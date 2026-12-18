import AppKit
import Combine
import SwiftUI
import UserNotifications

/// A panel that never becomes key, so keystrokes the agent sends can't land in it.
final class HUDPanel: NSPanel {
    override var canBecomeKey: Bool { false }
    override var canBecomeMain: Bool { false }
}

/// Lets the first click on a non-key panel press its buttons.
final class FirstClickHostingView<V: View>: NSHostingView<V> {
    override func acceptsFirstMouse(for event: NSEvent?) -> Bool { true }
}

final class AppDelegate: NSObject, NSApplicationDelegate, NSPopoverDelegate, UNUserNotificationCenterDelegate {
    let settings = AppSettings.shared
    lazy var engine = Engine(settings: settings)
    lazy var voice = VoiceController(settings: settings, engine: engine)
    lazy var live = LiveController(settings: settings, engine: engine)
    let perms = PermissionWatch()
    let micWatch = MicWatch()

    private var statusItem: NSStatusItem!
    private let popover = NSPopover()
    private var hud: HUDPanel?
    private let strip = StripState()        // the result the floating strip shows after a task
    private var stripHide: DispatchWorkItem?
    private var settingsWindow: NSWindow?
    private var resultWindow: NSWindow?
    private var setupWindow: NSWindow?
    private var hotKey: HotKey!
    private var liveHotKey: HotKey!
    private var pill: HUDPanel?                // the live call's floating pill
    private var holdTimer: DispatchWorkItem?   // a press that may turn into push to talk
    private var talking = false                // push to talk from the shortcut is on
    private var bag = Set<AnyCancellable>()

    func applicationDidFinishLaunching(_ note: Notification) {
        installMainMenu()
        statusItem = NSStatusBar.system.statusItem(withLength: NSStatusItem.squareLength)
        if let b = statusItem.button {
            b.image = menuBarIcon(dot: nil)
            b.toolTip = "Saarthi (\(settings.hotKeyLabel))"
            b.target = self
            b.action = #selector(statusClicked(_:))
            b.sendAction(on: [.leftMouseUp, .rightMouseUp])
        }

        var actions = AppActions()
        actions.openSettings = { [weak self] in self?.showSettings() }
        actions.openSetup = { [weak self] in self?.showSetup() }
        actions.quit = { NSApp.terminate(nil) }
        actions.handBackFocus = { [weak self] in self?.handBackFocus() }
        actions.openResult = { [weak self] r in self?.showResultWindow(r) }
        popover.behavior = .transient
        popover.animates = false
        popover.delegate = self
        let host = NSHostingController(
            rootView: PopoverView(engine: engine, settings: settings, perms: perms, voice: voice, live: live,
                                  actions: actions))
        host.sizingOptions = [.preferredContentSize]  // the popover grows with a long answer (up to a cap)
        popover.contentViewController = host

        voice.runTask = { [weak self] text, dryRun, via in
            guard let self else { return }
            self.handBackFocus()
            // The planner looks at the app in front, so start as soon as that's no longer Saarthi
            // (usually a few milliseconds), and never wait more than 0.25 s.
            self.whenFocusReturns { self.engine.run(text, dryRun: dryRun, via: via) }
        }
        micWatch.isOurs = { [weak self] in
            guard let self else { return false }
            return self.voice.phase == .listening || self.live.active
        }
        micWatch.onChange = { [weak self] busy in self?.engine.narrator(["mic_busy": busy]) }
        micWatch.start()
        engine.onTaskEnd = { [weak self] r in self?.taskEnded(r) }
        if Self.canNotify { UNUserNotificationCenter.current().delegate = self }
        engine.onEngineStart = { [weak self] in self?.voice.engineRestarted() }

        hotKey = HotKey(onPress: { [weak self] in self?.hotKeyDown() },
                        onRelease: { [weak self] in self?.hotKeyUp() })
        registerHotKey()

        // Live voice: its own shortcut starts or ends a call; a pill shows it while it lasts.
        liveHotKey = HotKey(id: 2, onPress: { [weak self] in self?.live.toggle() })
        registerLiveHotKey()
        voice.isLive = { [weak self] in self?.live.active ?? false }
        live.beforeTask = { [weak self] in self?.handBackFocus() }
        live.say = { [weak self] text in self?.voice.speakOffline(text) }  // the network is gone
        live.$phase.map { $0 != .off }.removeDuplicates().receive(on: RunLoop.main)
            .sink { [weak self] on in on ? self?.showPill() : self?.pill?.orderOut(nil) }
            .store(in: &bag)
        // Live couldn't start, or stopped by itself: show why, where the way forward is.
        live.$problem.compactMap { $0 }.receive(on: RunLoop.main)
            .sink { [weak self] _ in
                guard let self, !self.live.active, !self.popover.isShown else { return }
                self.showPopover()
            }
            .store(in: &bag)

        engine.onAsk = { [weak self] _ in self?.showPopover() }
        engine.$running.combineLatest(engine.$pending, engine.$mascot).receive(on: RunLoop.main)
            .sink { [weak self] running, pending, mascot in
                self?.updateIndicators(running: running, asking: !pending.isEmpty, error: mascot == .error)
            }
            .store(in: &bag)

        // A newly granted permission: start a fresh engine (when idle) so it sees it too.
        perms.onChange = { [weak self] in self?.engine.restartSoon() }
        perms.start()
        engine.start()

        // Setup also opens once, at launch, for anyone who hasn't set up file access yet (Full Disk Access
        // came after the first setup), so folders don't ask in the middle of a task.
        let fileAccessOffered = UserDefaults.standard.bool(forKey: "fileAccessOffered")
        if !settings.onboarded || !Permissions.accessibility || (!fileAccessOffered && !Folders.granted) {
            UserDefaults.standard.set(true, forKey: "fileAccessOffered")
            showSetup()
        }
    }

