// Text on a screenshot, read by Apple's Vision framework (on this Mac, offline).
//
//   swiftc -O tests/ios/ocr.swift -o build/ocr && build/ocr shot.png [more.png …]
//
// Prints one JSON object per image: {"image": path, "width": w, "height": h,
// "lines": [{"text", "confidence", "x", "y", "w", "h"}]} with boxes in image
// pixels, origin top-left. Used by tests/ios/basemap_check.py: street names on
// the map are drawn on a canvas, so the accessibility tree cannot see them.
// Lines are recognised at any angle Vision supports; street labels on the map
// follow the street, so Vision is asked for accurate recognition without
// language correction (it would "fix" street names).

import AppKit
import Foundation
import Vision

for path in CommandLine.arguments.dropFirst() {
    guard let image = NSImage(contentsOfFile: path),
          let cg = image.cgImage(forProposedRect: nil, context: nil, hints: nil) else {
        print("{\"image\": \"\(path)\", \"error\": \"cannot read\"}")
        continue
    }
    let w = Double(cg.width), h = Double(cg.height)
    var lines: [[String: Any]] = []
    let request = VNRecognizeTextRequest { req, _ in
        for case let obs as VNRecognizedTextObservation in req.results ?? [] {
            guard let best = obs.topCandidates(1).first else { continue }
            let b = obs.boundingBox
            lines.append(["text": best.string, "confidence": Double(best.confidence),
                          "x": b.minX * w, "y": (1 - b.maxY) * h, "w": b.width * w, "h": b.height * h])
        }
    }
    request.recognitionLevel = .accurate
    request.usesLanguageCorrection = false
    request.minimumTextHeight = 0.006
    try? VNImageRequestHandler(cgImage: cg, options: [:]).perform([request])
    let out: [String: Any] = ["image": path, "width": w, "height": h, "lines": lines]
    let data = try! JSONSerialization.data(withJSONObject: out, options: [])
    print(String(data: data, encoding: .utf8)!)
}
