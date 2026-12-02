import Foundation
import PDFKit
import Vision
import AppKit

guard CommandLine.arguments.count >= 2 else {
    fputs("Usage: pdf_ocr <path-to-pdf>\n", stderr)
    exit(1)
}

let pdfPath = CommandLine.arguments[1]
let pdfURL = URL(fileURLWithPath: pdfPath)

guard let doc = PDFDocument(url: pdfURL) else {
    fputs("Failed to open PDF: \(pdfPath)\n", stderr)
    exit(1)
}

let pageCount = min(doc.pageCount, 40)
var outputPages: [String] = []

for i in 0..<pageCount {
    guard let page = doc.page(at: i) else { continue }
    let bounds = page.bounds(for: .mediaBox)
    let scale: CGFloat = 2.2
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
    ) else { continue }

    ctx.setFillColor(NSColor.white.cgColor)
    ctx.fill(CGRect(x: 0, y: 0, width: width, height: height))
    ctx.saveGState()
    ctx.scaleBy(x: scale, y: scale)
    page.draw(with: .mediaBox, to: ctx)
    ctx.restoreGState()

    guard let cgImage = ctx.makeImage() else { continue }

    var recognizedLines: [String] = []
    let request = VNRecognizeTextRequest { req, _ in
        guard let observations = req.results as? [VNRecognizedTextObservation] else { return }
        // Sort top-to-bottom (Vision Y is normalized from bottom-left), then left-to-right
        let sorted = observations.sorted { a, b in
            let ay = a.boundingBox.midY
            let by = b.boundingBox.midY
            if abs(ay - by) > 0.012 { return ay > by }
            return a.boundingBox.minX < b.boundingBox.minX
        }
        // Group items on the same horizontal row
        var currentRowY: CGFloat? = nil
        var rowTokens: [String] = []
        for obs in sorted {
            guard let top = obs.topCandidates(1).first else { continue }
            let y = obs.boundingBox.midY
            if let ry = currentRowY, abs(y - ry) > 0.012 {
                if !rowTokens.isEmpty {
                    recognizedLines.append(rowTokens.joined(separator: " | "))
                }
                rowTokens = [top.string]
                currentRowY = y
            } else {
                if currentRowY == nil { currentRowY = y }
                rowTokens.append(top.string)
            }
        }
        if !rowTokens.isEmpty {
            recognizedLines.append(rowTokens.joined(separator: " | "))
        }
    }
    request.recognitionLevel = .accurate
    request.usesLanguageCorrection = true

    let handler = VNImageRequestHandler(cgImage: cgImage, options: [:])
    do {
        try handler.perform([request])
    } catch {
        fputs("Vision OCR error on page \(i + 1): \(error)\n", stderr)
    }

    let pageText = recognizedLines.joined(separator: "\n").trimmingCharacters(in: .whitespacesAndNewlines)
    if !pageText.isEmpty {
        outputPages.append("[Page \(i + 1)]\n\(pageText)")
    }
}

print(outputPages.joined(separator: "\n\n"))
