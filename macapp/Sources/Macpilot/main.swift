import AppKit

// A menu-bar app: no Dock icon, no main window (LSUIElement is also set in Info.plist).
let app = NSApplication.shared
let delegate = AppDelegate()
app.delegate = delegate
app.setActivationPolicy(.accessory)
app.run()
