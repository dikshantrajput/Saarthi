import AVFoundation
import AppKit

/// Live voice: a conversation with Saarthi over OpenAI's Realtime API (WebSocket).
///
/// The app owns the microphone (LiveAudio, echo-cancelled) and the connection; the API key comes
/// from the Keychain and goes only to OpenAI. The voice model talks; the engine does the work.
/// Its four tools map to bridge commands (saarthi/bridge.py), and whatever the engine answers is
/// what the model hears:
///   run_task(task, when) -> {"cmd": "run", "via": "live", ...}
///   stop_task()          -> {"cmd": "stop"}
///   answer_approval(...) -> {"cmd": "answer", "via": "voice", ...}   a risky step is refused
///   status()             -> {"cmd": "status"}
/// The instructions and tools come from the engine too (saarthi/live.py), so the Mac and the phone
/// say the same things. The engine sends "live_note" events (a task started, an approval, the
/// result) that go into the conversation as system messages.
///
/// Rules kept here: interrupting the voice only stops the voice; one call across the Mac and the
/// phone (starting on one ends the other); a minute of quiet with nothing running hangs up; the
/// daily cap ends the call after a goodbye. Nothing is written to disk: the transcript lives in
/// memory until the next call.
final class LiveController: NSObject, ObservableObject, URLSessionWebSocketDelegate {
    enum Phase: Equatable { case off, connecting, listening, thinking, working, speaking, tap }

    struct Line: Identifiable, Equatable {
        enum Who { case you, saarthi, note }
        let id = UUID()
        let who: Who
        var text: String
    }

    /// What to offer when live can't start or stops on its own.
    enum Fix { case none, settings, micSettings, pushToTalk, restartEngine }

    @Published private(set) var phase: Phase = .off
    @Published private(set) var muted = false
    @Published private(set) var lines: [Line] = []
    @Published private(set) var problem: String?
    @Published private(set) var fix: Fix = .none
    @Published private(set) var level: Float = 0           // the waveform, 0...1
    @Published private(set) var callMinutes = 0.0
    @Published private(set) var callCost = 0.0
    @Published private(set) var todayMinutes = 0.0
    @Published private(set) var todayCost = 0.0
    @Published private(set) var capMinutes = 30.0
    @Published private(set) var lastLatencyMs: Int?

    var active: Bool { phase != .off }

    /// Hand focus back to the app in front before a task starts (set by the app delegate).
    var beforeTask: (() -> Void)?
    /// Say something with the Mac's own voice when the call itself can't (lost connection).
    var say: ((String) -> Void)?

    private let settings: AppSettings
    private let engine: Engine
    private let audio = LiveAudio()
    private var session: URLSession!
    private var ws: URLSessionWebSocketTask? {
        didSet { socketLock.lock(); audioSocket = ws; socketLock.unlock() }
    }
    private var audioSocket: URLSessionWebSocketTask?  // the same socket, for the audio thread
    private let socketLock = NSLock()
    private var call: String?
    private var model = ""
    private var sessionConfig: [String: Any] = [:]
    private var configured = false
    private var started = Date()
    private var timers: [Timer] = []
    private var lastActivity = Date()
    private var responding = false
    private var wantResponse = false
    private var toolsPending = 0
    private var toolsInResponse = false
    private var hangupAfterReply: String?
    private var speechStoppedAt: Date?
    private var saarthiLine: UUID?
    private var connectDeadline: DispatchWorkItem?

    init(settings: AppSettings, engine: Engine) {
        self.settings = settings
        self.engine = engine
        super.init()
        session = URLSession(configuration: .default, delegate: self, delegateQueue: .main)
        audio.onDrained = { [weak self] in self?.drained() }
        engine.onLive = { [weak self] ev in self?.engineEvent(ev) }
        engine.onEngineExit = { [weak self] in self?.engineStopped() }
    }

    // MARK: start

    func toggle() { active ? hangUp() : start() }

