import AVFoundation
import AppKit
import Speech

/// Microphone permission. The app records; the engine never touches the mic.
enum Mic {
    static var status: AVAuthorizationStatus { AVCaptureDevice.authorizationStatus(for: .audio) }
    static var granted: Bool { status == .authorized }
    static let pane = "x-apple.systempreferences:com.apple.preference.security?Privacy_Microphone"

    /// Asks once (macOS shows its dialog); after a "Don't Allow" only System Settings can change it.
    static func request(_ done: @escaping (Bool) -> Void = { _ in }) {
        if status == .notDetermined {
            AVCaptureDevice.requestAccess(for: .audio) { ok in DispatchQueue.main.async { done(ok) } }
        } else {
            Permissions.open(pane)
            done(granted)
        }
    }
}

/// Speech Recognition permission, only for Apple's on-device recognizer.
enum SpeechAuth {
    static var status: SFSpeechRecognizerAuthorizationStatus { SFSpeechRecognizer.authorizationStatus() }
    static var granted: Bool { status == .authorized }
    static let pane = "x-apple.systempreferences:com.apple.preference.security?Privacy_SpeechRecognition"

    static func request(_ done: @escaping (Bool) -> Void = { _ in }) {
        if status == .notDetermined {
            SFSpeechRecognizer.requestAuthorization { s in DispatchQueue.main.async { done(s == .authorized) } }
        } else {
            Permissions.open(pane)
            done(granted)
        }
    }

    static func onDevice(_ locale: String) -> Bool {
        SFSpeechRecognizer(locale: Locale(identifier: locale))?.supportsOnDeviceRecognition ?? false
    }
}

/// Records the default input to a 16 kHz mono WAV (what speech models want; ~32 KB a second),
/// and hands every buffer to `onBuffer` (Apple's recognizer listens to the same audio).
final class Recorder {
    private let engine = AVAudioEngine()
    private var file: AVAudioFile?
    private var frames: AVAudioFramePosition = 0
    private var url: URL?
    private let lock = NSLock()
    var onBuffer: ((AVAudioPCMBuffer) -> Void)?

    static let rate = 16_000.0

    func start() throws {
        let input = engine.inputNode
        let inFormat = input.outputFormat(forBus: 0)
        guard inFormat.channelCount > 0, inFormat.sampleRate > 0 else {
            throw NSError(domain: "Saarthi", code: 1, userInfo: [NSLocalizedDescriptionKey: "No microphone found."])
        }
        guard let outFormat = AVAudioFormat(commonFormat: .pcmFormatFloat32, sampleRate: Self.rate, channels: 1,
                                            interleaved: false),
              let converter = AVAudioConverter(from: inFormat, to: outFormat) else {
            throw NSError(domain: "Saarthi", code: 2, userInfo: [NSLocalizedDescriptionKey: "Can't convert the microphone's audio."])
        }
        let u = FileManager.default.temporaryDirectory.appendingPathComponent("saarthi-\(UUID().uuidString).wav")
        let settings: [String: Any] = [AVFormatIDKey: kAudioFormatLinearPCM, AVSampleRateKey: Self.rate,
                                       AVNumberOfChannelsKey: 1, AVLinearPCMBitDepthKey: 16,
                                       AVLinearPCMIsFloatKey: false, AVLinearPCMIsBigEndianKey: false]
        let f = try AVAudioFile(forWriting: u, settings: settings, commonFormat: .pcmFormatFloat32, interleaved: false)
        lock.lock(); file = f; url = u; frames = 0; lock.unlock()

        let ratio = Self.rate / inFormat.sampleRate
        input.installTap(onBus: 0, bufferSize: 4096, format: inFormat) { [weak self] buf, _ in
            guard let self else { return }
            self.onBuffer?(buf)
            let cap = AVAudioFrameCount(Double(buf.frameLength) * ratio) + 64
            guard let out = AVAudioPCMBuffer(pcmFormat: outFormat, frameCapacity: cap) else { return }
            var fed = false
            var err: NSError?
            converter.convert(to: out, error: &err) { _, status in
                if fed { status.pointee = .noDataNow; return nil }
                fed = true
                status.pointee = .haveData
                return buf
            }
            guard err == nil, out.frameLength > 0 else { return }
            self.lock.lock()
            defer { self.lock.unlock() }
            guard let file = self.file else { return }
            do {
                try file.write(from: out)
                self.frames += AVAudioFramePosition(out.frameLength)
            } catch {}
        }
        engine.prepare()
        do {
            try engine.start()
        } catch {
            input.removeTap(onBus: 0)
            discard()
            throw error
        }
    }

