import SwiftUI

/// What the app delegate offers the views.
struct AppActions {
    var openSettings: () -> Void = {}
    var openSetup: () -> Void = {}
    var quit: () -> Void = {}
    var handBackFocus: () -> Void = {}  // close the popover so the agent works on the app it should
}

struct PopoverView: View {
    @ObservedObject var engine: Engine
    @ObservedObject var settings: AppSettings
    @ObservedObject var perms: PermissionWatch
    let actions: AppActions
    @State private var text = ""
    @State private var dryRun = false
    @FocusState private var focused: Bool

    var body: some View {
        VStack(alignment: .leading, spacing: 10) {
            header
            banners
            if !engine.pending.isEmpty {
                ForEach(engine.pending) { ask in
                    AskCard(ask: ask, engine: engine, afterAnswer: { if engine.running { actions.handBackFocus() } })
                }
            }
            taskField
            LogView(lines: engine.log)
            stopButton
        }
        .padding(14)
        .frame(width: 440, height: 580)
        .onAppear { focused = true }
    }

    private var header: some View {
        HStack(spacing: 10) {
            MascotView(state: mascotState, height: 64)
            VStack(alignment: .leading, spacing: 3) {
                Text("Saarthi").font(.headline)
                HStack(spacing: 5) {
                    Circle().fill(dotColor).frame(width: 8, height: 8).help(stateText)
                    Text(stateText).font(.caption).foregroundStyle(.secondary)
                }
            }
            Spacer()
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

    /// Listening while the person types a task; otherwise whatever the engine is doing.
    private var mascotState: MascotState {
        if case .crashed = engine.state { return .error }
        if !engine.running && engine.mascot == .idle && !text.isEmpty { return .listening }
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
                   text: "Saarthi needs Accessibility permission to click and type for you.",
                   button: "Set up", action: actions.openSetup)
        }
        if engine.state == .ready && !engine.hasKey {
            Banner(color: .yellow, icon: "key",
                   text: "No OpenAI API key. Fixed phrases like \"volume 30\" still work; other tasks need a key.",
                   button: "Add key", action: actions.openSettings)
        }
        if let b = engine.banner {
            Banner(color: .red, icon: "exclamationmark.triangle", text: b, button: "Dismiss") { engine.banner = nil }
        }
    }

    private var taskField: some View {
        VStack(alignment: .leading, spacing: 6) {
            HStack {
                TextField(engine.running ? (engine.task ?? "") : "What should I do? e.g. volume 30", text: $text)
                    .textFieldStyle(.roundedBorder)
                    .font(.system(size: 14))
                    .focused($focused)
                    .disabled(engine.running)  // keystrokes the agent sends must never land here
                    .onSubmit(submit)
                Button("Run", action: submit)
                    .keyboardShortcut(.defaultAction)
                    .disabled(engine.running || text.trimmingCharacters(in: .whitespaces).isEmpty)
            }
            HStack(spacing: 14) {
                Toggle("Auto-approve safe steps", isOn: $settings.autoApprove)
                Toggle("Dry run", isOn: $dryRun)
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

    private func submit() {
        let t = text.trimmingCharacters(in: .whitespacesAndNewlines)
        guard !t.isEmpty, !engine.running else { return }
        text = ""
        actions.handBackFocus()
        // Let the app that was in front get focus back before the planner looks at it.
        DispatchQueue.main.asyncAfter(deadline: .now() + 0.25) { engine.run(t, dryRun: dryRun) }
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
                if ask.risk.isEmpty {
                    Text("Run this step?").font(.headline)
                } else {
                    Label("⚠ \(ask.risk). Check before allowing.", systemImage: "exclamationmark.triangle.fill")
                        .font(.headline).foregroundStyle(.orange).labelStyle(.titleOnly)
                }
                Text(ask.label).font(.system(.callout, design: .monospaced)).textSelection(.enabled)
                    .lineLimit(6).frame(maxWidth: .infinity, alignment: .leading)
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
struct HUDView: View {
    @ObservedObject var engine: Engine
    let openPopover: () -> Void

    var body: some View {
        HStack(spacing: 8) {
            MascotView(state: engine.mascot, height: 54)
            VStack(alignment: .leading, spacing: 2) {
                Text(engine.pending.isEmpty ? (engine.task ?? "Working…") : "Waiting for your answer")
                    .font(.callout.weight(.semibold)).lineLimit(1)
                Text(engine.log.last?.text ?? "").font(.caption).foregroundStyle(.secondary).lineLimit(1)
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