    func start() {
        guard phase == .off else { return }
        problem = nil
        fix = .none
        guard Bundle.main.object(forInfoDictionaryKey: "NSMicrophoneUsageDescription") != nil else {
            return fail("Live voice needs the built app (scripts/build_app.sh): this copy can't use the microphone.")
        }
        switch Mic.status {
        case .authorized: break
        case .notDetermined:
            Mic.request { [weak self] ok in
                if ok { self?.start() } else { self?.fail("Saarthi can't use the microphone.", .micSettings) }
            }
            return
        default:
            return fail("The microphone is off for Saarthi. Turn it on in System Settings > Privacy & Security > "
                        + "Microphone. Typing a task always works.", .micSettings)
        }
        guard engine.state == .ready else {
            return fail("Saarthi's engine isn't running, so live voice can't do anything yet.", .restartEngine)
        }
        phase = .connecting
        lines = []
        DispatchQueue.global(qos: .userInitiated).async {  // the Keychain can show a prompt: never on main
            let key = Keychain.read()?.trimmingCharacters(in: .whitespacesAndNewlines)
            DispatchQueue.main.async { self.start(key: key) }
        }
    }

    private func start(key: String?) {
        guard phase == .connecting else { return }
        guard let key, !key.isEmpty else {
            phase = .off
            return fail("Live voice needs an OpenAI API key. Add it in Settings > General.", .settings)
        }
        engine.request(["cmd": "live", "on": true, "model": settings.liveModel, "voice": settings.liveVoice,
                        "cap_minutes": settings.liveCapMinutes, "keywords": settings.voiceWordList]) { [weak self] r in
            guard let self, self.phase == .connecting else { return }
            guard r["ok"] as? Bool == true, let call = r["call"] as? String,
                  let cfg = r["session"] as? [String: Any] else {
                self.phase = .off
                return self.fail(r["error"] as? String ?? "Live didn't start.", r["cap_reached"] as? Bool == true ? .pushToTalk : .none)
            }
            self.call = call
            self.model = r["model"] as? String ?? self.settings.liveModel
            self.sessionConfig = cfg
            self.updateTotals(r["today"] as? [String: Any] ?? [:], todayOnly: true)
            if let cap = (r["cap_minutes"] as? NSNumber)?.doubleValue { self.capMinutes = cap }
            self.connect(key: key)
        }
    }

    private func connect(key: String) {
        var comps = URLComponents(string: "wss://api.openai.com/v1/realtime")!
        comps.queryItems = [URLQueryItem(name: "model", value: model)]
        var req = URLRequest(url: comps.url!)
        req.setValue("Bearer \(key)", forHTTPHeaderField: "Authorization")
        let task = session.webSocketTask(with: req)
        task.maximumMessageSize = 16 * 1024 * 1024
        ws = task
        configured = false
        task.resume()
        receive(task)
        let w = DispatchWorkItem { [weak self] in
            guard let self, self.phase == .connecting, self.ws === task else { return }
            self.endCall("error", tellEngine: true)
            self.fail("OpenAI didn't answer within 15 seconds. Check the internet, or use push to talk.", .pushToTalk)
        }
        connectDeadline = w
        DispatchQueue.main.asyncAfter(deadline: .now() + 15, execute: w)
    }

    /// The socket is open and the session is set up: start listening.
    private func ready() {
        connectDeadline?.cancel()
        do {
            audio.onChunk = { [weak self] pcm in self?.sendAudio(pcm) }
            try audio.start()
        } catch {
            endCall("error", tellEngine: true)
            return fail("Couldn't start the microphone: \(error.localizedDescription)")
        }
        started = Date()
        lastActivity = Date()
        muted = false
        audio.earcon(.start)
        refreshPhase()
        timers = [
            Timer.scheduledTimer(withTimeInterval: 1 / 15, repeats: true) { [weak self] _ in
                guard let self else { return }
                self.level = max(self.audio.micLevel, self.audio.outLevel)
            },
            Timer.scheduledTimer(withTimeInterval: 1, repeats: true) { [weak self] _ in self?.tick() },
            Timer.scheduledTimer(withTimeInterval: 20, repeats: true) { [weak self] _ in self?.heartbeat() },
        ]
    }

    // MARK: stop

    func hangUp() {
        guard active else { return }
        endCall("hangup", tellEngine: true)
    }

