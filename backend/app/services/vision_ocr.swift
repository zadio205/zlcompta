import Foundation
import Vision
import PDFKit
import AppKit

// ZLCompta Native macOS Vision OCR CLI (100% gratuit, hors-ligne, Neural Engine, fr-FR)
// Usage: zlcompta-vision-ocr <input_file_path> [max_pages]
// Outputs JSON: {"engine":"apple_vision_macos","pages":N,"confidence":0.95,"text":"..."}
// "engine" vaut "apple_vision_macos_fast" dès qu'une page a dû être lue en mode rapide, moins sûr.

// Le mode précis échoue par moments sur macOS 27.0 (e5rtError … 13), après 30 à 50 s. Les pages suivantes ne le retentent pas ;
// le prochain fichier, si : la panne est passagère. La variable d'environnement simule cette panne, pour les tests.
var preciseModeFailed = false
let simulatedFailure = ProcessInfo.processInfo.environment["ZLCOMPTA_VISION_SIMULER_PANNE"] == "1"

func recognizeCGImage(_ cgImage: CGImage) -> (String, Float) {
    if !preciseModeFailed {
        do {
            if simulatedFailure { throw CocoaError(.featureUnsupported) }
            return try recognizeCGImage(cgImage, level: .accurate)
        } catch {
            fputs("VISION_ERR: \(error)\n", stderr)
            preciseModeFailed = true
        }
    }
    do {
        return try recognizeCGImage(cgImage, level: .fast)
    } catch {
        fputs("VISION_FAST_ERR: \(error)\n", stderr)
        return ("", 0.0)
    }
}

func recognizeCGImage(_ cgImage: CGImage, level: VNRequestTextRecognitionLevel) throws -> (String, Float) {
    var lines: [String] = []
    var totalConf: Float = 0.0
    var count: Int = 0

    let request = VNRecognizeTextRequest { req, _ in
        guard let observations = req.results as? [VNRecognizedTextObservation] else { return }
        // Sort top-to-bottom, left-to-right for cleaner French invoice reading order
        let sorted = observations.sorted { a, b in
            let ay = a.boundingBox.origin.y
            let by = b.boundingBox.origin.y
            if abs(ay - by) > 0.012 {
                return ay > by
            }
            return a.boundingBox.origin.x < b.boundingBox.origin.x
        }
        for obs in sorted {
            if let top = obs.topCandidates(1).first {
                lines.append(top.string)
                totalConf += top.confidence
                count += 1
            }
        }
    }
    request.recognitionLevel = level
    request.usesLanguageCorrection = level == .accurate  // en mode rapide, elle change « N° » en « N. »
    request.recognitionLanguages = ["fr-FR", "en-US"]

    let handler = VNImageRequestHandler(cgImage: cgImage, options: [:])
    try handler.perform([request])
    let avg = count > 0 ? (totalConf / Float(count)) : 0.0
    return (lines.joined(separator: "\n"), avg)
}

func renderPDFPage(_ page: PDFPage, scale: CGFloat = 2.0) -> CGImage? {
    let bounds = page.bounds(for: .mediaBox)
    let width = max(1, Int(bounds.width * scale))
    let height = max(1, Int(bounds.height * scale))
    let colorSpace = CGColorSpaceCreateDeviceRGB()
    guard let ctx = CGContext(
        data: nil,
        width: width,
        height: height,
        bitsPerComponent: 8,
        bytesPerRow: 0,
        space: colorSpace,
        bitmapInfo: CGImageAlphaInfo.premultipliedLast.rawValue
    ) else { return nil }

    ctx.setFillColor(CGColor(red: 1, green: 1, blue: 1, alpha: 1))
    ctx.fill(CGRect(x: 0, y: 0, width: width, height: height))
    ctx.scaleBy(x: scale, y: scale)
    ctx.translateBy(x: -bounds.origin.x, y: -bounds.origin.y)
    page.draw(with: .mediaBox, to: ctx)
    return ctx.makeImage()
}

