import AppKit
import Foundation

struct LogLine: Identifiable {
    enum Kind { case info, task, done, error }
    let id = UUID()
    let text: String
    let kind: Kind
}

/// An approval card ("confirm") or a "did it work?" card ("verdict") waiting for the person.
struct PendingAsk: Identifiable, Equatable {
    let id: String
    let kind: String
    let label: String   // the raw tool call
    let risk: String
    var intent: String = ""  // the same step as one plain question: "Send the email to Rahul?"
}

/// The mascot's pose, from what the engine is doing. "listening" is set by the popover while
/// the person types; the others come from engine events.
enum MascotState: String, CaseIterable {
    case idle, listening, thinking, working, paused, error, done
}

/// Runs `python -m saarthi bridge` as a child process and speaks its JSON-lines protocol
/// (see saarthi/bridge.py). Because the engine is our child, macOS credits its Accessibility
/// and Screen Recording use to this app. Everything here runs on the main thread.
final class Engine: ObservableObject {
    enum State: Equatable {
        case stopped, starting, ready
        case crashed(String)
    }

    @Published private(set) var state: State = .stopped
    @Published private(set) var log: [LogLine] = []
    @Published private(set) var pending: [PendingAsk] = []
    @Published private(set) var running = false
    @Published private(set) var task: String?
    @Published private(set) var stopRequestedAt: Date?
    @Published private(set) var enginePermissions: [String: Bool] = [:]
    @Published private(set) var hasKey = false
    @Published private(set) var info = ""  // "engine 0.2.0, Python 3.12.16"
    @Published private(set) var remoteOn = false
    @Published private(set) var remotePublic: String?
    @Published private(set) var pairingURL: String?
    @Published private(set) var remoteError: String?
    @Published var banner: String?  // last task error, in plain words
    /// macOS asked for, or refused, permission to control an app during the task ("permission" event).
    @Published var permissionNote: (app: String, text: String, pane: String, asking: Bool)?
    /// The running task's mode (fast | show | screen), from the "mode" event.
    @Published private(set) var taskMode: String?
    @Published private(set) var mascot: MascotState = .idle
    private var mascotRevert: DispatchWorkItem?
    /// The running (or last) task's steps in plain words, for the timeline.
    @Published private(set) var steps: [StepItem] = []
    /// What the running task found so far (the narrator's findings): the answer, growing.
    @Published private(set) var findings: [String] = []
    /// The latest line said or shown while the task runs ("Found 3 unread"), and when.
    @Published private(set) var narration: (text: String, at: Date)?
    /// How the last task ended. Kept until the next task starts.
    @Published private(set) var result: TaskResult?
    private var taskDryRun = false

    /// Called when a new card arrives, so the app can show the popover.
    var onAsk: ((PendingAsk) -> Void)?
    var onTaskEnd: ((TaskResult) -> Void)?
    /// What the engine made of an utterance (the "heard" event).
    var onHeard: (([String: Any]) -> Void)?
    /// A sentence that is always worth saying aloud (unless speech is set to never): an approval
    /// question, or an error that kept a task from starting. How a task ended goes to onTaskEnd.
    var onSpeak: ((String) -> Void)?
    /// A line to say aloud while a task runs, or at its end (saarthi/narrator.py "say" events).
    var onSay: (([String: Any]) -> Void)?
    /// Stop talking now and drop what's waiting ("say_clear").
    var onSayClear: (() -> Void)?
    /// A task started, or Stop was pressed: anything being said is out of date.
    var onTaskStart: (() -> Void)?
    var onStopRequested: (() -> Void)?
    /// The engine (re)started: anything it was transcribing is lost.
    var onEngineStart: (() -> Void)?
    /// Live voice: "live" (a call started or ended, here or on the phone) and "live_note" events.
    var onLive: (([String: Any]) -> Void)?
    /// The engine process went away (crash, restart, quit).
    var onEngineExit: (() -> Void)?
    /// A task waiting its turn (live voice: "do this next").
    @Published private(set) var queued: String?
    /// The short-term conversation (saarthi/conversation.py): the last few tasks from this Mac,
    /// push to talk, live voice and the phone, oldest first. From the "conversation" event.
    @Published private(set) var turns: [ConvTurn] = []
    /// What the running task was taken to mean ("→ exit full screen"), from the "resolved" event.
    @Published private(set) var resolvedNow: String?
    /// Remembered facts (saarthi/memory.py), and the answer to the last change made in Settings.
    @Published private(set) var memoryFacts: [MemoryFact] = []
    @Published var memoryMessage: String?
    private var acks: [String: ([String: Any]) -> Void] = [:]
    private var nextRef = 0

