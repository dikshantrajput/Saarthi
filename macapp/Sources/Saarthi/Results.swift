import AppKit
import SwiftUI

/// One step of the running task in plain words ("Opening your unread emails"), from the engine's
/// "step" events. The raw tool calls stay in the log, under Details.
struct StepItem: Identifiable, Equatable {
    enum State: String { case run, ok, fail, skipped, dry, note }  // note: a milestone the narrator showed
    let id: Int  // the engine's step number, unique within a task
    var text: String
    var state: State
}

/// How a task ended: what the result card shows (from the "task_end" event).
struct TaskResult: Identifiable, Equatable {
    let id = UUID()
    var task = ""
    var outcome = ""
    var summary = ""        // one sentence: what was done
    var answer = ""         // markdown: what the task asked for, when it asked for information
    var spoken = ""         // the summary as said aloud
    var spokenAnswer = ""   // the answer as said aloud: up to 3 items, then "the rest is on screen"
    var problem = ""        // why it didn't finish, in plain words
    var fix = ""            // the one thing to try
    var route = ""
    var wallSecs: Double?
    var modelCalls: Int?
    var actions: Int?
    var screenshots: Int?
    var dryRun = false
    /// One useful sentence after the result ("Want me to open his latest game?"), or empty.
    var followup = ""
    /// What a "yes" to the follow-up runs (an offer of a next step), or empty.
    var followupTask = ""
    var followupOffer = false
    /// What a follow-up was taken to mean ("can you do it for me?" -> "exit full screen"), or empty.
    var resolved = ""
    /// fast | show | screen, and the engine's receipt ("Screen control · 6 steps · 48 s").
    var mode = ""
    var modeReceipt = ""
    /// A System Settings pane that fixes what went wrong (a missing permission), or empty.
    var settingsPane = ""
    var permissionApp = ""

    init() {}

    init(event ev: [String: Any], dryRun: Bool) {
        let s = ev["summary"] as? [String: Any] ?? [:]
        task = ev["task"] as? String ?? ""
        outcome = s["outcome"] as? String ?? ""
        summary = s["final_text"] as? String ?? ""
        answer = (s["answer"] as? String ?? "").trimmingCharacters(in: .whitespacesAndNewlines)
        spoken = ev["spoken"] as? String ?? ""
        spokenAnswer = ev["spoken_answer"] as? String ?? ""
        problem = ev["problem"] as? String ?? ""
        fix = ev["fix"] as? String ?? ""
        route = s["route"] as? String ?? ""
        wallSecs = (s["wall_secs"] as? NSNumber)?.doubleValue
        modelCalls = (s["model_calls"] as? NSNumber)?.intValue
        actions = (s["actions"] as? NSNumber)?.intValue
        screenshots = (s["screenshots"] as? NSNumber)?.intValue
        self.dryRun = dryRun || outcome == "dry-run"
        let f = ev["followup"] as? [String: Any] ?? [:]
        followup = f["text"] as? String ?? ""
        followupTask = f["task"] as? String ?? ""
        followupOffer = f["offer"] as? Bool ?? false
        resolved = s["resolved_task"] as? String ?? ""
        mode = s["mode"] as? String ?? ""
        modeReceipt = s["receipt"] as? String ?? ""
        settingsPane = s["settings_pane"] as? String ?? ""
        if let p = s["permission"] as? [String: Any], (p["state"] as? String) == "denied" {
            permissionApp = p["app"] as? String ?? ""
            if settingsPane.isEmpty { settingsPane = p["pane"] as? String ?? "" }
        }
    }

    var finished: Bool { outcome == "finished" || outcome == "dry-run" }
    /// Stopped by the person: Stop, or "no" to an approval. Nothing to explain or say.
    var stopped: Bool { outcome == "stopped" || outcome == "aborted" || outcome == "rejected" }
    var failed: Bool { !finished && !stopped }
    var hasAnswer: Bool { !answer.isEmpty }
    /// Something to read rather than an effect to look at: an answer, or a reply with no actions ("hey").
    var isReply: Bool { finished && (hasAnswer || (actions == 0 && (modelCalls ?? 0) > 0)) }

