import AVFoundation
import AppKit
import Carbon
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
    @ObservedObject var apps = AutomationAccess.shared
    let openSettings: () -> Void
    let done: () -> Void
    @State private var calendar = CalendarAccess.granted
    @State private var folders = Folders.granted

    var body: some View {
        VStack(alignment: .leading, spacing: 16) {
            HStack(spacing: 12) {
                MascotView(state: perms.accessibility && perms.screenRecording && engine.hasKey ? .done : .idle,
                           height: 84)
                Text("Set up Saarthi").font(.title2.bold())
            }
            Text("Saarthi does what you ask by clicking, typing and running commands on this Mac. "
                 + "macOS asks you to allow that once: do it all here, and tasks never stop to ask.")
                .fixedSize(horizontal: false, vertical: true)

            PermissionRow(ok: perms.accessibility, title: "Accessibility",
                          detail: "To read buttons, click and type for you. Turn on Saarthi in the list that opens.",
                          button: "Open Accessibility settings", action: Permissions.requestAccessibility)
            PermissionRow(ok: perms.screenRecording, title: "Screen Recording",
                          detail: "To see the screen in Screen control and when a task looks. After you turn it on, "
                                + "macOS may offer to Quit & Reopen Saarthi: click it.",
                          button: "Open Screen Recording settings", action: Permissions.requestScreenRecording)
            PermissionRow(ok: perms.microphone, title: "Microphone",
                          detail: "To hear you while you hold \(settings.hotKeyLabel) or talk live. Nothing is recorded to disk.",
                          button: Mic.status == .notDetermined ? "Allow microphone" : "Open Microphone settings",
                          action: { Mic.request { _ in perms.refresh() } })
            PermissionRow(ok: calendar, title: "Calendar",
                          detail: "To add, move and find events when you ask, then show them in Calendar.",
                          button: CalendarAccess.notDetermined ? "Allow calendar access" : "Open Calendar settings",
                          action: { CalendarAccess.request { calendar = $0 } })
            VStack(alignment: .leading, spacing: 4) {
                PermissionRow(ok: folders, title: "Full Disk Access (recommended)",
                              detail: "One switch for all your files and folders, so tasks never stop to ask about "
                                    + "Desktop, Documents, Downloads, iCloud Drive and the rest. macOS doesn't let apps "
                                    + "ask for this: in the list that opens, turn on Saarthi, or drag Saarthi from the "
                                    + "Finder window into the list.",
                              button: "Open Full Disk Access settings",
                              action: Folders.requestFullDisk)
                if !folders {
                    HStack(spacing: 4) {
                        Text("Rather not give full access?").font(.caption).foregroundStyle(.secondary)
                        Button("Allow just Desktop, Documents and Downloads") { Folders.request { folders = $0 } }
                            .buttonStyle(.link).font(.caption)
                    }
                    .padding(.leading, 36)
                }
            }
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
            VStack(alignment: .leading, spacing: 6) {
                HStack(spacing: 8) {
                    Image(systemName: apps.allAllowed ? "checkmark.circle.fill" : "circle.dashed")
                        .font(.title2).foregroundStyle(apps.allAllowed ? .green : .orange)
                    Text("Control your apps").font(.headline)
                }
                Text("macOS asks once for each app Saarthi works in (Calendar, Mail, Chrome…). Click below and "
                     + "answer each question with OK; Saarthi asks for them one after the other.")
                    .font(.callout).foregroundStyle(.secondary).fixedSize(horizontal: false, vertical: true)
                AutomationChecklist(access: apps, compact: true)
            }
            HStack {
                Spacer()
                Button(perms.accessibility ? "Done" : "Skip for now", action: done).keyboardShortcut(.defaultAction)
            }
        }
        .padding(22)
        .frame(width: 540)
        .onAppear { engine.refreshStatus(); apps.refresh(); calendar = CalendarAccess.granted; folders = Folders.granted }
        .onReceive(NSApplication.shared.publisher(for: \.isActive)) { _ in
            let now = Folders.granted
            if now && !folders { engine.restartSoon() }  // the engine opens files with the new access
            folders = now
        }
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
    let reRegisterLiveHotKey: () -> Bool

    var body: some View {
        TabView {
            GeneralTab(settings: settings, engine: engine).tabItem { Label("General", systemImage: "gearshape") }
            ShortcutTab(settings: settings, reRegister: reRegisterHotKey)
                .tabItem { Label("Shortcut", systemImage: "keyboard") }
            VoiceTab(settings: settings, engine: engine, voice: voice)
                .tabItem { Label("Voice", systemImage: "mic") }
            LiveTab(settings: settings, engine: engine, reRegister: reRegisterLiveHotKey)
                .tabItem { Label("Live", systemImage: "waveform") }
            RemoteTab(settings: settings, engine: engine).tabItem { Label("Phone", systemImage: "iphone") }
            MemoryTab(engine: engine).tabItem { Label("Memory", systemImage: "brain") }
            EngineTab(engine: engine).tabItem { Label("Engine", systemImage: "cpu") }
        }
        .padding(18)
        .frame(width: 560, height: 520)
    }
}

