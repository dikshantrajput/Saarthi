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
    @Published var review: Bool { didSet { d.set(review, forKey: "review") } }
    @Published var recordingMode: Bool { didSet { d.set(recordingMode, forKey: "recordingMode") } }
    @Published var hotKeyCode: UInt32 { didSet { d.set(Int(hotKeyCode), forKey: "hotKeyCode") } }
    @Published var hotKeyMods: UInt32 { didSet { d.set(Int(hotKeyMods), forKey: "hotKeyMods") } }
    @Published var hotKeyLabel: String { didSet { d.set(hotKeyLabel, forKey: "hotKeyLabel") } }
    @Published var remoteOn: Bool { didSet { d.set(remoteOn, forKey: "remoteOn") } }
    @Published var remoteMode: String { didSet { d.set(remoteMode, forKey: "remoteMode") } }
    @Published var remoteAllowUser: String { didSet { d.set(remoteAllowUser, forKey: "remoteAllowUser") } }
    @Published var onboarded: Bool { didSet { d.set(onboarded, forKey: "onboarded") } }

    static let defaultModel = "gpt-6.1-terra"
    static let efforts = ["low", "medium", "high"]

    private init() {
        d.register(defaults: [
            "model": Self.defaultModel, "effort": "low", "autoApprove": false, "review": false,
            "recordingMode": false, "hotKeyCode": kVK_Space, "hotKeyMods": optionKey, "hotKeyLabel": "⌥Space",
            "remoteOn": false, "remoteMode": "tailscale", "remoteAllowUser": "", "onboarded": false,
        ])
        model = d.string(forKey: "model") ?? Self.defaultModel
        effort = d.string(forKey: "effort") ?? "low"
        autoApprove = d.bool(forKey: "autoApprove")
        review = d.bool(forKey: "review")
        recordingMode = d.bool(forKey: "recordingMode")
        hotKeyCode = UInt32(d.integer(forKey: "hotKeyCode"))
        hotKeyMods = UInt32(d.integer(forKey: "hotKeyMods"))
        hotKeyLabel = d.string(forKey: "hotKeyLabel") ?? "⌥Space"
        remoteOn = d.bool(forKey: "remoteOn")
        remoteMode = d.string(forKey: "remoteMode") ?? "tailscale"
        remoteAllowUser = d.string(forKey: "remoteAllowUser") ?? ""
        onboarded = d.bool(forKey: "onboarded")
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
