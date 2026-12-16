import AppKit
import SwiftUI

/// Polls the two permissions while something is watching, so the status updates without a restart.
final class PermissionWatch: ObservableObject {
    @Published private(set) var accessibility = Permissions.accessibility
    @Published private(set) var screenRecording = Permissions.screenRecording
    // The app itself records, so these two need no engine restart.
    @Published private(set) var microphone = Mic.granted
    @Published private(set) var speech = SpeechAuth.granted
    private var timer: Timer?
    var onChange: (() -> Void)?

    func start() {
        guard timer == nil else { return }
        timer = Timer.scheduledTimer(withTimeInterval: 1, repeats: true) { [weak self] _ in self?.refresh() }
    }

    func refresh() {
        if Mic.granted != microphone { microphone = Mic.granted }
        if SpeechAuth.granted != speech { speech = SpeechAuth.granted }
        let a = Permissions.accessibility, s = Permissions.screenRecording
        if a != accessibility || s != screenRecording {
            accessibility = a
            screenRecording = s
            onChange?()
        }
    }
}

struct OnboardingView: View {
    @ObservedObject var perms: PermissionWatch
    @ObservedObject var engine: Engine
    @ObservedObject var settings: AppSettings
    let openSettings: () -> Void
    let done: () -> Void

    var body: some View {
        VStack(alignment: .leading, spacing: 16) {
            HStack(spacing: 12) {
                MascotView(state: perms.accessibility && perms.screenRecording && engine.hasKey ? .done : .idle,
                           height: 84)
                Text("Set up Saarthi").font(.title2.bold())
            }
            Text("Saarthi does what you type by clicking, typing and running commands on this Mac. "
                 + "macOS asks you to allow that once.")
                .fixedSize(horizontal: false, vertical: true)

            PermissionRow(ok: perms.accessibility, title: "Accessibility",
                          detail: "Needed for every task: reading buttons, clicking and typing. "
                                + "Turn on Saarthi in the list that opens.",
                          button: "Open Accessibility settings", action: Permissions.requestAccessibility)
            PermissionRow(ok: perms.screenRecording, title: "Screen Recording",
                          detail: "Needed only when a task falls back to screenshots. After you turn it on, "
                                + "macOS may offer to Quit & Reopen Saarthi: click it.",
                          button: "Open Screen Recording settings", action: Permissions.requestScreenRecording)
            PermissionRow(ok: perms.microphone, title: "Microphone",
                          detail: "Optional, for talking to Saarthi: hold \(settings.hotKeyLabel) and speak. "
                                + "Audio is recorded only while you hold it.",
                          button: Mic.status == .notDetermined ? "Allow microphone" : "Open Microphone settings",
                          action: { Mic.request { _ in perms.refresh() } })
            if settings.sttEngine == "apple" {
                PermissionRow(ok: perms.speech, title: "Speech Recognition",
                              detail: "For Apple's on-device recognizer (Settings > Voice). Audio stays on this Mac.",
                              button: SpeechAuth.status == .notDetermined ? "Allow speech recognition" : "Open Speech Recognition settings",
                              action: { SpeechAuth.request { _ in perms.refresh() } })
            }
            PermissionRow(ok: engine.hasKey, title: "OpenAI API key",
                          detail: "Needed for anything beyond fixed phrases like \"volume 30\". Stored in your Keychain.",
                          button: "Add key in Settings", action: openSettings)

            if !perms.accessibility || !perms.screenRecording {
                HStack(alignment: .top) {
                    Text("Already turned on in System Settings but still not ticked here? The entry is from an "
                         + "older copy of Saarthi. Reset it, then turn Saarthi on again.")
                        .font(.caption).foregroundStyle(.secondary).fixedSize(horizontal: false, vertical: true)
                    Button("Reset", action: Permissions.resetStaleEntries).controlSize(.small)
                }
            }
            GroupBox {
                HStack {
                    Text("What the engine sees:").font(.caption)
                    check("Accessibility", engine.enginePermissions["accessibility"])
                    check("Screen Recording", engine.enginePermissions["screen_recording"])
                    Spacer()
                    Button("Check again") { engine.refreshStatus() }.controlSize(.small)
                }
            }
            Text("Apps you control by AppleScript (Notes, Mail, Music…) ask once each, the first time a task uses them.")
                .font(.caption).foregroundStyle(.secondary)
            HStack {
                Spacer()
                Button(perms.accessibility ? "Done" : "Skip for now", action: done).keyboardShortcut(.defaultAction)
            }
        }
        .padding(22)
        .frame(width: 520)
        .onAppear { engine.refreshStatus() }
    }