struct GeneralTab: View {
    @ObservedObject var settings: AppSettings
    @ObservedObject var engine: Engine
    @ObservedObject var apps = AutomationAccess.shared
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
                ModePicker(mode: $settings.mode)
                    .onChange(of: settings.mode) { _ in engine.sendMode() }
            } header: { Text("How Saarthi works") }

            Section {
                AutomationChecklist(access: apps)
                LabeledContent("Calendar", value: CalendarAccess.granted ? "allowed" : "not allowed")
                if !CalendarAccess.granted {
                    Button(CalendarAccess.notDetermined ? "Allow calendar access" : "Open System Settings") {
                        CalendarAccess.request { _ in }
                    }
                }
            } header: { Text("App permissions") }
            .onAppear { apps.refresh() }

            Section {
                TextField("Model", text: $settings.model, prompt: Text(AppSettings.defaultModel))
                Picker("Planner effort", selection: $settings.effort) {
                    ForEach(AppSettings.efforts, id: \.self) { Text($0) }
                }
                Toggle("Auto-approve safe steps", isOn: $settings.autoApprove)
                Toggle("Allow risky commands too (sending, deleting, buying, sudo and shutting down still ask)",
                       isOn: $settings.allowRisky)
                    .disabled(!settings.autoApprove)
                    .padding(.leading, 18)
                Stepper("Step limit: \(settings.maxSteps) model calls per task",
                        value: $settings.maxSteps, in: 5...200, step: 5)
                Stepper("Screen step limit: \(settings.screenSteps) screenshots per task",
                        value: $settings.screenSteps, in: 5...200, step: 5)
                Text("A task stops when it hits a limit. Screen steps send a screenshot each, so they cost far "
                     + "more: raise that one with care.")
                    .font(.caption).foregroundStyle(.secondary).fixedSize(horizontal: false, vertical: true)
                Toggle("Review mode: ask \"did it work?\" and save recipes only for confirmed runs", isOn: $settings.review)
            } header: { Text("Tasks") }

            Section {
                Toggle("Recording mode: show the on-screen trail in screen recordings", isOn: $settings.recordingMode)
                    .onChange(of: settings.recordingMode) { _ in engine.restartSoon() }
                Text("Off by default. When on, the overlay can also appear in the screenshots sent to the model.")
                    .font(.caption).foregroundStyle(.secondary)
                Toggle("Debug mode: show each command at the top of the screen", isOn: $settings.debugMode)
                    .onChange(of: settings.debugMode) { _ in engine.restartSoon() }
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

    var body: some View {
        VStack(alignment: .leading, spacing: 14) {
            Text("Open Saarthi from anywhere with:").font(.headline)
            ShortcutField(code: $settings.hotKeyCode, mods: $settings.hotKeyMods, label: $settings.hotKeyLabel,
                          reset: (49, UInt32(optionKey), "⌥Space"), reRegister: reRegister)
            Text("Hold it to talk (push to talk). Live voice has its own shortcut: Settings > Live.")
                .font(.caption).foregroundStyle(.secondary)
            Spacer()
        }
        .padding()
    }
}

/// Shows a shortcut and records a new one. Esc cancels; one of ⌘ ⌥ ⌃ is required.
struct ShortcutField: View {
    @Binding var code: UInt32
    @Binding var mods: UInt32
    @Binding var label: String
    let reset: (UInt32, UInt32, String)
    let reRegister: () -> Bool
    @State private var recording = false
    @State private var monitor: Any?
    @State private var message = ""

    var body: some View {
        VStack(alignment: .leading, spacing: 6) {
            HStack {
                Text(recording ? "Press the new shortcut…" : label)
                    .font(.system(size: 20, weight: .medium, design: .rounded))
                    .frame(minWidth: 180).padding(8)
                    .background(Color.secondary.opacity(0.12), in: RoundedRectangle(cornerRadius: 8))
                Button(recording ? "Cancel" : "Change…") { recording ? stopRecording() : startRecording() }
                Button("Reset to \(reset.2)") { save(code: reset.0, mods: reset.1, label: reset.2) }
            }
            Text(message.isEmpty ? "Use at least one of ⌘ ⌥ ⌃. Esc cancels." : message)
                .font(.caption).foregroundStyle(.secondary)
        }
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

    private func save(code newCode: UInt32, mods newMods: UInt32, label newLabel: String) {
        let old = (code, mods, label)
        (code, mods, label) = (newCode, newMods, newLabel)
        if reRegister() {
            message = "Saved."
        } else {
            message = "\(newLabel) is taken (by another app or Saarthi's other shortcut). Kept \(old.2)."
            (code, mods, label) = old
            _ = reRegister()
        }
    }
}

/// Live voice: model, voice, daily cap, shortcut, and what it costs and keeps.
struct LiveTab: View {
    @ObservedObject var settings: AppSettings
    @ObservedObject var engine: Engine
    let reRegister: () -> Bool
    @State private var previewing = false
    @State private var previewError = ""