    private let settings: AppSettings
    private var proc: Process?
    private var stdinHandle: FileHandle?
    private var outBuffer = Data()
    private var errBuffer = Data()
    private var stderrTail: [String] = []
    private var expectedExit = false
    private var restartWhenIdle = false
    private var startTimer: Timer?

    static var supportDir: URL {
        let u = FileManager.default.urls(for: .applicationSupportDirectory, in: .userDomainMask)[0]
            .appendingPathComponent("Saarthi", isDirectory: true)
        try? FileManager.default.createDirectory(at: u, withIntermediateDirectories: true)
        return u
    }

    static var logFile: URL {
        let dir = FileManager.default.urls(for: .libraryDirectory, in: .userDomainMask)[0]
            .appendingPathComponent("Logs/Saarthi", isDirectory: true)
        try? FileManager.default.createDirectory(at: dir, withIntermediateDirectories: true)
        return dir.appendingPathComponent("engine.log")
    }

    /// The bundled Python. SAARTHI_DEV_PYTHON (e.g. the project's .venv/bin/python) overrides it
    /// when running the app straight out of `swift build`.
    static var python: URL? {
        if let dev = ProcessInfo.processInfo.environment["SAARTHI_DEV_PYTHON"], !dev.isEmpty {
            return URL(fileURLWithPath: dev)
        }
        guard let res = Bundle.main.resourceURL else { return nil }
        let u = res.appendingPathComponent("python/bin/python3")
        return FileManager.default.isExecutableFile(atPath: u.path) ? u : nil
    }

    init(settings: AppSettings) {
        self.settings = settings
    }

    // MARK: lifecycle

    private var launching = false

    /// Reading the Keychain can show a macOS prompt ("Saarthi wants to use…") after a rebuild
    /// changed the signature. It waits for an answer, so it must never run on the main thread.
    func start() {
        guard proc == nil, !launching else { return }
        launching = true
        state = .starting
        DispatchQueue.global(qos: .userInitiated).async {
            let key = Keychain.read()?.trimmingCharacters(in: .whitespacesAndNewlines)
            DispatchQueue.main.async {
                self.launching = false
                self.launch(key: key)
            }
        }
    }

    private func launch(key: String?) {
        guard proc == nil else { return }
        guard let python = Self.python else {
            state = .crashed("The engine is missing from this copy of Saarthi (no bundled Python). Rebuild it with scripts/build_app.sh.")
            return
        }
        let p = Process()
        p.executableURL = python
        // -I: ignore PYTHON* variables and user site-packages; -B: never write .pyc into the signed bundle.
        p.arguments = ["-I", "-B", "-m", "saarthi", "bridge"]
        p.currentDirectoryURL = Self.supportDir
        p.environment = environment(key: key)

        let inPipe = Pipe(), outPipe = Pipe(), errPipe = Pipe()
        p.standardInput = inPipe
        p.standardOutput = outPipe
        p.standardError = errPipe
        outPipe.fileHandleForReading.readabilityHandler = { [weak self] h in
            let data = h.availableData
            DispatchQueue.main.async { self?.received(stdout: data) }
        }
        errPipe.fileHandleForReading.readabilityHandler = { [weak self] h in
            let data = h.availableData
            DispatchQueue.main.async { self?.received(stderr: data) }
        }
        p.terminationHandler = { [weak self] proc in
            let code = proc.terminationStatus, reason = proc.terminationReason
            outPipe.fileHandleForReading.readabilityHandler = nil
            errPipe.fileHandleForReading.readabilityHandler = nil
            DispatchQueue.main.async { self?.exited(code: code, signal: reason == .uncaughtSignal) }
        }

        expectedExit = false
        stderrTail = []
        outBuffer = Data()
        errBuffer = Data()
        state = .starting
        do {
            try p.run()
        } catch {
            state = .crashed("Couldn't start the engine: \(error.localizedDescription)")
            setMascot(.error)
            return
        }
        proc = p
        stdinHandle = inPipe.fileHandleForWriting
        appendLog("--- engine started (pid \(p.processIdentifier)) ---")
        startTimer?.invalidate()
        startTimer = Timer.scheduledTimer(withTimeInterval: 30, repeats: false) { [weak self] _ in
            guard let self, self.state == .starting else { return }
            self.state = .crashed("The engine didn't start within 30 seconds. " + self.lastError())
            self.kill()
        }
    }

