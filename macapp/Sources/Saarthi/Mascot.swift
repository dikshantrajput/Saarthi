import AppKit
import SwiftUI

/// The pony: one pose per state (art in Contents/Resources/Mascot, cut from
/// macapp/Resources/MascotSource/sheet.png by scripts/mascot_lift.swift), with the effects for
/// each state drawn and animated here so they stay crisp at any size.
enum MascotArt {
    private static var cache: [MascotState: NSImage] = [:]

    static func image(_ s: MascotState) -> NSImage? {
        if let img = cache[s] { return img }
        guard let url = Bundle.main.url(forResource: s.rawValue, withExtension: "png", subdirectory: "Mascot")
                ?? devURL(s),
              let img = NSImage(contentsOf: url) else { return nil }
        cache[s] = img
        return img
    }

    /// Running straight out of `swift build`: the art is in the source tree.
    private static func devURL(_ s: MascotState) -> URL? {
        guard let dir = ProcessInfo.processInfo.environment["SAARTHI_MASCOT_DIR"] else { return nil }
        return URL(fileURLWithPath: dir).appendingPathComponent("\(s.rawValue).png")
    }
}

struct MascotView: View {
    let state: MascotState
    var height: CGFloat = 72
    @State private var windowFrame: CGRect = .zero
    @State private var visible = false

    var body: some View {
        // Idle only needs to follow the pointer: a few frames a second keeps it cheap.
        // Paused while its window is closed or hidden, so a closed popover costs nothing.
        TimelineView(.animation(minimumInterval: state == .idle ? 1 / 8 : 1 / 24, paused: !visible)) { ctx in
            let t = ctx.date.timeIntervalSinceReferenceDate
            ZStack {
                behind(t)
                pony(t)
                inFront(t)
            }
        }
        .frame(width: height * 1.15, height: height)
        .background(WindowFrameReader(frame: $windowFrame, visible: $visible))
        .accessibilityLabel("Saarthi is \(state.rawValue)")
    }

    // MARK: the pony

    @ViewBuilder private func pony(_ t: Double) -> some View {
        if let img = MascotArt.image(state) {
            Image(nsImage: img)
                .resizable()
                .interpolation(.high)
                .aspectRatio(contentMode: .fit)
                .frame(height: height * (state == .working ? 0.8 : 0.92))
                .scaleEffect(x: facesLeft ? -1 : 1, y: 1)
                .rotationEffect(.degrees(tilt(t)))
                .offset(x: dx(t), y: dy(t))
        } else {
            Image(systemName: "cursorarrow.rays").font(.system(size: height * 0.5))
        }
    }

    /// Idle follows the pointer: the pose faces right, so mirror it when the pointer is to the left.
    private var facesLeft: Bool {
        guard state == .idle, windowFrame != .zero else { return false }
        return NSEvent.mouseLocation.x < windowFrame.midX - 4
    }

    private func dy(_ t: Double) -> CGFloat {
        switch state {
        case .idle, .listening: return CGFloat(sin(t * 2.2)) * height * 0.015
        case .thinking: return CGFloat(sin(t * 1.6)) * height * 0.02
        case .working: return CGFloat(sin(t * 9)) * height * 0.025
        case .done: return -abs(CGFloat(sin(t * 4.5))) * height * 0.05  // little hops
        default: return 0
        }
    }

    private func dx(_ t: Double) -> CGFloat {
        switch state {
        case .working: return CGFloat(sin(t * 3)) * height * 0.04 + height * 0.04
        case .error:  // a small shake every two seconds
            let p = t.truncatingRemainder(dividingBy: 2)
            return p < 0.4 ? CGFloat(sin(p * 50)) * height * 0.025 * CGFloat(1 - p / 0.4) : 0
        default: return 0
        }
    }

    private func tilt(_ t: Double) -> Double {
        switch state {
        case .idle:  // lean toward the pointer, gently
            guard windowFrame != .zero else { return 0 }
            let dyMouse = NSEvent.mouseLocation.y - windowFrame.midY
            return max(-6, min(6, Double(dyMouse) / 60)) * (facesLeft ? 1 : -1)
        case .thinking: return sin(t * 1.2) * 3
        case .working: return -4
        default: return 0
        }
    }

    // MARK: effects

    @ViewBuilder private func behind(_ t: Double) -> some View {
        switch state {
        case .listening: soundRings(t)
        case .thinking: orbit(t, back: true)
        case .working: speedLines(t)
        default: EmptyView()
        }
    }

    @ViewBuilder private func inFront(_ t: Double) -> some View {
        switch state {
        case .thinking: orbit(t, back: false); sparkles(t, color: .cyan, count: 3)
        case .paused: badge("pause.fill", .orange, t)
        case .error: badge("exclamationmark.triangle.fill", .red, t, plain: true)
        case .done: badge("checkmark", .green, t); sparkles(t, color: .yellow, count: 4)
        default: EmptyView()
        }
    }

    /// Blue arcs on both sides, moving outward.
    private func soundRings(_ t: Double) -> some View {
        ZStack {
            ForEach(0..<3) { i in
                let p = (t * 0.9 + Double(i) / 3).truncatingRemainder(dividingBy: 1)
                ForEach([-1.0, 1.0], id: \.self) { side in
                    Arc(side: side)
                        .stroke(Color.blue.opacity(0.9 * (1 - p)), style: StrokeStyle(lineWidth: height * 0.035, lineCap: .round))
                        .frame(width: height * (0.55 + 0.45 * p), height: height * (0.55 + 0.45 * p))
                }
            }
        }
        .offset(y: -height * 0.18)
        .shadow(color: .blue, radius: 4)
    }

