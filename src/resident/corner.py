"""The corner window (notices + reminder popups): the cards on it, and the thin glue that shows it.

`Corner` is plain Python and holds the truth: the ordered list of cards (oldest first, so the newest is lowest). Every
change pushes the whole list to the page as one `corner` event (the Publisher coalesces and drops repeats), shows the
window when the first card comes and hides it when the last one goes. The page (ui/corner.html + js/corner.js) draws
the list, times the notices out and tells Python what was pressed (`corner_answer`) and where the rounded cards are
(`corner_size`).

Python removes a popup's card FIRST and only then lets the reminder engine hear the answer (as the old popup did: a
challenge or question that follows can never end up behind a popup that is still up).

On Windows the window stays hidden until its page is ready and the first card region is installed. Cards that come
earlier wait for the page; the agent sends Windows notifications while the page is not ready (`page_ok`).

`CornerHost` is the Win32 / pywebview glue (bottom-right of the work area of the monitor with the window in front,
topmost, never takes the focus). It is kept thin; the maths is in `corner_rect`."""
import itertools
import sys
import threading

CARD_W = 360          # css px: the window is this wide (cards fit it without a sideways scroll)
SCROLLBAR_W = 8       # css px: matches the corner page's WebView scrollbar
MARGIN = 12           # css px between the window and the work area's edge
MAX_BUTTONS = 5
NOTICE_MS = 8000      # a notice leaves by itself after this (the page times it; it holds while the mouse is over it)
DEFAULT_WORK = (0, 0, 1920, 1040)       # when Windows can't be asked: a plain 1080p screen minus a taskbar


def corner_rect(work, height_css: float, dpr: float = 1.0, margin: int = MARGIN):
    """(x, y, w, h) in physical pixels for a window `CARD_W` css px wide and `height_css` tall in the bottom-right of the
    work area `work` = (left, top, right, bottom). Never taller than the work area, never off its top."""
    left, top, right, bottom = work
    m = round(margin * dpr)
    w = round(CARD_W * dpr)
    h = min(round(height_css * dpr), max(1, bottom - top - 2 * m))
    return right - m - w, bottom - m - h, w, h


def _clean_buttons(buttons) -> list[dict]:
    """The popup buttons as the page draws them: the first is filled, a "dismiss" is the small dark one."""
    out = []
    for i, (label, action) in enumerate(list(buttons)[:MAX_BUTTONS]):
        style = "dismiss" if action == "dismiss" else ("primary" if i == 0 else "outline")
        out.append({"label": str(label), "action": str(action), "style": style})
    return out