    func restart() {
        guard let p = proc else {
            if !launching { start() }
            return
        }
        expectedExit = true
        restartWhenIdle = false
        p.terminationHandler = nil
        p.terminate()
        DispatchQueue.global().async {
            p.waitUntilExit()
            DispatchQueue.main.async {
                self.proc = nil
                self.failAcks("Saarthi's engine restarted.")
                self.onEngineExit?()
                self.resetRunState()
                self.state = .stopped
                self.start()
            }
        }
    }

    /// Apply new settings (key, recording mode) by restarting, but never in the middle of a task.
    func restartSoon() {
        if running { restartWhenIdle = true } else { restart() }
    }

    func shutdown() {
        guard let p = proc else { return }
        expectedExit = true
        send(["cmd": "quit"])
        try? stdinHandle?.close()  // EOF also stops a running task
        let deadline = Date().addingTimeInterval(3)
        while p.isRunning && Date() < deadline { usleep(50_000) }
        if p.isRunning { p.terminate() }
    }

    private func kill() {
        expectedExit = true
        proc?.terminate()
    }

    private func environment(key: String?) -> [String: String] {
        var env = ProcessInfo.processInfo.environment
        for k in ["PYTHONHOME", "PYTHONPATH", "VIRTUAL_ENV", "__PYVENV_LAUNCHER__"] { env.removeValue(forKey: k) }
        // Apps opened from Finder get a bare PATH; the planner's shell commands need the usual ones.
        let path = ["/usr/bin", "/bin", "/usr/sbin", "/sbin", "/opt/homebrew/bin", "/usr/local/bin"]
        env["PATH"] = (path + (env["PATH"]?.split(separator: ":").map(String.init) ?? []))
            .reduce(into: [String]()) { if !$0.contains($1) { $0.append($1) } }.joined(separator: ":")
        env["LANG"] = env["LANG"] ?? "en_US.UTF-8"
        env["PYTHONDONTWRITEBYTECODE"] = "1"  // the overlay is a grandchild without -B
        env["SAARTHI_APP"] = "1"
        env["SAARTHI_RUNS"] = Self.supportDir.appendingPathComponent("runs").path
        env["OPENAI_MODEL"] = settings.model
        env["SAARTHI_EFFORT"] = settings.effort
        env["SAARTHI_REVIEW"] = settings.review ? "1" : "0"
        env["SAARTHI_MODE"] = settings.mode
        env["SAARTHI_VOICE_WORDS"] = settings.voiceWords  // names transcription must keep exact
        env["SAARTHI_SHOW_COMMANDS"] = settings.debugMode ? "1" : "0"  // the pill at the top of the screen
        if settings.recordingMode { env["SAARTHI_OVERLAY_RECORDABLE"] = "1" } else {
            env.removeValue(forKey: "SAARTHI_OVERLAY_RECORDABLE")
        }
        if let key, !key.isEmpty {
            env["OPENAI_API_KEY"] = key  // the Keychain wins over an inherited variable
        }
        return env
    }

    // MARK: commands

    func send(_ obj: [String: Any]) {
        guard let h = stdinHandle, proc?.isRunning == true,
              var data = try? JSONSerialization.data(withJSONObject: obj) else { return }
        data.append(0x0A)
        do { try h.write(contentsOf: data) } catch { /* the exit handler reports it */ }
    }