    func toggleMute() {
        guard active else { return }
        muted.toggle()
        audio.muted = muted
        lastActivity = Date()
    }

    private static let ended: [String: String] = [
        "silence": "Hung up after a minute of quiet.",
        "moved": "Live moved to your phone.",
        "cap": "Today's live minutes are used up. Push to talk still works.",
        "lost": "Lost the connection.",
    ]

    /// Ends the call here. tellEngine: false when the engine already knows (it ended it).
    private func endCall(_ reason: String, tellEngine: Bool) {
        guard phase != .off || ws != nil else { return }
        connectDeadline?.cancel()
        timers.forEach { $0.invalidate() }
        timers = []
        let wasRunning = audio.running
        audio.stop()  // the mic closes here
        engine.narrator(["talking": false])
        ws?.cancel(with: .normalClosure, reason: nil)
        ws = nil
        if tellEngine, let call { engine.send(["cmd": "live", "on": false, "call": call, "reason": reason]) }
        call = nil
        phase = .off
        level = 0
        responding = false
        wantResponse = false
        toolsPending = 0
        hangupAfterReply = nil
        if wasRunning { audio.earcon(reason == "lost" ? .lost : .end) }
        if let text = Self.ended[reason] {
            problem = reason == "lost" ? "Lost the connection. Hold \(settings.hotKeyLabel) to use push to talk." : text
            fix = reason == "lost" || reason == "cap" ? .pushToTalk : .none
        }
    }

    func clearProblem() {
        problem = nil
        fix = .none
    }

    private func fail(_ text: String, _ fix: Fix = .none) {
        problem = text
        self.fix = fix
    }

    // MARK: the WebSocket

    func urlSession(_ s: URLSession, webSocketTask t: URLSessionWebSocketTask, didOpenWithProtocol p: String?) {
        guard t === ws else { return }
        sendJSON(["type": "session.update", "session": sessionConfig])
    }

    private func receive(_ task: URLSessionWebSocketTask) {
        task.receive { [weak self] result in
            DispatchQueue.main.async {
                guard let self, task === self.ws else { return }
                switch result {
                case .success(let msg):
                    var data: Data?
                    switch msg {
                    case .string(let s): data = Data(s.utf8)
                    case .data(let d): data = d
                    @unknown default: break
                    }
                    if let data, let ev = try? JSONSerialization.jsonObject(with: data) as? [String: Any] {
                        self.realtime(ev)
                    }
                    if self.ws === task { self.receive(task) }
                case .failure(let error):
                    self.socketFailed(task, error)
                }
            }
        }
    }

    private func socketFailed(_ task: URLSessionWebSocketTask, _ error: Error) {
        let status = (task.response as? HTTPURLResponse)?.statusCode ?? 0
        if configured {  // it was working: the network went away
            endCall("lost", tellEngine: true)
            say?("Lost the connection. You can still use push to talk.")
            return
        }
        endCall("error", tellEngine: true)
        switch status {
        case 401: fail("OpenAI refused the API key. Check it in Settings > General.", .settings)
        case 403, 404: fail("The live voice model \(model) isn't available to this key right now. Pick the other "
                            + "model in Settings > Live, or use push to talk.", .settings)
        case 429: fail("OpenAI says the account is over its limit or out of credits. Check billing on the OpenAI "
                       + "dashboard. Push to talk may still work.", .pushToTalk)
        case 500...599: fail("OpenAI's live voice service had a problem (\(status)). Try again in a minute, or use "
                             + "push to talk.", .pushToTalk)
        default: fail("Can't reach OpenAI (\(error.localizedDescription)). Check the internet, or use push to talk.",
                      .pushToTalk)
        }
    }

    private func sendJSON(_ obj: [String: Any]) {
        guard let ws, let data = try? JSONSerialization.data(withJSONObject: obj),
              let s = String(data: data, encoding: .utf8) else { return }
        ws.send(.string(s)) { _ in }
    }

    /// Audio thread: append to the input buffer. The server's voice detection decides turns.
    private func sendAudio(_ pcm: Data) {
        socketLock.lock()
        let ws = audioSocket
        socketLock.unlock()
        guard let ws else { return }
        let s = "{\"type\":\"input_audio_buffer.append\",\"audio\":\"\(pcm.base64EncodedString())\"}"
        ws.send(.string(s)) { _ in }
    }

