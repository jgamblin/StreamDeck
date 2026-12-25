// Draws an installed app's own icon onto a key-sized tile: osascript -l JavaScript app-icon.js <app> <out.png>
ObjC.import('AppKit')
function run(argv) {
  const img = $.NSWorkspace.sharedWorkspace.iconForFile(argv[0])
  const rep = $.NSBitmapImageRep.alloc.initWithBitmapDataPlanesPixelsWidePixelsHighBitsPerSampleSamplesPerPixelHasAlphaIsPlanarColorSpaceNameBytesPerRowBitsPerPixel(null, 144, 144, 8, 4, true, false, $.NSDeviceRGBColorSpace, 0, 0)
  $.NSGraphicsContext.setCurrentContext($.NSGraphicsContext.graphicsContextWithBitmapImageRep(rep))
  $.NSColor.colorWithSRGBRedGreenBlueAlpha(0.11, 0.11, 0.118, 1).set
  $.NSRectFill($.NSMakeRect(0, 0, 144, 144))
  img.drawInRect($.NSMakeRect(25, 39, 94, 94))
  rep.representationUsingTypeProperties($.NSBitmapImageFileTypePNG, $()).writeToFileAtomically(argv[1], true)
}
