import SwiftUI

/// What the app delegate offers the views.
struct AppActions {
    var openSettings: () -> Void = {}
    var openSetup: () -> Void = {}
    var quit: () -> Void = {}
    var handBackFocus: () -> Void = {}  // close the popover so the agent works on the app it should
    var openResult: (TaskResult) -> Void = { _ in }  // the answer in a window of its own
}

struct PopoverView: View {
    @ObservedObject var engine: Engine
    @ObservedObject var settings: AppSettings
    @ObservedObject var perms: PermissionWatch
    @ObservedObject var voice: VoiceController
    @ObservedObject var live: LiveController
    let actions: AppActions
    @FocusState private var focused: Bool
    @AppStorage("showDetails") private var showDetails = false

    /// Top to bottom: approvals (never scrolled away), the conversation so far (earlier tasks, then
    /// how the last one ended: newest at the bottom), the task box, the steps in plain words, and
    /// the raw log under Details. The popover takes its height from this content; only the thread,
    /// the answer, the steps and the log scroll, each inside its own box.
    var body: some View {
        VStack(alignment: .leading, spacing: 10) {
            header
            banners
            if live.active { LiveSection(live: live) }
            ForEach(engine.pending) { ask in
                AskCard(ask: ask, engine: engine, hotKey: settings.holdToTalk ? settings.hotKeyLabel : nil,
                        afterAnswer: { if engine.running { actions.handBackFocus() } })
            }
            if !engine.turns.isEmpty {
                ConversationThread(turns: earlierTurns, canClear: !engine.turns.isEmpty && !engine.running,
                                   clear: { engine.newConversation() })
            }
            if let r = engine.result, !engine.running {
                ResultCard(result: r, speak: { voice.speak($0, asked: true) }, openWindow: { actions.openResult(r) },
                           accept: { voice.runTask?($0, false, "typed") })
            }
            taskField
            if engine.running, let meant = engine.resolvedNow {
                Text("→ \(meant)").font(.caption).foregroundStyle(.secondary).lineLimit(2)
                    .help("Saarthi took this to mean: \(meant)")
            }
            if engine.running && !engine.findings.isEmpty { SoFarCard(findings: engine.findings) }
            activity
            if engine.running { stopButton }
        }
        .padding(14)
        .frame(width: 440)
        .fixedSize(horizontal: false, vertical: true)
        .onAppear { focused = true }
    }

    /// The conversation's turns before the one the result card shows (all of them while a task runs).
    private var earlierTurns: [ConvTurn] {
        var t = engine.turns
        if let r = engine.result, !engine.running, let last = t.last, last.said == r.task { t.removeLast() }
        return t
    }

    private var activity: some View {
        VStack(alignment: .leading, spacing: 6) {
            if engine.running || !engine.steps.isEmpty {
                TimelineList(steps: engine.steps, running: engine.running, waiting: !engine.pending.isEmpty,
                             stopping: engine.stopRequestedAt != nil)
                if let next = engine.queued {
                    Label("Next: \(next)", systemImage: "text.badge.plus").font(.caption).foregroundStyle(.secondary)
                        .lineLimit(2)
                }
            } else if engine.result == nil {
                Text("Answers and the steps taken show up here.").font(.caption).foregroundStyle(.secondary)
            }
            DisclosureGroup(isExpanded: $showDetails) {
                LogView(lines: engine.log).frame(height: 190)
            } label: {
                Text("Details").font(.caption).foregroundStyle(.secondary)
            }
            .help("The exact tool calls, model timings and engine messages")
        }
    }