let args = CommandLine.arguments
if args.count < 2 {
    fputs("{\"error\":\"missing_path\"}\n", stderr)
    exit(1)
}

if args.count >= 4 && args[1] == "--render-pages" {
    let pdfPath = args[2]
    let outDir = args[3]
    let maxPages = args.count >= 5 ? (Int(args[4]) ?? 10) : 10
    let fm = FileManager.default
    try? fm.createDirectory(atPath: outDir, withIntermediateDirectories: true)

    let pdfUrl = URL(fileURLWithPath: pdfPath)
    guard let pdfDoc = PDFDocument(url: pdfUrl) else {
        fputs("{\"error\":\"invalid_pdf\",\"pages\":0,\"files\":[]}\n", stderr)
        exit(1)
    }

    let total = min(pdfDoc.pageCount, maxPages)
    var files: [String] = []
    for i in 0..<total {
        guard let page = pdfDoc.page(at: i),
              let cg = renderPDFPage(page, scale: 1.8),
              let pngData = NSBitmapImageRep(cgImage: cg).representation(using: .png, properties: [:]) else {
            continue
        }
        let filename = "page_\(i + 1).png"
        let outUrl = URL(fileURLWithPath: outDir).appendingPathComponent(filename)
        do {
            try pngData.write(to: outUrl)
            files.append(filename)
        } catch {
            fputs("WRITE_ERR: \(error)\n", stderr)
        }
    }
    let payload: [String: Any] = [
        "pages": files.count,
        "total_pages": pdfDoc.pageCount,
        "files": files
    ]
    if let jsonData = try? JSONSerialization.data(withJSONObject: payload, options: []),
       let jsonStr = String(data: jsonData, encoding: .utf8) {
        print(jsonStr)
    } else {
        print("{\"pages\":0,\"total_pages\":0,\"files\":[]}")
    }
    exit(files.isEmpty ? 1 : 0)
}

let filePath = args[1]
let maxPages = args.count >= 3 ? (Int(args[2]) ?? 5) : 5
let url = URL(fileURLWithPath: filePath)
let ext = url.pathExtension.lowercased()

var allText: [String] = []
var confSum: Float = 0.0
var pagesProcessed = 0

if ext == "pdf" {
    if let pdfDoc = PDFDocument(url: url) {
        let total = min(pdfDoc.pageCount, maxPages)
        for i in 0..<total {
            if let page = pdfDoc.page(at: i), let cg = renderPDFPage(page, scale: 2.0) {
                let (txt, conf) = recognizeCGImage(cg)
                if !txt.isEmpty { allText.append(txt) }
                confSum += conf
                pagesProcessed += 1
            }
        }
    }
} else {
    if let nsImg = NSImage(contentsOf: url) {
        var rect = CGRect(origin: .zero, size: nsImg.size)
        if let cg = nsImg.cgImage(forProposedRect: &rect, context: nil, hints: nil) {
            let (txt, conf) = recognizeCGImage(cg)
            if !txt.isEmpty { allText.append(txt) }
            confSum += conf
            pagesProcessed = 1
        }
    }
}

let avgConf = pagesProcessed > 0 ? (confSum / Float(pagesProcessed)) : 0.0
let payload: [String: Any] = [
    "engine": preciseModeFailed ? "apple_vision_macos_fast" : "apple_vision_macos",
    "pages": pagesProcessed,
    "confidence": Double(round(avgConf * 1000) / 1000),
    "text": allText.joined(separator: "\n\n")
]

if let jsonData = try? JSONSerialization.data(withJSONObject: payload, options: []),
   let jsonStr = String(data: jsonData, encoding: .utf8) {
    print(jsonStr)
} else {
    print("{\"engine\":\"apple_vision_macos\",\"pages\":0,\"confidence\":0,\"text\":\"\"}")
}
