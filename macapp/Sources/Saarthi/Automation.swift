import AppKit
import Carbon
import EventKit
import SwiftUI

/// "Allow Saarthi to control your apps": macOS asks once per app for Apple Events (Automation),
/// and has no blanket grant. So Setup asks for every installed app Saarthi scripts, one after the
/// other, in one sitting, and never in the middle of a task. Same list as saarthi/automation.py.
///
/// AEDeterminePermissionToAutomateTarget answers only for a running app, so an app that isn't
/// running is opened hidden for the question and quit again afterwards. The answers are kept, so
/// Settings shows the checklist later without opening anything.
final class AutomationAccess: ObservableObject {
    static let shared = AutomationAccess()

    enum State: String {
        case allowed, denied, notAsked, notInstalled, checking
    }

    struct Row: Identifiable, Equatable {
        let name: String
        let bundleID: String
        var state: State
        var id: String { bundleID }
    }

    static let apps: [(String, String)] = [
        ("Calendar", "com.apple.iCal"), ("Mail", "com.apple.mail"), ("Google Chrome", "com.google.Chrome"),
        ("Safari", "com.apple.Safari"), ("Finder", "com.apple.finder"), ("Music", "com.apple.Music"),
        ("Notes", "com.apple.Notes"), ("Reminders", "com.apple.reminders"),
        ("System Events", "com.apple.systemevents"), ("Spotify", "com.spotify.client"),
    ]
    static let pane = "x-apple.systempreferences:com.apple.preference.security?Privacy_Automation"
    private static let storeKey = "automationAnswers"

    @Published private(set) var rows: [Row] = []
    @Published private(set) var asking = false
    @Published private(set) var current: String?

    init() { refresh() }

    var installed: [Row] { rows.filter { $0.state != .notInstalled } }
    var allAllowed: Bool { !installed.isEmpty && installed.allSatisfy { $0.state == .allowed } }
    var anyDenied: Bool { installed.contains { $0.state == .denied } }

    /// What's known without asking: installed or not, and the last answer (checked again for apps
    /// that are running now). Never shows a prompt.
    func refresh() {
        let saved = UserDefaults.standard.dictionary(forKey: Self.storeKey) as? [String: String] ?? [:]
        rows = Self.apps.map { name, bid in
            guard NSWorkspace.shared.urlForApplication(withBundleIdentifier: bid) != nil else {
                return Row(name: name, bundleID: bid, state: .notInstalled)
            }
            var state = State(rawValue: saved[bid] ?? "") ?? .notAsked
            if !NSRunningApplication.runningApplications(withBundleIdentifier: bid).isEmpty {
                switch Self.status(bid, ask: false) {
                case noErr: state = .allowed
                case OSStatus(errAEEventNotPermitted): state = .denied
                case OSStatus(errAEEventWouldRequireUserConsent): state = .notAsked
                default: break
                }
            }
            return Row(name: name, bundleID: bid, state: state)
        }
    }

    /// Asks for each installed app that isn't allowed yet, one at a time (macOS shows its own
    /// "Saarthi wants to control …" prompt for each). Apps it had to open are quit again.
    func askAll(done: (() -> Void)? = nil) {
        guard !asking else { return }
        asking = true
        let todo = installed.filter { $0.state != .allowed && $0.state != .denied }
        DispatchQueue.global(qos: .userInitiated).async {
            for row in todo {
                DispatchQueue.main.async {
                    self.current = row.name
                    self.set(row.bundleID, .checking)
                }
                let result = Self.ask(row.bundleID)
                DispatchQueue.main.async { self.set(row.bundleID, result) }
            }
            DispatchQueue.main.async {
                self.current = nil
                self.asking = false
                done?()
            }
        }
    }

    private func set(_ bid: String, _ state: State) {
        if let i = rows.firstIndex(where: { $0.bundleID == bid }) { rows[i].state = state }
        guard state != .checking else { return }
        var saved = UserDefaults.standard.dictionary(forKey: Self.storeKey) as? [String: String] ?? [:]
        saved[bid] = state.rawValue
        UserDefaults.standard.set(saved, forKey: Self.storeKey)
    }

    /// Runs off the main thread: the prompt blocks until the person answers.
    private static func ask(_ bid: String) -> State {
        var launched: NSRunningApplication?
        if NSRunningApplication.runningApplications(withBundleIdentifier: bid).isEmpty {
            launched = launchHidden(bid)
            guard launched != nil else { return .notAsked }
        }
        defer { launched?.terminate() }
        switch status(bid, ask: true) {
        case noErr: return .allowed
        case OSStatus(errAEEventNotPermitted): return .denied
        default: return .notAsked
        }
    }

    private static func launchHidden(_ bid: String) -> NSRunningApplication? {
        guard let url = NSWorkspace.shared.urlForApplication(withBundleIdentifier: bid) else { return nil }
        let cfg = NSWorkspace.OpenConfiguration()
        cfg.activates = false
        cfg.hides = true
        cfg.addsToRecentItems = false
        let sem = DispatchSemaphore(value: 0)
        var app: NSRunningApplication?
        NSWorkspace.shared.openApplication(at: url, configuration: cfg) { a, _ in app = a; sem.signal() }
        _ = sem.wait(timeout: .now() + 10)
        // macOS can answer only once the app has finished launching.
        let deadline = Date().addingTimeInterval(8)
        while let a = app, !a.isFinishedLaunching, Date() < deadline { usleep(100_000) }
        usleep(300_000)
        return app
    }

