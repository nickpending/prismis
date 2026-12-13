import AppKit
import PrismisCore
import SwiftUI

// Renders the app's own PanelView, fed by its own StatusModel polling the configured daemon, to a PNG.
let app = NSApplication.shared
app.setActivationPolicy(.accessory)

@MainActor func render(to path: String) async {
  let model = StatusModel()
  model.refresh()
  for _ in 0..<150 where model.snapshot.checkedAt == nil {
    try? await Task.sleep(for: .milliseconds(200))
  }
  let view = PanelView(model: model)
    .background(Color(nsColor: .windowBackgroundColor))
    .environment(\.colorScheme, CommandLine.arguments.count > 2 ? .dark : .light)
  let renderer = ImageRenderer(content: view)
  renderer.scale = 2
  guard let image = renderer.nsImage, let tiff = image.tiffRepresentation,
    let rep = NSBitmapImageRep(data: tiff), let png = rep.representation(using: .png, properties: [:])
  else { print("render failed"); exit(1) }
  try? png.write(to: URL(fileURLWithPath: path))
  print("rows:", model.snapshot.rows.map { "\($0.item.duplicateCount) \($0.item.title)" })
  print("failure:", String(describing: model.snapshot.failure))
  exit(0)
}

Task { @MainActor in await render(to: CommandLine.arguments[1]) }
app.run()
