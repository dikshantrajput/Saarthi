import Carbon
import Foundation
import Security

/// Everything the person can change, stored in UserDefaults (the API key goes to the Keychain).
final class AppSettings: ObservableObject {
    static let shared = AppSettings()
    private let d = UserDefaults.standard

    @Published var model: String { didSet { d.set(model, forKey: "model") } }
    @Published var effort: String { didSet { d.set(effort, forKey: "effort") } }
    @Published var autoApprove: Bool { didSet { d.set(autoApprove, forKey: "autoApprove") } }
    /// With auto-approve: risky shell commands and scripts run without asking too. Sending, deleting,
    /// buying, sudo and shutting down still ask (saarthi/safety.py always_asks). Off by default.
    @Published var allowRisky: Bool { didSet { d.set(allowRisky, forKey: "allowRisky") } }
    /// Model calls a task may make: the planner's (cheap, text) and the screen route's (a screenshot
    /// each, so far more costly). A task that hits one stops and says so.
    @Published var maxSteps: Int { didSet { d.set(maxSteps, forKey: "maxSteps") } }
    @Published var screenSteps: Int { didSet { d.set(screenSteps, forKey: "screenSteps") } }
    /// How Saarthi works on this Mac (saarthi/modes.py): fast | show | screen. The phone keeps its own.
    @Published var mode: String { didSet { d.set(mode, forKey: "mode") } }
    @Published var review: Bool { didSet { d.set(review, forKey: "review") } }
    @Published var recordingMode: Bool { didSet { d.set(recordingMode, forKey: "recordingMode") } }
    /// Show each step's command in a pill at the top of the screen. Off by default.
    @Published var debugMode: Bool { didSet { d.set(debugMode, forKey: "debugMode") } }
    @Published var hotKeyCode: UInt32 { didSet { d.set(Int(hotKeyCode), forKey: "hotKeyCode") } }
    @Published var hotKeyMods: UInt32 { didSet { d.set(Int(hotKeyMods), forKey: "hotKeyMods") } }
    @Published var hotKeyLabel: String { didSet { d.set(hotKeyLabel, forKey: "hotKeyLabel") } }
    @Published var remoteOn: Bool { didSet { d.set(remoteOn, forKey: "remoteOn") } }
    @Published var remoteMode: String { didSet { d.set(remoteMode, forKey: "remoteMode") } }
    @Published var remoteAllowUser: String { didSet { d.set(remoteAllowUser, forKey: "remoteAllowUser") } }
    @Published var onboarded: Bool { didSet { d.set(onboarded, forKey: "onboarded") } }
    // voice
    @Published var holdToTalk: Bool { didSet { d.set(holdToTalk, forKey: "holdToTalk") } }
    @Published var sttEngine: String { didSet { d.set(sttEngine, forKey: "sttEngine") } }      // openai | apple
    @Published var appleLocale: String { didSet { d.set(appleLocale, forKey: "appleLocale") } }  // en-IN | hi-IN
    @Published var voiceWords: String { didSet { d.set(voiceWords, forKey: "voiceWords") } }    // names to keep exact
    @Published var voiceMuted: Bool { didSet { d.set(voiceMuted, forKey: "voiceMuted") } }
    @Published var speakMode: String { didSet { d.set(speakMode, forKey: "speakMode") } }       // smart | always | never
    /// Talk while working (saarthi/narrator.py): chatty | normal | quiet. Shared with the phone page.
    @Published var talkLevel: String { didSet { d.set(talkLevel, forKey: "talkLevel") } }
    /// One useful line after a task (saarthi/narrator.py): on | offers | off. Shared with the phone page.
    @Published var followups: String { didSet { d.set(followups, forKey: "followups") } }
    /// Who says replies outside a live call: "openai" (the Live voice, via the engine) or "mac".
    @Published var speechVoice: String { didSet { d.set(speechVoice, forKey: "speechVoice") } }
    // live voice (OpenAI Realtime)
    @Published var liveModel: String { didSet { d.set(liveModel, forKey: "liveModel") } }
    @Published var liveVoice: String { didSet { d.set(liveVoice, forKey: "liveVoice") } }
    @Published var liveCapMinutes: Double { didSet { d.set(liveCapMinutes, forKey: "liveCapMinutes") } }
    @Published var liveHotKeyCode: UInt32 { didSet { d.set(Int(liveHotKeyCode), forKey: "liveHotKeyCode") } }
    @Published var liveHotKeyMods: UInt32 { didSet { d.set(Int(liveHotKeyMods), forKey: "liveHotKeyMods") } }
    @Published var liveHotKeyLabel: String { didSet { d.set(liveHotKeyLabel, forKey: "liveHotKeyLabel") } }

    static let defaultModel = "gpt-6.1-terra"
    static let efforts = ["low", "medium", "high"]
    // Same names and order as saarthi/live.py. Prices: developers.openai.com/api/docs/pricing (Dec 2026).
    static let liveModels = [("gpt-realtime-2.1-mini", "Standard: gpt-realtime-2.1-mini, about 2–4¢ a minute"),
                             ("gpt-realtime-2.1", "Better: gpt-realtime-2.1, about 7–12¢ a minute")]
    static let liveVoices = ["marin", "cedar", "coral", "sage", "shimmer", "ballad", "alloy", "ash", "echo", "verse"]

    /// The names to keep exact (Settings > Voice), as a list.
    var voiceWordList: [String] {
        voiceWords.split(whereSeparator: { $0 == "," || $0 == "\n" })
            .map { $0.trimmingCharacters(in: .whitespaces) }.filter { !$0.isEmpty }
    }