    private var header: some View {
        HStack(spacing: 10) {
            MascotView(state: mascotState, height: 64)
            VStack(alignment: .leading, spacing: 3) {
                HStack(spacing: 6) {
                    Text("Saarthi").font(.headline)
                    modeChip
                }
                HStack(spacing: 5) {
                    Circle().fill(dotColor).frame(width: 8, height: 8).help(stateText)
                    Text(stateText).font(.caption).foregroundStyle(.secondary)
                }
            }
            Spacer()
            Button(action: { live.toggle() }) {
                Label(live.active ? "Live" : "Live", systemImage: "waveform")
                    .foregroundStyle(live.active ? Color.white : Color.accentColor)
                    .padding(.horizontal, 8).padding(.vertical, 3)
                    .background(live.active ? Color.accentColor : Color.accentColor.opacity(0.12), in: Capsule())
            }
            .buttonStyle(.plain)
            .disabled(engine.state != .ready && !live.active)
            .help(live.active ? "End the live call (\(settings.liveHotKeyLabel))"
                  : "Talk with Saarthi: interrupt it, ask follow-ups (\(settings.liveHotKeyLabel)). Costs a few cents a minute.")
            Button(action: {
                settings.voiceMuted.toggle()
                if settings.voiceMuted { voice.stopSpeaking() }
            }) {
                Image(systemName: settings.voiceMuted ? "speaker.slash" : (voice.speaking ? "speaker.wave.2.fill" : "speaker.wave.2"))
            }
            .buttonStyle(.borderless)
            .help(settings.voiceMuted ? "Spoken replies are off" : "Spoken replies are on (click to mute)")
            Menu {
                Button("Settings…", action: actions.openSettings)
                Button("Setup & permissions…", action: actions.openSetup)
                Button("Restart engine") { engine.restart() }
                Button("Clear log") { engine.clearLog() }
                Divider()
                Button("Quit Saarthi", action: actions.quit)
            } label: { Image(systemName: "gearshape") }
                .menuStyle(.borderlessButton).menuIndicator(.hidden).frame(width: 28)
        }
    }

    /// The mode as a chip: the Mac's setting, or the running task's own when it differs (a phrase
    /// like "do it on screen", or a task from the phone). A menu to change the setting.
    private var modeChip: some View {
        let shown = engine.running ? (engine.taskMode ?? settings.mode) : settings.mode
        return Menu {
            ForEach(Modes.all, id: \.id) { m in
                Button { settings.mode = m.id; engine.sendMode() } label: {
                    if m.id == settings.mode { Label(m.name, systemImage: "checkmark") } else { Text(m.name) }
                }
            }
            Divider()
            Text(Modes.all.first { $0.id == settings.mode }?.why ?? "")
        } label: {
            Text(Modes.name(shown)).font(.caption.weight(.medium))
                .padding(.horizontal, 7).padding(.vertical, 2)
                .background(Color.accentColor.opacity(0.14), in: Capsule())
        }
        .menuStyle(.borderlessButton).menuIndicator(.hidden).fixedSize()
        .help("How Saarthi works: \(Modes.name(settings.mode)). Click to change.")
    }

    /// Listening while the person types a task; otherwise whatever the engine is doing.
    private var mascotState: MascotState {
        if case .crashed = engine.state { return .error }
        if voice.phase != .idle { return .listening }
        if !engine.running && engine.mascot == .idle && !voice.draft.isEmpty { return .listening }
        return engine.mascot
    }

    private var dotColor: Color {
        switch engine.state {
        case .ready: return engine.running ? .orange : .green
        case .starting: return .yellow
        case .stopped: return .gray
        case .crashed: return .red
        }
    }

    private var stateText: String {
        switch engine.state {
        case .ready: return engine.running ? "working" : "ready"
        case .starting: return "starting…"
        case .stopped: return "stopped"
        case .crashed: return "engine stopped"
        }
    }