    /// Stops and closes the file. Returns (file, seconds), or nil when nothing was recorded.
    func stop() -> (URL, Double)? {
        engine.stop()
        engine.inputNode.removeTap(onBus: 0)
        lock.lock()
        defer { lock.unlock() }
        let result = url.map { ($0, Double(frames) / Self.rate) }
        file = nil  // closes it
        url = nil
        return result
    }

    func discard() {
        if let (u, _) = stop() { try? FileManager.default.removeItem(at: u) }
    }
}

/// Apple's recognizer, on this Mac only (requiresOnDeviceRecognition): free and private, but
/// one language at a time and weaker on Hinglish than OpenAI's model.
final class AppleTranscriber {
    private var task: SFSpeechRecognitionTask?
    private var request: SFSpeechAudioBufferRecognitionRequest?
    private var latest = ""
    private var finished: ((String) -> Void)?
    var onPartial: ((String) -> Void)?

    /// Returns nil, or why it can't start.
    func start(locale: String, words: [String]) -> String? {
        guard let rec = SFSpeechRecognizer(locale: Locale(identifier: locale)), rec.isAvailable else {
            return "Apple's speech recognizer isn't available for \(locale)."
        }
        guard rec.supportsOnDeviceRecognition else {
            return "On-device recognition for \(locale) isn't installed. Turn on Dictation for that language in "
                + "System Settings > Keyboard, or switch to OpenAI in Settings > Voice."
        }
        let req = SFSpeechAudioBufferRecognitionRequest()
        req.requiresOnDeviceRecognition = true
        req.shouldReportPartialResults = true
        req.contextualStrings = Array(words.prefix(100))
        req.addsPunctuation = true
        request = req
        latest = ""
        task = rec.recognitionTask(with: req) { [weak self] result, error in
            DispatchQueue.main.async {
                guard let self else { return }
                if let r = result {
                    self.latest = r.bestTranscription.formattedString
                    self.onPartial?(self.latest)
                    if r.isFinal { self.complete() }
                } else if error != nil {
                    self.complete()  // "no speech" and friends: whatever was heard so far
                }
            }
        }
        return nil
    }

    func append(_ buf: AVAudioPCMBuffer) { request?.append(buf) }

    func finish(_ done: @escaping (String) -> Void) {
        finished = done
        request?.endAudio()
        DispatchQueue.main.asyncAfter(deadline: .now() + 3) { [weak self] in self?.complete() }
    }

    func cancel() {
        task?.cancel()
        task = nil
        request = nil
        finished = nil
    }

    private func complete() {
        guard let done = finished else { return }
        finished = nil
        task?.cancel()
        task = nil
        request = nil
        done(latest)
    }
}

/// Push to talk, the task field, and spoken replies.
///
/// - Hold the shortcut (or the mic button) to talk; release to send.
/// - The engine decides what was meant (saarthi/voice.py): a task is shown in the field for a few
///   seconds, then runs unless cancelled or edited; "stop" stops; "yes"/"no" answers a SAFE approval.
///   Risky approvals refuse a spoken answer in the engine itself: they need a click.
/// - Speaks only short things: answers, approval questions, errors, sometimes the result (SpeechPolicy).
///   Never the log. Stops when a task starts, Stop is pressed, or the person starts talking.
final class VoiceController: NSObject, ObservableObject, AVSpeechSynthesizerDelegate, AVAudioPlayerDelegate {
    enum Phase { case idle, listening, transcribing }

    @Published private(set) var phase: Phase = .idle
    @Published var draft = ""                 // the task field
    @Published var dryRun = false
    @Published private(set) var countdownEnds: Date?
    @Published private(set) var feedback: String?   // what happened to the last utterance, briefly
    @Published private(set) var speaking = false