    func run(_ text: String, dryRun: Bool, via: String = "typed") {
        let t = text.trimmingCharacters(in: .whitespacesAndNewlines)
        guard !t.isEmpty else { return }
        banner = nil
        if case .crashed = state { restart() }
        if proc == nil { start() }
        let cmd: [String: Any] = ["cmd": "run", "task": t, "auto": settings.autoApprove, "dry_run": dryRun,
                                  "trust": settings.autoApprove && settings.allowRisky,
                                  "max_steps": settings.maxSteps, "screen_steps": settings.screenSteps,
                                  "review": settings.review, "model": settings.model, "effort": settings.effort,
                                  "via": via, "mode": settings.mode]
        if state == .ready { send(cmd) } else { queuedRun = cmd }
    }

    private var queuedRun: [String: Any]?

    func answer(_ ask: PendingAsk, approved: Bool, reason: String = "") {
        send(["cmd": "answer", "pending": ask.id, "approved": approved, "reason": reason])
        pending.removeAll { $0.id == ask.id }
        if running { setMascot(busyPose) }
    }

    func verdict(_ ask: PendingAsk, _ v: String) {
        send(["cmd": "answer", "pending": ask.id, "verdict": v])
        pending.removeAll { $0.id == ask.id }
    }

    /// An utterance: a recording to transcribe (OpenAI, in the engine) or text from Apple's recognizer.
    /// The answer comes back as a "heard" event.
    func voice(id: String, path: String? = nil, seconds: Double? = nil, text: String? = nil) {
        var cmd: [String: Any] = ["cmd": "voice", "id": id]
        if let path { cmd["path"] = path }
        if let seconds { cmd["seconds"] = seconds }
        if let text { cmd["text"] = text }
        if state == .ready {
            send(cmd)
        } else {
            onHeard?(["id": id, "action": "error", "text": "", "detail": "The engine isn't running.",
                      "spoken": "The engine isn't running."])
        }
    }

    func stopTask() {
        guard running else { return }
        onStopRequested?()
        stopRequestedAt = Date()
        setMascot(.paused)
        send(["cmd": "stop"])
    }

    /// For a task that doesn't reach its next step (a long model call): kill the engine and start a new one.
    func forceStop() {
        appendLog("Force stop: restarting the engine.", .error)
        restart()
    }

    func refreshStatus() { send(["cmd": "status"]) }

    /// Tell the narrator something: the talk level, "talking", "mic_busy", "clear" (bridge.py).
    func narrator(_ fields: [String: Any]) {
        var cmd = fields
        cmd["cmd"] = "narrator"
        send(cmd)
    }

    /// A command answered by an "ack" event (bridge.py): live tool calls and live calls. `done`
    /// always runs once, on the main thread: with the engine's result, or an error.
    func request(_ cmd: [String: Any], timeout: Double = 20, _ done: @escaping ([String: Any]) -> Void) {
        guard state == .ready, proc?.isRunning == true else {
            done(["ok": false, "error": "Saarthi's engine isn't running."])
            return
        }
        nextRef += 1
        let ref = "a\(nextRef)"
        acks[ref] = done
        var c = cmd
        c["ref"] = ref
        send(c)
        DispatchQueue.main.asyncAfter(deadline: .now() + timeout) { [weak self] in
            if let h = self?.acks.removeValue(forKey: ref) { h(["ok": false, "error": "The engine didn't answer in time."]) }
        }
    }

    private func failAcks(_ why: String) {
        let pending = acks
        acks.removeAll()
        for (_, h) in pending { h(["ok": false, "error": why]) }
    }

    /// The live voice settings, so a call from the phone uses the same model, voice and cap.
    func sendLiveSettings() {
        send(["cmd": "live_settings", "model": settings.liveModel, "voice": settings.liveVoice,
              "cap_minutes": settings.liveCapMinutes, "keywords": settings.voiceWordList])
    }

    /// The Mac's mode, so the phone page knows it (and offers Screen control when it's Fast).
    func sendMode() { send(["cmd": "mode", "mode": settings.mode]) }

    /// Run the current task again in Screen control (after a permission prompt).
    func switchToScreenControl() {
        permissionNote = nil
        send(["cmd": "switch_mode", "mode": "screen"])
    }