    /// AEDeterminePermissionToAutomateTarget: 0 allowed, -1743 refused, -1744 would ask, -600 not running.
    static func status(_ bid: String, ask: Bool) -> OSStatus {
        let target = NSAppleEventDescriptor(bundleIdentifier: bid)
        guard let desc = target.aeDesc else { return OSStatus(procNotFound) }
        return AEDeterminePermissionToAutomateTarget(desc, AEEventClass(typeWildCard), AEEventID(typeWildCard), ask)
    }
}

/// Calendar access for the engine's calendar tool (EventKit). One privacy prompt, asked in Setup.
enum CalendarAccess {
    static let pane = "x-apple.systempreferences:com.apple.preference.security?Privacy_Calendars"

    static var granted: Bool {
        let s = EKEventStore.authorizationStatus(for: .event)
        if #available(macOS 14.0, *) { return s == .fullAccess }
        return s == .authorized
    }

    static var notDetermined: Bool { EKEventStore.authorizationStatus(for: .event) == .notDetermined }

    static func request(_ done: @escaping (Bool) -> Void) {
        guard notDetermined else {
            if !granted { Permissions.open(pane) }
            done(granted)
            return
        }
        let store = EKEventStore()
        let finish: (Bool, Error?) -> Void = { ok, _ in DispatchQueue.main.async { done(ok) } }
        if #available(macOS 14.0, *) {
            store.requestFullAccessToEvents(completion: finish)
        } else {
            store.requestAccess(to: .event, completion: finish)
        }
    }
}

/// The checklist: one line per installed app, with what macOS answered.
struct AutomationChecklist: View {
    @ObservedObject var access: AutomationAccess
    var compact = false

    var body: some View {
        VStack(alignment: .leading, spacing: 6) {
            ForEach(access.installed) { row in
                HStack(spacing: 6) {
                    icon(row.state)
                    Text(row.name).font(compact ? .caption : .callout)
                    Spacer()
                    Text(label(row.state)).font(.caption).foregroundStyle(.secondary)
                }
            }
            HStack {
                Button(access.asking ? "Asking about \(access.current ?? "…")…" : "Allow Saarthi to control your apps") {
                    access.askAll()
                }
                .disabled(access.asking || access.allAllowed)
                if access.anyDenied {
                    Button("Open System Settings") { Permissions.open(AutomationAccess.pane) }
                }
                Spacer()
                Button("Check again") { access.refresh() }.controlSize(.small).disabled(access.asking)
            }
            if access.anyDenied {
                Text("For a turned-off app: System Settings > Privacy & Security > Automation > Saarthi, then turn it on.")
                    .font(.caption).foregroundStyle(.secondary).fixedSize(horizontal: false, vertical: true)
            }
        }
    }

    private func icon(_ s: AutomationAccess.State) -> some View {
        let (name, color): (String, Color) = {
            switch s {
            case .allowed: return ("checkmark.circle.fill", .green)
            case .denied: return ("xmark.circle.fill", .red)
            case .checking: return ("hourglass", .orange)
            default: return ("circle.dashed", .secondary)
            }
        }()
        return Image(systemName: name).foregroundStyle(color)
    }

    private func label(_ s: AutomationAccess.State) -> String {
        switch s {
        case .allowed: return "allowed"
        case .denied: return "turned off"
        case .checking: return "asking…"
        case .notAsked: return "not asked yet"
        case .notInstalled: return "not installed"
        }
    }
}

/// The three modes (saarthi/modes.py), with the same names and one-line why.
enum Modes {
    static let all: [(id: String, name: String, why: String)] = [
        ("fast", "Fast", "Fastest and cheapest: works in the background, then shows you the result. "
            + "Some apps ask once for permission to be controlled."),
        ("show", "Show me", "Does it in the app in front of you, moving the cursor to each button before it "
            + "clicks, so you can follow along."),
        ("screen", "Screen control", "Every step through screenshots and the real mouse: no app permissions, "
            + "works in any app, and you can watch each step on your phone. Slower (about 5–10 s a step) and costs more."),
    ]

    static func name(_ id: String) -> String { all.first { $0.id == id }?.name ?? "Fast" }
}

/// Settings > General > How Saarthi works: the three modes with their why.
struct ModePicker: View {
    @Binding var mode: String

    var body: some View {
        VStack(alignment: .leading, spacing: 8) {
            ForEach(Modes.all, id: \.id) { m in
                Button { mode = m.id } label: {
                    HStack(alignment: .top, spacing: 8) {
                        Image(systemName: mode == m.id ? "largecircle.fill.circle" : "circle")
                            .foregroundStyle(mode == m.id ? Color.accentColor : Color.secondary)
                        VStack(alignment: .leading, spacing: 2) {
                            Text(m.name).font(.callout.weight(.medium))
                            Text(m.why).font(.caption).foregroundStyle(.secondary)
                                .fixedSize(horizontal: false, vertical: true)
                        }
                        Spacer(minLength: 0)
                    }
                    .contentShape(Rectangle())
                }
                .buttonStyle(.plain)
            }
            Text("Shortcut phrases (volume, media, dark mode) are instant in every mode. Say “do it on screen”, "
                 + "“show me how” or “quickly” to pick a mode for one task. The phone has its own choice.")
                .font(.caption).foregroundStyle(.secondary).fixedSize(horizontal: false, vertical: true)
        }
    }
}
