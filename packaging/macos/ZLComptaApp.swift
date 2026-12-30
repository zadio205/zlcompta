import Cocoa
import CryptoKit
import WebKit
import Darwin

final class AppDelegate: NSObject, NSApplicationDelegate, WKNavigationDelegate, WKUIDelegate, WKDownloadDelegate {
    private var window: NSWindow!
    private var webView: WKWebView!
    private var popupWindows: [NSWindow] = []
    private var backendProcess: Process?
    private var serverPort: UInt16 = 18420
    private var serverURL: URL!
    // Connue de cette fenêtre et du moteur seulement : les autres sessions du même Mac n'obtiennent rien
    private let launchKey = UUID().uuidString + UUID().uuidString
    private var openingURL: URL { URL(string: "ouvrir?cle=\(launchKey)", relativeTo: serverURL)!.absoluteURL }
    private var dataDirURL: URL!
    private var logFileURL: URL!
    private var healthTimer: Timer?
    private var healthAttempts: Int = 0
    private var activeDownloads: [WKDownload: URL] = [:]
    private lazy var appUpdater = AppUpdater(appDelegate: self)

    var currentAppVersion: String {
        (Bundle.main.infoDictionary?["CFBundleShortVersionString"] as? String)?
            .trimmingCharacters(in: .whitespacesAndNewlines) ?? "0.0.0"
    }

    var githubRepo: String {
        let raw = (Bundle.main.infoDictionary?["ZLGitHubRepo"] as? String)?
            .trimmingCharacters(in: .whitespacesAndNewlines)
        return (raw?.isEmpty == false) ? raw! : "zadio205/zlcompta"
    }

    /// Vide tant que l'éditeur ne signe pas ses versions (packaging/signer_version.py)
    var publisherKey: String {
        (Bundle.main.infoDictionary?["ZLPublisherKey"] as? String)?
            .trimmingCharacters(in: .whitespacesAndNewlines) ?? ""
    }

    var logsDirectoryURL: URL {
        dataDirURL.appendingPathComponent("logs", isDirectory: true)
    }

