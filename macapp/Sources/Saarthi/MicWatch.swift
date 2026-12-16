import CoreAudio
import Foundation

/// Whether another app is using the microphone (a Meet or Zoom call): the default input device's
/// "running somewhere" flag, read every 2 seconds while Saarthi itself isn't recording. While it's
/// on, the narrator says nothing (the pill and the popover still show every line).
///
/// Focus mode isn't checked: macOS only tells apps about Focus through INFocusStatusCenter, which
/// needs the Communication Notifications entitlement (a provisioning profile), not available to a
/// self-signed or ad-hoc build.
final class MicWatch {
    var onChange: ((Bool) -> Void)?
    /// Saarthi itself has the mic open (push to talk, live call): then the flag means nothing.
    var isOurs: () -> Bool = { false }
    private var timer: Timer?
    private var busy = false
    private var oursUntil = Date.distantPast  // the device keeps running a moment after we stop

    func start() {
        timer?.invalidate()
        timer = Timer.scheduledTimer(withTimeInterval: 2, repeats: true) { [weak self] _ in self?.check() }
        check()
    }

    private func check() {
        if isOurs() { oursUntil = Date().addingTimeInterval(3) }
        let now = Date() >= oursUntil && Self.inputRunningSomewhere()
        if now != busy {
            busy = now
            onChange?(now)
        }
    }

    static func inputRunningSomewhere() -> Bool {
        var device = AudioDeviceID(0)
        var size = UInt32(MemoryLayout<AudioDeviceID>.size)
        var addr = AudioObjectPropertyAddress(mSelector: kAudioHardwarePropertyDefaultInputDevice,
                                              mScope: kAudioObjectPropertyScopeGlobal,
                                              mElement: kAudioObjectPropertyElementMain)
        guard AudioObjectGetPropertyData(AudioObjectID(kAudioObjectSystemObject), &addr, 0, nil, &size, &device) == noErr,
              device != 0 else { return false }
        var running = UInt32(0)
        size = UInt32(MemoryLayout<UInt32>.size)
        addr.mSelector = kAudioDevicePropertyDeviceIsRunningSomewhere
        guard AudioObjectGetPropertyData(device, &addr, 0, nil, &size, &running) == noErr else { return false }
        return running != 0
    }
}
