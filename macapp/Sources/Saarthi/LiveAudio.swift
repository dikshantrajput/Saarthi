import AVFoundation

/// The microphone and the speaker for a live call, in one AVAudioEngine with Apple's voice
/// processing on: echo cancellation, so Saarthi never hears itself through the speakers.
///
/// - In: the default input, downmixed and resampled to 24 kHz 16-bit mono PCM (what the Realtime
///   API takes), handed to `onChunk` on the audio thread. Nothing is written anywhere.
/// - Out: 24 kHz 16-bit mono PCM from the model, queued on a player node. Played time is
///   counted per conversation item, so a barge-in can tell the server how much was heard.
/// - Earcons: short tones on a second player, so the system volume applies to them too.
final class LiveAudio {
    static let rate = 24_000.0

    private let engine = AVAudioEngine()
    private let player = AVAudioPlayerNode()
    private let fx = AVAudioPlayerNode()
    private let floatFormat = AVAudioFormat(commonFormat: .pcmFormatFloat32, sampleRate: LiveAudio.rate,
                                            channels: 1, interleaved: false)!
    private let pcmFormat = AVAudioFormat(commonFormat: .pcmFormatInt16, sampleRate: LiveAudio.rate,
                                          channels: 1, interleaved: true)!
    private let lock = NSLock()

    /// 24 kHz PCM16 mono from the mic (audio thread). Not called while muted.
    var onChunk: ((Data) -> Void)?
    /// Everything queued has been played (main thread).
    var onDrained: (() -> Void)?

    private(set) var running = false
    private var _muted = false
    var muted: Bool {
        get { lock.lock(); defer { lock.unlock() }; return _muted }
        set { lock.lock(); _muted = newValue; lock.unlock() }
    }

    // levels for the waveform, 0...1
    private var _micLevel: Float = 0
    private var _outLevel: Float = 0
    var micLevel: Float { lock.lock(); defer { lock.unlock() }; return _muted ? 0 : _micLevel }
    var outLevel: Float { lock.lock(); defer { lock.unlock() }; return _outLevel }

    // playback accounting (under lock)
    private var generation = 0
    private var pending = 0
    private var currentItem: String?
    private var playedFrames: [String: Int] = [:]

    func start() throws {
        let input = engine.inputNode
        // Echo cancellation and noise suppression on the mic; the output node joins in.
        try input.setVoiceProcessingEnabled(true)
        if #available(macOS 14.0, *) {
            // Voice processing turns other apps' audio down; keep that to a minimum.
            input.voiceProcessingOtherAudioDuckingConfiguration =
                AVAudioVoiceProcessingOtherAudioDuckingConfiguration(enableAdvancedDucking: false, duckingLevel: .min)
        }
        engine.attach(player)
        engine.attach(fx)
        engine.connect(player, to: engine.mainMixerNode, format: floatFormat)
        engine.connect(fx, to: engine.mainMixerNode, format: floatFormat)

