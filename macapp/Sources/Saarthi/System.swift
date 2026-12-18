import AppKit
import ApplicationServices
import Carbon
import CoreGraphics
import CoreImage
import ServiceManagement

/// Accessibility and Screen Recording, checked for this app. The engine is a child process, so
/// macOS credits its clicks and screenshots to this app: granting them here is all it needs.
enum Permissions {
    /// Trusted AND answering. After an ad-hoc rebuild macOS can still call the app trusted while it
    /// refuses every accessibility call (a stale grant), so this reads Finder's windows to be sure.
    static var accessibility: Bool { AXIsProcessTrusted() && accessibilityAnswers }
    /// Listed as allowed, but macOS refuses the calls: the entry must be removed and added again.
    static var accessibilityStale: Bool { AXIsProcessTrusted() && !accessibilityAnswers }
    static let staleAccessibilityText = "Saarthi lost Accessibility permission — re-add it in System Settings "
        + "(remove Saarthi from the list, add it again, then reopen Saarthi)."

    private static var accessibilityAnswers: Bool {
        guard let finder = NSRunningApplication.runningApplications(withBundleIdentifier: "com.apple.finder").first
        else { return true }  // can't tell
        var value: CFTypeRef?
        let err = AXUIElementCopyAttributeValue(AXUIElementCreateApplication(finder.processIdentifier),
                                                kAXWindowsAttribute as CFString, &value)
        return err != .apiDisabled && err != .cannotComplete
    }
    static var screenRecording: Bool { CGPreflightScreenCaptureAccess() }

    static let accessibilityPane = "x-apple.systempreferences:com.apple.preference.security?Privacy_Accessibility"
    static let screenPane = "x-apple.systempreferences:com.apple.preference.security?Privacy_ScreenCapture"

    /// Adds Saarthi to the Accessibility list (and shows macOS's prompt), then opens the pane.
    static func requestAccessibility() {
        let opts = ["AXTrustedCheckOptionPrompt": true] as CFDictionary
        _ = AXIsProcessTrustedWithOptions(opts)
        open(accessibilityPane)
    }

    /// Adds Saarthi to the Screen Recording list (macOS asks once), then opens the pane.
    static func requestScreenRecording() {
        _ = CGRequestScreenCaptureAccess()
        open(screenPane)
    }

    /// After a rebuild with a new signature, System Settings keeps showing the old Saarthi entry
    /// as on, but it no longer matches this copy. Removing Saarthi's entries (only Saarthi's) lets
    /// the next grant stick. Same as `tccutil reset Accessibility dev.saarthi.app` in Terminal.
    static func resetStaleEntries() {
        let id = Bundle.main.bundleIdentifier ?? "dev.saarthi.app"
        for service in ["Accessibility", "ScreenCapture"] {
            let p = Process()
            p.executableURL = URL(fileURLWithPath: "/usr/bin/tccutil")
            p.arguments = ["reset", service, id]
            try? p.run()
            p.waitUntilExit()
        }
        requestAccessibility()
    }

    static func open(_ url: String) {
        if let u = URL(string: url) { NSWorkspace.shared.open(u) }
    }
}

/// Desktop, Documents and Downloads. macOS asks about each one the first time Saarthi (or the engine,
/// its child) opens it, which used to happen in the middle of a task. Setup asks for all three at
/// once instead, or the person turns on Full Disk Access, one switch that covers every folder.
enum Folders {
    static let names = ["Desktop", "Documents", "Downloads"]
    static let fullDiskPane = "x-apple.systempreferences:com.apple.preference.security?Privacy_AllFiles"
    private static let home = FileManager.default.homeDirectoryForCurrentUser.path
    private static let askedKey = "foldersAsked"

    /// Full Disk Access: the privacy database is readable only with it. Opening it shows no prompt.
    static var fullDiskAccess: Bool {
        guard let h = FileHandle(forReadingAtPath: home + "/Library/Application Support/com.apple.TCC/TCC.db")
        else { return false }
        try? h.close()
        return true
    }

    /// All three folders can be opened. Only checked after setup asked (opening one before that
    /// is what shows macOS's question), or with Full Disk Access.
    static var granted: Bool {
        if fullDiskAccess { return true }
        guard UserDefaults.standard.bool(forKey: askedKey) else { return false }
        return names.allSatisfy { (try? FileManager.default.contentsOfDirectory(atPath: home + "/" + $0)) != nil }
    }

    /// Opens System Settings at Full Disk Access, and the Applications folder with Saarthi selected,
    /// so it can be dragged into the list (or added with +). Reading the privacy database first lets
    /// macOS list Saarthi there on versions that add apps that tried.
    static func requestFullDisk() {
        _ = fullDiskAccess
        Permissions.open(fullDiskPane)
        DispatchQueue.main.asyncAfter(deadline: .now() + 0.8) {
            NSWorkspace.shared.activateFileViewerSelecting([Bundle.main.bundleURL])
        }
    }

    /// Opens each folder once, so macOS asks about all three now, one after the other.
    static func request(_ done: @escaping (Bool) -> Void) {
        UserDefaults.standard.set(true, forKey: askedKey)
        DispatchQueue.global(qos: .userInitiated).async {
            for n in names { _ = try? FileManager.default.contentsOfDirectory(atPath: home + "/" + n) }
            let ok = granted
            DispatchQueue.main.async { done(ok) }
        }
    }
}

