import AppKit
import PrismisCore
import SwiftUI

// Renders the app's own PanelView, fed by its own StatusModel polling the configured daemon, and the app's
// own MenuBarIcon for the resulting IconState, to PNGs. Arguments: panel path, icon path, then "dark" for
// the dark appearance.
let app = NSApplication.shared
app.setActivationPolicy(.accessory)

func png(_ image: NSImage?) -> Data? {
  guard let image, let tiff = image.tiffRepresentation, let rep = NSBitmapImageRep(data: tiff) else {
    return nil
  }
  return rep.representation(using: .png, properties: [:])
}

@MainActor func render(panel: String, icon: String) async {
  let model = StatusModel()
  model.refresh()
  for _ in 0..<150 where model.snapshot.checkedAt == nil {
    try? await Task.sleep(for: .milliseconds(200))
  }
  let dark = CommandLine.arguments.count > 3
  let view = PanelView(model: model)
    .background(Color(nsColor: .windowBackgroundColor))
    .environment(\.colorScheme, dark ? .dark : .light)
  let renderer = ImageRenderer(content: view)
  renderer.scale = 2
  guard let panelPNG = png(renderer.nsImage) else {
    print("panel render failed")
    exit(1)
  }
  try? panelPNG.write(to: URL(fileURLWithPath: panel))

  // The template glyph drawn in the label colour on the bar's own background, at 4x, as the bar paints it.
  let glyph = MenuBarIcon.image(model.icon)
  let iconView = Image(nsImage: glyph).renderingMode(.template)
    .foregroundStyle(dark ? Color.white : Color.black)
    .padding(6)
    .background(dark ? Color.black : Color(white: 0.93))
  let iconRenderer = ImageRenderer(content: iconView)
  iconRenderer.scale = 4
  try? png(iconRenderer.nsImage)?.write(to: URL(fileURLWithPath: icon))

  print("icon:", model.icon, "label:", MenuBarIcon.label(model.icon))
  print("failure:", String(describing: model.snapshot.failure))
  print("newCount:", model.snapshot.newCount, "rows:", model.snapshot.rows.count)
  print("breaker lines:", model.snapshot.breakers.map(PanelPresentation.breakerLine))
  exit(0)
}

Task { @MainActor in await render(panel: CommandLine.arguments[1], icon: CommandLine.arguments[2]) }
app.run()
