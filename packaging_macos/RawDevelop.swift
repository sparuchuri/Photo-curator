// Native, one-file-at-a-time development. Uses the system camera profiles.
import Foundation
import CoreImage
import CoreImage.CIFilterBuiltins
import ImageIO

func fail(_ reason: String) -> Never {
    FileHandle.standardError.write(Data((reason + "\n").utf8))
    exit(1)
}

let args = CommandLine.arguments
guard args.count == 7,
      let ev = Float(args[3]), (-3...3).contains(ev),
      let contrast = Float(args[4]), (-30...30).contains(contrast),
      let saturation = Float(args[5]), (-30...30).contains(saturation),
      let maxEdge = Int(args[6]), [0,1200].contains(maxEdge)
else { fail("Expected source, new JPEG, exposure, contrast, saturation and size.") }

let input = URL(fileURLWithPath: args[1])
let output = URL(fileURLWithPath: args[2])
guard output.pathExtension.lowercased() == "jpg",
      !FileManager.default.fileExists(atPath: output.path)
else { fail("Choose a new JPEG output.") }

var info = ["model": "", "taken": ""]
if let src = CGImageSourceCreateWithURL(input as CFURL, nil),
   let meta = CGImageSourceCopyPropertiesAtIndex(src, 0, nil) as? [String:Any] {
    if let tiff = meta[kCGImagePropertyTIFFDictionary as String] as? [String:Any] {
        info["model"] = tiff[kCGImagePropertyTIFFModel as String] as? String ?? ""
    }
    if let exif = meta[kCGImagePropertyExifDictionary as String] as? [String:Any] {
        info["taken"] = exif[kCGImagePropertyExifDateTimeOriginal as String] as? String ?? ""
    }
}
var image: CIImage
if ["jpg","jpeg"].contains(input.pathExtension.lowercased()) {
    guard let original = CIImage(contentsOf: input, options: [.applyOrientationProperty: true])
    else { fail("JPEG decoding failed.") }
    image = original.applyingFilter("CIExposureAdjust", parameters: [kCIInputEVKey: ev])
} else {
    guard let raw = CIRAWFilter(imageURL: input) else {
        fail("macOS could not open this camera RAW. Check the camera model or try RawTherapee.")
    }
    raw.exposure += ev
    guard let developed = raw.outputImage else { fail("Apple RAW processing failed.") }
    image = developed
}
if contrast != 0 || saturation != 0 {
    image = image.applyingFilter("CIColorControls", parameters: [
        kCIInputContrastKey: 1 + contrast/100, kCIInputSaturationKey: 1 + saturation/100
    ])
}
let edge = max(image.extent.width, image.extent.height)
guard edge.isFinite, edge > 0 else { fail("Camera returned an invalid image size.") }
if maxEdge > 0 && edge > CGFloat(maxEdge) {
    image = image.applyingFilter("CILanczosScaleTransform", parameters: [
        kCIInputScaleKey: CGFloat(maxEdge)/edge, kCIInputAspectRatioKey: 1.0
    ])
}
guard let space = CGColorSpace(name: CGColorSpace.sRGB) else { fail("sRGB unavailable.") }
let quality = CIImageRepresentationOption(rawValue: kCGImageDestinationLossyCompressionQuality as String)
let context = CIContext(options: [.cacheIntermediates: false])
do {
    let bytes = context.jpegRepresentation(of: image, colorSpace: space, options: [quality:0.95])
    guard let data = bytes else { fail("JPEG rendering failed.") }
    try data.write(to: output, options: .withoutOverwriting)
    FileHandle.standardOutput.write(try JSONSerialization.data(withJSONObject: info))
} catch { fail(error.localizedDescription) }