    func setRemote(on: Bool) {
        let users = settings.remoteAllowUser.split(whereSeparator: { $0 == "," || $0 == " " }).map(String.init)
        remoteError = nil
        send(["cmd": "remote", "on": on, "mode": settings.remoteMode, "allow_users": users])
    }

    func newPairingLink() { send(["cmd": "pair"]) }

    /// The "New conversation" button: earlier tasks stop counting for follow-ups, everywhere.
    func newConversation() { send(["cmd": "conversation", "clear": true]) }

    /// Settings > Memory: op is add, edit, remove or clear.
    func memory(_ op: String, text: String = "", id: String = "") {
        memoryMessage = nil
        send(["cmd": "memory", "op": op, "text": text, "id": id])
    }

    func clearLog() { log.removeAll() }

    // MARK: mascot

    /// Show a pose; with `secs`, go back to `then` afterwards (unless something else happened).
    private func setMascot(_ s: MascotState, for secs: Double? = nil, then next: MascotState = .idle) {
        mascotRevert?.cancel()
        mascot = s
        guard let secs else { return }
        let w = DispatchWorkItem { [weak self] in self?.mascot = next }
        mascotRevert = w
        DispatchQueue.main.asyncAfter(deadline: .now() + secs, execute: w)
    }

    /// The pose while a task runs and nobody is being asked anything.
    private var busyPose: MascotState { pending.isEmpty ? .thinking : .paused }

    // MARK: events

    private func received(stdout data: Data) {
        guard !data.isEmpty else { return }
        outBuffer.append(data)
        while let nl = outBuffer.firstIndex(of: 0x0A) {
            let line = outBuffer.subdata(in: outBuffer.startIndex..<nl)
            outBuffer.removeSubrange(outBuffer.startIndex...nl)
            if let obj = try? JSONSerialization.jsonObject(with: line) as? [String: Any] {
                handle(obj)
            } else if let s = String(data: line, encoding: .utf8), !s.isEmpty {
                appendLog(s)
            }
        }
    }

    private func received(stderr data: Data) {
        guard !data.isEmpty else { return }
        if let h = try? FileHandle(forWritingTo: Self.logFile) {
            h.seekToEndOfFile(); h.write(data); try? h.close()
        } else {
            try? data.write(to: Self.logFile)
        }
        errBuffer.append(data)
        while let nl = errBuffer.firstIndex(of: 0x0A) {
            let line = String(decoding: errBuffer.subdata(in: errBuffer.startIndex..<nl), as: UTF8.self)
            errBuffer.removeSubrange(errBuffer.startIndex...nl)
            if !line.trimmingCharacters(in: .whitespaces).isEmpty { stderrTail.append(line) }
        }
        if stderrTail.count > 40 { stderrTail.removeFirst(stderrTail.count - 40) }
    }