    @ViewBuilder private var banners: some View {
        if case .crashed(let why) = engine.state {
            Banner(color: .red, icon: "exclamationmark.octagon", text: why,
                   button: "Restart engine") { engine.restart() }
        }
        if !perms.accessibility {
            Banner(color: .orange, icon: "hand.raised",
                   text: Permissions.accessibilityStale ? Permissions.staleAccessibilityText
                       : "Saarthi needs Accessibility permission to click and type for you.",
                   button: "Set up", action: actions.openSetup)
        }
        if engine.state == .ready && !engine.hasKey {
            Banner(color: .yellow, icon: "key",
                   text: "No OpenAI API key. Fixed phrases like \"volume 30\" still work; other tasks need a key.",
                   button: "Add key", action: actions.openSettings)
        }
        if let p = live.problem, !live.active {
            switch live.fix {
            case .settings: Banner(color: .orange, icon: "waveform", text: p, button: "Settings") {
                live.clearProblem(); actions.openSettings() }
            case .micSettings: Banner(color: .orange, icon: "mic.slash", text: p, button: "Open Settings") {
                live.clearProblem(); Permissions.open(Mic.pane) }
            case .restartEngine: Banner(color: .red, icon: "waveform", text: p, button: "Restart engine") {
                live.clearProblem(); engine.restart() }
            case .pushToTalk: Banner(color: .orange, icon: "waveform", text: p + (settings.holdToTalk
                    ? " Push to talk: hold \(settings.hotKeyLabel)." : ""), button: "OK") { live.clearProblem() }
            case .none: Banner(color: .secondary, icon: "waveform", text: p, button: "OK") { live.clearProblem() }
            }
        }
        if let b = engine.banner {
            Banner(color: .red, icon: "exclamationmark.triangle", text: b, button: "Dismiss") { engine.banner = nil }
        }
        if let p = engine.permissionNote {
            if p.asking && engine.running {
                Banner(color: .orange, icon: "lock.shield", text: p.text, button: "Use Screen control") {
                    engine.switchToScreenControl() }
            } else {
                Banner(color: .orange, icon: "lock.shield", text: p.text, button: "Open System Settings") {
                    Permissions.open(p.pane); engine.permissionNote = nil }
            }
        }
    }

    private var placeholder: String {
        if engine.running { return engine.task ?? "" }
        switch voice.phase {
        case .listening: return "Listening…"
        case .transcribing: return "Transcribing…"
        case .idle: return settings.holdToTalk ? "What should I do? Type, or hold \(settings.hotKeyLabel) and speak"
            : "What should I do? e.g. volume 30"
        }
    }

    private var taskField: some View {
        VStack(alignment: .leading, spacing: 6) {
            HStack {
                TextField(placeholder, text: $voice.draft)
                    .textFieldStyle(.roundedBorder)
                    .font(.system(size: 14))
                    .focused($focused)
                    .disabled(engine.running)  // keystrokes the agent sends must never land here
                    .onSubmit { voice.submit() }
                    .onChange(of: voice.draft) { _ in voice.draftEdited() }
                MicButton(voice: voice).disabled(engine.state != .ready)
                Button("Run") { voice.submit() }
                    .keyboardShortcut(.defaultAction)
                    .disabled(engine.running || voice.draft.trimmingCharacters(in: .whitespaces).isEmpty)
            }
            if let ends = voice.countdownEnds {
                CountdownBar(ends: ends, cancel: { voice.cancelCountdown(); focused = true }, runNow: { voice.runNow() })
            }
            if let f = voice.feedback {
                Text(f).font(.caption).foregroundStyle(.secondary).fixedSize(horizontal: false, vertical: true)
            }
            HStack(spacing: 14) {
                Toggle("Auto-approve safe steps", isOn: $settings.autoApprove)
                Toggle("Dry run", isOn: $voice.dryRun)
                Spacer()
            }
            .toggleStyle(.checkbox).font(.caption)
        }
    }

    private var stopButton: some View {
        VStack(spacing: 4) {
            Button(action: { engine.stopTask() }) {
                Label(engine.stopRequestedAt == nil ? "Stop" : "Stopping…", systemImage: "stop.fill")
                    .font(.title3.weight(.semibold))
                    .frame(maxWidth: .infinity, minHeight: 36)
            }
            .buttonStyle(.borderedProminent).tint(.red)
            .disabled(!engine.running || engine.stopRequestedAt != nil)
            .keyboardShortcut(".", modifiers: .command)
            if let since = engine.stopRequestedAt {
                TimelineView(.periodic(from: since, by: 1)) { ctx in
                    if ctx.date.timeIntervalSince(since) > 8 {
                        HStack {
                            Text("Still waiting for a model call to finish.").font(.caption)
                            Button("Force stop") { engine.forceStop() }.font(.caption)
                        }
                    } else {
                        Text("Stops before the next step.").font(.caption).foregroundStyle(.secondary)
                    }
                }
            }
        }
    }

}

/// The earlier turns of the conversation, oldest first, small; and the "New conversation" button.
/// Follow-ups ("do it", "the second one", "a little more") lean on these, from any device.
struct ConversationThread: View {
    let turns: [ConvTurn]
    let canClear: Bool
    let clear: () -> Void