class Corner:
    """The cards. Thread-safe: reminders, workers and the page's calls all arrive on different threads.

    publisher: has `publish(event, payload)` (the corner window's Publisher).   host: `show()`, `hide()`, `place(h, dpr, outlines)`.
    spawn(fn): runs a notice's button callback off the calling thread.
    page_ready: is the page known to work? The agent passes False: the window is then only shown after `page_loaded()`."""

    def __init__(self, publisher=None, host=None, spawn=None, log=None, page_ready=True, schedule=None):
        self.publisher, self.host = publisher, host
        self._page_ok = bool(page_ready)
        self.spawn = spawn or _spawn
        self._schedule = schedule or self._timer
        self.log = log or (lambda text: None)
        self._lock = threading.RLock()
        self._host_lock = threading.Lock()
        self._cards: list[dict] = []        # what the page shows, oldest first
        self._meta: dict[str, dict] = {}    # key -> {"callbacks"} (never sent to the page)
        self._ids = itertools.count(1)
        self._seq = 0                       # counts the changes: the page ignores a list older than the one it has
        self._shown = False
        self._pending_size = None
        self.height = 0
        self.popup_sink = None              # fn(key, action): the reminder engine hears the answer (on its worker)

    # ------------------------------------------------------------------ adding and removing (any thread)
    def popup(self, key: str, title: str, text: str, buttons):
        """A reminder popup under `key` (a popup already there with that key goes first; this one is the newest)."""
        card = {"key": key, "id": next(self._ids), "kind": "popup", "title": str(title), "text": str(text),
                "buttons": _clean_buttons(buttons)}
        with self._lock:
            self._drop(key)
            self._cards.append(card)
        self._changed()

    def notice(self, message: str, actions=(), sticky: bool = False, *, key: str | None = None,
               warning=False, title: str | None = None, tone: str | None = None, since: str | None = None,
               guard: bool = False) -> str:
        """An in-app notice. `actions`: [(label, callback)] or [(label, callback, style)]; sticky = it stays until a click
        dismisses it or a button is pressed. title: instead of "Lockdown" (the text may then hold "• " lines).
        tone: "ok" / "bad" colours its edge. since: when it began (ISO), shown as its age. guard: its buttons ignore a
        click in the first moment (the card came up under the mouse), and only the ✕ dismisses it."""
        actions = list(actions)[:MAX_BUTTONS]
        key = key or f"notice:{next(self._ids)}"
        card = {"key": key, "id": next(self._ids), "kind": "notice", "text": str(message), "sticky": bool(sticky),
                "ms": NOTICE_MS, "buttons": [{"label": str(label), "action": f"act:{i}",
                                              "style": style[0] if style else
                                              "primary" if i == 0 and len(actions) > 1 else "outline"}
                                             for i, (label, _fn, *style) in enumerate(actions)]}
        card.update({name: value for name, value in
                     (("title", title), ("tone", tone), ("since", since), ("guard", guard)) if value})
        with self._lock:
            self._drop(key)
            self._cards.append(card)
            self._meta[key] = {"callbacks": [action[1] for action in actions]}
        if warning and not sticky and not actions:
            self._schedule(NOTICE_MS / 1000, lambda: self._expire_notice(key, card["id"]))
        self._changed(warning=warning)
        return key

    @staticmethod
    def _timer(seconds, callback):
        timer = threading.Timer(seconds, callback)
        timer.daemon = True
        timer.start()

    def _expire_notice(self, key, card_id):
        with self._lock:
            found = any(c["key"] == key and c["id"] == card_id for c in self._cards) and self._drop(key)
        if found:
            self._changed()

    def warning(self, message: str) -> bool:
        if not self._page_ok or self.host is None:
            return False
        key = "notice:warnings"
        try:
            self.notice(" • ".join(message.splitlines()), key=key, warning=True)
        except Exception:
            self.remove(key)
            raise
        return True

    def remove(self, key: str) -> bool:
        with self._lock:
            found = self._drop(key)
        if found:
            self._changed()
        return found

    def has(self, key: str) -> bool:
        with self._lock:
            return any(c["key"] == key for c in self._cards)

    def cards(self) -> list[dict]:
        with self._lock:
            return [dict(c) for c in self._cards]

    def _drop(self, key: str):
        before = len(self._cards)
        self._cards = [c for c in self._cards if c["key"] != key]
        self._meta.pop(key, None)
        return len(self._cards) != before

    # ------------------------------------------------------------------ to the page and the window
    def payload(self) -> dict:
        """The whole list as the page gets it (a `corner` push / `corner_ready`), numbered."""
        with self._lock:
            return {"seq": self._seq, "cards": [dict(c) for c in self._cards]}

    def _changed(self, *, warning=False):
        with self._lock:
            self._seq += 1
            payload = {"seq": self._seq, "cards": [dict(c) for c in self._cards]}
        if self.publisher is not None:
            self.publisher.publish("corner", payload)
        self._sync_host(warning=warning)

    @property
    def page_ok(self) -> bool:
        """Has the page said it works? (Until then nothing should count on a card being seen.)"""
        return self._page_ok

    def page_loaded(self):
        """The page has loaded and drawn the cards (its `page_ready` call): the window may be shown from now on."""
        if self._page_ok:
            return
        self._page_ok = True
        self._sync_host()

    def _sync_host(self, *, warning=False):
        """Show the window when there are cards, hide it when there are none (self-correcting: it looks at the cards as
        they are NOW, so two threads racing here still end right). Never before the page is ready."""
        if self.host is None:
            return
        with self._host_lock:
            wanted = bool(self._cards)
            if wanted and (warning or not self._shown):
                if not self._page_ok:
                    return
                if warning:
                    getattr(self.host, "show_warning", self.host.show)()
                    self._shown = True
                else:
                    self._shown = self._guard(self.host.show)
                if self._shown and self._pending_size is not None:
                    seq, args = self._pending_size
                    self._pending_size = None
                    if seq is None or seq == self._seq:
                        self._guard(self.host.place, *args)
            elif not wanted:
                self._pending_size = None
                self.height = 0
                if self._shown:
                    self._shown = False
                    self._guard(self.host.hide)

    def _guard(self, fn, *args):
        try:
            fn(*args)
            return True
        except Exception as error:      # a window glitch must never stop a reminder
            self.log(f"corner window: {error}")
            return False

    def ready(self) -> dict:
        """What the page asks for when it has loaded: the cards as they are now (it may have missed a push)."""
        return self.payload()

    def page_size(self, height: float, dpr: float = 1.0, outlines=(), seq=None):
        """Resize and shape the window to the stack of cards, in CSS pixels."""
        if height <= 0:
            return
        with self._host_lock:
            if not self._cards or (seq is not None and seq != self._seq):
                return
            self.height = height
            if self.host is not None and self._shown:
                return self._guard(self.host.place, height, dpr, outlines)
            else:
                self._pending_size = (seq, (height, dpr, outlines))

    # ------------------------------------------------------------------ answers from the page
    def answer(self, key: str, action: str):
        """A button on a card (or its ✕). The card is taken down FIRST (and the window hidden if it was the last), then
        the answer is acted on. Raises ValueError for a key that isn't up or a button the card doesn't have."""
        with self._lock:
            card = next((c for c in self._cards if c["key"] == key), None)
            if card is None:
                raise ValueError("That is not on screen any more.")
            allowed = [b["action"] for b in card["buttons"]]
            if card["kind"] == "notice":
                allowed.append("close")
            if action not in allowed:     # (a strict break has no ✕: "dismiss" is refused for it)
                raise ValueError("That button is not on this card.")
            meta = self._meta.get(key, {})
            self._drop(key)
        self._changed()                    # <- the card and the window are gone before anything below can show a challenge or question
        if card["kind"] == "notice":
            if action.startswith("act:"):
                callbacks = meta.get("callbacks", [])
                index = int(action[4:])
                if index < len(callbacks):
                    self.spawn(callbacks[index])
            return None
        self._answer(key, action)
        return None

    def _answer(self, key: str, action: str):
        if self.popup_sink is not None:
            self.popup_sink(key, action)