    private func handle(_ ev: [String: Any]) {
        let type = ev["type"] as? String ?? ""
        switch type {
        case "ready":
            startTimer?.invalidate()
            state = .ready
            setMascot(.idle)
            updateStatus(ev)
            info = "engine \(ev["version"] as? String ?? "?"), Python \(ev["python"] as? String ?? "?")"
            sendMode()
            if settings.remoteOn { setRemote(on: true) }
            sendLiveSettings()
            narrator(["level": settings.talkLevel, "followups": settings.followups])
            if let q = queuedRun { queuedRun = nil; send(q) }
            send(["cmd": "conversation"])
            send(["cmd": "memory", "op": "list"])
            onEngineStart?()
        case "status":
            updateStatus(ev)
        case "log":
            appendLog(ev["text"] as? String ?? "")
        case "step":
            let n = (ev["n"] as? NSNumber)?.intValue ?? 0
            let st = StepItem.State(rawValue: ev["state"] as? String ?? "") ?? .ok
            let text = ev["text"] as? String ?? ""
            if let i = steps.firstIndex(where: { $0.id == n }) {
                steps[i].state = st
                if !text.isEmpty { steps[i].text = text }
            } else {
                steps.append(StepItem(id: n, text: text, state: st))
            }
            // Acting while a step runs; thinking between steps (a model call is deciding the next one).
            if running && pending.isEmpty && stopRequestedAt == nil { setMascot(st == .run ? .working : .thinking) }
        case "task_start":
            running = true
            task = ev["task"] as? String
            stopRequestedAt = nil
            steps = []
            findings = []
            narration = nil
            resolvedNow = nil
            result = nil
            banner = nil
            permissionNote = nil
            taskMode = nil
            taskDryRun = (ev["dry_run"] as? Bool) == true
            appendLog("▶ \(task ?? "")\(taskDryRun ? "  (dry run)" : "")", .task)
            setMascot(.working)
            onTaskStart?()
        case "task_end":
            running = false
            stopRequestedAt = nil
            pending.removeAll()
            let r = TaskResult(event: ev, dryRun: taskDryRun)
            // A step still marked as running when the task ended didn't finish.
            for i in steps.indices where steps[i].state == .run { steps[i].state = r.finished ? .ok : .fail }
            appendLog("■ \(r.outcome)\(r.summary.isEmpty ? "" : ": \(r.summary)")", r.failed ? .error : .done)
            if !r.answer.isEmpty { appendLog(r.answer, .done) }
            result = r
            if r.finished { setMascot(.done, for: 5) } else if r.stopped { setMascot(.idle) } else { setMascot(.error, for: 8) }
            task = nil
            onTaskEnd?(r)
            if restartWhenIdle { restart() }
        case "confirm", "verdict":
            let ask = PendingAsk(id: ev["pending"] as? String ?? "", kind: type,
                                 label: ev["label"] as? String ?? "", risk: ev["risk"] as? String ?? "",
                                 intent: ev["intent"] as? String ?? "")
            pending.append(ask)
            setMascot(.paused)
            onAsk?(ask)  // the narrator says the question ("say", kind approval)
        case "answered":
            let id = ev["pending"] as? String ?? ""
            if let res = ev["result"] as? String, pending.contains(where: { $0.id == id }) {
                appendLog(res == "timeout" ? "No answer in time, so it was not run." : "Question closed (\(res)).")
            }
            pending.removeAll { $0.id == id }  // answered here, on the phone, or timed out
            if running && stopRequestedAt == nil { setMascot(busyPose) }
        case "remote":
            remoteOn = ev["on"] as? Bool ?? false
            remotePublic = ev["public"] as? String
            if let url = ev["pairing_url"] as? String { pairingURL = url }
            if !remoteOn { pairingURL = nil }
            if let err = ev["error"] as? String {
                remoteError = err
                appendLog("Phone remote: \(err)", .error)
            }
        case "ack":
            if let ref = ev["ref"] as? String, let h = acks.removeValue(forKey: ref) {
                h(ev["result"] as? [String: Any] ?? [:])
            }
        case "tell":
            let text = ev["text"] as? String ?? ""
            guard !text.isEmpty, running else { break }
            if (ev["kind"] as? String) == "finding" {
                findings.append(text)
            } else if ["milestone", "note"].contains(ev["kind"] as? String ?? "") {
                // A milestone joins the timeline, so it's there with the voice off too. A note (the
                // screen route's own words) is only ever shown.
                steps.append(StepItem(id: -1000 - steps.count, text: text, state: .note))
            }
            narration = (text, Date())
        case "say":
            if let k = ev["kind"] as? String, ["milestone", "slow", "long"].contains(k), let t = ev["text"] as? String {
                narration = (t, Date())
            }
            onSay?(ev)
        case "say_clear":
            onSayClear?()
        case "talk":
            if let level = ev["level"] as? String, level != settings.talkLevel { settings.talkLevel = level }
            if let f = ev["followups"] as? String, f != settings.followups { settings.followups = f }
        case "live", "live_note":
            onLive?(ev)
        case "queued":
            queued = ev["task"] as? String
        case "conversation":
            turns = (ev["turns"] as? [[String: Any]] ?? []).enumerated().map { ConvTurn($1, index: $0) }
        case "resolved":
            if let t = ev["text"] as? String, !t.isEmpty { resolvedNow = t }
        case "mode":
            taskMode = ev["mode"] as? String
        case "permission":
            let app = ev["app"] as? String ?? "an app"
            let asking = (ev["state"] as? String) == "asking"
            let text = asking ? "macOS is asking whether Saarthi may control \(app). Click OK in its dialog, "
                + "or switch this task to Screen control, which needs no app permissions."
                : ev["text"] as? String ?? "Saarthi needs permission to control \(app)."
            permissionNote = (app, text, ev["pane"] as? String ?? AutomationAccess.pane, asking)
            appendLog(text, .error)
            if !asking { AutomationAccess.shared.refresh() }
        case "memory":
            memoryFacts = (ev["facts"] as? [[String: Any]] ?? []).compactMap(MemoryFact.init)
            if let r = ev["result"] as? [String: Any] { memoryMessage = r["message"] as? String }
        case "heard":
            let action = ev["action"] as? String ?? ""
            let said = ev["text"] as? String ?? ""
            if action != "task" {
                appendLog("🎤 \(said.isEmpty ? "" : "“\(said)” ")→ \(ev["detail"] as? String ?? action)",
                          action == "refused" || action == "error" ? .error : .info)
            }
            onHeard?(ev)
        case "error":
            let text = ev["text"] as? String ?? "unknown error"
            appendLog(text, .error)
            if (ev["where"] as? String) == "run" {
                banner = text
                onSpeak?(text)
            }
        default:
            break
        }
    }