    var body: some View {
        VStack(alignment: .leading, spacing: 4) {
            HStack {
                Text(turns.isEmpty ? "Conversation" : "Earlier in this conversation")
                    .font(.caption.weight(.semibold)).foregroundStyle(.secondary)
                Spacer()
                Button(action: clear) { Label("New conversation", systemImage: "plus.bubble") }
                    .buttonStyle(.borderless).font(.caption).disabled(!canClear)
                    .help("Forget the earlier tasks: \"do it\" or \"the second one\" won't refer to them. "
                          + "Also clears it on the phone. Ends by itself after 30 minutes idle.")
            }
            if !turns.isEmpty {
                ScrollViewReader { proxy in
                    ScrollView {
                        VStack(alignment: .leading, spacing: 6) {
                            ForEach(turns) { t in row(t).id(t.id) }
                        }
                        .frame(maxWidth: .infinity, alignment: .leading)
                    }
                    .frame(maxHeight: 120)
                    .onAppear { if let id = turns.last?.id { proxy.scrollTo(id, anchor: .bottom) } }
                    .onChange(of: turns.last?.id) { id in if let id { proxy.scrollTo(id, anchor: .bottom) } }
                }
            }
        }
    }

    private func row(_ t: ConvTurn) -> some View {
        VStack(alignment: .leading, spacing: 1) {
            HStack(spacing: 4) {
                if t.fromPhone { Image(systemName: "iphone").font(.caption2).foregroundStyle(.secondary) }
                Text("“\(t.said)”").font(.callout).lineLimit(2)
            }
            if !t.resolved.isEmpty && t.resolved != t.said {
                Text("→ \(t.resolved)").font(.caption).foregroundStyle(.secondary).lineLimit(1)
            }
            if !t.reply.isEmpty {
                Text(t.reply).font(.caption).foregroundStyle(.secondary).lineLimit(2)
            }
        }
        .textSelection(.enabled)
    }
}

/// What the running task has found so far: the answer, growing, before the task ends.
struct SoFarCard: View {
    let findings: [String]

    var body: some View {
        VStack(alignment: .leading, spacing: 4) {
            Text("So far").font(.caption.weight(.semibold)).foregroundStyle(.secondary)
            ForEach(Array(findings.enumerated()), id: \.offset) { _, f in
                HStack(alignment: .firstTextBaseline, spacing: 6) {
                    Text("•").foregroundStyle(.secondary)
                    Text(f).fixedSize(horizontal: false, vertical: true).textSelection(.enabled)
                }
            }
        }
        .font(.callout)
        .padding(10)
        .frame(maxWidth: .infinity, alignment: .leading)
        .background(Color.green.opacity(0.08), in: RoundedRectangle(cornerRadius: 10))
    }
}

/// Hold to talk; release to send. (The shortcut does the same from anywhere.)
struct MicButton: View {
    @ObservedObject var voice: VoiceController
    @State private var holding = false

    var body: some View {
        Image(systemName: voice.phase == .listening ? "mic.fill" : (voice.phase == .transcribing ? "ellipsis" : "mic"))
            .font(.system(size: 15, weight: .semibold))
            .foregroundStyle(voice.phase == .listening ? Color.white : Color.primary)
            .frame(width: 30, height: 24)
            .background(voice.phase == .listening ? Color.red : Color.secondary.opacity(0.15),
                        in: RoundedRectangle(cornerRadius: 6))
            .contentShape(Rectangle())
            .gesture(DragGesture(minimumDistance: 0)
                .onChanged { _ in
                    if !holding { holding = true; voice.startListening() }
                }
                .onEnded { _ in
                    holding = false
                    voice.stopListening()
                })
            .help("Hold to talk, release to send")
    }
}

/// "Running in 3 s": the heard task is in the field; Cancel (or editing it, or closing the popover) keeps it from running.
struct CountdownBar: View {
    let ends: Date
    let cancel: () -> Void
    let runNow: () -> Void