    // MARK: Realtime events

    private func realtime(_ ev: [String: Any]) {
        let type = ev["type"] as? String ?? ""
        switch type {
        case "session.updated":
            if !configured {
                configured = true
                ready()
            }
        case "input_audio_buffer.speech_started":
            // Barge-in: the voice stops at once. The server cancels its reply; we tell it how much
            // was heard. A running task is never touched by this.
            lastActivity = Date()
            engine.narrator(["talking": true])  // the narrator drops what was waiting, for good
            if toolsPending == 0 { wantResponse = false }  // a stale progress line never comes back
            if let cut = audio.interrupt() {
                sendJSON(["type": "conversation.item.truncate", "item_id": cut.item, "content_index": 0,
                          "audio_end_ms": cut.ms])
            }
            refreshPhase()
        case "input_audio_buffer.speech_stopped":
            engine.narrator(["talking": false])
            speechStoppedAt = Date()
            lastActivity = Date()
            if phase != .tap { phase = .thinking }
        case "conversation.item.input_audio_transcription.completed":
            let t = (ev["transcript"] as? String ?? "").trimmingCharacters(in: .whitespacesAndNewlines)
            if !t.isEmpty { add(.you, t) }
            if let u = ev["usage"] as? [String: Any] { usage(["transcription": u]) }
        case "response.created":
            responding = true
            toolsInResponse = false
            saarthiLine = nil
            refreshPhase()
        case "response.output_audio.delta":
            guard let b64 = ev["delta"] as? String, let pcm = Data(base64Encoded: b64) else { return }
            if let t = speechStoppedAt {
                lastLatencyMs = Int(Date().timeIntervalSince(t) * 1000)
                speechStoppedAt = nil
            }
            audio.play(pcm, item: ev["item_id"] as? String ?? "")
            lastActivity = Date()
            if phase != .tap { phase = .speaking }
        case "response.output_audio_transcript.delta":
            appendSaarthi(ev["delta"] as? String ?? "")
        case "response.output_audio_transcript.done":
            if saarthiLine == nil, let t = ev["transcript"] as? String { add(.saarthi, t) }
            saarthiLine = nil
        case "response.function_call_arguments.done":
            toolsInResponse = true
            runTool(name: ev["name"] as? String ?? "", args: ev["arguments"] as? String ?? "{}",
                    callID: ev["call_id"] as? String ?? "")
        case "response.done":
            responding = false
            if let r = ev["response"] as? [String: Any], let u = r["usage"] as? [String: Any] { usage(["usage": u]) }
            if toolsInResponse || toolsPending > 0 {
                wantResponse = true  // answered once every tool has its output
                flushResponse()
            } else if wantResponse {
                flushResponse()
            } else if hangupAfterReply != nil && !audio.playing {
                endCall(hangupAfterReply!, tellEngine: true)
                return
            }
            refreshPhase()
        case "error":
            let err = ev["error"] as? [String: Any] ?? [:]
            let code = err["code"] as? String ?? ""
            let msg = err["message"] as? String ?? "error"
            if code == "response_cancel_not_active" || code == "conversation_already_has_active_response" { return }
            if !configured {
                endCall("error", tellEngine: true)
                if code.contains("model") {
                    fail("The live voice model \(model) isn't available: \(msg) Pick the other model in Settings > Live.",
                         .settings)
                } else if code.contains("api_key") || code.contains("auth") {
                    fail("OpenAI refused the API key: \(msg)", .settings)
                } else {
                    fail("Live didn't start: \(msg)", .pushToTalk)
                }
            } else {
                add(.note, "OpenAI: \(msg)")
            }
        default:
            break
        }
    }

    private func drained() {
        guard active else { return }
        lastActivity = Date()
        if let reason = hangupAfterReply, !responding {
            endCall(reason, tellEngine: true)
            return
        }
        refreshPhase()
    }

    /// Ask for one reply, after every tool has its output and no reply is in progress.
    private func askForReply() {
        wantResponse = true
        flushResponse()
    }