    private func updateStatus(_ ev: [String: Any]) {
        if let p = ev["permissions"] as? [String: Bool] { enginePermissions = p }
        hasKey = ev["key"] as? Bool ?? false
    }

    private func exited(code: Int32, signal: Bool) {
        startTimer?.invalidate()
        proc = nil
        stdinHandle = nil
        failAcks("Saarthi's engine stopped.")
        onEngineExit?()
        let wasRunning = running
        resetRunState()
        if expectedExit {
            state = .stopped
            return
        }
        let how = signal ? "was killed (signal \(code))" : "stopped unexpectedly (exit code \(code))"
        state = .crashed("The engine \(how)\(wasRunning ? " during a task" : ""). \(lastError())")
        setMascot(.error)
        appendLog("--- engine \(how) ---", .error)
    }

    private func resetRunState() {
        running = false
        queued = nil
        task = nil
        pending.removeAll()
        stopRequestedAt = nil
        remoteOn = false
        pairingURL = nil
    }

    private func lastError() -> String {
        // The most useful line of a traceback is the last one ("ModuleNotFoundError: ...").
        guard let last = stderrTail.last(where: { !$0.hasPrefix(" ") }) ?? stderrTail.last else { return "" }
        return "Last message: \(last.prefix(300))"
    }

    private func appendLog(_ text: String, _ kind: LogLine.Kind = .info) {
        log.append(LogLine(text: text, kind: kind))
        if log.count > 1500 { log.removeFirst(log.count - 1500) }
    }
}


/// One finished task in the conversation (a "conversation" event's turn).
struct ConvTurn: Identifiable, Equatable {
    let id: String
    let said: String
    let resolved: String
    let outcome: String
    let finalText: String
    let answer: String
    let followup: String
    let via: String

    init(_ d: [String: Any], index: Int) {
        said = d["said"] as? String ?? ""
        resolved = d["resolved"] as? String ?? ""
        outcome = d["outcome"] as? String ?? ""
        finalText = d["final_text"] as? String ?? ""
        answer = d["answer"] as? String ?? ""
        followup = d["followup"] as? String ?? ""
        via = d["via"] as? String ?? ""
        let ts = (d["ts"] as? NSNumber)?.doubleValue ?? 0
        id = "\(index)-\(ts)"
    }

    /// The reply in one line: the answer's first line, or the result.
    var reply: String {
        let first = Markdown.plain(answer).components(separatedBy: .newlines).first { !$0.isEmpty } ?? ""
        return first.isEmpty ? finalText : first
    }

    var fromPhone: Bool { via.hasPrefix("phone") }
}

/// A fact the person asked Saarthi to remember.
struct MemoryFact: Identifiable, Equatable {
    let id: String
    let text: String

    init?(_ d: [String: Any]) {
        guard let id = d["id"] as? String, let text = d["text"] as? String else { return nil }
        self.id = id
        self.text = text
    }
}