    /// A glowing ring around the pony; the back half is drawn behind it, the front half in front.
    private func orbit(_ t: Double, back: Bool) -> some View {
        Ellipse()
            .trim(from: back ? 0.5 : 0, to: back ? 1 : 0.5)
            .stroke(LinearGradient(colors: [.cyan, .blue, .cyan], startPoint: .leading, endPoint: .trailing),
                    style: StrokeStyle(lineWidth: height * 0.025, lineCap: .round))
            .frame(width: height * 1.05, height: height * 0.3)
            .rotationEffect(.degrees(-12 + sin(t * 1.5) * 6))
            .offset(y: height * 0.05 + CGFloat(sin(t * 2)) * height * 0.05)
            .shadow(color: .cyan, radius: 4)
            .opacity(back ? 0.6 : 1)
    }

    /// Streaks behind the pony while it flies forward (to the right).
    private func speedLines(_ t: Double) -> some View {
        ZStack {
            ForEach(0..<4) { i in
                let p = (t * 2.2 + Double(i) / 4).truncatingRemainder(dividingBy: 1)
                Capsule()
                    .fill(LinearGradient(colors: [.blue.opacity(0), .blue.opacity(0.7)], startPoint: .leading, endPoint: .trailing))
                    .frame(width: height * 0.35, height: height * 0.025)
                    .offset(x: -height * (0.25 + 0.3 * p), y: height * (-0.12 + 0.1 * Double(i)))
                    .opacity(1 - p)
            }
        }
    }

    private func sparkles(_ t: Double, color: Color, count: Int) -> some View {
        let spots: [(CGFloat, CGFloat)] = [(-0.42, -0.32), (0.45, -0.38), (0.4, 0.15), (-0.45, 0.2)]
        return ZStack {
            ForEach(0..<count, id: \.self) { i in
                let p = (t * 0.8 + Double(i) * 0.27).truncatingRemainder(dividingBy: 1)
                Image(systemName: "sparkle")
                    .font(.system(size: height * 0.13, weight: .bold))
                    .foregroundStyle(color)
                    .shadow(color: color, radius: 3)
                    .scaleEffect(0.5 + sin(p * .pi))
                    .opacity(sin(p * .pi))
                    .offset(x: height * spots[i].0, y: height * spots[i].1)
            }
        }
    }

    /// The state icon in a glowing circle at the top right (error: a bare warning triangle).
    private func badge(_ symbol: String, _ color: Color, _ t: Double, plain: Bool = false) -> some View {
        let size = height * 0.3
        let pulse = 1 + 0.06 * sin(t * 4)
        return Group {
            if plain {
                Image(systemName: symbol)
                    .font(.system(size: size * 0.85, weight: .bold))
                    .symbolRenderingMode(.palette)
                    .foregroundStyle(.white, color)
            } else {
                Image(systemName: symbol)
                    .font(.system(size: size * 0.45, weight: .heavy))
                    .foregroundStyle(.white)
                    .frame(width: size, height: size)
                    .background(Circle().fill(color))
            }
        }
        .shadow(color: color, radius: 5)
        .scaleEffect(pulse)
        .offset(x: height * 0.42, y: -height * 0.3)
    }
}

/// One side of the "sound" brackets: a 70° arc opening left (side -1) or right (side 1).
private struct Arc: Shape {
    let side: Double
    func path(in r: CGRect) -> Path {
        var p = Path()
        let mid = side > 0 ? 0.0 : 180.0
        p.addArc(center: CGPoint(x: r.midX, y: r.midY), radius: r.width / 2,
                 startAngle: .degrees(mid - 35), endAngle: .degrees(mid + 35), clockwise: false)
        return p
    }
}

/// Where the view's window is on screen (for following the pointer) and whether it can be seen.
private struct WindowFrameReader: NSViewRepresentable {
    @Binding var frame: CGRect
    @Binding var visible: Bool

    final class Coordinator {
        var observers: [NSObjectProtocol] = []
        weak var window: NSWindow?
        deinit { observers.forEach(NotificationCenter.default.removeObserver) }
    }

    func makeCoordinator() -> Coordinator { Coordinator() }

    func makeNSView(context: Context) -> NSView {
        let v = NSView()
        DispatchQueue.main.async { update(v, context.coordinator) }
        return v
    }

    func updateNSView(_ v: NSView, context: Context) {
        DispatchQueue.main.async { update(v, context.coordinator) }
    }

    private func update(_ v: NSView, _ c: Coordinator) {
        guard let w = v.window else {
            if visible { visible = false }
            return
        }
        if c.window !== w {  // watch this window being shown, hidden, covered, moved
            c.observers.forEach(NotificationCenter.default.removeObserver)
            c.window = w
            let names: [Notification.Name] = [NSWindow.didChangeOcclusionStateNotification, NSWindow.willCloseNotification,
                                              NSWindow.didMoveNotification]
            c.observers = names.map { name in
                NotificationCenter.default.addObserver(forName: name, object: w, queue: .main) { n in
                    if n.name == NSWindow.willCloseNotification { visible = false } else { update(v, c) }
                }
            }
        }
        let f = w.convertToScreen(v.convert(v.bounds, to: nil))
        if f != frame { frame = f }
        let vis = w.isVisible && w.occlusionState.contains(.visible)
        if vis != visible { visible = vis }
    }
}
