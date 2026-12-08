import Cocoa
import WebKit
import Darwin

final class AppDelegate: NSObject, NSApplicationDelegate, WKNavigationDelegate, WKUIDelegate, WKDownloadDelegate {
    private var window: NSWindow!
    private var webView: WKWebView!
    private var popupWindows: [NSWindow] = []
    private var backendProcess: Process?
    private var serverPort: UInt16 = 18420
    private var serverURL: URL!
    private var dataDirURL: URL!
    private var logFileURL: URL!
    private var healthTimer: Timer?
    private var healthAttempts: Int = 0
    private var activeDownloads: [WKDownload: URL] = [:]

    func applicationDidFinishLaunching(_ notification: Notification) {
        setupDirectories()
        serverPort = findAvailablePort(preferred: 18420)
        serverURL = URL(string: "http://127.0.0.1:\(serverPort)/")!

        setupMenuBar()
        setupMainWindow()
        loadSplashHTML()
        startBackendProcess()
        startHealthPolling()
    }

    func applicationShouldTerminateAfterLastWindowClosed(_ sender: NSApplication) -> Bool {
        return true
    }

    func applicationWillTerminate(_ notification: Notification) {
        healthTimer?.invalidate()
        stopBackendProcess()
    }

    // MARK: - Directories & Port

    private func setupDirectories() {
        let fm = FileManager.default
        let appSupport = fm.urls(for: .applicationSupportDirectory, in: .userDomainMask).first!
        dataDirURL = appSupport.appendingPathComponent("ZLCompta", isDirectory: true)
        let logsDir = dataDirURL.appendingPathComponent("logs", isDirectory: true)
        try? fm.createDirectory(at: logsDir, withIntermediateDirectories: true)
        logFileURL = logsDir.appendingPathComponent("launcher.log")
    }

    private func findAvailablePort(preferred: UInt16) -> UInt16 {
        if isPortAvailable(preferred) {
            return preferred
        }
        let sock = socket(AF_INET, SOCK_STREAM, 0)
        guard sock >= 0 else { return preferred }
        defer { close(sock) }

        var addr = sockaddr_in()
        addr.sin_len = UInt8(MemoryLayout<sockaddr_in>.size)
        addr.sin_family = sa_family_t(AF_INET)
        addr.sin_port = in_port_t(0).bigEndian
        addr.sin_addr = in_addr(s_addr: inet_addr("127.0.0.1"))

        let bindResult = withUnsafePointer(to: &addr) {
            $0.withMemoryRebound(to: sockaddr.self, capacity: 1) {
                Darwin.bind(sock, $0, socklen_t(MemoryLayout<sockaddr_in>.size))
            }
        }
        guard bindResult == 0 else { return preferred }

        var assignedAddr = sockaddr_in()
        var len = socklen_t(MemoryLayout<sockaddr_in>.size)
        let nameResult = withUnsafeMutablePointer(to: &assignedAddr) {
            $0.withMemoryRebound(to: sockaddr.self, capacity: 1) {
                getsockname(sock, $0, &len)
            }
        }
        guard nameResult == 0 else { return preferred }
        return UInt16(bigEndian: assignedAddr.sin_port)
    }

    private func isPortAvailable(_ port: UInt16) -> Bool {
        let sock = socket(AF_INET, SOCK_STREAM, 0)
        guard sock >= 0 else { return false }
        defer { close(sock) }

        var reuse: Int32 = 1
        setsockopt(sock, SOL_SOCKET, SO_REUSEADDR, &reuse, socklen_t(MemoryLayout<Int32>.size))

        var addr = sockaddr_in()
        addr.sin_len = UInt8(MemoryLayout<sockaddr_in>.size)
        addr.sin_family = sa_family_t(AF_INET)
        addr.sin_port = port.bigEndian
        addr.sin_addr = in_addr(s_addr: inet_addr("127.0.0.1"))

        let res = withUnsafePointer(to: &addr) {
            $0.withMemoryRebound(to: sockaddr.self, capacity: 1) {
                Darwin.bind(sock, $0, socklen_t(MemoryLayout<sockaddr_in>.size))
            }
        }
        return res == 0
    }

    // MARK: - Window & Menu Bar

