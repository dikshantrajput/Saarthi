import AppKit
import CoreImage
import Vision

// Cuts the 7 mascot poses out of the sheet and removes the background with Apple Vision (macOS 14+).
// usage: swift scripts/mascot_lift.swift macapp/Resources/MascotSource/sheet.png macapp/Resources/Mascot
let args = CommandLine.arguments
let sheet = NSImage(contentsOfFile: args[1])!
var rect = NSRect(origin: .zero, size: sheet.size)
let cg = sheet.cgImage(forProposedRect: &rect, context: nil, hints: nil)!
let W = cg.width, H = cg.height
// (name, x, y, w, h) in pixels, top-left origin: 4 cells on top, 3 below
let top = H * 49 / 100
let cells: [(String, Int, Int, Int, Int)] = [
  ("idle", 0, 0, W/4 + 30, top), ("listening", W/4, 0, W/4, top), ("thinking", W/2, 0, W/4, top), ("working", 3*W/4, 0, W/4, top),
  ("paused", 0, top, W/3, H-top), ("error", W/3, top, W/3, H-top), ("done", 2*W/3, top, W/3, H-top)]
let ctx = CIContext()
for (name, x, y, w, h) in cells {
  let crop = cg.cropping(to: CGRect(x: x, y: y, width: w, height: h))!
  let req = VNGenerateForegroundInstanceMaskRequest()
  let handler = VNImageRequestHandler(cgImage: crop)
  try handler.perform([req])
  guard let obs = req.results?.first else { print(name, "no subject"); continue }
  let buf = try obs.generateMaskedImage(ofInstances: obs.allInstances, from: handler, croppedToInstancesExtent: true)
  let ci = CIImage(cvPixelBuffer: buf)
  let out = URL(fileURLWithPath: args[2]).appendingPathComponent("\(name).png")
  try ctx.writePNGRepresentation(of: ci, to: out, format: .RGBA8, colorSpace: CGColorSpace(name: CGColorSpace.sRGB)!)
  print(name, "instances:", obs.allInstances.count, "size:", Int(ci.extent.width), "x", Int(ci.extent.height))
}
