"""A fake ApplicationServices + NSWorkspace, so saarthi.accessibility.AX runs on a made-up tree."""
from types import SimpleNamespace as NS

from saarthi.accessibility import AX_NO_VALUE

AX_ATTR_UNSUPPORTED = -25205


class Node:
    def __init__(self, role, children=(), **attrs):
        self.attrs = {"AXRole": role, "AXChildren": list(children), "AXPosition": (10, 10), "AXSize": (100, 20),
                      **attrs}
        self.alive = True

    def __repr__(self):
        return f"Node({self.attrs['AXRole']}, {self.attrs.get('AXDescription') or self.attrs.get('AXTitle')!r})"


class FakeAS:
    kAXValueCGPointType, kAXValueCGSizeType = 1, 2

    def __init__(self, apps: dict):
        self.apps = apps                     # pid -> app root Node
        self.errors: dict = {}               # (pid or node, attr) -> AX error code
        self.pressed: list = []

    def AXUIElementCreateApplication(self, pid):
        return self.apps[pid]

    def AXUIElementSetAttributeValue(self, el, name, value):
        return 0

    def AXUIElementCopyAttributeValue(self, el, name, _):
        for key in ((el, name), (getattr(el, "pid", None), name)):
            if key in self.errors:
                return self.errors[key], None
        if not el.alive:
            return -25202, None              # kAXErrorInvalidUIElement
        if name not in el.attrs:
            return AX_NO_VALUE if name.startswith("AXFocused") else AX_ATTR_UNSUPPORTED, None
        return 0, el.attrs[name]

    def AXValueGetValue(self, val, kind, _):
        a, b = val
        return True, (NS(x=a, y=b) if kind == self.kAXValueCGPointType else NS(width=a, height=b))

    def AXUIElementPerformAction(self, el, action):
        self.pressed.append(el)
        return 0


class FakeApp:
    def __init__(self, name, pid, bundle="com.example.app"):
        self.name, self.pid, self.bundle = name, pid, bundle

    def localizedName(self): return self.name
    def processIdentifier(self): return self.pid
    def bundleIdentifier(self): return self.bundle
    def activationPolicy(self): return 0
    def bundleURL(self): return NS(path=lambda: "/Applications/Nothing.app")


class FakeWS:
    def __init__(self, apps, front):
        self.apps, self.front = apps, front

    def runningApplications(self): return self.apps
    def frontmostApplication(self): return self.front


def app_root(pid, window=None, focus=None):
    root = Node("AXApplication")
    root.pid = pid
    if window is not None:
        root.attrs["AXFocusedWindow"] = window
        root.attrs["AXWindows"] = [window]
    else:
        root.attrs["AXWindows"] = []
    if focus is not None:
        root.attrs["AXFocusedUIElement"] = focus
    return root


def nest(depth: int, leaf: Node) -> Node:
    """leaf wrapped in `depth` AXGroups."""
    node = leaf
    for _ in range(depth):
        node = Node("AXGroup", [node])
    return node


def gmail(depth: int = 45):
    """A Chrome window: toolbar + a page with an inbox row, a Reply button and a deep reply box."""
    box = Node("AXTextArea", AXDescription="Message Body", AXValue="")
    reply = Node("AXButton", AXDescription="Reply")
    row = Node("AXRow", AXDescription="Building AI agents with Angie Jones")
    page = Node("AXWebArea", [row, reply, nest(depth - 1, box)], AXTitle="Gmail")
    toolbar = Node("AXToolbar", [Node("AXButton", AXDescription="Reload"),
                                 Node("AXTextField", AXDescription="Address and search bar", AXValue="mail.google.com")])
    win = Node("AXWindow", [toolbar, Node("AXGroup", [page])], AXTitle="Inbox - Gmail")
    return dict(win=win, page=page, box=box, reply=reply, row=row)


def make_ax(name="Google Chrome", window=None, focus=None, finder_err=None):
    from saarthi.accessibility import AX
    root = app_root(1, window, focus)
    finder_root = app_root(2, Node("AXWindow", AXTitle="Desktop"))
    fas = FakeAS({1: root, 2: finder_root})
    if finder_err is not None:
        fas.errors[(2, "AXWindows")] = finder_err
    app = FakeApp(name, 1)
    finder = FakeApp("Finder", 2, "com.apple.finder")
    ax = AX(AS=fas, ws=FakeWS([app, finder], app))
    ax.same = lambda a, b: a is not None and a is b
    return ax, fas, root