    /// The card's headline.
    var title: String {
        if failed { return problem.isEmpty ? (summary.isEmpty ? "That didn't finish." : summary) : problem }
        if stopped { return problem.isEmpty ? "Stopped." : problem }
        if outcome == "dry-run" && summary.isEmpty { return "Dry run done. Nothing was changed." }
        if route == "rules" && !spoken.isEmpty { return spoken }  // "Turned it all the way up.", not the log's label
        return summary.isEmpty ? "Done." : summary
    }

    /// "planner · 8.2 s · 3 model calls · no screenshots"
    var receipt: String {
        var bits: [String] = []
        if !modeReceipt.isEmpty {
            bits.append(modeReceipt)   // "Screen control · 6 steps · 48 s"
        } else {
            let r = route.contains("screen") ? "screen" : route
            if !r.isEmpty { bits.append(r == "recipe" ? "saved recipe" : r) }
            if let w = wallSecs { bits.append(w < 10 ? String(format: "%.1f s", w) : "\(Int(w.rounded())) s") }
        }
        if let m = modelCalls { bits.append(m == 0 ? "no AI" : (m == 1 ? "1 model call" : "\(m) model calls")) }
        if let s = screenshots { bits.append(s == 0 ? "no screenshots" : (s == 1 ? "1 screenshot" : "\(s) screenshots")) }
        if dryRun { bits.append("dry run") }
        return bits.joined(separator: " · ")
    }

    /// What Copy puts on the clipboard.
    var copyText: String { hasAnswer ? answer : title }

    /// The whole result as plain text, for the Speak button (the person asked: read all of it).
    var speakAll: String { hasAnswer ? Markdown.plain(answer) : (failed ? "\(title) \(fix)" : (spoken.isEmpty ? title : spoken)) }
}

// MARK: what gets said aloud

/// How a task's end is shown, and the speaking rules (the phone page's app.js follows the same):
/// - A reply or an answer within `autoOpenWithin` seconds opens the popover on the result card:
///   the person asked and is waiting. Later, or for a task that did something, the floating strip
///   shows the result for a few seconds instead, without taking keyboard focus.
/// - Speech comes from the engine's narrator (saarthi/narrator.py "say" events): what to say during
///   the task and at its end. One rule decides there (a line's `important`): a visible task typed at
///   the Mac is the screen, so its result is not important; voice, the phone, answers, errors and
///   long tasks are. The app adds only its Speak setting: "never" says nothing; "when it matters"
///   plays the chime for a result that isn't important and shows it, without words; "after every
///   task" says it too. A follow-up has the importance of the result before it.
/// - A notification only after a long task the person isn't looking at, so the result waits in
///   Notification Center.
enum SpeechPolicy {
    static let longTask: Double = 10
    static let autoOpenWithin: Double = 20

    /// Open the popover on the result card when the task ends?
    static func opensPopover(_ r: TaskResult) -> Bool { r.isReply && (r.wallSecs ?? 0) <= autoOpenWithin }

    /// Only when the person isn't looking: the popover is closed or another app is in front.
    static func notifies(_ r: TaskResult, looking: Bool = false) -> Bool {
        !r.stopped && !looking && (r.wallSecs ?? 0) > longTask
    }

    /// How long the floating strip shows the result.
    static func stripSeconds(_ r: TaskResult) -> Double { r.failed ? 15 : (r.isReply ? 12 : 6) }

    /// Approval questions and errors that kept a task from starting.
    static func important(mode: String) -> Bool { mode != "never" }

    /// The notification for a result nobody is looking at: (title, body).
    static func notification(_ r: TaskResult) -> (String, String) {
        if r.failed { return (r.title, r.fix) }
        guard r.hasAnswer else { return (r.title, r.receipt) }
        let lines = Markdown.plain(r.answer).components(separatedBy: .newlines).filter { !$0.isEmpty }
        var body = lines.first ?? ""
        if body.hasSuffix(":"), lines.count > 1 { body += " " + lines[1] }  // "Your emails:" says little alone
        return (r.title, body)
    }
}