    func applicationWillTerminate(_ note: Notification) {
        live.hangUp()
        engine.shutdown()
    }

    /// A menu-bar app shows no menu bar of its own, but text fields still need one: ⌘V, ⌘C, ⌘A
    /// and ⌘Z are menu shortcuts, and without an Edit menu they do nothing (no pasting the API key).
    private func installMainMenu() {
        let main = NSMenu()
        let appItem = NSMenuItem()
        let appMenu = NSMenu()
        appMenu.addItem(withTitle: "Quit Saarthi", action: #selector(NSApplication.terminate(_:)), keyEquivalent: "q")
        appItem.submenu = appMenu
        main.addItem(appItem)

        let editItem = NSMenuItem()
        let edit = NSMenu(title: "Edit")
        edit.addItem(withTitle: "Undo", action: Selector(("undo:")), keyEquivalent: "z")
        edit.addItem(withTitle: "Redo", action: Selector(("redo:")), keyEquivalent: "Z")
        edit.addItem(.separator())
        edit.addItem(withTitle: "Cut", action: #selector(NSText.cut(_:)), keyEquivalent: "x")
        edit.addItem(withTitle: "Copy", action: #selector(NSText.copy(_:)), keyEquivalent: "c")
        edit.addItem(withTitle: "Paste", action: #selector(NSText.paste(_:)), keyEquivalent: "v")
        edit.addItem(withTitle: "Select All", action: #selector(NSText.selectAll(_:)), keyEquivalent: "a")
        editItem.submenu = edit
        main.addItem(editItem)

        let windowItem = NSMenuItem()
        let windowMenu = NSMenu(title: "Window")
        windowMenu.addItem(withTitle: "Close", action: #selector(NSWindow.performClose(_:)), keyEquivalent: "w")
        windowItem.submenu = windowMenu
        main.addItem(windowItem)
        NSApp.mainMenu = main
    }

    // MARK: status item and popover

    /// The pony's head (Mascot/menubar.png, cropped from the idle pose), with a coloured dot for
    /// what it's doing: blue working, orange waiting for you, red after an error.
    private func menuBarIcon(dot: NSColor?) -> NSImage? {
        let size = NSSize(width: 22, height: 22)
        guard let url = Bundle.main.url(forResource: "menubar", withExtension: "png", subdirectory: "Mascot"),
              let head = NSImage(contentsOf: url) else {
            let img = NSImage(systemSymbolName: "cursorarrow.rays", accessibilityDescription: "Saarthi")
            img?.isTemplate = true
            return img
        }
        let img = NSImage(size: size, flipped: false) { rect in
            head.draw(in: rect)
            if let dot {
                let d = NSRect(x: rect.maxX - 8, y: 0, width: 8, height: 8)
                NSColor.white.setFill(); NSBezierPath(ovalIn: d.insetBy(dx: -1, dy: -1)).fill()
                dot.setFill(); NSBezierPath(ovalIn: d).fill()
            }
            return true
        }
        img.accessibilityDescription = "Saarthi"
        return img
    }

    @objc private func statusClicked(_ sender: NSStatusBarButton) {
        if NSApp.currentEvent?.type == .rightMouseUp {
            let menu = NSMenu()
            menu.addItem(withTitle: "Open Saarthi  (\(settings.hotKeyLabel))", action: #selector(openFromMenu), keyEquivalent: "").target = self
            menu.addItem(withTitle: "Settings…", action: #selector(settingsFromMenu), keyEquivalent: ",").target = self
            menu.addItem(withTitle: "Setup & permissions…", action: #selector(setupFromMenu), keyEquivalent: "").target = self
            menu.addItem(withTitle: "Restart engine", action: #selector(restartFromMenu), keyEquivalent: "").target = self
            menu.addItem(.separator())
            menu.addItem(withTitle: "Quit Saarthi", action: #selector(NSApplication.terminate(_:)), keyEquivalent: "q")
            statusItem.menu = menu
            sender.performClick(nil)
            statusItem.menu = nil
        } else {
            togglePopover()
        }
    }

    // MARK: the shortcut: tap to open, hold to talk

    /// A tap opens or closes the popover, as before. Held for 0.3 s, it listens until released.
    private func hotKeyDown() {
        guard holdTimer == nil, !talking else { return }  // ignore key repeat
        guard settings.holdToTalk else { togglePopover(); return }
        let w = DispatchWorkItem { [weak self] in
            guard let self else { return }
            self.holdTimer = nil
            self.talking = true
            // During a task the popover stays shut (the agent is working on the app in front);
            // the floating strip shows that Saarthi is listening.
            if !self.engine.running { self.showPopover() }
            self.voice.startListening()
        }
        holdTimer = w
        DispatchQueue.main.asyncAfter(deadline: .now() + 0.3, execute: w)
    }

    private func hotKeyUp() {
        if let w = holdTimer {  // released quickly: a tap
            w.cancel()
            holdTimer = nil
            togglePopover()
            return
        }
        if talking {
            talking = false
            voice.stopListening()
        }
    }

    func popoverDidClose(_ notification: Notification) {
        // Esc: stop talking and drop whatever was waiting to be said.
        if let e = NSApp.currentEvent, e.type == .keyDown, e.keyCode == 53 {
            voice.stopSpeaking()
            engine.narrator(["clear": true])
        }
    }

    @objc private func openFromMenu() { showPopover() }
    @objc private func settingsFromMenu() { showSettings() }
    @objc private func setupFromMenu() { showSetup() }
    @objc private func restartFromMenu() { engine.restart() }

    func togglePopover() {
        if popover.isShown { popover.performClose(nil) } else { showPopover() }
    }

    func showPopover() {
        guard let b = statusItem.button else { return }
        if strip.result != nil { hideStrip() }
        NSApp.activate(ignoringOtherApps: true)
        if !popover.isShown {
            popover.show(relativeTo: b.bounds, of: b, preferredEdge: .minY)
        }
        popover.contentViewController?.view.window?.makeKey()
    }

    /// Close the popover and give focus back to the app that was in front, so the agent's
    /// clicks, keys and accessibility snapshot go to that app and not to Saarthi.
    private func whenFocusReturns(_ go: @escaping () -> Void) {
        let deadline = Date().addingTimeInterval(0.25)
        func check() {
            let front = NSWorkspace.shared.frontmostApplication?.processIdentifier
            if front != ProcessInfo.processInfo.processIdentifier || Date() >= deadline { go(); return }
            DispatchQueue.main.asyncAfter(deadline: .now() + 0.01, execute: check)
        }
        check()
    }

    private func handBackFocus() {
        popover.performClose(nil)
        let ownWindowsOpen = [settingsWindow, setupWindow, resultWindow].contains { $0?.isVisible == true }
        if !ownWindowsOpen { NSApp.hide(nil) }
    }

    private func updateIndicators(running: Bool, asking: Bool, error: Bool) {
        statusItem.button?.image = menuBarIcon(dot: asking ? .systemOrange : (running ? .systemBlue : (error ? .systemRed : nil)))
        if running {
            strip.result = nil
            showHUD()
        } else if strip.result == nil {
            hud?.orderOut(nil)
        }
    }

    // MARK: the end of a task

    /// A `swift build` binary has no bundle identifier, and UNUserNotificationCenter crashes without one.
    static var canNotify: Bool { Bundle.main.bundleIdentifier != nil }

    /// Show how the task ended where the person is looking (see SpeechPolicy for the rules).
    private func taskEnded(_ r: TaskResult) {
        // What's said at the end comes from the narrator ("say", kind final). A notification only
        // when the person isn't looking: the popover is closed or another app is in front.
        let looking = popover.isShown && NSApp.isActive
        if SpeechPolicy.notifies(r, looking: looking) { notify(r) }
        if r.stopped { return }
        if SpeechPolicy.opensPopover(r) {
            showPopover()
        } else if !popover.isShown {
            showStrip(r)
        }
    }

    /// The floating strip turns into the result for a few seconds; it never takes keyboard focus.
    private func showStrip(_ r: TaskResult) {
        strip.result = r
        showHUD()
        stripHide?.cancel()
        let w = DispatchWorkItem { [weak self] in self?.hideStrip() }
        stripHide = w
        DispatchQueue.main.asyncAfter(deadline: .now() + SpeechPolicy.stripSeconds(r), execute: w)
    }

    private func hideStrip() {
        stripHide?.cancel()
        strip.result = nil
        if !engine.running { hud?.orderOut(nil) }
    }

    /// After a long task, the result also waits in Notification Center. Clicking it opens the
    /// popover on the result card.
    private func notify(_ r: TaskResult) {
        guard Self.canNotify else { return }
        let (title, body) = SpeechPolicy.notification(r)
        let center = UNUserNotificationCenter.current()
        center.requestAuthorization(options: [.alert]) { granted, _ in  // asks once; no sound: it may speak
            guard granted else { return }
            let content = UNMutableNotificationContent()
            content.title = title
            content.body = body
            content.threadIdentifier = "result"
            center.add(UNNotificationRequest(identifier: "saarthi-result", content: content, trigger: nil))
        }
    }

    func userNotificationCenter(_ center: UNUserNotificationCenter, didReceive response: UNNotificationResponse,
                                withCompletionHandler done: @escaping () -> Void) {
        DispatchQueue.main.async { self.showPopover() }
        done()
    }

    /// Show it even though Saarthi counts as the active app (it is, right after a hand-back).
    func userNotificationCenter(_ center: UNUserNotificationCenter, willPresent n: UNNotification,
                                withCompletionHandler done: @escaping (UNNotificationPresentationOptions) -> Void) {
        done([.banner, .list])
    }

    // MARK: HUD

    private func showHUD() {
        if hud == nil {
            let p = HUDPanel(contentRect: NSRect(x: 0, y: 0, width: 400, height: 64),
                             styleMask: [.nonactivatingPanel, .borderless], backing: .buffered, defer: false)
            p.isOpaque = false
            p.backgroundColor = .clear
            p.hasShadow = true
            p.level = .statusBar
            p.hidesOnDeactivate = false
            p.canHide = false  // stays when we hide the app to hand focus back
            p.isMovableByWindowBackground = true
            p.collectionBehavior = [.canJoinAllSpaces, .fullScreenAuxiliary, .stationary]
            p.contentView = FirstClickHostingView(rootView: HUDView(
                engine: engine, voice: voice, strip: strip,
                openPopover: { [weak self] in self?.hideStrip(); self?.showPopover() },
                dismiss: { [weak self] in self?.hideStrip() }))
            hud = p
        }
        guard let p = hud else { return }
        // Keep it out of the model's screenshots, like the overlay, unless recording mode is on.
        p.sharingType = settings.recordingMode ? .readOnly : .none
        if !p.isVisible, let screen = NSScreen.main {
            let f = screen.visibleFrame
            p.setFrameOrigin(NSPoint(x: f.maxX - 400 - 16, y: f.maxY - 64 - 10))
        }
        p.orderFrontRegardless()
    }

    // MARK: the live pill

    private func showPill() {
        if pill == nil {
            let p = HUDPanel(contentRect: NSRect(x: 0, y: 0, width: 330, height: 52),
                             styleMask: [.nonactivatingPanel, .borderless], backing: .buffered, defer: false)
            p.isOpaque = false
            p.backgroundColor = .clear
            p.hasShadow = true
            p.level = .statusBar
            p.hidesOnDeactivate = false
            p.canHide = false
            p.isMovableByWindowBackground = true
            p.collectionBehavior = [.canJoinAllSpaces, .fullScreenAuxiliary, .stationary]
            p.contentView = FirstClickHostingView(rootView: LivePillView(
                live: live, engine: engine, openPopover: { [weak self] in self?.showPopover() }))
            pill = p
        }
        guard let p = pill else { return }
        p.sharingType = settings.recordingMode ? .readOnly : .none  // out of the model's screenshots
        if !p.isVisible, let screen = NSScreen.main {
            let f = screen.visibleFrame  // under the task strip's place, so both fit
            p.setFrameOrigin(NSPoint(x: f.maxX - 330 - 16, y: f.maxY - 64 - 10 - 52 - 8))
        }
        p.orderFrontRegardless()
    }

    // MARK: windows

    private func makeWindow<V: View>(_ title: String, _ view: V) -> NSWindow {
        let w = NSWindow(contentViewController: NSHostingController(rootView: view))
        w.title = title
        w.styleMask = [.titled, .closable, .miniaturizable]
        w.isReleasedWhenClosed = false
        w.center()
        return w
    }

    func showSettings() {
        popover.performClose(nil)
        if settingsWindow == nil {
            settingsWindow = makeWindow("Saarthi Settings", SettingsView(
                settings: settings, engine: engine, voice: voice,
                reRegisterHotKey: { [weak self] in self?.registerHotKey() ?? false },
                reRegisterLiveHotKey: { [weak self] in self?.registerLiveHotKey() ?? false }))
        }
        bringForward(settingsWindow)
    }

    /// The answer in a window of its own: resizable, stays open while the popover comes and goes.
    func showResultWindow(_ r: TaskResult) {
        popover.performClose(nil)
        let view = ResultWindowView(result: r, speak: { [weak self] in self?.voice.speak($0, asked: true) })
        if let w = resultWindow {
            w.contentViewController = NSHostingController(rootView: view)
        } else {
            let w = makeWindow("Saarthi: answer", view)
            w.styleMask.insert(.resizable)
            w.setContentSize(NSSize(width: 520, height: 560))
            w.center()
            resultWindow = w
        }
        bringForward(resultWindow)
    }

    func showSetup() {
        popover.performClose(nil)
        if setupWindow == nil {
            setupWindow = makeWindow("Set up Saarthi", OnboardingView(
                perms: perms, engine: engine, settings: settings,
                openSettings: { [weak self] in self?.showSettings() },
                done: { [weak self] in
                    self?.settings.onboarded = true
                    self?.setupWindow?.close()
                    self?.showPopover()
                }))
        }
        bringForward(setupWindow)
    }

    /// Since macOS 14 an app may be refused activation when it wasn't clicked (launch at login,
    /// opened from a script), so also order the window to the front regardless.
    private func bringForward(_ w: NSWindow?) {
        NSApp.activate(ignoringOtherApps: true)
        w?.makeKeyAndOrderFront(nil)
        w?.orderFrontRegardless()
    }

    @discardableResult
    private func registerHotKey() -> Bool {
        hotKey.register(keyCode: settings.hotKeyCode, modifiers: settings.hotKeyMods)
    }

    @discardableResult
    private func registerLiveHotKey() -> Bool {
        if settings.liveHotKeyCode == settings.hotKeyCode && settings.liveHotKeyMods == settings.hotKeyMods { return false }
        return liveHotKey.register(keyCode: settings.liveHotKeyCode, modifiers: settings.liveHotKeyMods)
    }
}