def _spawn(fn):
    threading.Thread(target=fn, name="lockdown-notice-action", daemon=True).start()


# ====================================================================== the window (Windows only, thin glue)

WS_EX_NOACTIVATE, WS_EX_TOOLWINDOW, WS_EX_APPWINDOW, GWL_EXSTYLE = 0x08000000, 0x80, 0x40000, -20
HWND_TOPMOST, SWP_NOACTIVATE, SW_HIDE, SW_SHOWNOACTIVATE = -1, 0x10, 0, 4


def foreground_work_area():
    """The work area (screen minus the taskbar) of the monitor with the window in front, (l, t, r, b) in physical
    pixels; None off Windows or when it can't be read."""
    if not sys.platform.startswith("win"):
        return None
    try:
        import ctypes
        from ctypes import wintypes

        class MONITORINFO(ctypes.Structure):
            _fields_ = [("cbSize", wintypes.DWORD), ("rcMonitor", wintypes.RECT), ("rcWork", wintypes.RECT),
                        ("dwFlags", wintypes.DWORD)]

        user32 = ctypes.WinDLL("user32")
        user32.GetForegroundWindow.restype = wintypes.HWND
        user32.MonitorFromWindow.argtypes = [wintypes.HWND, wintypes.DWORD]
        user32.MonitorFromWindow.restype = wintypes.HANDLE
        user32.GetMonitorInfoW.argtypes = [wintypes.HANDLE, ctypes.POINTER(MONITORINFO)]
        monitor = user32.MonitorFromWindow(user32.GetForegroundWindow(), 1)    # MONITOR_DEFAULTTOPRIMARY
        info = MONITORINFO(cbSize=ctypes.sizeof(MONITORINFO))
        if monitor and user32.GetMonitorInfoW(monitor, ctypes.byref(info)):
            r = info.rcWork
            return r.left, r.top, r.right, r.bottom
    except Exception:
        pass
    return None