    /// Run a task the same way the Run button does (hand focus back, then run). Set by the app delegate.
    var runTask: ((_ text: String, _ dryRun: Bool, _ via: String) -> Void)?
    /// A live call is on: it does the talking and listening, so push to talk and these spoken replies stay quiet.
    var isLive: () -> Bool = { false }

    private let settings: AppSettings
    private let engine: Engine
    private let recorder = Recorder()
    private var apple: AppleTranscriber?
    private let synth = AVSpeechSynthesizer()
    private var heardDraft: String?
    private var countdownTimer: Timer?
    private var feedbackClear: DispatchWorkItem?
    private var nextID = 0
    private var files: [String: URL] = [:]
    private var listenStarted = Date()
    private var waiting: String?   // the one line waiting for the current one to finish (never more)
    private var waitingPause = false   // the waiting line is a follow-up: a short pause before it
    private var pauseToken = 0         // a pause in progress (0: none); Stop makes it stale
    private var armAfterSpeech = false // a spoken offer from a voice task: listen for "yes" once it's said
    // Listening without the shortcut after an offer: about 5 s for a "yes" (or the next task).
    private var armed = false
    private var armedHeard = false     // speech was heard in the armed window
    private var armedLastLoud = Date()
    private var armedTimer: Timer?
    static let armedSeconds = 5.0
    private var player: AVAudioPlayer?   // a line in the OpenAI voice
    private var fetching = 0             // the OpenAI line being made (0: none); a newer number makes it stale
    private var lineID = 0
    /// Something is being said, or about to be (the OpenAI audio is on its way).
    private var busy: Bool { synth.isSpeaking || player?.isPlaying == true || fetching != 0 || pauseToken != 0 }

    init(settings: AppSettings, engine: Engine) {
        self.settings = settings
        self.engine = engine
        super.init()
        synth.delegate = self
        engine.onHeard = { [weak self] ev in self?.heard(ev) }
        engine.onSpeak = { [weak self] text in self?.speakImportant(text) }
        engine.onTaskStart = { [weak self] in self?.stopSpeaking(); self?.cancelArmed() }
        engine.onStopRequested = { [weak self] in self?.stopSpeaking() }
        engine.onSay = { [weak self] ev in self?.say(ev) }
        engine.onSayClear = { [weak self] in self?.stopSpeaking() }
    }

    /// The names to keep exact, as a list (Settings > Voice).
    var words: [String] {
        settings.voiceWords.split(whereSeparator: { $0 == "," || $0 == "\n" })
            .map { $0.trimmingCharacters(in: .whitespaces) }.filter { !$0.isEmpty }
    }

    // MARK: listening

    /// armed: started by itself after a spoken offer, not by the shortcut. Then it never shows
    /// permission hints, stops on its own after a short silence, and sends nothing if no one spoke.
    func startListening(armed auto: Bool = false) {
        guard phase == .idle else { return }
        if auto && (isLive() || !Mic.granted || engine.running) { return }
        if isLive() {
            show("You're live: just talk.")
            return
        }
        stopSpeaking()  // don't record our own voice
        cancelCountdown()
        // Without these keys in Info.plist macOS kills the app on first mic use (e.g. a `swift build` binary).
        guard Bundle.main.object(forInfoDictionaryKey: "NSMicrophoneUsageDescription") != nil else {
            show("Voice needs the built app (scripts/build_app.sh): this copy has no microphone permission text.")
            return
        }
        switch Mic.status {
        case .authorized: break
        case .notDetermined:
            Mic.request { [weak self] ok in self?.show(ok ? "Microphone allowed. Hold again to talk." : "Microphone not allowed.") }
            return
        default:
            show("The microphone is off for Saarthi: System Settings > Privacy & Security > Microphone.")
            return
        }
        recorder.onBuffer = nil
        apple = nil
        if settings.sttEngine == "apple" {
            guard Bundle.main.object(forInfoDictionaryKey: "NSSpeechRecognitionUsageDescription") != nil else {
                show("Apple speech recognition needs the built app (scripts/build_app.sh).")
                return
            }
            switch SpeechAuth.status {
            case .authorized: break
            case .notDetermined:
                SpeechAuth.request { [weak self] ok in self?.show(ok ? "Speech recognition allowed. Hold again to talk." : "Speech recognition not allowed.") }
                return
            default:
                show("Speech Recognition is off for Saarthi: System Settings > Privacy & Security > Speech Recognition.")
                return
            }
            let a = AppleTranscriber()
            if let err = a.start(locale: settings.appleLocale, words: words) {
                show(err)
                return
            }
            a.onPartial = { [weak self] text in
                guard let self, self.phase != .idle, !self.engine.running else { return }
                self.draft = text
                self.heardDraft = text
            }
            apple = a
            recorder.onBuffer = { [weak a] buf in a?.append(buf) }
        }
        do {
            try recorder.start()
        } catch {
            apple?.cancel()
            apple = nil
            show("Couldn't start the microphone: \(error.localizedDescription)")
            return
        }
        listenStarted = Date()
        feedback = nil
        phase = .listening
        engine.narrator(["talking": true])  // nothing is said while the mic is open
        if auto { watchArmed() }
    }