// MARK: markdown

/// The small markdown the planner writes: headings, bullet and numbered lists, paragraphs,
/// inline bold/italic/code/links, and fenced code. Anything else shows as text.
enum Markdown {
    enum Block: Hashable {
        case heading(String)
        case item(marker: String, text: String, indent: Int)
        case para(String)
        case code(String)
    }

    static func blocks(_ md: String) -> [Block] {
        var out: [Block] = []
        var code: [String]? = nil
        for raw in md.components(separatedBy: .newlines) {
            if raw.trimmingCharacters(in: .whitespaces).hasPrefix("```") {
                if let c = code { out.append(.code(c.joined(separator: "\n"))); code = nil } else { code = [] }
                continue
            }
            if code != nil { code!.append(raw); continue }
            let line = raw.trimmingCharacters(in: .whitespaces)
            if line.isEmpty { continue }
            let indent = (raw.prefix(while: { $0 == " " }).count) / 2
            if let r = line.range(of: #"^#{1,6}\s+"#, options: .regularExpression) {
                out.append(.heading(String(line[r.upperBound...])))
            } else if let r = line.range(of: #"^[-*•+]\s+"#, options: .regularExpression) {
                out.append(.item(marker: "•", text: String(line[r.upperBound...]), indent: indent))
            } else if let r = line.range(of: #"^\d{1,2}[.)]\s+"#, options: .regularExpression) {
                let marker = line[..<r.upperBound].trimmingCharacters(in: .whitespaces)
                out.append(.item(marker: marker, text: String(line[r.upperBound...]), indent: indent))
            } else {
                out.append(.para(line))
            }
        }
        if let c = code { out.append(.code(c.joined(separator: "\n"))) }
        return out
    }

    static func inline(_ s: String) -> AttributedString {
        (try? AttributedString(markdown: s, options: .init(interpretedSyntax: .inlineOnlyPreservingWhitespace)))
            ?? AttributedString(s)
    }

    /// Markdown as it should sound or paste as plain text.
    static func plain(_ md: String) -> String {
        blocks(md).map { b -> String in
            switch b {
            case .heading(let s), .para(let s): return String(inline(s).characters)
            case .item(_, let s, _): return String(inline(s).characters)
            case .code(let s): return s
            }
        }.joined(separator: "\n")
    }
}

struct MarkdownView: View {
    let text: String
    var font: Font = .body

    var body: some View {
        VStack(alignment: .leading, spacing: 5) {
            ForEach(Array(Markdown.blocks(text).enumerated()), id: \.offset) { _, block in
                switch block {
                case .heading(let s):
                    Text(Markdown.inline(s)).font(.headline).padding(.top, 2)
                case .item(let marker, let s, let indent):
                    HStack(alignment: .firstTextBaseline, spacing: 6) {
                        Text(marker).foregroundStyle(.secondary)
                        Text(Markdown.inline(s)).fixedSize(horizontal: false, vertical: true)
                    }
                    .padding(.leading, CGFloat(indent) * 14)
                case .para(let s):
                    Text(Markdown.inline(s)).fixedSize(horizontal: false, vertical: true)
                case .code(let s):
                    Text(s).font(.system(.caption, design: .monospaced))
                        .padding(6).frame(maxWidth: .infinity, alignment: .leading)
                        .background(Color.secondary.opacity(0.12), in: RoundedRectangle(cornerRadius: 6))
                }
            }
        }
        .font(font)
        .textSelection(.enabled)
        .frame(maxWidth: .infinity, alignment: .leading)
    }
}

// MARK: result card

private struct HeightKey: PreferenceKey {
    static var defaultValue: CGFloat = 0
    static func reduce(value: inout CGFloat, nextValue: () -> CGFloat) { value = max(value, nextValue()) }
}

/// How the last task ended: the answer (or the summary), Copy / Speak / open in a window, an
/// error in plain words with one fix, and a receipt. Stays until the next task starts.
/// "“can you do it for me?” → exit full screen": shown under the person's words, small.
struct ResolvedLine: View {
    let said: String
    let resolved: String