/// A system-wide shortcut through Carbon's RegisterEventHotKey, which needs no permission.
/// It reports both key down and key up, for push to talk (hold) as well as a tap. Each HotKey has
/// its own id: the app has two (open / push to talk, and live voice).
final class HotKey {
    private var ref: EventHotKeyRef?
    private let id: UInt32
    private let onPress: () -> Void
    private let onRelease: () -> Void
    private static var all: [UInt32: HotKey] = [:]
    private static var handlerRef: EventHandlerRef?

    init(id: UInt32 = 1, onPress: @escaping () -> Void, onRelease: @escaping () -> Void = {}) {
        self.id = id
        self.onPress = onPress
        self.onRelease = onRelease
        HotKey.all[id] = self
        HotKey.installHandler()
    }

    private static func installHandler() {
        guard handlerRef == nil else { return }
        var specs = [EventTypeSpec(eventClass: OSType(kEventClassKeyboard), eventKind: UInt32(kEventHotKeyPressed)),
                     EventTypeSpec(eventClass: OSType(kEventClassKeyboard), eventKind: UInt32(kEventHotKeyReleased))]
        InstallEventHandler(GetApplicationEventTarget(), { _, event, _ in
            var hk = EventHotKeyID()
            GetEventParameter(event, EventParamName(kEventParamDirectObject), EventParamType(typeEventHotKeyID), nil,
                              MemoryLayout<EventHotKeyID>.size, nil, &hk)
            let released = GetEventKind(event) == UInt32(kEventHotKeyReleased)
            let id = hk.id
            DispatchQueue.main.async {
                guard let key = HotKey.all[id] else { return }
                if released { key.onRelease() } else { key.onPress() }
            }
            return noErr
        }, 2, &specs, nil, &handlerRef)
    }

    /// Returns false when macOS refuses it (another app, or our other shortcut, has it).
    @discardableResult
    func register(keyCode: UInt32, modifiers: UInt32) -> Bool {
        unregister()
        let hid = EventHotKeyID(signature: OSType(0x4D50_4C54), id: id)  // 'MPLT'
        return RegisterEventHotKey(keyCode, modifiers, hid, GetApplicationEventTarget(), 0, &ref) == noErr
    }

    func unregister() {
        if let r = ref { UnregisterEventHotKey(r) }
        ref = nil
    }

    static func carbonModifiers(_ f: NSEvent.ModifierFlags) -> UInt32 {
        var m: UInt32 = 0
        if f.contains(.command) { m |= UInt32(cmdKey) }
        if f.contains(.option) { m |= UInt32(optionKey) }
        if f.contains(.control) { m |= UInt32(controlKey) }
        if f.contains(.shift) { m |= UInt32(shiftKey) }
        return m
    }

    static func label(_ f: NSEvent.ModifierFlags, keyCode: UInt16, chars: String?) -> String {
        var s = ""
        if f.contains(.control) { s += "⌃" }
        if f.contains(.option) { s += "⌥" }
        if f.contains(.shift) { s += "⇧" }
        if f.contains(.command) { s += "⌘" }
        let names: [UInt16: String] = [49: "Space", 36: "Return", 48: "Tab", 53: "Esc", 51: "Delete",
                                       122: "F1", 120: "F2", 99: "F3", 118: "F4", 96: "F5", 97: "F6",
                                       98: "F7", 100: "F8", 101: "F9", 109: "F10", 103: "F11", 111: "F12",
                                       123: "←", 124: "→", 125: "↓", 126: "↑"]
        return s + (names[keyCode] ?? (chars ?? "?").uppercased())
    }
}

enum LoginItem {
    static var enabled: Bool { SMAppService.mainApp.status == .enabled }

    static var statusText: String {
        switch SMAppService.mainApp.status {
        case .enabled: return "Saarthi opens when you log in."
        case .requiresApproval: return "Waiting for approval in System Settings > General > Login Items."
        case .notFound: return "macOS can't find this copy of Saarthi. Move it to Applications and try again."
        default: return "Off."
        }
    }

    /// Returns nil on success, or a plain-words error.
    static func set(_ on: Bool) -> String? {
        do {
            if on { try SMAppService.mainApp.register() } else { try SMAppService.mainApp.unregister() }
            return nil
        } catch {
            return "Couldn't change the login item: \(error.localizedDescription)"
        }
    }
}

enum QR {
    static func image(_ text: String, size: CGFloat = 180) -> NSImage? {
        guard let f = CIFilter(name: "CIQRCodeGenerator") else { return nil }
        f.setValue(Data(text.utf8), forKey: "inputMessage")
        f.setValue("M", forKey: "inputCorrectionLevel")
        guard let out = f.outputImage else { return nil }
        let scaled = out.transformed(by: CGAffineTransform(scaleX: size / out.extent.width, y: size / out.extent.height))
        let rep = NSCIImageRep(ciImage: scaled)
        let img = NSImage(size: rep.size)
        img.addRepresentation(rep)
        return img
    }
}