    /// The armed window: give up quietly if nobody spoke within `armedSeconds` (no recording is
    /// sent, so it costs nothing); after speech, stop at the first pause of about a second.
    private func watchArmed() {
        armed = true
        armedHeard = false
        armedLastLoud = Date()
        let feed = recorder.onBuffer
        recorder.onBuffer = { [weak self] buf in
            feed?(buf)
            guard let ch = buf.floatChannelData?[0], buf.frameLength > 0 else { return }
            var sum: Float = 0
            for i in 0..<Int(buf.frameLength) { sum += ch[i] * ch[i] }
            let loud = (sum / Float(buf.frameLength)).squareRoot() > 0.02
            if loud { DispatchQueue.main.async { self?.armedHeard = true; self?.armedLastLoud = Date() } }
        }
        show("Listening… say “yes”, or what's next.")
        armedTimer?.invalidate()
        armedTimer = Timer.scheduledTimer(withTimeInterval: 0.1, repeats: true) { [weak self] _ in
            guard let self, self.armed, self.phase == .listening else { return }
            let now = Date()
            if !self.armedHeard && now.timeIntervalSince(self.listenStarted) > Self.armedSeconds {
                self.cancelArmed()
            } else if self.armedHeard && (now.timeIntervalSince(self.armedLastLoud) > 0.9
                                          || now.timeIntervalSince(self.listenStarted) > 12) {
                self.endArmed()
                self.stopListening()
            }
        }
    }

    private func endArmed() {
        armed = false
        armedTimer?.invalidate()
        armedTimer = nil
    }

    /// Stop an armed window without sending anything.
    func cancelArmed() {
        guard armed else { return }
        endArmed()
        guard phase == .listening else { return }
        engine.narrator(["talking": false])
        recorder.discard()
        apple?.cancel()
        apple = nil
        phase = .idle
        feedback = nil
    }

    func stopListening() {
        guard phase == .listening else { return }
        endArmed()  // the shortcut released during an armed window: send what was said
        engine.narrator(["talking": false])
        let rec = recorder.stop()
        let secs = rec?.1 ?? Date().timeIntervalSince(listenStarted)
        if secs < 0.4 {
            if let u = rec?.0 { try? FileManager.default.removeItem(at: u) }
            apple?.cancel()
            apple = nil
            phase = .idle
            show("Too short: hold the shortcut while you speak.")
            return
        }
        phase = .transcribing
        nextID += 1
        let id = "v\(nextID)"
        if let a = apple {
            if let u = rec?.0 { try? FileManager.default.removeItem(at: u) }  // the text is all we need
            a.finish { [weak self] text in
                self?.apple = nil
                self?.engine.voice(id: id, text: text)
            }
        } else if let (url, s) = rec {
            files[id] = url
            engine.voice(id: id, path: url.path, seconds: s)
        } else {
            phase = .idle
        }
    }

    // MARK: what the engine heard

    private func heard(_ ev: [String: Any]) {
        let id = ev["id"] as? String ?? ""
        if let u = files.removeValue(forKey: id) { try? FileManager.default.removeItem(at: u) }
        phase = .idle
        let action = ev["action"] as? String ?? ""
        let text = ev["text"] as? String ?? ""
        let detail = ev["detail"] as? String ?? ""
        if action == "task" {
            draft = text
            heardDraft = text
            startCountdown()
            return
        }
        show(text.isEmpty ? detail : "“\(text)”: \(detail)")
        let spoken = ev["spoken"] as? String ?? ""
        speakImportant(spoken.isEmpty ? detail : spoken)
    }