    var body: some View {
        HStack(spacing: 8) {
            Image(systemName: "waveform").foregroundStyle(Color.accentColor)
            TimelineView(.periodic(from: .now, by: 0.25)) { ctx in
                let left = max(0, Int(ceil(ends.timeIntervalSince(ctx.date))))
                Text("Heard you. Running in \(left) s…").font(.callout)
            }
            Spacer()
            Button("Cancel", action: cancel).keyboardShortcut(.cancelAction)
            Button("Run now", action: runNow).buttonStyle(.borderedProminent)
        }
        .padding(8)
        .background(Color.accentColor.opacity(0.12), in: RoundedRectangle(cornerRadius: 8))
    }
}

struct Banner: View {
    let color: Color
    let icon: String
    let text: String
    let button: String
    let action: () -> Void

    var body: some View {
        HStack(alignment: .top, spacing: 8) {
            Image(systemName: icon).foregroundStyle(color)
            Text(text).font(.callout).fixedSize(horizontal: false, vertical: true).textSelection(.enabled)
            Spacer(minLength: 4)
            Button(button, action: action).controlSize(.small)
        }
        .padding(8)
        .background(color.opacity(0.12), in: RoundedRectangle(cornerRadius: 8))
    }
}

/// An approval ("run this?") or a "did it work?" question.
struct AskCard: View {
    let ask: PendingAsk
    @ObservedObject var engine: Engine
    let hotKey: String?  // shown in the "say yes or no" hint when hold-to-talk is on
    let afterAnswer: () -> Void
    @State private var reason = ""

    var body: some View {
        VStack(alignment: .leading, spacing: 8) {
            if ask.kind == "verdict" {
                Text("Did it work?").font(.headline)
                HStack {
                    Button("Yes") { engine.verdict(ask, "y"); afterAnswer() }.keyboardShortcut(.defaultAction)
                    Button("Partly") { engine.verdict(ask, "partial"); afterAnswer() }
                    Button("No") { engine.verdict(ask, "n"); afterAnswer() }
                }
            } else {
                if !ask.risk.isEmpty {
                    Text("⚠ \(ask.risk). Check before allowing.").font(.callout.weight(.semibold)).foregroundStyle(.orange)
                }
                Text(ask.intent.isEmpty ? "Run this step?" : ask.intent).font(.headline)
                    .fixedSize(horizontal: false, vertical: true)
                DisclosureGroup("Exact step") {
                    Text(ask.label).font(.system(.caption, design: .monospaced)).textSelection(.enabled)
                        .lineLimit(8).frame(maxWidth: .infinity, alignment: .leading)
                }
                .font(.caption)
                if let hotKey {
                    Text(ask.risk.isEmpty ? "Or hold \(hotKey) and say “yes” or “no”."
                         : "Risky step: click to answer. Voice can't approve it.")
                        .font(.caption).foregroundStyle(.secondary)
                }
                TextField("Reason if you reject (shown to the AI; empty = stop the task)", text: $reason)
                    .textFieldStyle(.roundedBorder).font(.caption)
                HStack {
                    Button(reason.trimmingCharacters(in: .whitespaces).isEmpty ? "Reject & stop" : "Reject") {
                        engine.answer(ask, approved: false, reason: reason); afterAnswer()
                    }
                    Spacer()
                    let allow = Button("Allow") { engine.answer(ask, approved: true); afterAnswer() }
                        .buttonStyle(.borderedProminent).tint(ask.risk.isEmpty ? .accentColor : .orange)
                    // Risky steps need a click; safe ones also take Return.
                    if ask.risk.isEmpty { allow.keyboardShortcut(.defaultAction) } else { allow }
                }
            }
        }
        .padding(10)
        .background((ask.risk.isEmpty ? Color.accentColor : Color.orange).opacity(0.12),
                    in: RoundedRectangle(cornerRadius: 10))
    }
}

struct LogView: View {
    let lines: [LogLine]