    private func check(_ name: String, _ v: Bool?) -> some View {
        Label(name, systemImage: v == nil ? "questionmark.circle" : (v! ? "checkmark.circle.fill" : "xmark.circle.fill"))
            .foregroundStyle(v == nil ? Color.secondary : (v! ? Color.green : Color.red)).font(.caption)
    }
}

struct PermissionRow: View {
    let ok: Bool
    let title: String
    let detail: String
    let button: String
    let action: () -> Void

    var body: some View {
        HStack(alignment: .top, spacing: 12) {
            Image(systemName: ok ? "checkmark.circle.fill" : "circle.dashed")
                .font(.title2).foregroundStyle(ok ? .green : .orange)
            VStack(alignment: .leading, spacing: 4) {
                Text(title).font(.headline)
                Text(detail).font(.callout).foregroundStyle(.secondary).fixedSize(horizontal: false, vertical: true)
                if !ok { Button(button, action: action).padding(.top, 2) }
            }
        }
    }
}

struct SettingsView: View {
    @ObservedObject var settings: AppSettings
    @ObservedObject var engine: Engine
    @ObservedObject var voice: VoiceController
    let reRegisterHotKey: () -> Bool

    var body: some View {
        TabView {
            GeneralTab(settings: settings, engine: engine).tabItem { Label("General", systemImage: "gearshape") }
            ShortcutTab(settings: settings, reRegister: reRegisterHotKey)
                .tabItem { Label("Shortcut", systemImage: "keyboard") }
            VoiceTab(settings: settings, engine: engine, voice: voice)
                .tabItem { Label("Voice", systemImage: "mic") }
            RemoteTab(settings: settings, engine: engine).tabItem { Label("Phone", systemImage: "iphone") }
            EngineTab(engine: engine).tabItem { Label("Engine", systemImage: "cpu") }
        }
        .padding(18)
        .frame(width: 560, height: 520)
    }
}

struct GeneralTab: View {
    @ObservedObject var settings: AppSettings
    @ObservedObject var engine: Engine
    @State private var key = ""
    @State private var keyMessage: String?
    @State private var hasStoredKey = Keychain.exists()
    @State private var loginOn = LoginItem.enabled
    @State private var loginMessage = LoginItem.statusText

    var body: some View {
        Form {
            Section {
                HStack {
                    SecureField(hasStoredKey ? "•••••••• (saved in Keychain)" : "sk-…", text: $key)
                    Button("Save") {
                        let k = key.trimmingCharacters(in: .whitespacesAndNewlines)
                        guard !k.isEmpty else { return }
                        if let err = Keychain.save(k) { keyMessage = err; return }
                        key = ""
                        hasStoredKey = true
                        keyMessage = "Saved in your Keychain. The engine restarts to use it."
                        engine.restartSoon()
                    }.disabled(key.trimmingCharacters(in: .whitespaces).isEmpty)
                    if hasStoredKey {
                        Button("Remove") {
                            Keychain.delete()
                            hasStoredKey = false
                            keyMessage = "Removed."
                            engine.restartSoon()
                        }
                    }
                }
                if let m = keyMessage { Text(m).font(.caption).foregroundStyle(.secondary) }
            } header: { Text("OpenAI API key") }

            Section {
                TextField("Model", text: $settings.model, prompt: Text(AppSettings.defaultModel))
                Picker("Planner effort", selection: $settings.effort) {
                    ForEach(AppSettings.efforts, id: \.self) { Text($0) }
                }
                Toggle("Auto-approve safe steps (risky ones always ask)", isOn: $settings.autoApprove)
                Toggle("Review mode: ask \"did it work?\" and save recipes only for confirmed runs", isOn: $settings.review)
            } header: { Text("Tasks") }

            Section {
                Toggle("Recording mode: show the on-screen trail in screen recordings", isOn: $settings.recordingMode)
                    .onChange(of: settings.recordingMode) { _ in engine.restartSoon() }
                Text("Off by default. When on, the overlay can also appear in the screenshots sent to the model.")
                    .font(.caption).foregroundStyle(.secondary)
                Toggle("Open Saarthi when I log in", isOn: $loginOn)
                    .onChange(of: loginOn) { on in
                        if let err = LoginItem.set(on) { loginMessage = err } else { loginMessage = LoginItem.statusText }
                        loginOn = LoginItem.enabled
                    }
                Text(loginMessage).font(.caption).foregroundStyle(.secondary)
            } header: { Text("This Mac") }
        }
        .formStyle(.grouped)
        .onChange(of: settings.model) { m in if m.trimmingCharacters(in: .whitespaces).isEmpty { settings.model = AppSettings.defaultModel } }
    }
}