    var body: some View {
        Form {
            Section {
                Picker("Model", selection: $settings.liveModel) {
                    ForEach(AppSettings.liveModels, id: \.0) { m in Text(m.1).tag(m.0) }
                }
                HStack {
                    Picker("Voice", selection: $settings.liveVoice) {
                        ForEach(AppSettings.liveVoices, id: \.self) { v in
                            Text(v.capitalized + (v == "marin" ? " (default)" : "")).tag(v)
                        }
                    }
                    Button(previewing ? "Playing…" : "Preview") { preview() }
                        .disabled(previewing || engine.state != .ready || !engine.hasKey)
                }
                if !previewError.isEmpty { Text(previewError).font(.caption).foregroundStyle(.orange) }
                Stepper(value: $settings.liveCapMinutes, in: 5...240, step: 5) {
                    Text("Daily limit: \(Int(settings.liveCapMinutes)) minutes")
                }
                Text("At the limit Saarthi says goodbye and hangs up; push to talk keeps working. The Mac and the "
                     + "phone share the limit, and only one live call runs at a time.")
                    .font(.caption).foregroundStyle(.secondary)
            } header: { Text("Live voice") }
            .onChange(of: settings.liveModel) { _ in engine.sendLiveSettings() }
            .onChange(of: settings.liveVoice) { _ in engine.sendLiveSettings() }
            .onChange(of: settings.liveCapMinutes) { _ in engine.sendLiveSettings() }

            Section {
                ShortcutField(code: $settings.liveHotKeyCode, mods: $settings.liveHotKeyMods,
                              label: $settings.liveHotKeyLabel,
                              reset: (49, UInt32(optionKey | shiftKey), "⌥⇧Space"), reRegister: reRegister)
                Text("Press it to start a call, again to hang up. Or click Live in the popover.")
                    .font(.caption).foregroundStyle(.secondary)
            } header: { Text("Shortcut") }

            Section {
                Text("The microphone is open only during a call: the floating pill and macOS's mic indicator show "
                     + "it. Nothing is recorded to disk; the transcript stays in the popover until the next call. "
                     + "Your speech goes to OpenAI. Risky steps (send, delete…) always need a click or tap: saying "
                     + "\u{201C}yes\u{201D} can't approve them. Interrupting Saarthi only stops its voice; say "
                     + "\u{201C}stop\u{201D} or \u{201C}cancel\u{201D} to stop a task.")
                    .font(.caption).fixedSize(horizontal: false, vertical: true)
            } header: { Text("Privacy and safety") }
        }
        .formStyle(.grouped)
    }

    private func preview() {
        previewing = true
        previewError = ""
        engine.request(["cmd": "voice_preview", "voice": settings.liveVoice], timeout: 40) { r in
            if let b64 = r["wav"] as? String, let data = Data(base64Encoded: b64), Preview.play(data) {
                DispatchQueue.main.asyncAfter(deadline: .now() + Preview.duration) { previewing = false }
            } else {
                previewing = false
                previewError = r["error"] as? String ?? "Couldn't play the preview."
            }
        }
    }
}

/// Keeps the preview's player alive while it plays.
enum Preview {
    private static var player: AVAudioPlayer?
    static var duration: Double { player?.duration ?? 0 }