    var body: some View {
        ScrollViewReader { proxy in
            ScrollView {
                LazyVStack(alignment: .leading, spacing: 2) {
                    ForEach(lines) { line in
                        Text(line.text)
                            .font(.system(size: 11, weight: line.kind == .task ? .bold : .regular, design: .monospaced))
                            .foregroundStyle(color(line.kind))
                            .frame(maxWidth: .infinity, alignment: .leading)
                            .textSelection(.enabled)
                            .id(line.id)
                    }
                }
                .padding(6)
            }
            .background(Color(nsColor: .textBackgroundColor).opacity(0.6), in: RoundedRectangle(cornerRadius: 8))
            .onChange(of: lines.last?.id) { id in
                if let id { proxy.scrollTo(id, anchor: .bottom) }
            }
            .onAppear { if let id = lines.last?.id { proxy.scrollTo(id, anchor: .bottom) } }
        }
    }

    private func color(_ k: LogLine.Kind) -> Color {
        switch k {
        case .info: return .primary
        case .task: return .accentColor
        case .done: return .green
        case .error: return .red
        }
    }
}

/// A small floating strip shown during a task. It never takes keyboard focus, so it can't
/// get in the way of the clicks and keys the agent sends; Stop works with one click.
/// What the floating strip shows once a task has ended (nil while a task runs).
final class StripState: ObservableObject {
    @Published var result: TaskResult?
}

struct HUDView: View {
    @ObservedObject var engine: Engine
    @ObservedObject var voice: VoiceController
    @ObservedObject var strip: StripState
    let openPopover: () -> Void
    let dismiss: () -> Void

    private var subtitle: String {
        switch voice.phase {
        case .listening: return "🎤 Listening… say “stop” to stop"
        case .transcribing: return "🎤 …"
        case .idle:
            if let f = voice.feedback { return f }
            // The narrator's latest line ("Found 3 unread"), while it's fresher than the step.
            if let n = engine.narration, Date().timeIntervalSince(n.at) < 8 { return n.text }
            if let step = engine.steps.last(where: { $0.state == .run }) { return step.text }
            return engine.stopRequestedAt != nil ? "Stopping before the next step…" : "Thinking…"
        }
    }

    var body: some View {
        if let r = strip.result, !engine.running { resultBody(r) } else { runningBody }
    }

    /// The task ended while the popover was closed: its result, briefly.
    private func resultBody(_ r: TaskResult) -> some View {
        HStack(spacing: 8) {
            MascotView(state: engine.mascot, height: 54)
            VStack(alignment: .leading, spacing: 2) {
                Text(r.title).font(.callout.weight(.semibold)).lineLimit(2)
                let detail = r.failed ? r.fix : (r.hasAnswer ? Markdown.plain(r.answer) : r.receipt)
                if !detail.isEmpty {
                    Text(detail.replacingOccurrences(of: "\n", with: " · "))
                        .font(.caption).foregroundStyle(.secondary).lineLimit(1)
                }
            }
            Spacer(minLength: 6)
            Button(r.hasAnswer ? "Show answer" : "Show", action: openPopover)
            Button(action: dismiss) { Image(systemName: "xmark") }.buttonStyle(.borderless).help("Dismiss")
        }
        .padding(.leading, 6).padding(.trailing, 12).padding(.vertical, 4)
        .frame(width: 400, height: 64)
        .background(.regularMaterial, in: RoundedRectangle(cornerRadius: 12))
    }

    private var runningBody: some View {
        HStack(spacing: 8) {
            MascotView(state: engine.mascot, height: 54)
            VStack(alignment: .leading, spacing: 2) {
                Text(engine.pending.isEmpty ? (engine.task ?? "Working…") : "Waiting for your answer")
                    .font(.callout.weight(.semibold)).lineLimit(1)
                Text(subtitle).font(.caption).foregroundStyle(.secondary).lineLimit(1)
            }
            Spacer(minLength: 6)
            if !engine.pending.isEmpty {
                Button("Open", action: openPopover)
            }
            Button(action: { engine.stopTask() }) {
                Label(engine.stopRequestedAt == nil ? "Stop" : "Stopping", systemImage: "stop.fill")
                    .frame(minWidth: 70)
            }
            .buttonStyle(.borderedProminent).tint(.red).controlSize(.large)
            .disabled(engine.stopRequestedAt != nil)
        }
        .padding(.leading, 6).padding(.trailing, 12).padding(.vertical, 4)
        .frame(width: 400, height: 64)
        .background(.regularMaterial, in: RoundedRectangle(cornerRadius: 12))
    }
}
