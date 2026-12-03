import Foundation
import Vision

var pages = [[[String]]]()
for path in CommandLine.arguments.dropFirst() {
    let request = VNRecognizeTextRequest()
    request.recognitionLevel = .accurate
    request.recognitionLanguages = ["zh-Hans", "zh-Hant", "en-US"]
    try VNImageRequestHandler(url: URL(fileURLWithPath: path)).perform([request])

    var paragraphs = [[String]]()
    var previous: CGRect?
    for observation in request.results ?? [] {
        guard let text = observation.topCandidates(1).first?.string else { continue }
        let box = observation.boundingBox
        if let previous, previous.minY - box.maxY < max(previous.height, box.height) * 0.75 {
            paragraphs[paragraphs.count - 1].append(text)
        } else {
            paragraphs.append([text])
        }
        previous = box
    }
    pages.append(paragraphs)
}
FileHandle.standardOutput.write(try JSONEncoder().encode(pages))