def window_hwnd(window):
    """Read the existing WinForms handle without creating a window."""
    if sys.platform == "win32":
        native = getattr(window, "native", None)
        if native is not None and native.IsHandleCreated:
            return native.Handle.ToInt64()
    return 0


def _clip_cards(user32, hwnd, outlines, dpr, scrollbar=(0, 0, 0, 0)):
    """Match the native window and hit area to the rounded cards and any scrollbar in the WebView."""
    import ctypes
    from ctypes import wintypes

    gdi32 = ctypes.WinDLL("gdi32")
    gdi32.CreateRectRgn.argtypes = [ctypes.c_int] * 4
    gdi32.CreateRoundRectRgn.argtypes = [ctypes.c_int] * 6
    gdi32.CreateRectRgn.restype = gdi32.CreateRoundRectRgn.restype = wintypes.HANDLE
    gdi32.CombineRgn.argtypes = [wintypes.HANDLE] * 3 + [ctypes.c_int]
    gdi32.DeleteObject.argtypes = [wintypes.HANDLE]
    user32.SetWindowRgn.argtypes = [wintypes.HWND, wintypes.HANDLE, wintypes.BOOL]

    region = gdi32.CreateRectRgn(*scrollbar)
    if not region:
        return False
    try:
        for left, top, right, bottom, radius in outlines:
            bounds = [round(edge * dpr) for edge in (left, top, right, bottom)]
            diameter = max(1, round(2 * radius * dpr))
            card = gdi32.CreateRoundRectRgn(*bounds, diameter, diameter)
            if not card:
                return False
            try:
                if not gdi32.CombineRgn(region, region, card, 2):   # RGN_OR
                    return False
            finally:
                gdi32.DeleteObject(card)
        if user32.SetWindowRgn(hwnd, region, True):
            region = None                    # Windows now owns the region.
            return True
        return False
    finally:
        if region:
            gdi32.DeleteObject(region)


def _disable_backdrop(hwnd):
    """pywebview sets a DWM system backdrop on WinForms windows. The corner only uses the WebView surface."""
    import ctypes
    from ctypes import wintypes

    setting = ctypes.c_int(1)    # DWMSBT_NONE
    apply = ctypes.WinDLL("dwmapi").DwmSetWindowAttribute
    apply.argtypes = [wintypes.HWND, wintypes.DWORD, ctypes.c_void_p, wintypes.DWORD]
    apply(hwnd, 38, ctypes.byref(setting), ctypes.sizeof(setting))    # DWMWA_SYSTEMBACKDROP_TYPE (Windows 11)