    private func flushResponse() {
        guard wantResponse, !responding, toolsPending == 0 else { return }
        wantResponse = false
        responding = true
        sendJSON(["type": "response.create"])
    }

    // MARK: tools -> bridge commands

    private func runTool(name: String, args raw: String, callID: String) {
        let args = (try? JSONSerialization.jsonObject(with: Data(raw.utf8)) as? [String: Any]) ?? [:]
        var cmd: [String: Any]
        switch name {
        case "run_task":
            let task = args["task"] as? String ?? ""
            cmd = ["cmd": "run", "via": "live", "task": task, "when": args["when"] as? String ?? "now",
                   "auto": settings.autoApprove, "dry_run": false, "review": settings.review,
                   "trust": settings.autoApprove && settings.allowRisky,
                   "max_steps": settings.maxSteps, "screen_steps": settings.screenSteps,
                   "model": settings.model, "effort": settings.effort]
        case "stop_task":
            cmd = ["cmd": "stop"]
        case "answer_approval":
            cmd = ["cmd": "answer", "pending": args["id"] as? String ?? "", "approved": args["approved"] as? Bool ?? false,
                   "reason": args["reason"] as? String ?? "", "via": "voice"]
        case "status":
            cmd = ["cmd": "status"]
        default:
            return output(callID, ["ok": false, "error": "unknown tool \(name)"])
        }
        toolsPending += 1
        lastActivity = Date()
        let send = { [weak self] in
            guard let self else { return }
            self.engine.request(cmd) { [weak self] result in
                guard let self else { return }
                if name == "run_task", result["ok"] as? Bool == true, let t = args["task"] as? String {
                    self.add(.note, (result["queued"] as? Bool == true ? "Next: " : "Task: ") + t)
                }
                self.output(callID, result)
                self.toolsPending = max(0, self.toolsPending - 1)
                self.flushResponse()
            }
        }
        if name == "run_task" && !engine.running {
            // Let the app the person was using have focus back before the planner looks at it.
            beforeTask?()
            DispatchQueue.main.asyncAfter(deadline: .now() + 0.25, execute: send)
        } else {
            send()
        }
    }

    private func output(_ callID: String, _ result: [String: Any]) {
        let json = (try? JSONSerialization.data(withJSONObject: result)).flatMap { String(data: $0, encoding: .utf8) } ?? "{}"
        sendJSON(["type": "conversation.item.create",
                  "item": ["type": "function_call_output", "call_id": callID, "output": json]])
    }

    // MARK: engine events

    private func engineEvent(_ ev: [String: Any]) {
        guard active, let call else { return }
        let type = ev["type"] as? String ?? ""
        let evCall = ev["call"] as? String
        if type == "live" {
            let on = ev["on"] as? Bool ?? false
            if on && evCall != call {
                endCall("moved", tellEngine: false)  // started on the phone: one voice at a time
            } else if !on && evCall == call {
                let reason = ev["reason"] as? String ?? "hangup"
                endCall(reason == "moved" ? "moved" : reason, tellEngine: false)
            }
            return
        }
        guard type == "live_note", evCall == call, configured, let text = ev["text"] as? String else { return }
        sendJSON(["type": "conversation.item.create",
                  "item": ["type": "message", "role": "system", "content": [["type": "input_text", "text": text]]]])
        if let h = ev["hangup"] as? String { hangupAfterReply = h }
        if ev["respond"] as? Bool == true { askForReply() }
        if text.contains("RISKY") { audio.earcon(.tap) }
        lastActivity = Date()
        DispatchQueue.main.asyncAfter(deadline: .now() + 0.05) { self.refreshPhase() }
    }