    /// The engine never answered (it restarted): don't stay in "Transcribing…" for ever.
    func engineRestarted() {
        if phase == .transcribing { phase = .idle }
        for (_, u) in files { try? FileManager.default.removeItem(at: u) }
        files.removeAll()
    }

    // MARK: the countdown before a heard task runs

    private func startCountdown() {
        cancelCountdown()
        let delay = max(1, settings.voiceRunDelay)
        countdownEnds = Date().addingTimeInterval(delay)
        countdownTimer = Timer.scheduledTimer(withTimeInterval: delay, repeats: false) { [weak self] _ in self?.runNow() }
    }

    func cancelCountdown() {
        countdownTimer?.invalidate()
        countdownTimer = nil
        countdownEnds = nil
    }

    /// The person typed in the field: it's their task now, don't run it on a timer.
    func draftEdited() {
        if countdownEnds != nil && draft != heardDraft { cancelCountdown() }
    }

    func runNow() {
        cancelCountdown()
        submit()
    }

    /// The Run button, Return, and the end of a countdown all come here.
    func submit() {
        let t = draft.trimmingCharacters(in: .whitespacesAndNewlines)
        guard !t.isEmpty, !engine.running else { return }
        let spoken = heardDraft?.trimmingCharacters(in: .whitespacesAndNewlines) == t
        cancelCountdown()
        draft = ""
        heardDraft = nil
        runTask?(t, dryRun, spoken ? "voice" : "typed")
    }

    // MARK: speaking

    private func speakImportant(_ text: String) {
        if SpeechPolicy.important(mode: settings.speakMode) && !isLive() { speak(text) }
    }

    /// A line from the narrator (saarthi/narrator.py): it already chose what and when (the gap,
    /// the talk level, nobody talking, no other app on the mic). Said only on the device the task
    /// came from; in a live call the voice model says it. One line at a time: a newer line replaces
    /// one that's still waiting, so nothing stale piles up.
    private func say(_ ev: [String: Any]) {
        guard !isLive() else { return }
        let via = ev["via"] as? String ?? "typed"
        guard !via.hasPrefix("phone") else { return }  // the phone says those
        let kind = ev["kind"] as? String ?? ""
        let text = (ev["text"] as? String ?? "").trimmingCharacters(in: .whitespacesAndNewlines)
        if kind == "ack" { Self.chime() }
        // The one rule (SpeechPolicy): a line that isn't important, like the result of a visible task
        // typed here, is the chime plus the screen, unless set to speak after every task.
        let quietResult = ev["important"] as? Bool == false && settings.speakMode != "always"
        if kind == "final" && quietResult { Self.chime() }
        guard settings.speakMode != "never", !text.isEmpty else { return }
        if (kind == "final" || kind == "followup") && quietResult { return }
        if kind == "approval" || kind == "final" { waiting = nil; waitingPause = false; armAfterSpeech = false }
        if kind == "followup" {
            // An offer to a spoken task: once it's said, listen a few seconds for "yes".
            armAfterSpeech = ev["offer"] as? Bool == true && via == "voice" && settings.holdToTalk == true
                && !settings.voiceMuted
            if busy { waiting = text; waitingPause = true } else { pauseThenSpeak(text) }
            return
        }
        if busy { waiting = text; waitingPause = false } else { speak(text) }
    }

    /// A follow-up comes after a short pause, so it doesn't run into the result.
    private func pauseThenSpeak(_ text: String) {
        pauseToken += 1
        let token = pauseToken
        DispatchQueue.main.asyncAfter(deadline: .now() + 0.6) { [weak self] in
            guard let self, self.pauseToken == token else { return }  // stopped meanwhile
            self.pauseToken = 0
            self.speak(text)
        }
    }

    /// The acknowledgement: a short, quiet chime (the narrator skips it while another app has the mic).
    static func chime() {
        guard let s = NSSound(named: "Tink") else { return }
        s.volume = 0.35
        s.play()
    }