    var body: some View {
        VStack(alignment: .leading, spacing: 1) {
            if !said.isEmpty { Text("“\(said)”").font(.callout).lineLimit(2) }
            Text("→ \(resolved)").font(.caption).foregroundStyle(.secondary).lineLimit(2)
                .help("Saarthi took this to mean: \(resolved)")
        }
        .textSelection(.enabled)
    }
}

struct ResultCard: View {
    let result: TaskResult
    let speak: (String) -> Void
    let openWindow: () -> Void
    /// Run the offered next step (the follow-up's "Yes, do it").
    var accept: ((String) -> Void)? = nil
    @State private var answerHeight: CGFloat = 0
    @State private var copied = false

    /// The answer scrolls past this height; the rest of the popover needs about 430 points.
    private var maxAnswerHeight: CGFloat {
        let screen = NSScreen.main?.visibleFrame.height ?? 900
        return min(460, max(160, screen - 470))
    }

    private var tint: Color {
        if result.failed { return .red }
        if result.stopped { return .secondary }
        return .green
    }

    private var icon: String {
        if result.failed { return "exclamationmark.triangle.fill" }
        if result.stopped { return "stop.circle" }
        return result.dryRun ? "eye" : "checkmark.circle.fill"
    }

    var body: some View {
        VStack(alignment: .leading, spacing: 8) {
            if !result.resolved.isEmpty {  // a follow-up: their words, and what they were taken to mean
                ResolvedLine(said: result.task, resolved: result.resolved)
            }
            HStack(alignment: .top, spacing: 8) {
                Image(systemName: icon).foregroundStyle(tint).font(.title3)
                Text(result.title).font(.headline).fixedSize(horizontal: false, vertical: true)
                    .textSelection(.enabled)
                Spacer(minLength: 4)
                buttons
            }
            if result.hasAnswer {
                ScrollView {
                    MarkdownView(text: result.answer)
                        .padding(.trailing, 6)
                        .background(GeometryReader { g in Color.clear.preference(key: HeightKey.self, value: g.size.height) })
                }
                .frame(height: min(max(answerHeight, 20), maxAnswerHeight))
                .onPreferenceChange(HeightKey.self) { answerHeight = $0 }
            }
            if result.finished && !result.followup.isEmpty {
                HStack(alignment: .firstTextBaseline, spacing: 6) {
                    Image(systemName: result.followupOffer ? "questionmark.bubble" : "lightbulb")
                        .foregroundStyle(Color.accentColor)
                    if result.followup != result.answer {  // a question already shown as the answer: just the button
                        Text(result.followup).font(.callout).fixedSize(horizontal: false, vertical: true)
                            .textSelection(.enabled)
                    }
                    Spacer(minLength: 4)
                    if !result.followupTask.isEmpty, let accept {
                        Button("Yes, do it") { accept(result.followupTask) }
                            .controlSize(.small)
                            .help(result.followupTask)
                    }
                }
            }
            if result.failed && !result.fix.isEmpty {
                HStack(alignment: .top, spacing: 6) {
                    Image(systemName: "lightbulb").foregroundStyle(.orange)
                    Text(result.fix).font(.callout).fixedSize(horizontal: false, vertical: true).textSelection(.enabled)
                }
            }
            if !result.settingsPane.isEmpty {
                HStack(spacing: 6) {
                    Image(systemName: "lock.shield").foregroundStyle(.orange)
                    Text(result.permissionApp.isEmpty ? "A permission is missing."
                         : "Saarthi needs permission to control \(result.permissionApp).")
                        .font(.callout).fixedSize(horizontal: false, vertical: true)
                    Spacer(minLength: 4)
                    Button("Open System Settings") { Permissions.open(result.settingsPane) }.controlSize(.small)
                }
            }
            if !result.receipt.isEmpty {
                Text(result.receipt).font(.caption).foregroundStyle(.secondary)
            }
        }
        .padding(10)
        .background(tint.opacity(0.10), in: RoundedRectangle(cornerRadius: 10))
    }