struct ShortcutTab: View {
    @ObservedObject var settings: AppSettings
    let reRegister: () -> Bool
    @State private var recording = false
    @State private var monitor: Any?
    @State private var message = ""

    var body: some View {
        VStack(alignment: .leading, spacing: 14) {
            Text("Open Saarthi from anywhere with:").font(.headline)
            HStack {
                Text(recording ? "Press the new shortcut…" : settings.hotKeyLabel)
                    .font(.system(size: 20, weight: .medium, design: .rounded))
                    .frame(minWidth: 180).padding(8)
                    .background(Color.secondary.opacity(0.12), in: RoundedRectangle(cornerRadius: 8))
                Button(recording ? "Cancel" : "Change…") { recording ? stopRecording() : startRecording() }
                Button("Reset to ⌥Space") { save(code: 49, mods: UInt32(0x0800), label: "⌥Space") }
            }
            Text(message).font(.caption).foregroundStyle(.secondary)
            Text("Use at least one of ⌘ ⌥ ⌃. Esc cancels.").font(.caption).foregroundStyle(.secondary)
            Spacer()
        }
        .padding()
        .onDisappear(perform: stopRecording)
    }

    private func startRecording() {
        recording = true
        message = ""
        monitor = NSEvent.addLocalMonitorForEvents(matching: .keyDown) { e in
            if e.keyCode == 53 { stopRecording(); return nil }  // Esc
            let f = e.modifierFlags.intersection([.command, .option, .control, .shift])
            guard !f.intersection([.command, .option, .control]).isEmpty else {
                message = "Add ⌘, ⌥ or ⌃."
                return nil
            }
            save(code: UInt32(e.keyCode), mods: HotKey.carbonModifiers(f),
                 label: HotKey.label(f, keyCode: e.keyCode, chars: e.charactersIgnoringModifiers))
            stopRecording()
            return nil
        }
    }

    private func stopRecording() {
        if let m = monitor { NSEvent.removeMonitor(m) }
        monitor = nil
        recording = false
    }

    private func save(code: UInt32, mods: UInt32, label: String) {
        let old = (settings.hotKeyCode, settings.hotKeyMods, settings.hotKeyLabel)
        settings.hotKeyCode = code
        settings.hotKeyMods = mods
        settings.hotKeyLabel = label
        if reRegister() {
            message = "Saved."
        } else {
            message = "\(label) is taken by another app. Kept \(old.2)."
            (settings.hotKeyCode, settings.hotKeyMods, settings.hotKeyLabel) = old
            _ = reRegister()
        }
    }
}

struct VoiceTab: View {
    @ObservedObject var settings: AppSettings
    @ObservedObject var engine: Engine
    @ObservedObject var voice: VoiceController
    @State private var words = AppSettings.shared.voiceWords
    @State private var saved = ""

    var body: some View {
        Form {
            Section {
                Toggle("Hold \(settings.hotKeyLabel) to talk (a tap still opens Saarthi)", isOn: $settings.holdToTalk)
                Picker("Speech to text", selection: $settings.sttEngine) {
                    Text("OpenAI gpt-transcribe: English, Hindi, Hinglish (about $0.27 per hour of speech)").tag("openai")
                    Text("Apple, on this Mac: free and private, one language").tag("apple")
                }
                if settings.sttEngine == "apple" {
                    Picker("Language", selection: $settings.appleLocale) {
                        Text("English (India)").tag("en-IN")
                        Text("Hindi (India)").tag("hi-IN")
                    }
                    Text(SpeechAuth.onDevice(settings.appleLocale)
                         ? "On-device recognition is installed for this language."
                         : "Not installed on this Mac. Turn on Dictation for this language in System Settings > Keyboard, then check again.")
                        .font(.caption).foregroundStyle(SpeechAuth.onDevice(settings.appleLocale) ? Color.secondary : Color.orange)
                    Text("The phone always uses OpenAI: Apple's recognizer only hears this Mac's microphone.")
                        .font(.caption).foregroundStyle(.secondary)
                }
                Stepper(value: $settings.voiceRunDelay, in: 1...6, step: 1) {
                    Text("Show what I said for \(Int(settings.voiceRunDelay)) s before running it")
                }
            } header: { Text("Talking") }

            Section {
                TextField("Names", text: $words, prompt: Text("Rahul, report.pdf, Mummy, Jira"), axis: .vertical)
                    .lineLimit(2...4)
                HStack {
                    Button("Save") {
                        settings.voiceWords = words
                        saved = "Saved. The engine restarts to use them (between tasks)."
                        engine.restartSoon()
                    }.disabled(words == settings.voiceWords)
                    Text(saved).font(.caption).foregroundStyle(.secondary)
                }
                Text("People, files and apps that must come out spelled exactly. Comma-separated. Apps that are open are added by themselves.")
                    .font(.caption).foregroundStyle(.secondary)
            } header: { Text("Names to keep exact") }

            Section {
                Toggle("Mute spoken replies", isOn: $settings.voiceMuted)
                Picker("Speak", selection: $settings.speakMode) {
                    Text("When it matters").tag("smart")
                    Text("After every task").tag("always")
                    Text("Never").tag("never")
                }.disabled(settings.voiceMuted)
                Text("When it matters: approval questions, errors, and answers to questions (the first few "
                     + "items, then “the rest is on screen”). A plain “done” only after a long task, or when "
                     + "the popover is closed. Never the log. Uses an Indian English voice when this Mac has one.")
                    .font(.caption).foregroundStyle(.secondary)
                Button("Test voice") { voice.speak("Namaste! Send the email to Rahul with report.pdf attached?") }
                    .disabled(settings.voiceMuted)
            } header: { Text("Spoken replies") }

            Section {
                Text("Saying “yes” or “no” answers safe approvals only. Risky steps (delete, send, rm…) always need a "
                     + "click or a tap, so a TV or a stray “yes” can never approve them. Saying “stop” stops a running task.")
                    .font(.caption).fixedSize(horizontal: false, vertical: true)
            } header: { Text("Voice and approvals") }
        }
        .formStyle(.grouped)
    }
}

