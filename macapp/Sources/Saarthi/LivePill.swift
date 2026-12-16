import SwiftUI

/// The live call, always on screen while it lasts (the popover closes when you work elsewhere):
/// the mascot, what's happening, a live waveform, mute and hang up. Clicking it opens the popover.
/// It lives in a panel that never takes keyboard focus, like the task strip.
struct LivePillView: View {
    @ObservedObject var live: LiveController
    @ObservedObject var engine: Engine
    let openPopover: () -> Void

    var body: some View {
        HStack(spacing: 8) {
            MascotView(state: live.mascot, height: 40)
            VStack(alignment: .leading, spacing: 1) {
                Text(live.phaseText).font(.callout.weight(.semibold)).lineLimit(1)
                Text(subtitle).font(.caption).foregroundStyle(.secondary).lineLimit(1)
            }
            .frame(maxWidth: .infinity, alignment: .leading)
            Waveform(level: live.level, active: live.phase != .connecting && !live.muted)
                .frame(width: 44, height: 24)
            Button(action: { live.toggleMute() }) {
                Image(systemName: live.muted ? "mic.slash.fill" : "mic.fill")
                    .foregroundStyle(live.muted ? Color.orange : Color.primary)
                    .frame(width: 28, height: 28)
            }
            .buttonStyle(.borderless)
            .help(live.muted ? "Unmute the microphone" : "Mute the microphone")
            Button(action: { live.hangUp() }) {
                Image(systemName: "phone.down.fill").foregroundStyle(.white)
                    .frame(width: 34, height: 28)
                    .background(Color.red, in: Capsule())
            }
            .buttonStyle(.plain)
            .help("Hang up")
        }
        .padding(.leading, 6).padding(.trailing, 10).padding(.vertical, 4)
        .frame(width: 330, height: 52)
        .background(.regularMaterial, in: Capsule())
        .overlay(Capsule().stroke(live.phase == .tap ? Color.orange : Color.accentColor.opacity(0.5), lineWidth: 1.5))
        .contentShape(Capsule())
        .onTapGesture(perform: openPopover)
    }

    private var subtitle: String {
        switch live.phase {
        case .tap: return engine.pending.first?.intent ?? "A risky step needs a click"
        case .working:
            if let n = engine.narration, Date().timeIntervalSince(n.at) < 8 { return n.text }
            return engine.steps.last(where: { $0.state == .run })?.text ?? (engine.task ?? "")
        case .connecting: return "Saarthi · Live"
        default:
            if let line = live.lines.last(where: { $0.who != .note }) { return line.text }
            return "Saarthi · Live"
        }
    }
}

/// A few bars that follow the loudest of the mic and Saarthi's voice.
struct Waveform: View {
    let level: Float
    let active: Bool

    var body: some View {
        TimelineView(.animation(minimumInterval: 1 / 20, paused: !active)) { ctx in
            let t = ctx.date.timeIntervalSinceReferenceDate
            HStack(alignment: .center, spacing: 2.5) {
                ForEach(0..<6, id: \.self) { i in
                    let shape = 0.55 + 0.45 * sin(t * 9 + Double(i) * 1.3)
                    let h = active ? max(3, min(24, Double(level) * 170 * shape)) : 3
                    Capsule().fill(Color.accentColor).frame(width: 3.5, height: h)
                }
            }
            .frame(maxWidth: .infinity, maxHeight: .infinity)
        }
    }
}

/// The live part of the popover: the call's state, the transcript of both sides (so a misheard
/// word can be spotted), and what this call and today cost.
struct LiveSection: View {
    @ObservedObject var live: LiveController

    var body: some View {
        VStack(alignment: .leading, spacing: 6) {
            HStack(spacing: 8) {
                Circle().fill(dot).frame(width: 8, height: 8)
                Text(live.phaseText).font(.callout.weight(.semibold))
                Waveform(level: live.level, active: live.phase != .connecting && !live.muted).frame(width: 44, height: 18)
                Spacer()
                Button(action: { live.toggleMute() }) {
                    Label(live.muted ? "Unmute" : "Mute", systemImage: live.muted ? "mic.slash.fill" : "mic.fill")
                }
                .controlSize(.small)
                Button(action: { live.hangUp() }) { Label("Hang up", systemImage: "phone.down.fill") }
                    .controlSize(.small).tint(.red).buttonStyle(.borderedProminent)
            }
            ScrollViewReader { proxy in
                ScrollView {
                    VStack(alignment: .leading, spacing: 3) {
                        if live.lines.isEmpty {
                            Text(live.phase == .connecting ? "Connecting…" : "Say what you need. Interrupt any time.")
                                .font(.caption).foregroundStyle(.secondary)
                        }
                        ForEach(live.lines) { line in
                            row(line).id(line.id)
                        }
                    }
                    .frame(maxWidth: .infinity, alignment: .leading)
                    .padding(6)
                }
                .frame(maxHeight: 130)
                .background(Color(nsColor: .textBackgroundColor).opacity(0.6), in: RoundedRectangle(cornerRadius: 8))
                .onChange(of: live.lines.last?.text) { _ in
                    if let id = live.lines.last?.id { proxy.scrollTo(id, anchor: .bottom) }
                }
            }
            HStack {
                Text(live.costLine).font(.caption).foregroundStyle(.secondary)
                Spacer()
                if let ms = live.lastLatencyMs {
                    Text(String(format: "replied in %.1f s", Double(ms) / 1000)).font(.caption).foregroundStyle(.secondary)
                        .help("From the end of your words to Saarthi's first sound")
                }
            }
        }
        .padding(10)
        .background(Color.accentColor.opacity(0.10), in: RoundedRectangle(cornerRadius: 10))
    }

    private var dot: Color {
        switch live.phase {
        case .tap: return .orange
        case .speaking: return .purple
        case .working: return .blue
        case .thinking, .connecting: return .yellow
        default: return live.muted ? .gray : .green
        }
    }

    @ViewBuilder private func row(_ line: LiveController.Line) -> some View {
        switch line.who {
        case .you:
            (Text("You: ").foregroundColor(.secondary) + Text(line.text)).font(.callout).textSelection(.enabled)
        case .saarthi:
            (Text("Saarthi: ").foregroundColor(.accentColor) + Text(line.text)).font(.callout).textSelection(.enabled)
        case .note:
            Text(line.text).font(.caption).foregroundStyle(.secondary)
        }
    }
}
