import AppKit

let arguments = CommandLine.arguments
let logo = NSImage(contentsOfFile: arguments[1])!
var images = Data()
for (type, pixels) in [("icp4", 16), ("icp5", 32), ("ic07", 128), ("ic08", 256), ("ic09", 512), ("ic10", 1024)] {
    let bitmap = NSBitmapImageRep(bitmapDataPlanes: nil, pixelsWide: pixels, pixelsHigh: pixels,
        bitsPerSample: 8, samplesPerPixel: 4, hasAlpha: true, isPlanar: false, colorSpaceName: .deviceRGB,
        bytesPerRow: 0, bitsPerPixel: 0)!
    NSGraphicsContext.saveGraphicsState()
    NSGraphicsContext.current = NSGraphicsContext(bitmapImageRep: bitmap)
    let side = CGFloat(pixels)
    NSGraphicsContext.current?.imageInterpolation = .high
    // The artwork already includes its tile. Leave the surrounding pixels transparent.
    let width = side * 0.90
    let height = width * logo.size.height / logo.size.width
    logo.draw(in: CGRect(x: (side - width) / 2, y: (side - height) / 2, width: width, height: height))
    NSGraphicsContext.restoreGraphicsState()
    images.append(record(type, bitmap.representation(using: .png, properties: [:])!))
}
try record("icns", images).write(to: URL(fileURLWithPath: arguments[2]))

func record(_ type: String, _ payload: Data) -> Data {
    var result = Data(type.utf8)
    let length = UInt32(payload.count + 8).bigEndian
    result.append(withUnsafeBytes(of: length) { Data($0) })
    result.append(payload)
    return result
}