    private init() {
        d.register(defaults: [
            "model": Self.defaultModel, "effort": "low", "autoApprove": false, "allowRisky": false, "maxSteps": 40, "screenSteps": 60, "review": false, "mode": "fast",
            "recordingMode": false, "debugMode": false, "hotKeyCode": kVK_Space, "hotKeyMods": optionKey, "hotKeyLabel": "⌥Space",
            "remoteOn": false, "remoteMode": "tailscale", "remoteAllowUser": "", "onboarded": false,
            "holdToTalk": true, "sttEngine": "openai", "appleLocale": "en-IN", "voiceWords": "",
            "voiceMuted": false, "speakMode": "smart", "talkLevel": "normal", "followups": "on", "speechVoice": "openai",
            "liveModel": "gpt-realtime-2.1-mini", "liveVoice": "marin", "liveCapMinutes": 30.0,
            "liveHotKeyCode": kVK_Space, "liveHotKeyMods": optionKey | shiftKey, "liveHotKeyLabel": "⌥⇧Space",
        ])
        model = d.string(forKey: "model") ?? Self.defaultModel
        effort = d.string(forKey: "effort") ?? "low"
        autoApprove = d.bool(forKey: "autoApprove")
        allowRisky = d.bool(forKey: "allowRisky")
        maxSteps = max(5, d.integer(forKey: "maxSteps"))
        screenSteps = max(5, d.integer(forKey: "screenSteps"))
        let m = d.string(forKey: "mode") ?? "fast"
        mode = ["fast", "show", "screen"].contains(m) ? m : "fast"
        review = d.bool(forKey: "review")
        recordingMode = d.bool(forKey: "recordingMode")
        debugMode = d.bool(forKey: "debugMode")
        hotKeyCode = UInt32(d.integer(forKey: "hotKeyCode"))
        hotKeyMods = UInt32(d.integer(forKey: "hotKeyMods"))
        hotKeyLabel = d.string(forKey: "hotKeyLabel") ?? "⌥Space"
        remoteOn = d.bool(forKey: "remoteOn")
        remoteMode = d.string(forKey: "remoteMode") ?? "tailscale"
        remoteAllowUser = d.string(forKey: "remoteAllowUser") ?? ""
        onboarded = d.bool(forKey: "onboarded")
        holdToTalk = d.bool(forKey: "holdToTalk")
        sttEngine = d.string(forKey: "sttEngine") ?? "openai"
        appleLocale = d.string(forKey: "appleLocale") ?? "en-IN"
        voiceWords = d.string(forKey: "voiceWords") ?? ""
        voiceMuted = d.bool(forKey: "voiceMuted")
        let mode = d.string(forKey: "speakMode") ?? "smart"
        speakMode = mode == "voice" ? "smart" : mode  // "voice" (only voice tasks) was the old default
        talkLevel = d.string(forKey: "talkLevel") ?? "normal"
        followups = d.string(forKey: "followups") ?? "on"
        speechVoice = d.string(forKey: "speechVoice") ?? "openai"
        liveModel = d.string(forKey: "liveModel") ?? "gpt-realtime-2.1-mini"
        liveVoice = d.string(forKey: "liveVoice") ?? "marin"
        liveCapMinutes = d.double(forKey: "liveCapMinutes")
        liveHotKeyCode = UInt32(d.integer(forKey: "liveHotKeyCode"))
        liveHotKeyMods = UInt32(d.integer(forKey: "liveHotKeyMods"))
        liveHotKeyLabel = d.string(forKey: "liveHotKeyLabel") ?? "⌥⇧Space"
    }
}

/// The OpenAI API key, kept in the login Keychain and handed to the engine as OPENAI_API_KEY.
enum Keychain {
    static let service = "dev.saarthi.app"
    static let account = "OPENAI_API_KEY"

    private static var query: [String: Any] {
        [kSecClass as String: kSecClassGenericPassword,
         kSecAttrService as String: service,
         kSecAttrAccount as String: account]
    }

    static func read() -> String? {
        var q = query
        q[kSecReturnData as String] = true
        q[kSecMatchLimit as String] = kSecMatchLimitOne
        var out: CFTypeRef?
        guard SecItemCopyMatching(q as CFDictionary, &out) == errSecSuccess, let data = out as? Data else { return nil }
        return String(data: data, encoding: .utf8)
    }

    /// Whether a key is saved, without reading it: this never shows a Keychain prompt.
    static func exists() -> Bool {
        var q = query
        q[kSecReturnAttributes as String] = true
        q[kSecMatchLimit as String] = kSecMatchLimitOne
        var out: CFTypeRef?
        return SecItemCopyMatching(q as CFDictionary, &out) == errSecSuccess
    }

    /// Returns nil on success, or a plain-words error.
    static func save(_ key: String) -> String? {
        let data = Data(key.utf8)
        var status = SecItemUpdate(query as CFDictionary, [kSecValueData as String: data] as CFDictionary)
        if status == errSecItemNotFound {
            var q = query
            q[kSecValueData as String] = data
            q[kSecAttrLabel as String] = "Saarthi OpenAI API key"
            status = SecItemAdd(q as CFDictionary, nil)
        }
        if status == errSecSuccess { return nil }
        let why = SecCopyErrorMessageString(status, nil) as String? ?? "error \(status)"
        return "Couldn't save the key in the Keychain: \(why)"
    }

    static func delete() {
        SecItemDelete(query as CFDictionary)
    }
}