    private func setupMainWindow() {
        let screenFrame = NSScreen.main?.visibleFrame ?? NSRect(x: 0, y: 0, width: 1440, height: 900)
        let width = min(1440, max(1120, screenFrame.width - 60))
        let height = min(920, max(720, screenFrame.height - 60))
        let originX = screenFrame.origin.x + (screenFrame.width - width) / 2
        let originY = screenFrame.origin.y + (screenFrame.height - height) / 2

        window = NSWindow(
            contentRect: NSRect(x: originX, y: originY, width: width, height: height),
            styleMask: [.titled, .closable, .miniaturizable, .resizable],
            backing: .buffered,
            defer: false
        )
        window.title = "ZLCompta — Suite Comptable & Fiscale"
        window.minSize = NSSize(width: 1024, height: 680)
        window.setFrameAutosaveName("ZLComptaMainWindow")
        window.isReleasedWhenClosed = false

        let config = WKWebViewConfiguration()
        config.preferences.setValue(true, forKey: "developerExtrasEnabled")
        config.websiteDataStore = WKWebsiteDataStore.default()

        webView = WKWebView(frame: window.contentView!.bounds, configuration: config)
        webView.autoresizingMask = [.width, .height]
        webView.navigationDelegate = self
        webView.uiDelegate = self
        webView.allowsBackForwardNavigationGestures = false

        window.contentView?.addSubview(webView)
        window.makeKeyAndOrderFront(nil)
        NSApp.activate(ignoringOtherApps: true)
    }