struct RemoteTab: View {
    @ObservedObject var settings: AppSettings
    @ObservedObject var engine: Engine

    var body: some View {
        Form {
            Section {
                Toggle("Control this Mac from my phone", isOn: $settings.remoteOn)
                    .onChange(of: settings.remoteOn) { on in engine.setRemote(on: on) }
                Picker("Connection", selection: $settings.remoteMode) {
                    Text("Tailscale (HTTPS, from anywhere)").tag("tailscale")
                    Text("Wi-Fi only, plain HTTP (testing at home)").tag("lan")
                }
                .disabled(settings.remoteOn)
                TextField("Allowed Tailscale login (optional)", text: $settings.remoteAllowUser,
                          prompt: Text("you@example.com"))
                    .disabled(settings.remoteOn || settings.remoteMode != "tailscale")
                Text("Same server as `saarthi serve`. Setup and security: docs/remote.md.")
                    .font(.caption).foregroundStyle(.secondary)
            }
            if let err = engine.remoteError {
                Text(err).foregroundStyle(.red).font(.callout)
            }
            if engine.remoteOn {
                Section {
                    if let pub = engine.remotePublic { LabeledContent("Address", value: pub) }
                    if let url = engine.pairingURL {
                        HStack(alignment: .top, spacing: 14) {
                            if let img = QR.image(url) { Image(nsImage: img).interpolation(.none) }
                            VStack(alignment: .leading, spacing: 8) {
                                Text("Scan with your phone, or open the link. It works once, for 10 minutes.")
                                    .font(.callout)
                                Text(url).font(.caption.monospaced()).textSelection(.enabled).lineLimit(3)
                                HStack {
                                    Button("Copy link") {
                                        NSPasteboard.general.clearContents()
                                        NSPasteboard.general.setString(url, forType: .string)
                                    }
                                    Button("New link") { engine.newPairingLink() }
                                }
                            }
                        }
                    }
                } header: { Text("Pair a phone") }
            }
        }
        .formStyle(.grouped)
    }
}

struct EngineTab: View {
    @ObservedObject var engine: Engine

    var body: some View {
        Form {
            LabeledContent("Status", value: statusText)
            LabeledContent("Version", value: engine.info.isEmpty ? "-" : engine.info)
            LabeledContent("Runs and recipes", value: Engine.supportDir.appendingPathComponent("runs").path)
            HStack {
                Button("Restart engine") { engine.restart() }
                Button("Show engine log") { NSWorkspace.shared.activateFileViewerSelecting([Engine.logFile]) }
                Button("Open runs folder") {
                    let runs = Engine.supportDir.appendingPathComponent("runs")
                    try? FileManager.default.createDirectory(at: runs, withIntermediateDirectories: true)
                    NSWorkspace.shared.open(runs)
                }
            }
        }
        .formStyle(.grouped)
    }

    private var statusText: String {
        switch engine.state {
        case .ready: return engine.running ? "running a task" : "ready"
        case .starting: return "starting"
        case .stopped: return "stopped"
        case .crashed(let why): return why
        }
    }
}