class CornerHost:
    """Shows / hides / places the pywebview window `window` ("Lockdown notices"). With Win32 it is placed with
    SWP_NOACTIVATE and WS_EX_NOACTIVATE | WS_EX_TOOLWINDOW (never takes the focus, no taskbar button)."""

    def __init__(self, window, work_area=foreground_work_area):
        self.window, self._work_area = window, work_area
        self.work = DEFAULT_WORK
        self.size = (CARD_W, 120)
        self.dpr = 1.0
        self.outlines = ()

    def show(self):
        self.work = self._work_area() or self.work       # the monitor with the window in front, as it is now
        self._on_window_thread(self._put)

    def show_warning(self):
        self.show()

    def place(self, height_css: float, dpr: float = 1.0, outlines=()):
        self.size, self.dpr, self.outlines = (CARD_W, height_css), dpr, outlines
        self._on_window_thread(self._put)

    def hide(self):
        self.outlines = ()
        self._on_window_thread(self._hide)

    def _hide(self):
        hwnd = self._hwnd()
        if hwnd:
            import ctypes
            from ctypes import wintypes
            show = ctypes.WinDLL("user32").ShowWindow
            show.argtypes = [wintypes.HWND, ctypes.c_int]
            show(hwnd, SW_HIDE)
        else:
            self.window.hide()

    def _on_window_thread(self, fn):
        native = getattr(self.window, "native", None)
        if sys.platform == "win32" and getattr(native, "InvokeRequired", False):
            from System import Action
            native.Invoke(Action(fn))
        else:
            fn()

    def _put(self):
        x, y, w, h = corner_rect(self.work, self.size[1], self.dpr)
        hwnd = self._hwnd()
        if not hwnd:
            if sys.platform == "win32":
                raise OSError("Missing corner HWND")
            self.window.resize(round(w / self.dpr), round(h / self.dpr))
            self.window.move(x, y)
            self.window.show()
            return
        import ctypes
        from ctypes import wintypes
        user32 = ctypes.WinDLL("user32")
        user32.GetWindowLongW.argtypes = [wintypes.HWND, ctypes.c_int]
        user32.SetWindowLongW.argtypes = [wintypes.HWND, ctypes.c_int, ctypes.c_long]
        user32.SetWindowPos.argtypes = [wintypes.HWND, wintypes.HWND, ctypes.c_int, ctypes.c_int, ctypes.c_int,
                                        ctypes.c_int, wintypes.UINT]
        user32.IsWindowVisible.argtypes = [wintypes.HWND]
        user32.ShowWindow.argtypes = [wintypes.HWND, ctypes.c_int]
        style = user32.GetWindowLongW(hwnd, GWL_EXSTYLE) & 0xFFFFFFFF
        # (WS_EX_APPWINDOW off: WinForms sets it on every form, and it forces a taskbar button even on a tool window)
        wanted = (style | WS_EX_NOACTIVATE | WS_EX_TOOLWINDOW) & ~WS_EX_APPWINDOW
        if wanted != style:
            user32.SetWindowLongW(hwnd, GWL_EXSTYLE, ctypes.c_long(wanted).value)
            if (user32.GetWindowLongW(hwnd, GWL_EXSTYLE) & 0xFFFFFFFF) != wanted:
                raise OSError("Could not apply corner window styles")
        if not self.outlines:
            return                          # Never expose the rectangular host while waiting for the page.
        if not user32.SetWindowPos(hwnd, HWND_TOPMOST, x, y, w, h, SWP_NOACTIVATE):
            raise OSError("Could not position corner window")
        scrollbar = (0, 0, 0, 0)
        if h < round(self.size[1] * self.dpr):
            scrollbar = (w - round(SCROLLBAR_W * self.dpr), 0, w, h)
        if not _clip_cards(user32, hwnd, self.outlines, self.dpr, scrollbar):
            raise OSError("Could not clip corner window")
        if not user32.IsWindowVisible(hwnd):
            _disable_backdrop(hwnd)
            # ShowWindow sends WM_SHOWWINDOW so the WinForms WebView2 control starts drawing.
            user32.ShowWindow(hwnd, SW_SHOWNOACTIVATE)
            if not user32.IsWindowVisible(hwnd):
                raise OSError("Could not show corner window")

    def _hwnd(self):
        try:
            return window_hwnd(self.window)
        except Exception:
            return 0