    static func play(_ data: Data) -> Bool {
        guard let p = try? AVAudioPlayer(data: data) else { return false }
        player = p
        return p.play()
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
                     + "items, then “the rest is on screen”). For something you can see, like a search or dark "
                     + "mode, a chime and the result on screen, unless you asked by voice or it took long. "
                     + "Never the app, the browser or the clicks. Uses an Indian English voice when this Mac has one.")
                    .font(.caption).foregroundStyle(.secondary)
                Picker("Speaking voice", selection: $settings.speechVoice) {
                    Text("OpenAI: \(settings.liveVoice.capitalized), same as Live").tag("openai")
                    Text("This Mac (free, offline)").tag("mac")
                }
                Text(settings.speechVoice == "openai"
                     ? "Replies are said in the voice picked under Live (gpt-4o-mini-tts), about $0.015 a minute of "
                       + "speech: a short line costs a fraction of a cent. It needs the API key and the internet; "
                       + "without them it uses this Mac's voice."
                     : "This Mac's own voice: free and works offline. The Indian English voice when there is one.")
                    .font(.caption).foregroundStyle(.secondary)
                Button("Test voice") { voice.speak("Namaste! Send the email to Rahul with report.pdf attached?", asked: true) }
                    .disabled(settings.voiceMuted)
                Picker("Talk while working", selection: $settings.talkLevel) {
                    Text("Chatty").tag("chatty")
                    Text("Normal").tag("normal")
                    Text("Quiet").tag("quiet")
                }
                .onChange(of: settings.talkLevel) { level in engine.narrator(["level": level]) }
                Picker("Follow-ups", selection: $settings.followups) {
                    Text("On").tag("on")
                    Text("Offers only").tag("offers")
                    Text("Off").tag("off")
                }
                .onChange(of: settings.followups) { f in engine.narrator(["followups": f]) }
                Text("Normal: “On it” for spoken tasks, a milestone at most every 10 s (“Opening Gmail”, “Found 3 "
                     + "unread”), and what it finds as it goes. Chatty: a "
                     + "milestone about every 6 s. Quiet: only approvals, errors and the result. It stays silent "
                     + "while you talk or another app is using the mic (a Meet or Zoom call); the pill and the "
                     + "popover still show every line. Same setting on the phone page.")
                    .font(.caption).foregroundStyle(.secondary)
                Text("Follow-ups: now and then, one short line after a task, when it clearly helps: the obvious "
                     + "next step (“Want me to open his latest game?”) or one fact that matters. Never after volume, "
                     + "dark mode or opening an app, and never twice. Say “yes” within a few seconds, or click "
                     + "“Yes, do it”, to run the offer; it asks for approval like any other task. Offers only: no "
                     + "facts. Same setting on the phone page.")
                    .font(.caption).foregroundStyle(.secondary)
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

/// What Saarthi keeps between tasks: the short-term conversation (memory only) and the facts the
/// person asked it to remember (saarthi/memory.py: a file on this Mac, chmod 600).
struct MemoryTab: View {
    @ObservedObject var engine: Engine
    @State private var newFact = ""
    @State private var editing: String?
    @State private var editText = ""

    var body: some View {
        Form {
            Section {
                LabeledContent("Right now", value: engine.turns.isEmpty ? "No conversation"
                               : "\(engine.turns.count) recent task\(engine.turns.count == 1 ? "" : "s")")
                Button("New conversation") { engine.newConversation() }.disabled(engine.turns.isEmpty)
                Text("Follow-ups like \"do it for me\", \"reply to the second one\" or \"a little more\" use the last few "
                     + "tasks, from this Mac, push to talk, live voice and the phone. Kept in memory only, never on disk. "
                     + "It ends after 30 minutes without a task, or when you say \"new conversation\" or \"forget that\".")
                    .font(.caption).foregroundStyle(.secondary)
            } header: { Text("Conversation") }

            Section {
                if engine.memoryFacts.isEmpty {
                    Text("Nothing yet. Say \"remember that Rahul is rahul@example.com\", or add one below.")
                        .foregroundStyle(.secondary)
                }
                ForEach(engine.memoryFacts) { f in
                    HStack {
                        if editing == f.id {
                            TextField("Fact", text: $editText).onSubmit { save(f) }
                            Button("Save") { save(f) }
                        } else {
                            Text(f.text).textSelection(.enabled)
                            Spacer()
                            Button { editing = f.id; editText = f.text } label: { Image(systemName: "pencil") }
                                .buttonStyle(.borderless).help("Edit")
                            Button { engine.memory("remove", id: f.id) } label: { Image(systemName: "trash") }
                                .buttonStyle(.borderless).help("Forget this")
                        }
                    }
                }
                HStack {
                    TextField("Add a fact, e.g. My manager is Priya", text: $newFact).onSubmit(add)
                    Button("Add", action: add).disabled(newFact.trimmingCharacters(in: .whitespaces).isEmpty)
                }
                if let m = engine.memoryMessage { Text(m).font(.caption).foregroundStyle(.secondary) }
                Text("Only what you ask it to remember. Never passwords, codes or card numbers. Stored on this Mac "
                     + "(~/.config/saarthi/memory.json), and given to the AI with tasks they relate to.")
                    .font(.caption).foregroundStyle(.secondary)
                if !engine.memoryFacts.isEmpty {
                    Button("Forget everything", role: .destructive) { engine.memory("clear") }
                }
            } header: { Text("Remembered facts") }
        }
        .formStyle(.grouped)
    }

    private func add() {
        let t = newFact.trimmingCharacters(in: .whitespacesAndNewlines)
        guard !t.isEmpty else { return }
        engine.memory("add", text: t)
        newFact = ""
    }

    private func save(_ f: MemoryFact) {
        engine.memory("edit", text: editText, id: f.id)
        editing = nil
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
