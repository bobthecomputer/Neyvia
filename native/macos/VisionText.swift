// A single in-memory image per process. No screen access, paths, files or
// network. The parent treats these OCR lines as untrusted evidence only.
import Foundation
import ImageIO
import Vision

private let maxBytes = 12 * 1024 * 1024
private let maxPixels = 16_777_216

private func imageData() throws -> Data {
    var data = Data()
    while let next = try FileHandle.standardInput.read(upToCount: 65_536), !next.isEmpty {
        guard next.count <= maxBytes - data.count else { exit(2) }
        data.append(next)
    }
    guard !data.isEmpty,
          let src = CGImageSourceCreateWithData(data as CFData, nil),
          CGImageSourceGetCount(src) == 1,
          let props = CGImageSourceCopyPropertiesAtIndex(src, 0, nil) as? [String: Any],
          let w = props[kCGImagePropertyPixelWidth as String] as? Int,
          let h = props[kCGImagePropertyPixelHeight as String] as? Int,
          (8...16_384).contains(w), (8...16_384).contains(h),
          w <= maxPixels / h else { exit(2) }
    return data
}

do {
    let handler = VNImageRequestHandler(data: try imageData(), options: [:])
    let request = VNRecognizeTextRequest()
    request.recognitionLevel = .accurate
    request.usesLanguageCorrection = false
    request.automaticallyDetectsLanguage = true
    try handler.perform([request])
    var lines: [String] = []
    var remaining = 1200
    for result in request.results ?? [] {
        guard let best = result.topCandidates(1).first, best.confidence >= 0.8 else { continue }
        let line = best.string.trimmingCharacters(in: .whitespacesAndNewlines)
        let bytes = line.utf8.count
        guard !line.isEmpty, bytes <= remaining, bytes <= 320 else { continue }
        lines.append(line)
        remaining -= bytes
        if lines.count == 20 || remaining <= 0 { break }
    }
    FileHandle.standardOutput.write(try JSONEncoder().encode(lines))
} catch {
    // OCR is optional. Do not copy image data or diagnostics to logs.
    exit(3)
}