    /// The engine stopped mid-call: nothing can be done, so say so and hang up.
    private func engineStopped() {
        guard active else { return }
        guard configured else {
            endCall("error", tellEngine: false)
            return fail("Saarthi's engine stopped.", .restartEngine)
        }
        sendJSON(["type": "conversation.item.create",
                  "item": ["type": "message", "role": "system", "content": [["type": "input_text", "text":
                    "[engine] Saarthi's engine stopped. Say in one sentence that you have to hang up and that they "
                    + "can restart Saarthi from the menu bar. Don't claim anything was done."]]]])
        hangupAfterReply = "engine"
        askForReply()
        problem = "Saarthi's engine stopped during the call."
        fix = .restartEngine
        DispatchQueue.main.asyncAfter(deadline: .now() + 12) { [weak self] in
            if self?.hangupAfterReply == "engine" { self?.endCall("engine", tellEngine: false) }
        }
    }

    // MARK: time: silence, heartbeat, cost

    private func tick() {
        guard active, configured else { return }
        callMinutes = Date().timeIntervalSince(started) / 60
        let busy = engine.running || audio.playing || responding || toolsPending > 0 || !engine.pending.isEmpty
        if busy { lastActivity = Date() }
        if Date().timeIntervalSince(lastActivity) > Double(LiveController.silenceSecs) {
            endCall("silence", tellEngine: true)
        }
        refreshPhase()
    }

    static let silenceSecs = 60

    private func heartbeat() { usage([:]) }

    private func usage(_ extra: [String: Any]) {
        guard let call else { return }
        var cmd: [String: Any] = ["cmd": "live_usage", "call": call]
        cmd.merge(extra) { a, _ in a }
        engine.request(cmd) { [weak self] r in
            guard let self, self.call == call else { return }
            if r["ended"] as? Bool == true { return self.endCall("moved", tellEngine: false) }
            self.updateTotals(r, todayOnly: false)
        }
    }

    private func updateTotals(_ r: [String: Any], todayOnly: Bool) {
        func num(_ k: String) -> Double? { (r[k] as? NSNumber)?.doubleValue }
        if todayOnly {
            todayMinutes = num("minutes") ?? todayMinutes
            todayCost = num("cost") ?? todayCost
            callMinutes = 0
            callCost = 0
            return
        }
        callMinutes = num("call_minutes") ?? callMinutes
        callCost = num("call_cost") ?? callCost
        todayMinutes = num("today_minutes") ?? todayMinutes
        todayCost = num("today_cost") ?? todayCost
        capMinutes = num("cap_minutes") ?? capMinutes
    }

    // MARK: what the pill and the popover show

    private func refreshPhase() {
        guard active else { return }
        guard configured else { phase = .connecting; return }
        if engine.pending.contains(where: { !$0.risk.isEmpty }) {
            phase = .tap
        } else if audio.playing {
            phase = .speaking
        } else if responding || toolsPending > 0 {
            phase = .thinking
        } else if engine.running {
            phase = .working
        } else {
            phase = .listening
        }
    }

    private func add(_ who: Line.Who, _ text: String) {
        lines.append(Line(who: who, text: text))
        if lines.count > 80 { lines.removeFirst(lines.count - 80) }
    }

    private func appendSaarthi(_ delta: String) {
        guard !delta.isEmpty else { return }
        if let id = saarthiLine, let i = lines.firstIndex(where: { $0.id == id }) {
            lines[i].text += delta
        } else {
            add(.saarthi, delta)
            saarthiLine = lines.last?.id
        }
    }

    var phaseText: String {
        switch phase {
        case .off: return "Off"
        case .connecting: return "Connecting…"
        case .listening: return muted ? "Mic muted" : "Listening"
        case .thinking: return "Thinking…"
        case .working: return "Working on the task"
        case .speaking: return "Speaking"
        case .tap: return "Waiting for your tap"
        }
    }

    var mascot: MascotState {
        switch phase {
        case .off: return .idle
        case .connecting, .thinking: return .thinking
        case .listening: return muted ? .idle : .listening
        case .working: return .working
        case .speaking: return .done
        case .tap: return .paused
        }
    }

    /// "This call 2.3 min, $0.05 · today 6.1 of 30 min, $0.14"
    var costLine: String {
        func usd(_ v: Double) -> String { v < 0.1 ? String(format: "$%.3f", v) : String(format: "$%.2f", v) }
        return String(format: "This call %.1f min, %@ · today %.1f of %.0f min, %@", callMinutes, usd(callCost),
                      todayMinutes, capMinutes, usd(todayCost))
    }
}