    /// Says a short text. `asked`: the person pressed a Speak button, which works even when
    /// spoken replies are muted.
    func speak(_ text: String, asked: Bool = false) {
        let t = text.trimmingCharacters(in: .whitespacesAndNewlines)
        guard asked || !settings.voiceMuted, !t.isEmpty, phase != .listening else { return }
        if asked { stopSpeaking() }
        if settings.speechVoice == "openai" && engine.hasKey && engine.state == .ready {
            speakOpenAI(t)
        } else {
            speakOnMac(t)
        }
    }

    /// Always the Mac's own voice: for when the network is what failed.
    func speakOffline(_ text: String) {
        stopSpeaking()
        speakOnMac(text)
    }

    private func speakOnMac(_ t: String) {
        let u = AVSpeechUtterance(string: t)
        u.voice = Self.voice(for: t)
        synth.speak(u)
    }

    /// The engine makes the audio (the key stays there); it plays here. A line that comes back
    /// after Stop, a new task or the person talking is thrown away. On any error: the Mac's voice.
    private func speakOpenAI(_ t: String) {
        lineID += 1
        let id = lineID
        fetching = id
        speaking = true
        engine.request(["cmd": "tts", "text": t, "voice": settings.liveVoice], timeout: 15) { [weak self] r in
            guard let self, self.fetching == id else { return }  // stale: stopped meanwhile
            self.fetching = 0
            guard self.phase != .listening else { self.speaking = false; return }
            if r["ok"] as? Bool == true, let b64 = r["wav"] as? String, let data = Data(base64Encoded: b64),
               let p = try? AVAudioPlayer(data: data) {
                p.delegate = self
                self.player = p
                p.play()
            } else {
                self.speakOnMac(t)
            }
        }
    }

    func audioPlayerDidFinishPlaying(_ p: AVAudioPlayer, successfully ok: Bool) {
        DispatchQueue.main.async {
            guard p === self.player else { return }
            self.player = nil
            self.speaking = self.synth.isSpeaking
            self.next()
        }
    }

    /// The line that waited for the one just said; after the last one, the armed mic for an offer.
    private func next() {
        guard !busy else { return }
        if let line = waiting {
            let pause = waitingPause
            waiting = nil
            waitingPause = false
            if pause { pauseThenSpeak(line) } else { speak(line) }
            return
        }
        if armAfterSpeech {
            armAfterSpeech = false
            DispatchQueue.main.asyncAfter(deadline: .now() + 0.2) { [weak self] in self?.startListening(armed: true) }
        }
    }

    func stopSpeaking() {
        waiting = nil
        waitingPause = false
        pauseToken = 0
        armAfterSpeech = false
        fetching = 0
        player?.stop()
        player = nil
        synth.stopSpeaking(at: .immediate)
        speaking = false
    }

    /// An Indian English voice (Hindi for Devanagari text) when this Mac has one, the best quality first.
    static func voice(for text: String) -> AVSpeechSynthesisVoice? {
        let hindi = text.unicodeScalars.contains { (0x0900...0x097F).contains($0.value) }
        let lang = hindi ? "hi-IN" : "en-IN"
        let all = AVSpeechSynthesisVoice.speechVoices().filter { $0.language == lang }
        return all.max(by: { $0.quality.rawValue < $1.quality.rawValue })
            ?? AVSpeechSynthesisVoice(language: lang) ?? AVSpeechSynthesisVoice(language: "en-GB")
    }

    func speechSynthesizer(_ s: AVSpeechSynthesizer, didStart u: AVSpeechUtterance) {
        DispatchQueue.main.async { self.speaking = true }
    }
    func speechSynthesizer(_ s: AVSpeechSynthesizer, didFinish u: AVSpeechUtterance) {
        DispatchQueue.main.async {
            self.speaking = self.busy
            self.next()
        }
    }
    func speechSynthesizer(_ s: AVSpeechSynthesizer, didCancel u: AVSpeechUtterance) {
        DispatchQueue.main.async { self.speaking = false }
    }

    private func show(_ text: String) {
        feedback = text
        feedbackClear?.cancel()
        let w = DispatchWorkItem { [weak self] in self?.feedback = nil }
        feedbackClear = w
        DispatchQueue.main.asyncAfter(deadline: .now() + 8, execute: w)
    }
}