    private func setupMenuBar() {
        let mainMenu = NSMenu()

        // App Menu
        let appMenuItem = NSMenuItem()
        mainMenu.addItem(appMenuItem)
        let appMenu = NSMenu()
        appMenu.addItem(withTitle: "À propos de ZLCompta", action: #selector(showAbout), keyEquivalent: "")
        appMenu.addItem(NSMenuItem.separator())
        appMenu.addItem(withTitle: "Ouvrir le dossier des données…", action: #selector(openDataFolder), keyEquivalent: "d")
        appMenu.addItem(withTitle: "Voir les journaux serveur…", action: #selector(openLogsFolder), keyEquivalent: "")
        appMenu.addItem(NSMenuItem.separator())
        appMenu.addItem(withTitle: "Masquer ZLCompta", action: #selector(NSApplication.hide(_:)), keyEquivalent: "h")
        appMenu.addItem(NSMenuItem.separator())
        appMenu.addItem(withTitle: "Quitter ZLCompta", action: #selector(NSApplication.terminate(_:)), keyEquivalent: "q")
        appMenuItem.submenu = appMenu

        // File Menu
        let fileMenuItem = NSMenuItem()
        mainMenu.addItem(fileMenuItem)
        let fileMenu = NSMenu(title: "Fichier")
        fileMenu.addItem(withTitle: "Actualiser", action: #selector(reloadWebView), keyEquivalent: "r")
        fileMenu.addItem(withTitle: "Imprimer…", action: #selector(printCurrentPage), keyEquivalent: "p")
        fileMenu.addItem(NSMenuItem.separator())
        fileMenu.addItem(withTitle: "Ouvrir dans le navigateur par défaut", action: #selector(openInBrowser), keyEquivalent: "o")
        fileMenu.addItem(NSMenuItem.separator())
        fileMenu.addItem(withTitle: "Fermer la fenêtre", action: #selector(NSWindow.performClose(_:)), keyEquivalent: "w")
        fileMenuItem.submenu = fileMenu

        // Edit Menu (indispensable pour Cmd+C / Cmd+V / Cmd+A / Cmd+Z dans WKWebView)
        let editMenuItem = NSMenuItem()
        mainMenu.addItem(editMenuItem)
        let editMenu = NSMenu(title: "Édition")
        editMenu.addItem(withTitle: "Annuler", action: Selector(("undo:")), keyEquivalent: "z")
        editMenu.addItem(withTitle: "Rétablir", action: Selector(("redo:")), keyEquivalent: "Z")
        editMenu.addItem(NSMenuItem.separator())
        editMenu.addItem(withTitle: "Couper", action: #selector(NSText.cut(_:)), keyEquivalent: "x")
        editMenu.addItem(withTitle: "Copier", action: #selector(NSText.copy(_:)), keyEquivalent: "c")
        editMenu.addItem(withTitle: "Coller", action: #selector(NSText.paste(_:)), keyEquivalent: "v")
        editMenu.addItem(withTitle: "Tout sélectionner", action: #selector(NSText.selectAll(_:)), keyEquivalent: "a")
        editMenuItem.submenu = editMenu

        // View Menu
        let viewMenuItem = NSMenuItem()
        mainMenu.addItem(viewMenuItem)
        let viewMenu = NSMenu(title: "Affichage")
        viewMenu.addItem(withTitle: "Zoom avant", action: #selector(zoomIn), keyEquivalent: "+")
        viewMenu.addItem(withTitle: "Zoom arrière", action: #selector(zoomOut), keyEquivalent: "-")
        viewMenu.addItem(withTitle: "Taille réelle", action: #selector(zoomReset), keyEquivalent: "0")
        viewMenu.addItem(NSMenuItem.separator())
        let fsItem = NSMenuItem(title: "Plein écran", action: #selector(NSWindow.toggleFullScreen(_:)), keyEquivalent: "f")
        fsItem.keyEquivalentModifierMask = [.command, .control]
        viewMenu.addItem(fsItem)
        viewMenuItem.submenu = viewMenu

        // Window Menu
        let windowMenuItem = NSMenuItem()
        mainMenu.addItem(windowMenuItem)
        let windowMenu = NSMenu(title: "Fenêtre")
        windowMenu.addItem(withTitle: "Réduire", action: #selector(NSWindow.performMiniaturize(_:)), keyEquivalent: "m")
        windowMenu.addItem(withTitle: "Agrandir", action: #selector(NSWindow.performZoom(_:)), keyEquivalent: "")
        windowMenuItem.submenu = windowMenu
        NSApp.windowsMenu = windowMenu

        NSApp.mainMenu = mainMenu
    }

    // MARK: - Menu Actions

    @objc private func showAbout() {
        let alert = NSAlert()
        alert.messageText = "ZLCompta v3.0.0"
        alert.informativeText = """
        Suite Comptable & Fiscale Française Nouvelle Génération
        PCG 2025 (ANC 2022-06) • Liasses 2033 / 2050-2059 / 2065 / 2035 / 2072 • EDI-TDFC & EDI-TVA • FEC • Factur-X

        Données stockées localement dans :
        \(dataDirURL.path)
        """
        alert.alertStyle = .informational
        alert.addButton(withTitle: "OK")
        alert.runModal()
    }

    @objc private func openDataFolder() {
        NSWorkspace.shared.open(dataDirURL)
    }

    @objc private func openLogsFolder() {
        NSWorkspace.shared.open(logFileURL.deletingLastPathComponent())
    }

    @objc private func reloadWebView() {
        webView.reload()
    }

    @objc private func printCurrentPage() {
        webView.evaluateJavaScript("window.print()", completionHandler: nil)
    }

    @objc private func openInBrowser() {
        NSWorkspace.shared.open(serverURL)
    }

    @objc private func zoomIn() {
        webView.pageZoom = min(2.0, webView.pageZoom + 0.1)
    }

    @objc private func zoomOut() {
        webView.pageZoom = max(0.6, webView.pageZoom - 0.1)
    }

    @objc private func zoomReset() {
        webView.pageZoom = 1.0
    }

    // MARK: - Splash & Error Views

    private func loadSplashHTML() {
        let html = """
        <!DOCTYPE html>
        <html lang="fr">
        <head>
          <meta charset="utf-8" />
          <style>
            * { box-sizing: border-box; margin: 0; padding: 0; }
            body {
              font-family: -apple-system, BlinkMacSystemFont, "SF Pro Display", "Segoe UI", sans-serif;
              background: #fafbf8;
              color: #14291a;
              height: 100vh;
              display: flex;
              align-items: center;
              justify-content: center;
            }
            .card {
              text-align: center;
              padding: 40px 48px;
              border-radius: 24px;
              background: #ffffff;
              border: 1px solid #dfe8d5;
              box-shadow: 0 12px 36px rgba(20, 41, 26, 0.06);
              max-width: 440px;
            }
            .logo {
              width: 68px;
              height: 68px;
              margin: 0 auto 20px;
              border-radius: 18px;
              background: linear-gradient(135deg, #a3e635 0%, #65a30d 55%, #3f6212 100%);
              display: flex;
              align-items: center;
              justify-content: center;
              color: white;
              font-weight: 800;
              font-size: 26px;
              letter-spacing: -0.03em;
              box-shadow: 0 8px 20px rgba(101, 163, 13, 0.30);
            }
            h1 { font-size: 22px; font-weight: 700; letter-spacing: -0.02em; }
            h1 span { color: #65a30d; }
            p { font-size: 13px; color: #5c7361; margin-top: 8px; }
            .bar {
              margin: 22px auto 0;
              width: 180px;
              height: 4px;
              background: #eaf1e2;
              border-radius: 999px;
              overflow: hidden;
            }
            .bar-inner {
              width: 45%;
              height: 100%;
              background: #65a30d;
              border-radius: 999px;
              animation: slide 1.1s ease-in-out infinite;
            }
            @keyframes slide {
              0% { transform: translateX(-100%); }
              100% { transform: translateX(260%); }
            }
          </style>
        </head>
        <body>
          <div class="card">
            <div class="logo">ZL</div>
            <h1>ZL<span>Compta</span></h1>
            <p>Démarrage du moteur comptable &amp; fiscal PCG 2025…</p>
            <div class="bar"><div class="bar-inner"></div></div>
          </div>
        </body>
        </html>
        """
        webView.loadHTMLString(html, baseURL: nil)
    }

    private func showStartupError(_ detail: String) {
        let escaped = detail
            .replacingOccurrences(of: "&", with: "&amp;")
            .replacingOccurrences(of: "<", with: "&lt;")
            .replacingOccurrences(of: ">", with: "&gt;")
        let html = """
        <!DOCTYPE html>
        <html lang="fr">
        <head>
          <meta charset="utf-8" />
          <style>
            body {
              font-family: -apple-system, BlinkMacSystemFont, sans-serif;
              background: #fafbf8;
              color: #14291a;
              display: flex;
              align-items: center;
              justify-content: center;
              height: 100vh;
              margin: 0;
            }
            .box {
              max-width: 600px;
              background: white;
              border: 1px solid #fecaca;
              border-radius: 18px;
              padding: 28px 32px;
            }
            h2 { color: #b91c1c; margin: 0 0 10px; font-size: 18px; }
            p { font-size: 13px; color: #445949; line-height: 1.5; }
            pre {
              margin-top: 14px;
              background: #14291a;
              color: #d9f99d;
              padding: 12px;
              border-radius: 10px;
              font-size: 11px;
              overflow: auto;
              max-height: 220px;
              white-space: pre-wrap;
            }
          </style>
        </head>
        <body>
          <div class="box">
            <h2>Impossible de démarrer le moteur local ZLCompta</h2>
            <p>Vérifiez le journal dans <code>\(logFileURL.path)</code> (menu ZLCompta → Voir les journaux serveur…).</p>
            <pre>\(escaped)</pre>
          </div>
        </body>
        </html>
        """
        webView.loadHTMLString(html, baseURL: nil)
    }

    // MARK: - Embedded Backend Lifecycle

    private func startBackendProcess() {
        guard let resourcePath = Bundle.main.resourcePath else {
            showStartupError("Bundle.main.resourcePath introuvable.")
            return
        }
        let backendExec = URL(fileURLWithPath: resourcePath)
            .appendingPathComponent("backend/zlcompta-backend")
        let frontendDir = URL(fileURLWithPath: resourcePath)
            .appendingPathComponent("frontend")
        let bundledDataDir = URL(fileURLWithPath: resourcePath)
            .appendingPathComponent("bundled_data")

        guard FileManager.default.isExecutableFile(atPath: backendExec.path) else {
            showStartupError("Binaire serveur introuvable ou non exécutable : \(backendExec.path)")
            return
        }

        let proc = Process()
        proc.executableURL = backendExec
        proc.currentDirectoryURL = dataDirURL

        var env = ProcessInfo.processInfo.environment
        env["ZLCOMPTA_ENV"] = "production"
        env["ZLCOMPTA_SEED_DEMO"] = "0"
        env["ZLCOMPTA_HOST"] = "127.0.0.1"
        env["ZLCOMPTA_PORT"] = String(serverPort)
        env["ZLCOMPTA_DATA_DIR"] = dataDirURL.path
        env["ZLCOMPTA_STATIC_DIR"] = frontendDir.path
        env["ZLCOMPTA_BUNDLED_DATA_DIR"] = bundledDataDir.path
        env["PYTHONUNBUFFERED"] = "1"
        proc.environment = env

        FileManager.default.createFile(atPath: logFileURL.path, contents: nil)
        if let fh = try? FileHandle(forWritingTo: logFileURL) {
            proc.standardOutput = fh
            proc.standardError = fh
        }

        do {
            try proc.run()
            backendProcess = proc
        } catch {
            showStartupError("Erreur de lancement du serveur : \(error.localizedDescription)")
        }
    }

    private func stopBackendProcess() {
        guard let proc = backendProcess, proc.isRunning else { return }
        proc.terminate()
        let deadline = Date().addingTimeInterval(2.0)
        while proc.isRunning && Date() < deadline {
            Thread.sleep(forTimeInterval: 0.05)
        }
        if proc.isRunning {
            kill(proc.processIdentifier, SIGKILL)
        }
        backendProcess = nil
    }

    private func startHealthPolling() {
        healthAttempts = 0
        healthTimer = Timer.scheduledTimer(withTimeInterval: 0.2, repeats: true) { [weak self] _ in
            self?.checkBackendHealth()
        }
    }

    private func checkBackendHealth() {
        healthAttempts += 1
        if let proc = backendProcess, !proc.isRunning {
            healthTimer?.invalidate()
            let logTail = (try? String(contentsOf: logFileURL, encoding: .utf8)) ?? "Aucun détail dans le journal."
            showStartupError("Le serveur s'est arrêté (code \(proc.terminationStatus)).\n\n\(logTail.suffix(2000))")
            return
        }
        if healthAttempts > 150 {
            healthTimer?.invalidate()
            let logTail = (try? String(contentsOf: logFileURL, encoding: .utf8)) ?? ""
            showStartupError("Délai dépassé lors du démarrage du serveur local.\n\n\(logTail.suffix(2000))")
            return
        }

        let healthURL = URL(string: "http://127.0.0.1:\(serverPort)/api/health")!
        var req = URLRequest(url: healthURL)
        req.timeoutInterval = 1.0
        URLSession.shared.dataTask(with: req) { [weak self] _, response, _ in
            guard let self = self else { return }
            if let http = response as? HTTPURLResponse, http.statusCode == 200 {
                DispatchQueue.main.async {
                    self.healthTimer?.invalidate()
                    self.webView.load(URLRequest(url: self.serverURL))
                }
            }
        }.resume()
    }

    // MARK: - WKNavigationDelegate (Downloads & External Links)

    func webView(
        _ webView: WKWebView,
        decidePolicyFor navigationAction: WKNavigationAction,
        preferences: WKWebpagePreferences,
        decisionHandler: @escaping (WKNavigationActionPolicy, WKWebpagePreferences) -> Void
    ) {
        if navigationAction.shouldPerformDownload {
            decisionHandler(.download, preferences)
            return
        }
        if let url = navigationAction.request.url,
           let host = url.host,
           host != "127.0.0.1" && host != "localhost" && (url.scheme == "http" || url.scheme == "https") {
            NSWorkspace.shared.open(url)
            decisionHandler(.cancel, preferences)
            return
        }
        decisionHandler(.allow, preferences)
    }

    func webView(
        _ webView: WKWebView,
        decidePolicyFor navigationResponse: WKNavigationResponse,
        decisionHandler: @escaping (WKNavigationResponsePolicy) -> Void
    ) {
        if let http = navigationResponse.response as? HTTPURLResponse,
           let disp = http.value(forHTTPHeaderField: "Content-Disposition")?.lowercased(),
           disp.contains("attachment") {
            decisionHandler(.download)
            return
        }
        if !navigationResponse.canShowMIMEType {
            decisionHandler(.download)
            return
        }
        decisionHandler(.allow)
    }

    func webView(_ webView: WKWebView, navigationAction: WKNavigationAction, didBecome download: WKDownload) {
        download.delegate = self
    }

    func webView(_ webView: WKWebView, navigationResponse: WKNavigationResponse, didBecome download: WKDownload) {
        download.delegate = self
    }

    // MARK: - WKDownloadDelegate

    func download(
        _ download: WKDownload,
        decideDestinationUsing response: URLResponse,
        suggestedFilename: String,
        completionHandler: @escaping (URL?) -> Void
    ) {
        DispatchQueue.main.async {
            let panel = NSSavePanel()
            panel.nameFieldStringValue = suggestedFilename
            panel.directoryURL = FileManager.default.urls(for: .downloadsDirectory, in: .userDomainMask).first
            panel.canCreateDirectories = true
            panel.beginSheetModal(for: self.window) { resp in
                if resp == .OK, let dest = panel.url {
                    try? FileManager.default.removeItem(at: dest)
                    self.activeDownloads[download] = dest
                    completionHandler(dest)
                } else {
                    completionHandler(nil)
                }
            }
        }
    }

    func downloadDidFinish(_ download: WKDownload) {
        if let savedURL = activeDownloads.removeValue(forKey: download) {
            NSWorkspace.shared.activateFileViewerSelecting([savedURL])
        }
    }

    func download(_ download: WKDownload, didFailWithError error: Error, resumeData: Data?) {
        activeDownloads.removeValue(forKey: download)
    }

    // MARK: - WKUIDelegate (File Picker, Popups, Dialogs)

    func webView(
        _ webView: WKWebView,
        runOpenPanelWith parameters: WKOpenPanelParameters,
        initiatedByFrame frame: WKFrameInfo,
        completionHandler: @escaping ([URL]?) -> Void
    ) {
        let panel = NSOpenPanel()
        panel.canChooseFiles = true
        panel.canChooseDirectories = parameters.allowsDirectories
        panel.allowsMultipleSelection = parameters.allowsMultipleSelection
        panel.beginSheetModal(for: window) { resp in
            completionHandler(resp == .OK ? panel.urls : nil)
        }
    }

    func webView(
        _ webView: WKWebView,
        createWebViewWith configuration: WKWebViewConfiguration,
        for navigationAction: WKNavigationAction,
        windowFeatures: WKWindowFeatures
    ) -> WKWebView? {
        if let url = navigationAction.request.url {
            if let host = url.host, host != "127.0.0.1" && host != "localhost" {
                NSWorkspace.shared.open(url)
                return nil
            }
            let popup = NSWindow(
                contentRect: NSRect(x: 0, y: 0, width: 1080, height: 820),
                styleMask: [.titled, .closable, .miniaturizable, .resizable],
                backing: .buffered,
                defer: false
            )
            popup.center()
            popup.title = "ZLCompta — Aperçu document"
            let childWebView = WKWebView(frame: popup.contentView!.bounds, configuration: configuration)
            childWebView.autoresizingMask = [.width, .height]
            childWebView.navigationDelegate = self
            childWebView.uiDelegate = self
            popup.contentView?.addSubview(childWebView)
            popup.makeKeyAndOrderFront(nil)
            popupWindows.append(popup)
            childWebView.load(navigationAction.request)
            return childWebView
        }
        return nil
    }

    func webView(
        _ webView: WKWebView,
        runJavaScriptAlertPanelWithMessage message: String,
        initiatedByFrame frame: WKFrameInfo,
        completionHandler: @escaping () -> Void
    ) {
        let alert = NSAlert()
        alert.messageText = "ZLCompta"
        alert.informativeText = message
        alert.addButton(withTitle: "OK")
        alert.beginSheetModal(for: window) { _ in completionHandler() }
    }

    func webView(
        _ webView: WKWebView,
        runJavaScriptConfirmPanelWithMessage message: String,
        initiatedByFrame frame: WKFrameInfo,
        completionHandler: @escaping (Bool) -> Void
    ) {
        let alert = NSAlert()
        alert.messageText = "ZLCompta"
        alert.informativeText = message
        alert.addButton(withTitle: "Confirmer")
        alert.addButton(withTitle: "Annuler")
        alert.beginSheetModal(for: window) { resp in
            completionHandler(resp == .alertFirstButtonReturn)
        }
    }
}

let app = NSApplication.shared
let delegate = AppDelegate()
app.delegate = delegate
app.setActivationPolicy(.regular)
app.run()