        let inFormat = input.outputFormat(forBus: 0)
        guard inFormat.channelCount > 0, inFormat.sampleRate > 0 else {
            throw NSError(domain: "Saarthi", code: 1, userInfo: [NSLocalizedDescriptionKey: "No microphone found."])
        }
        guard let converter = AVAudioConverter(from: inFormat, to: pcmFormat) else {
            throw NSError(domain: "Saarthi", code: 2,
                          userInfo: [NSLocalizedDescriptionKey: "Can't convert the microphone's audio."])
        }
        converter.downmix = true  // voice processing can hand over several channels
        let ratio = Self.rate / inFormat.sampleRate
        input.installTap(onBus: 0, bufferSize: 2048, format: inFormat) { [weak self] buf, _ in
            guard let self else { return }
            let level = Self.rms(buf)
            self.lock.lock()
            self._micLevel = level
            let muted = self._muted
            self.lock.unlock()
            if muted { return }
            let cap = AVAudioFrameCount(Double(buf.frameLength) * ratio) + 64
            guard let out = AVAudioPCMBuffer(pcmFormat: self.pcmFormat, frameCapacity: cap) else { return }
            var fed = false
            var err: NSError?
            converter.convert(to: out, error: &err) { _, status in
                if fed { status.pointee = .noDataNow; return nil }
                fed = true
                status.pointee = .haveData
                return buf
            }
            guard err == nil, out.frameLength > 0, let p = out.int16ChannelData else { return }
            self.onChunk?(Data(bytes: p[0], count: Int(out.frameLength) * 2))
        }
        engine.prepare()
        do {
            try engine.start()
        } catch {
            input.removeTap(onBus: 0)
            throw error
        }
        player.play()
        fx.play()
        running = true
    }

    /// Stops everything: the mic is closed when this returns.
    func stop() {
        guard running else { return }
        running = false
        engine.inputNode.removeTap(onBus: 0)
        player.stop()
        fx.stop()
        engine.stop()
        try? engine.inputNode.setVoiceProcessingEnabled(false)
        lock.lock()
        generation += 1
        pending = 0
        currentItem = nil
        playedFrames = [:]
        _micLevel = 0
        _outLevel = 0
        lock.unlock()
    }

    // MARK: the model's voice

    /// Queue PCM16 (24 kHz mono) from response.output_audio.delta.
    func play(_ pcm: Data, item: String) {
        guard running else { return }
        let frames = pcm.count / 2
        guard frames > 0, let buf = AVAudioPCMBuffer(pcmFormat: floatFormat, frameCapacity: AVAudioFrameCount(frames)),
              let dst = buf.floatChannelData?[0] else { return }
        buf.frameLength = AVAudioFrameCount(frames)
        var sum: Float = 0
        pcm.withUnsafeBytes { raw in
            let src = raw.bindMemory(to: Int16.self)
            for i in 0..<frames {
                let v = Float(Int16(littleEndian: src[i])) / 32768
                dst[i] = v
                sum += v * v
            }
        }
        let level = (sum / Float(frames)).squareRoot()
        lock.lock()
        let gen = generation
        pending += 1
        currentItem = item
        lock.unlock()
        player.scheduleBuffer(buf, completionCallbackType: .dataPlayedBack) { [weak self] _ in
            guard let self else { return }
            self.lock.lock()
            guard gen == self.generation else { self.lock.unlock(); return }  // flushed by a barge-in
            self.pending -= 1
            self.playedFrames[item, default: 0] += frames
            self._outLevel = self.pending > 0 ? level : 0
            let drained = self.pending == 0
            self.lock.unlock()
            if drained { DispatchQueue.main.async { self.onDrained?() } }
        }
    }

    var playing: Bool { lock.lock(); defer { lock.unlock() }; return pending > 0 }

    /// The person started talking: cut the voice off now. Returns the item being played and how
    /// many milliseconds of it were heard (for conversation.item.truncate), or nil if nothing was.
    @discardableResult
    func interrupt() -> (item: String, ms: Int)? {
        lock.lock()
        let wasPlaying = pending > 0
        let item = currentItem
        let frames = item.flatMap { playedFrames[$0] } ?? 0
        generation += 1
        pending = 0
        currentItem = nil
        _outLevel = 0
        lock.unlock()
        guard wasPlaying, let item else { return nil }
        player.stop()
        player.play()
        return (item, Int(Double(frames) / Self.rate * 1000))
    }

    // MARK: earcons

    enum Earcon { case start, end, tap, lost }

    /// A short tone sequence. Played through this engine while it runs (so it is echo-cancelled
    /// and follows the system volume), otherwise through a one-off engine with no microphone.
    func earcon(_ e: Earcon) {
        guard let buf = Self.tones(e, format: floatFormat) else { return }
        if running {
            fx.scheduleBuffer(buf, completionHandler: nil)
        } else {
            Chime.play(buf)
        }
    }

    static func tones(_ e: Earcon, format: AVAudioFormat) -> AVAudioPCMBuffer? {
        let notes: [Double]
        switch e {
        case .start: notes = [523.25, 783.99]
        case .end: notes = [783.99, 523.25]
        case .tap: notes = [880, 880, 880]
        case .lost: notes = [440, 329.63]
        }
        let noteLen = Int(rate * 0.11), gap = Int(rate * 0.03)
        let total = notes.count * (noteLen + gap)
        guard let buf = AVAudioPCMBuffer(pcmFormat: format, frameCapacity: AVAudioFrameCount(total)),
              let d = buf.floatChannelData?[0] else { return nil }
        buf.frameLength = AVAudioFrameCount(total)
        for i in 0..<total { d[i] = 0 }
        for (n, f) in notes.enumerated() {
            let start = n * (noteLen + gap)
            for i in 0..<noteLen {
                let t = Double(i) / rate
                let env = min(1, Double(i) / (rate * 0.01)) * min(1, Double(noteLen - i) / (rate * 0.04))
                d[start + i] = Float(sin(2 * .pi * f * t) * 0.22 * env)
            }
        }
        return buf
    }

    private static func rms(_ buf: AVAudioPCMBuffer) -> Float {
        guard let d = buf.floatChannelData?[0], buf.frameLength > 0 else { return 0 }
        var sum: Float = 0
        let n = Int(buf.frameLength)
        for i in stride(from: 0, to: n, by: 4) { sum += d[i] * d[i] }
        return (sum / Float(max(1, n / 4))).squareRoot()
    }
}

/// Plays a short buffer with an output-only engine (no microphone): the hang-up chime.
enum Chime {
    private static var engines: [AVAudioEngine] = []

    static func play(_ buf: AVAudioPCMBuffer) {
        let engine = AVAudioEngine()
        let node = AVAudioPlayerNode()
        engine.attach(node)
        engine.connect(node, to: engine.mainMixerNode, format: buf.format)
        do { try engine.start() } catch { return }
        engines.append(engine)
        node.scheduleBuffer(buf) {
            DispatchQueue.main.asyncAfter(deadline: .now() + 0.2) {
                engine.stop()
                engines.removeAll { $0 === engine }
            }
        }
        node.play()
    }
}