    private var buttons: some View {
        HStack(spacing: 2) {
            Button(action: {
                NSPasteboard.general.clearContents()
                NSPasteboard.general.setString(result.copyText, forType: .string)
                copied = true
                DispatchQueue.main.asyncAfter(deadline: .now() + 1.5) { copied = false }
            }) { Image(systemName: copied ? "checkmark" : "doc.on.doc") }
                .help(result.hasAnswer ? "Copy the answer" : "Copy")
            Button(action: { speak(result.speakAll) }) { Image(systemName: "speaker.wave.2") }
                .help("Read it aloud")
            if result.hasAnswer {
                Button(action: openWindow) { Image(systemName: "macwindow") }
                    .help("Open the answer in a window")
            }
        }
        .buttonStyle(.borderless)
    }
}

/// The answer on its own, in a window that can be resized and kept open.
struct ResultWindowView: View {
    let result: TaskResult
    let speak: (String) -> Void

    var body: some View {
        VStack(alignment: .leading, spacing: 10) {
            Text(result.task).font(.caption).foregroundStyle(.secondary).lineLimit(2)
            Text(result.title).font(.headline)
            Divider()
            ScrollView { MarkdownView(text: result.answer).padding(.trailing, 8) }
            HStack {
                Text(result.receipt).font(.caption).foregroundStyle(.secondary)
                Spacer()
                Button("Copy") {
                    NSPasteboard.general.clearContents()
                    NSPasteboard.general.setString(result.copyText, forType: .string)
                }
                Button("Speak") { speak(result.speakAll) }
            }
        }
        .padding(16)
        .frame(minWidth: 380, idealWidth: 520, minHeight: 300, idealHeight: 560)
    }
}

// MARK: the step timeline

struct TimelineList: View {
    let steps: [StepItem]
    let running: Bool
    let waiting: Bool       // an approval card is open
    let stopping: Bool

    /// While a task runs and no step is in progress, the model is deciding what to do next.
    private var thinking: String? {
        guard running, !steps.contains(where: { $0.state == .run }) else { return nil }
        if stopping { return "Stopping before the next step…" }
        return waiting ? "Waiting for your answer" : (steps.isEmpty ? "Working out what to do…" : "Thinking…")
    }

    private var rows: Int { steps.count + (thinking == nil ? 0 : 1) }

    var body: some View {
        ScrollViewReader { proxy in
            ScrollView {
                VStack(alignment: .leading, spacing: 4) {
                    ForEach(steps) { s in row(s.text, s.state).id(s.id) }
                    if let t = thinking { row(t, .run).id(-1) }
                }
                .padding(.vertical, 4)
                .frame(maxWidth: .infinity, alignment: .leading)
            }
            .frame(height: min(CGFloat(max(rows, 1)) * 22 + 8, 156))
            .onChange(of: rows) { _ in withAnimation { proxy.scrollTo(thinking == nil ? steps.last?.id : -1, anchor: .bottom) } }
        }
    }

    @ViewBuilder private func row(_ text: String, _ state: StepItem.State) -> some View {
        HStack(spacing: 8) {
            Group {
                switch state {
                case .run: ProgressView().controlSize(.small).scaleEffect(0.7)
                case .ok: Image(systemName: "checkmark").foregroundStyle(.green)
                case .fail: Image(systemName: "xmark").foregroundStyle(.red)
                case .skipped: Image(systemName: "arrow.uturn.right").foregroundStyle(.secondary)
                case .dry: Image(systemName: "eye").foregroundStyle(.secondary)
                case .note: Image(systemName: "text.bubble").foregroundStyle(Color.accentColor)
                }
            }
            .frame(width: 16, height: 16)
            Text(state == .dry ? "\(text) (dry run: not done)" : text)
                .font(.callout)
                .foregroundStyle(state == .run ? .primary : (state == .fail ? Color.red : .secondary))
                .lineLimit(2)
        }
    }
}