    func applicationDidFinishLaunching(_ notification: Notification) {
        setupDirectories()
        serverPort = findAvailablePort(preferred: 18420)
        serverURL = URL(string: "http://127.0.0.1:\(serverPort)/")!

        setupMenuBar()
        setupMainWindow()
        loadSplashHTML()
        startBackendProcess()
        startHealthPolling()

        DispatchQueue.main.asyncAfter(deadline: .now() + 4.0) { [weak self] in
            self?.appUpdater.checkForUpdates(interactive: false)
        }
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
        appMenu.addItem(withTitle: "Rechercher des mises à jour…", action: #selector(checkForUpdatesManually), keyEquivalent: "u")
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
        alert.messageText = "ZLCompta v\(currentAppVersion)"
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

    @objc private func checkForUpdatesManually() {
        appUpdater.checkForUpdates(interactive: true)
    }

    func stopBackendForUpdate() {
        healthTimer?.invalidate()
        stopBackendProcess()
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
        NSWorkspace.shared.open(openingURL)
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
              width: 76px;
              height: 76px;
              margin: 0 auto 20px;
              border-radius: 20px;
              background: linear-gradient(135deg, #ffffff 0%, #f3f9ea 100%);
              border: 1px solid #dce6d2;
              display: flex;
              align-items: center;
              justify-content: center;
              padding: 7px;
              box-sizing: border-box;
              box-shadow: 0 12px 32px rgba(20, 41, 26, 0.14);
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
            <div class="logo">
              <svg viewBox="0 0 120 96" width="62" height="50" aria-hidden="true">
                <defs>
                  <linearGradient id="splashPistache" x1="0%" y1="0%" x2="100%" y2="100%">
                    <stop offset="0%" stop-color="#89c724" />
                    <stop offset="100%" stop-color="#699e14" />
                  </linearGradient>
                  <linearGradient id="splashForest" x1="80%" y1="0%" x2="20%" y2="100%">
                    <stop offset="0%" stop-color="#164f1d" />
                    <stop offset="100%" stop-color="#08290c" />
                  </linearGradient>
                </defs>
                <path d="M 24 27.5 L 54.0 27.5 C 60.8 27.5 62.2 33.2 56.8 39.0 L 31.8 58.3 L 55.8 58.3 L 49.0 69.5 L 18.5 69.5 C 11.8 69.5 10.6 64.0 16.0 58.7 L 41.2 38.5 L 15.5 38.5 Z" fill="url(#splashPistache)" />
                <path d="M 62.8 27.5 L 74.2 27.5 L 69.9 58.3 L 76.4 58.3 C 73.0 62.7 69.0 66.5 64.0 69.5 L 56.8 69.5 Z" fill="url(#splashPistache)" />
                <path d="M 85.2 18.5 C 97.6 16.8 104.2 23.6 101.6 35.8 C 99.7 44.2 95.6 51.8 90.6 58.3 L 98.4 58.3 L 90.0 69.5 L 81.6 69.5 C 71.2 79.8 58.6 86.5 49.6 86.5 C 43.2 86.5 41.4 81.0 43.0 72.2 L 48.6 72.2 C 50.2 77.0 54.4 77.8 60.8 74.8 C 70.6 70.4 80.4 60.4 87.2 48.2 C 93.2 37.6 95.6 27.8 92.5 22.6 C 90.9 19.9 88.4 18.8 85.2 18.5 Z" fill="url(#splashForest)" />
                <path d="M 65.5 26.0 C 75.5 14.5 89.2 8.4 98.5 10.4 C 105.5 11.9 107.2 19.4 103.8 27.8 C 103.5 20.4 100.2 15.1 93.8 14.0 C 84.8 12.4 74.5 17.4 65.5 26.0 Z" fill="url(#splashPistache)" />
              </svg>
            </div>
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
        let existingPath = env["PATH"] ?? "/usr/bin:/bin:/usr/sbin:/sbin"
        env["PATH"] = "/opt/homebrew/bin:/usr/local/bin:\(existingPath)"
        env["ZLCOMPTA_ENV"] = "production"
        env["ZLCOMPTA_SEED_DEMO"] = "0"
        env["ZLCOMPTA_HOST"] = "127.0.0.1"
        env["ZLCOMPTA_PORT"] = String(serverPort)
        env["ZLCOMPTA_LAUNCH_KEY"] = launchKey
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
                    let req = URLRequest(
                        url: self.openingURL,
                        cachePolicy: .reloadIgnoringLocalCacheData,
                        timeoutInterval: 60.0
                    )
                    self.webView.load(req)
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

// MARK: - GitHub Releases In-App Updater (Option 1)

private struct GitHubAsset: Codable {
    let name: String
    let browser_download_url: String
    let size: Int64?
    let digest: String?
}

private struct GitHubRelease: Codable {
    let tag_name: String
    let name: String?
    let body: String?
    let html_url: String
    let assets: [GitHubAsset]
}

final class AppUpdater: NSObject, URLSessionDownloadDelegate {
    private weak var appDelegate: AppDelegate?
    private let skippedVersionKey = "ZLSkippedUpdateVersion"
    private var isChecking = false
    private var isUpdating = false

    private var progressWindow: NSWindow?
    private var progressLabel: NSTextField?
    private var progressBar: NSProgressIndicator?
    private var cancelButton: NSButton?
    private var downloadTask: URLSessionDownloadTask?
    private var downloadSession: URLSession?
    private var activeTempDir: URL?
    private var pendingAsset: GitHubAsset?
    private var pendingRelease: GitHubRelease?
    private var expectedSha256: String?
    private var publisherSignature: String?
    private var downloadedFileURL: URL?

    init(appDelegate: AppDelegate) {
        self.appDelegate = appDelegate
        super.init()
    }

    // MARK: - Semantic Version & Asset Helpers

    static func parseVersion(_ raw: String) -> (parts: [Int], isPrerelease: Bool) {
        var cleaned = raw.trimmingCharacters(in: .whitespacesAndNewlines)
        if cleaned.lowercased().hasPrefix("v") {
            cleaned.removeFirst()
        }
        let dashSplit = cleaned.split(separator: "-", maxSplits: 1, omittingEmptySubsequences: false)
        let core = String(dashSplit.first ?? "")
        let isPrerelease = dashSplit.count > 1 && !dashSplit[1].isEmpty
        let parts = core.split(separator: ".").map { seg -> Int in
            let digits = seg.prefix { $0.isNumber }
            return Int(digits) ?? 0
        }
        return (parts.isEmpty ? [0] : parts, isPrerelease)
    }

    static func isVersion(_ remote: String, newerThan local: String) -> Bool {
        let r = parseVersion(remote)
        let l = parseVersion(local)
        let count = max(r.parts.count, l.parts.count)
        for idx in 0..<count {
            let rv = idx < r.parts.count ? r.parts[idx] : 0
            let lv = idx < l.parts.count ? l.parts[idx] : 0
            if rv != lv {
                return rv > lv
            }
        }
        // Même version numérique : stable > pré-release
        return l.isPrerelease && !r.isPrerelease
    }

    private static var hostArchToken: String {
        #if arch(arm64)
        return "arm64"
        #elseif arch(x86_64)
        return "x86_64"
        #else
        return "arm64"
        #endif
    }

    private static func selectAsset(from assets: [GitHubAsset]) -> GitHubAsset? {
        let arch = hostArchToken
        let dmgs = assets.filter { $0.name.lowercased().hasSuffix(".dmg") }
        if let exactDmg = dmgs.first(where: { $0.name.lowercased().contains(arch) }) {
            return exactDmg
        }
        if let anyDmg = dmgs.first {
            return anyDmg
        }
        let zips = assets.filter { $0.name.lowercased().hasSuffix(".zip") }
        if let exactZip = zips.first(where: { $0.name.lowercased().contains(arch) }) {
            return exactZip
        }
        return zips.first
    }

    private static func extractSha256Hex(from text: String, preferredAssetName: String) -> String? {
        let lines = text.components(separatedBy: .newlines)
        for line in lines {
            let trimmed = line.trimmingCharacters(in: .whitespacesAndNewlines)
            if trimmed.isEmpty { continue }
            if trimmed.localizedCaseInsensitiveContains(preferredAssetName),
               let hex = firstSha256Hex(in: trimmed) {
                return hex
            }
        }
        if lines.filter({ !$0.trimmingCharacters(in: .whitespaces).isEmpty }).count == 1 {
            return firstSha256Hex(in: text)
        }
        return nil
    }

    private static func firstSha256Hex(in text: String) -> String? {
        guard let regex = try? NSRegularExpression(pattern: "\\b([A-Fa-f0-9]{64})\\b") else {
            return nil
        }
        let nsRange = NSRange(text.startIndex..<text.endIndex, in: text)
        guard let match = regex.firstMatch(in: text, range: nsRange),
              let range = Range(match.range(at: 1), in: text) else {
            return nil
        }
        return String(text[range]).lowercased()
    }

    private func resolveExpectedSha256(
        for asset: GitHubAsset,
        in assets: [GitHubAsset],
        userAgent: String,
        completion: @escaping (String?) -> Void
    ) {
        if let digest = asset.digest?.trimmingCharacters(in: .whitespacesAndNewlines),
           digest.lowercased().hasPrefix("sha256:"),
           let hex = Self.firstSha256Hex(in: digest) {
            completion(hex)
            return
        }

        let sidecar = assets.first(where: { $0.name.lowercased() == "\(asset.name.lowercased()).sha256" })
            ?? assets.first(where: { $0.name.uppercased() == "SHA256SUMS.TXT" || $0.name.lowercased() == "sha256sums.txt" })

        guard let sidecarAsset = sidecar, let url = URL(string: sidecarAsset.browser_download_url) else {
            completion(nil)
            return
        }

        var req = URLRequest(url: url)
        req.timeoutInterval = 10.0
        req.setValue(userAgent, forHTTPHeaderField: "User-Agent")
        URLSession.shared.dataTask(with: req) { data, response, _ in
            guard let http = response as? HTTPURLResponse,
                  (200..<300).contains(http.statusCode),
                  let data = data,
                  let text = String(data: data, encoding: .utf8) else {
                completion(nil)
                return
            }
            completion(Self.extractSha256Hex(from: text, preferredAssetName: asset.name))
        }.resume()
    }

    /// Signature faite hors de GitHub : un compte GitHub volé ne suffit pas à publier une version.
    private func fetchPublisherSignature(for asset: GitHubAsset, in assets: [GitHubAsset], completion: @escaping (String?) -> Void) {
        guard let file = assets.first(where: { $0.name == "signatures.json" }), let url = URL(string: file.browser_download_url) else {
            completion(nil)
            return
        }
        var req = URLRequest(url: url)
        req.timeoutInterval = 10.0
        URLSession.shared.dataTask(with: req) { data, _, _ in
            let signatures = data.flatMap { try? JSONDecoder().decode([String: String].self, from: $0) }
            completion(signatures?[asset.name])
        }.resume()
    }

    private static func isSignedByPublisher(name: String, tag: String, sha256: String, signature: String?, key: String) -> Bool {
        let version = tag.hasPrefix("v") ? String(tag.dropFirst()) : tag
        // Le nom porte la version : une ancienne version signée ne peut pas être présentée comme nouvelle
        guard name.contains("-\(version)-"),
              let signature = signature.flatMap({ Data(base64Encoded: $0) }),
              let raw = Data(base64Encoded: key),
              let publicKey = try? Curve25519.Signing.PublicKey(rawRepresentation: raw) else { return false }
        return publicKey.isValidSignature(signature, for: Data("zlcompta-publication\n\(name)\n\(sha256)".utf8))
    }

    // MARK: - Public Entry Point

    func checkForUpdates(interactive: Bool) {
        guard !isChecking, !isUpdating, let appDelegate = appDelegate else { return }
        isChecking = true

        let repo = appDelegate.githubRepo
        let currentVersion = appDelegate.currentAppVersion
        let userAgent = "ZLCompta-macOS-Updater/\(currentVersion)"
        guard let apiURL = URL(string: "https://api.github.com/repos/\(repo)/releases/latest") else {
            isChecking = false
            return
        }

        var req = URLRequest(url: apiURL)
        req.timeoutInterval = 15.0
        req.cachePolicy = .reloadIgnoringLocalCacheData
        req.setValue("application/vnd.github+json", forHTTPHeaderField: "Accept")
        req.setValue(userAgent, forHTTPHeaderField: "User-Agent")

        URLSession.shared.dataTask(with: req) { [weak self] data, response, error in
            DispatchQueue.main.async {
                guard let self = self else { return }
                self.isChecking = false

                if let error = error {
                    if interactive {
                        self.showInfoAlert(
                            title: "Impossible de vérifier les mises à jour",
                            message: "Connexion à GitHub impossible (\(error.localizedDescription)). Vérifiez votre accès Internet et réessayez."
                        )
                    }
                    return
                }

                guard let http = response as? HTTPURLResponse else {
                    if interactive {
                        self.showInfoAlert(
                            title: "Réponse invalide",
                            message: "Le serveur de mises à jour n'a pas renvoyé de réponse valide."
                        )
                    }
                    return
                }

                guard (200..<300).contains(http.statusCode), let data = data else {
                    if interactive {
                        let detail = http.statusCode == 404
                            ? "Aucune version publiée n'a encore été trouvée sur GitHub Releases."
                            : "GitHub a renvoyé le code HTTP \(http.statusCode)."
                        self.showInfoAlert(title: "Vérification des mises à jour", message: detail)
                    }
                    return
                }

                guard let release = try? JSONDecoder().decode(GitHubRelease.self, from: data) else {
                    if interactive {
                        self.showInfoAlert(
                            title: "Format inattendu",
                            message: "Impossible de lire les informations de la dernière version."
                        )
                    }
                    return
                }

                guard Self.isVersion(release.tag_name, newerThan: currentVersion) else {
                    if interactive {
                        self.showInfoAlert(
                            title: "ZLCompta est à jour",
                            message: "Vous utilisez déjà la dernière version disponible (v\(currentVersion))."
                        )
                    }
                    return
                }

                if !interactive {
                    // Publiée mais pas encore signée par l'éditeur : elle sera proposée une fois signée
                    if !appDelegate.publisherKey.isEmpty && !release.assets.contains(where: { $0.name == "signatures.json" }) {
                        return
                    }
                    let skipped = UserDefaults.standard.string(forKey: self.skippedVersionKey) ?? ""
                    if !skipped.isEmpty && !Self.isVersion(release.tag_name, newerThan: skipped) {
                        return
                    }
                }

                self.presentUpdatePrompt(release: release, currentVersion: currentVersion, interactive: interactive)
            }
        }.resume()
    }

    private func presentUpdatePrompt(release: GitHubRelease, currentVersion: String, interactive: Bool) {
        let asset = Self.selectAsset(from: release.assets)
        let remoteVersion = release.tag_name.trimmingCharacters(in: .whitespacesAndNewlines)
        let notesRaw = (release.body ?? "").trimmingCharacters(in: .whitespacesAndNewlines)
        let notesExcerpt: String
        if notesRaw.isEmpty {
            notesExcerpt = "Nouvelle version disponible sur GitHub Releases."
        } else if notesRaw.count > 500 {
            notesExcerpt = String(notesRaw.prefix(500)) + "…"
        } else {
            notesExcerpt = notesRaw
        }

        let alert = NSAlert()
        alert.alertStyle = .informational
        alert.messageText = "Nouvelle version disponible : ZLCompta \(remoteVersion)"
        alert.informativeText = """
        Version installée : v\(currentVersion) → Nouvelle version : \(remoteVersion)

        \(notesExcerpt)

        Vos dossiers comptables (~/Library/Application Support/ZLCompta) sont intégralement conservés lors de la mise à jour.
        """

        if asset != nil {
            alert.addButton(withTitle: "Mettre à jour et relancer")
        } else {
            alert.addButton(withTitle: "Ouvrir la page de téléchargement")
        }
        alert.addButton(withTitle: "Plus tard")
        if !interactive {
            alert.addButton(withTitle: "Ignorer cette version")
        }

        let response = alert.runModal()
        if response == .alertFirstButtonReturn {
            if let asset = asset {
                startInPlaceUpdate(release: release, asset: asset)
            } else if let pageURL = URL(string: release.html_url) {
                NSWorkspace.shared.open(pageURL)
            }
        } else if response == .alertThirdButtonReturn {
            UserDefaults.standard.set(remoteVersion, forKey: skippedVersionKey)
        }
    }

    // MARK: - Pre-flight, Download & Atomic Replace

    private func startInPlaceUpdate(release: GitHubRelease, asset: GitHubAsset) {
        let bundleURL = Bundle.main.bundleURL.standardizedFileURL
        let bundlePath = bundleURL.path

        if bundlePath.hasPrefix("/Volumes/") || bundlePath.contains("AppTranslocation") {
            let alert = NSAlert()
            alert.alertStyle = .warning
            alert.messageText = "Déplacez d'abord ZLCompta dans Applications"
            alert.informativeText = """
            ZLCompta est actuellement lancée depuis une image disque ou un emplacement temporaire (\(bundlePath)).
            Glissez d'abord ZLCompta.app dans le dossier Applications, puis relancez la mise à jour depuis Applications.
            """
            alert.addButton(withTitle: "OK")
            alert.runModal()
            return
        }

        let parentDir = bundleURL.deletingLastPathComponent()
        guard FileManager.default.isWritableFile(atPath: parentDir.path) else {
            let alert = NSAlert()
            alert.alertStyle = .warning
            alert.messageText = "Droits insuffisants sur \(parentDir.lastPathComponent)"
            alert.informativeText = "ZLCompta ne peut pas remplacer automatiquement l'application dans \(parentDir.path). Voulez-vous ouvrir la page de téléchargement GitHub ?"
            alert.addButton(withTitle: "Ouvrir GitHub Releases")
            alert.addButton(withTitle: "Annuler")
            if alert.runModal() == .alertFirstButtonReturn, let url = URL(string: release.html_url) {
                NSWorkspace.shared.open(url)
            }
            return
        }

        guard let downloadURL = URL(string: asset.browser_download_url) else {
            showErrorAlert(title: "URL invalide", message: "Le lien de téléchargement de \(asset.name) est invalide.")
            return
        }

        let tempDir = FileManager.default.temporaryDirectory
            .appendingPathComponent("ZLCompta-Update-\(UUID().uuidString)", isDirectory: true)
        do {
            try FileManager.default.createDirectory(at: tempDir, withIntermediateDirectories: true)
        } catch {
            showErrorAlert(title: "Erreur temporaire", message: "Impossible de créer le dossier temporaire : \(error.localizedDescription)")
            return
        }

        isUpdating = true
        activeTempDir = tempDir
        pendingAsset = asset
        pendingRelease = release
        publisherSignature = nil
        expectedSha256 = nil
        downloadedFileURL = nil

        showProgressWindow(initialStatus: "Préparation de la mise à jour \(release.tag_name)…")

        let currentVersion = appDelegate?.currentAppVersion ?? "0.0.0"
        let userAgent = "ZLCompta-macOS-Updater/\(currentVersion)"

        let begin: (String?, String?) -> Void = { [weak self] shaHex, signature in
            DispatchQueue.main.async {
                guard let self = self, self.isUpdating else { return }
                self.expectedSha256 = shaHex
                self.publisherSignature = signature

                let cfg = URLSessionConfiguration.ephemeral
                cfg.requestCachePolicy = .reloadIgnoringLocalCacheData
                let session = URLSession(configuration: cfg, delegate: self, delegateQueue: .main)
                self.downloadSession = session

                var req = URLRequest(url: downloadURL)
                req.setValue(userAgent, forHTTPHeaderField: "User-Agent")
                let task = session.downloadTask(with: req)
                self.downloadTask = task
                self.updateProgressUI(status: "Téléchargement de \(asset.name)…", fraction: nil)
                task.resume()
            }
        }
        resolveExpectedSha256(for: asset, in: release.assets, userAgent: userAgent) { [weak self] shaHex in
            self?.fetchPublisherSignature(for: asset, in: release.assets) { begin(shaHex, $0) }
        }
    }

    private func showProgressWindow(initialStatus: String) {
        let win = NSWindow(
            contentRect: NSRect(x: 0, y: 0, width: 420, height: 130),
            styleMask: [.titled],
            backing: .buffered,
            defer: false
        )
        win.title = "Mise à jour ZLCompta"
        win.center()
        win.isReleasedWhenClosed = false

        let content = NSView(frame: NSRect(x: 0, y: 0, width: 420, height: 130))

        let label = NSTextField(labelWithString: initialStatus)
        label.frame = NSRect(x: 20, y: 84, width: 380, height: 22)
        label.font = NSFont.systemFont(ofSize: 13, weight: .medium)
        label.lineBreakMode = .byTruncatingMiddle
        content.addSubview(label)

        let bar = NSProgressIndicator(frame: NSRect(x: 20, y: 54, width: 380, height: 18))
        bar.isIndeterminate = true
        bar.minValue = 0
        bar.maxValue = 1
        bar.startAnimation(nil)
        content.addSubview(bar)

        let btn = NSButton(title: "Annuler", target: self, action: #selector(cancelActiveUpdate))
        btn.frame = NSRect(x: 310, y: 14, width: 90, height: 28)
        btn.bezelStyle = .rounded
        content.addSubview(btn)

        win.contentView = content
        win.makeKeyAndOrderFront(nil)

        progressWindow = win
        progressLabel = label
        progressBar = bar
        cancelButton = btn
    }

    private func updateProgressUI(status: String, fraction: Double?) {
        progressLabel?.stringValue = status
        guard let bar = progressBar else { return }
        if let fraction = fraction {
            if bar.isIndeterminate {
                bar.stopAnimation(nil)
                bar.isIndeterminate = false
            }
            bar.doubleValue = max(0.0, min(1.0, fraction))
        } else if !bar.isIndeterminate {
            bar.isIndeterminate = true
            bar.startAnimation(nil)
        }
    }

    private func closeProgressWindow() {
        progressWindow?.orderOut(nil)
        progressWindow = nil
        progressLabel = nil
        progressBar = nil
        cancelButton = nil
    }

    @objc private func cancelActiveUpdate() {
        downloadTask?.cancel()
        downloadSession?.invalidateAndCancel()
        cleanupUpdaterState(removeTempDir: true)
    }

    private func cleanupUpdaterState(removeTempDir: Bool) {
        downloadTask = nil
        downloadSession?.invalidateAndCancel()
        downloadSession = nil
        if removeTempDir, let dir = activeTempDir {
            try? FileManager.default.removeItem(at: dir)
        }
        activeTempDir = nil
        pendingAsset = nil
        pendingRelease = nil
        expectedSha256 = nil
        downloadedFileURL = nil
        isUpdating = false
        closeProgressWindow()
    }

    // MARK: - URLSessionDownloadDelegate

    func urlSession(
        _ session: URLSession,
        downloadTask: URLSessionDownloadTask,
        didWriteData bytesWritten: Int64,
        totalBytesWritten: Int64,
        totalBytesExpectedToWrite: Int64
    ) {
        let totalExpected = totalBytesExpectedToWrite > 0 ? totalBytesExpectedToWrite : (pendingAsset?.size ?? 0)
        let writtenMB = Double(totalBytesWritten) / (1024.0 * 1024.0)
        if totalExpected > 0 {
            let totalMB = Double(totalExpected) / (1024.0 * 1024.0)
            let pct = Int((Double(totalBytesWritten) / Double(totalExpected)) * 100.0)
            updateProgressUI(
                status: String(format: "Téléchargement… %d %% (%.1f Mo / %.1f Mo)", pct, writtenMB, totalMB),
                fraction: Double(totalBytesWritten) / Double(totalExpected)
            )
        } else {
            updateProgressUI(
                status: String(format: "Téléchargement… %.1f Mo reçus", writtenMB),
                fraction: nil
            )
        }
    }

    func urlSession(_ session: URLSession, downloadTask: URLSessionDownloadTask, didFinishDownloadingTo location: URL) {
        guard let tempDir = activeTempDir, let asset = pendingAsset else { return }
        let dest = tempDir.appendingPathComponent(asset.name)
        do {
            try? FileManager.default.removeItem(at: dest)
            try FileManager.default.moveItem(at: location, to: dest)
            downloadedFileURL = dest
        } catch {
            downloadedFileURL = nil
            DispatchQueue.main.async { [weak self] in
                self?.cleanupUpdaterState(removeTempDir: true)
                self?.showErrorAlert(title: "Erreur de téléchargement", message: "Impossible d'enregistrer l'archive : \(error.localizedDescription)")
            }
        }
    }

    func urlSession(_ session: URLSession, task: URLSessionTask, didCompleteWithError error: Error?) {
        if let error = error {
            let nsErr = error as NSError
            let cancelled = nsErr.domain == NSURLErrorDomain && nsErr.code == NSURLErrorCancelled
            cleanupUpdaterState(removeTempDir: true)
            if !cancelled {
                showErrorAlert(title: "Échec du téléchargement", message: error.localizedDescription)
            }
            return
        }

        guard let fileURL = downloadedFileURL,
              let tempDir = activeTempDir,
              let asset = pendingAsset else {
            cleanupUpdaterState(removeTempDir: true)
            showErrorAlert(title: "Mise à jour interrompue", message: "Le fichier téléchargé est introuvable.")
            return
        }

        let expectedHash = expectedSha256
        let key = appDelegate?.publisherKey ?? ""
        let isSigned = key.isEmpty || Self.isSignedByPublisher(
            name: asset.name, tag: pendingRelease?.tag_name ?? "", sha256: expectedHash ?? "", signature: publisherSignature, key: key
        )
        cancelButton?.isEnabled = false
        updateProgressUI(status: "Vérification de l'intégrité et extraction…", fraction: nil)

        DispatchQueue.global(qos: .userInitiated).async { [weak self] in
            self?.verifyExtractAndApply(
                downloadedFile: fileURL,
                assetName: asset.name,
                expectedSha256: expectedHash,
                isSigned: isSigned,
                tempDir: tempDir
            )
        }
    }

    // MARK: - Verification, Extraction & Relaunch

    private static func computeSha256(fileURL: URL) throws -> String {
        let fh = try FileHandle(forReadingFrom: fileURL)
        defer { try? fh.close() }
        var hasher = SHA256()
        while true {
            let chunk = try fh.read(upToCount: 1024 * 1024) ?? Data()
            if chunk.isEmpty { break }
            hasher.update(data: chunk)
        }
        return hasher.finalize().map { String(format: "%02x", $0) }.joined()
    }

    @discardableResult
    private static func runProcess(_ launchPath: String, _ arguments: [String]) -> (status: Int32, output: String) {
        let proc = Process()
        proc.executableURL = URL(fileURLWithPath: launchPath)
        proc.arguments = arguments
        let pipe = Pipe()
        proc.standardOutput = pipe
        proc.standardError = pipe
        do {
            try proc.run()
            let data = pipe.fileHandleForReading.readDataToEndOfFile()
            proc.waitUntilExit()
            let text = String(data: data, encoding: .utf8) ?? ""
            return (proc.terminationStatus, text)
        } catch {
            return (-1, error.localizedDescription)
        }
    }

    private static func findAppBundle(in rootDir: URL) -> URL? {
        let fm = FileManager.default
        let preferred = rootDir.appendingPathComponent("ZLCompta.app")
        if fm.fileExists(atPath: preferred.path) {
            return preferred
        }
        if let entries = try? fm.contentsOfDirectory(at: rootDir, includingPropertiesForKeys: nil) {
            if let top = entries.first(where: { $0.pathExtension.lowercased() == "app" }) {
                return top
            }
            for sub in entries {
                if let subEntries = try? fm.contentsOfDirectory(at: sub, includingPropertiesForKeys: nil),
                   let nested = subEntries.first(where: { $0.pathExtension.lowercased() == "app" }) {
                    return nested
                }
            }
        }
        return nil
    }

    private func verifyExtractAndApply(
        downloadedFile: URL,
        assetName: String,
        expectedSha256: String?,
        isSigned: Bool,
        tempDir: URL
    ) {
        do {
            // Sans empreinte publiée, rien ne prouve que le fichier est le bon : on n'installe pas.
            guard let expected = expectedSha256 else {
                throw NSError(
                    domain: "ZLComptaUpdater",
                    code: 11,
                    userInfo: [NSLocalizedDescriptionKey: "L'empreinte de contrôle de cette version est introuvable. Mise à jour annulée par sécurité."]
                )
            }
            guard isSigned else {
                throw NSError(
                    domain: "ZLComptaUpdater",
                    code: 12,
                    userInfo: [NSLocalizedDescriptionKey: "Cette version ne porte pas la signature de l'éditeur de ZLCompta. Mise à jour annulée par sécurité."]
                )
            }
            let actual = try Self.computeSha256(fileURL: downloadedFile)
            guard actual.lowercased() == expected.lowercased() else {
                throw NSError(
                    domain: "ZLComptaUpdater",
                    code: 10,
                    userInfo: [NSLocalizedDescriptionKey: "Empreinte SHA-256 invalide (attendue : \(expected.prefix(12))…, obtenue : \(actual.prefix(12))…)."]
                )
            }

            let stagedDir = tempDir.appendingPathComponent("staged", isDirectory: true)
            try FileManager.default.createDirectory(at: stagedDir, withIntermediateDirectories: true)
            let stagedApp = stagedDir.appendingPathComponent("ZLCompta.app", isDirectory: true)

            if assetName.lowercased().hasSuffix(".dmg") {
                let mountDir = tempDir.appendingPathComponent("mount", isDirectory: true)
                try FileManager.default.createDirectory(at: mountDir, withIntermediateDirectories: true)

                let attachRes = Self.runProcess(
                    "/usr/bin/hdiutil",
                    ["attach", downloadedFile.path, "-nobrowse", "-readonly", "-mountpoint", mountDir.path]
                )
                guard attachRes.status == 0 else {
                    throw NSError(
                        domain: "ZLComptaUpdater",
                        code: 20,
                        userInfo: [NSLocalizedDescriptionKey: "Impossible de monter l'image disque : \(attachRes.output)"]
                    )
                }
                defer {
                    _ = Self.runProcess("/usr/bin/hdiutil", ["detach", mountDir.path, "-force"])
                }

                guard let mountedApp = Self.findAppBundle(in: mountDir) else {
                    throw NSError(
                        domain: "ZLComptaUpdater",
                        code: 21,
                        userInfo: [NSLocalizedDescriptionKey: "ZLCompta.app est introuvable dans l'image disque."]
                    )
                }

                let dittoRes = Self.runProcess("/usr/bin/ditto", [mountedApp.path, stagedApp.path])
                guard dittoRes.status == 0 else {
                    throw NSError(
                        domain: "ZLComptaUpdater",
                        code: 22,
                        userInfo: [NSLocalizedDescriptionKey: "Échec de copie de la mise à jour : \(dittoRes.output)"]
                    )
                }
            } else {
                let extractDir = tempDir.appendingPathComponent("extract", isDirectory: true)
                try FileManager.default.createDirectory(at: extractDir, withIntermediateDirectories: true)
                let unzipRes = Self.runProcess("/usr/bin/ditto", ["-xk", downloadedFile.path, extractDir.path])
                guard unzipRes.status == 0 else {
                    throw NSError(
                        domain: "ZLComptaUpdater",
                        code: 23,
                        userInfo: [NSLocalizedDescriptionKey: "Impossible d'extraire l'archive ZIP : \(unzipRes.output)"]
                    )
                }
                guard let foundApp = Self.findAppBundle(in: extractDir) else {
                    throw NSError(
                        domain: "ZLComptaUpdater",
                        code: 24,
                        userInfo: [NSLocalizedDescriptionKey: "ZLCompta.app est introuvable dans l'archive ZIP."]
                    )
                }
                if foundApp.standardizedFileURL != stagedApp.standardizedFileURL {
                    let moveRes = Self.runProcess("/usr/bin/ditto", [foundApp.path, stagedApp.path])
                    guard moveRes.status == 0 else {
                        throw NSError(
                            domain: "ZLComptaUpdater",
                            code: 25,
                            userInfo: [NSLocalizedDescriptionKey: "Échec de préparation du bundle : \(moveRes.output)"]
                        )
                    }
                }
            }

            let fm = FileManager.default
            let execMain = stagedApp.appendingPathComponent("Contents/MacOS/ZLCompta").path
            let execBackend = stagedApp.appendingPathComponent("Contents/Resources/backend/zlcompta-backend").path
            guard fm.isExecutableFile(atPath: execMain), fm.isExecutableFile(atPath: execBackend) else {
                throw NSError(
                    domain: "ZLComptaUpdater",
                    code: 30,
                    userInfo: [NSLocalizedDescriptionKey: "Le nouveau bundle ZLCompta.app est incomplet ou non exécutable."]
                )
            }

            let targetApp = Bundle.main.bundleURL.standardizedFileURL
            let scriptURL = tempDir.appendingPathComponent("apply_update.sh")
            let scriptBody = """
            #!/bin/sh
            APP_PID="$1"
            STAGED_APP="$2"
            TARGET_APP="$3"
            TEMP_DIR="$4"
            LOG_FILE="$5"
            BACKUP_APP="${TARGET_APP}.backup-update"

            i=0
            while [ "$i" -lt 150 ]; do
              if ! /bin/kill -0 "$APP_PID" 2>/dev/null; then
                break
              fi
              /bin/sleep 0.1
              i=$((i + 1))
            done

            /bin/rm -rf "$BACKUP_APP"
            if [ -e "$TARGET_APP" ]; then
              if ! /bin/mv "$TARGET_APP" "$BACKUP_APP" 2>>"$LOG_FILE"; then
                echo "Erreur de sauvegarde avant remplacement de $TARGET_APP" >> "$LOG_FILE"
                /bin/rm -rf "$TEMP_DIR"
                exit 1
              fi
            fi

            if /usr/bin/ditto "$STAGED_APP" "$TARGET_APP" 2>>"$LOG_FILE"; then
              /bin/rm -rf "$BACKUP_APP"
              /usr/bin/xattr -dr com.apple.quarantine "$TARGET_APP" 2>/dev/null || true
              /bin/rm -rf "$TEMP_DIR"
              /usr/bin/open -n "$TARGET_APP"
              exit 0
            else
              echo "Échec de copie vers $TARGET_APP — restauration automatique." >> "$LOG_FILE"
              /bin/rm -rf "$TARGET_APP"
              if [ -e "$BACKUP_APP" ]; then
                /bin/mv "$BACKUP_APP" "$TARGET_APP" 2>>"$LOG_FILE" || true
              fi
              /bin/rm -rf "$TEMP_DIR"
              exit 1
            fi
            """
            try scriptBody.write(to: scriptURL, atomically: true, encoding: .utf8)
            try fm.setAttributes([.posixPermissions: 0o755], ofItemAtPath: scriptURL.path)

            DispatchQueue.main.async { [weak self] in
                guard let self = self else { return }
                self.updateProgressUI(status: "Installation de la mise à jour et redémarrage…", fraction: 1.0)
                let updateLog = self.appDelegate?.logsDirectoryURL.appendingPathComponent("updater.log").path
                    ?? "/tmp/zlcompta-updater.log"

                self.appDelegate?.stopBackendForUpdate()

                let relay = Process()
                relay.executableURL = URL(fileURLWithPath: "/bin/sh")
                relay.arguments = [
                    scriptURL.path,
                    String(ProcessInfo.processInfo.processIdentifier),
                    stagedApp.path,
                    targetApp.path,
                    tempDir.path,
                    updateLog,
                ]
                relay.standardInput = FileHandle.nullDevice
                relay.standardOutput = FileHandle.nullDevice
                relay.standardError = FileHandle.nullDevice

                do {
                    try relay.run()
                    self.cleanupUpdaterState(removeTempDir: false)
                    NSApp.terminate(nil)
                } catch {
                    self.cleanupUpdaterState(removeTempDir: true)
                    self.showErrorAlert(title: "Échec du redémarrage", message: error.localizedDescription)
                }
            }
        } catch {
            DispatchQueue.main.async { [weak self] in
                self?.cleanupUpdaterState(removeTempDir: true)
                self?.showErrorAlert(title: "Échec de la mise à jour", message: error.localizedDescription)
            }
        }
    }

    private func showInfoAlert(title: String, message: String) {
        let alert = NSAlert()
        alert.alertStyle = .informational
        alert.messageText = title
        alert.informativeText = message
        alert.addButton(withTitle: "OK")
        alert.runModal()
    }

    private func showErrorAlert(title: String, message: String) {
        let alert = NSAlert()
        alert.alertStyle = .critical
        alert.messageText = title
        alert.informativeText = message
        alert.addButton(withTitle: "OK")
        alert.runModal()
    }
}

let app = NSApplication.shared
let delegate = AppDelegate()
app.delegate = delegate
app.setActivationPolicy(.regular)
app.run()
