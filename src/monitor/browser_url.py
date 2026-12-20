"""Bounded UI Automation probes of a browser window's chrome.

Only the probe thread owns COM controls. The family selectors beyond the
original Chrome and Firefox selectors are provisional pending Windows captures.
"""
import sys
import threading
from collections import OrderedDict, deque
from contextlib import contextmanager
from dataclasses import dataclass, field, replace

import uiautomation as auto

from monitor.address import classify_address
from monitor.browser_catalog import BROWSERS, BrowserIdentity, identify

SEARCH_DEPTH = 10
_MAX_CONTROLS = 160
_MAX_SPLIT_CONTROLS = 64
_MAX_SPLIT_SIBLINGS = 256
_MAX_WINDOWS = 64
_READ_TIMEOUT = 0.3
_EDITS = {"EditControl", "ComboBoxControl"}
_ADDRESS_IDS = {"urlbar-input", "urlbar", "addressbar", "address-bar", "address-and-search-bar",
                "omnibox", "location-bar", "locationbar"}
_NAV_IDS = {"nav-bar", "navigation-bar", "navigation-toolbar", "address-toolbar", "omnibox-container"}
_TAB_IDS = {"tabbrowser-tabs", "tabstrip", "tab-strip", "vertical-tabs"}
_FIREFOX_PANELS = "tabbrowser-tabpanels"
_CONTENT_IDS = {"appcontent", _FIREFOX_PANELS, "webview", "browser"}
_CONTENT_CLASSES = {"chrome_renderwidgethosthwnd", "internet explorer_server", "webview", "webview2"}
_TAB_URL_IDS = {"selected-tab-url", "tab-url"}


@dataclass(frozen=True)
class ChromeRead:
    url: str | None = None
    host: str | None = None
    tab_token: tuple | None = None
    window_class: str = "unknown"
    stage: str = "window"
    reason: str | None = None
    sampled: bool = True
    count: int | None = None
    split_urls: tuple[str, ...] = ()


def _key(control, name):
    value = getattr(control, name, "")
    return value.casefold() if isinstance(value, str) else ""


def _window_class(window):
    value = _key(window, "ClassName")
    if value in {"chrome_widgetwin_0", "chrome_widgetwin_1", "chrome_widgetwin_2"}:
        return "Chrome_WidgetWin_" + value[-1]
    if value == "mozillawindowclass":
        return "MozillaWindowClass"
    if value in {"applicationframewindow", "winuidesktopwin32windowclass"}:
        return value
    return "other"


def _chrome(window, include_split=False):
    """Breadth-first scan of browser chrome; never descend into a page or renderer."""
    pending = deque([(window, 0, False)])
    visited = 0
    while pending and visited < _MAX_CONTROLS:
        control, depth, nav = pending.popleft()
        visited += 1
        kind = control.ControlTypeName
        aid = _key(control, "AutomationId")
        cls = _key(control, "ClassName")
        if include_split and aid == _FIREFOX_PANELS:
            yield control, kind, aid, cls, False
            continue
        if depth and (kind == "DocumentControl" or cls in _CONTENT_CLASSES
                      or (aid in _CONTENT_IDS and not (include_split and aid in {"browser", "appcontent"}))):
            continue
        nav = nav or aid in _NAV_IDS or cls in {"navigationtoolbar", "locationbarview", "omniboxcontainer"}
        yield control, kind, aid, cls, nav
        # Firefox puts many inactive popup menus before the tab panels. Their
        # children can fill the probe budget without supplying a browser address.
        if (depth < SEARCH_DEPTH and kind not in {"EditControl", "TabItemControl", "HyperlinkControl"}
                and not (include_split and kind == "MenuControl")):
            child = control.GetFirstChildControl()
            while child is not None and visited + len(pending) < _MAX_CONTROLS:
                pending.append((child, depth + 1, nav))
                child = child.GetNextSiblingControl()


def _visible_panel_children(panels, *, raw=False):
    """Keep inactive Firefox tabs out of the budget before walking either pane."""
    element = None if raw else getattr(panels, "Element", None)
    if element is not None:
        try:
            from uiautomation.uiautomation import _AutomationClient

            client = _AutomationClient.instance().IUIAutomation
            visible = client.CreatePropertyCondition(auto.PropertyId.IsOffscreenProperty, False)
            children = element.FindAll(2, visible)   # TreeScope_Children
            if children.Length:
                return [auto.Control.CreateControlFromElement(children.GetElement(i))
                        for i in range(min(children.Length, _MAX_SPLIT_CONTROLS))]
        except Exception:
            pass
    result = []
    child = panels.GetFirstChildControl()
    for _ in range(_MAX_SPLIT_SIBLINGS):
        if child is None or len(result) >= _MAX_SPLIT_CONTROLS:
            break
        if not child.IsOffscreen:
            result.append(child)
        child = child.GetNextSiblingControl()
    return result


def _find_firefox_panels(window):
    """Firefox normally exposes its tab panel container directly under the window."""
    element = getattr(window, "Element", None)
    if element is not None:
        try:
            from uiautomation.uiautomation import _AutomationClient

            client = _AutomationClient.instance().IUIAutomation
            known_id = client.CreatePropertyCondition(auto.PropertyId.AutomationIdProperty, _FIREFOX_PANELS)
            direct = element.FindFirst(2, known_id)   # TreeScope_Children
            if direct:
                return auto.Control.CreateControlFromElement(direct)
        except Exception:
            pass
    return next((control for control, _kind, aid, _cls, _nav in _chrome(window, True)
                 if aid == _FIREFOX_PANELS), None)


def _document_url(doc):
    for pattern_name in ("GetValuePattern", "GetLegacyIAccessiblePattern"):
        try:
            pattern = getattr(doc, pattern_name)()
            value = pattern.Value if pattern is not None else None
        except Exception:
            continue
        url, host = classify_address(value)
        if url:
            return url if host and url.lower().startswith(("http://", "https://")) else None
    return None


def _firefox_split_urls(panels, known_panes=()):
    """Read browser-supplied URLs from two side-by-side top-level documents."""
    if panels.IsOffscreen:
        return (), ()
    # Keep the two pane containers, not URLs or child documents. This avoids
    # repeatedly walking a large legacy tab deck and still reads each new page.
    panes = known_panes if all(not pane.IsOffscreen for pane in known_panes) else ()
    children = panes or _visible_panel_children(panels)
    urls, verified = _urls_from_panes(children)
    if not urls and not verified:
        # The MSAA bridge can flatten or omit a visible panel in FindAll.
        # A browser tabpanel occupying only part of its deck warrants a raw
        # walk. Avoid that slower pass for normal single-tab browsing.
        for child in children:
            if child is None or not _key(child, "AutomationId").startswith("tabpanel-"):
                continue
            width = panels.BoundingRectangle.right - panels.BoundingRectangle.left
            rect = child.BoundingRectangle
            if 0 < rect.right - rect.left < width * 0.9:
                return _urls_from_panes(_visible_panel_children(panels, raw=True))
    return urls, verified


def _urls_from_panes(children):
    pending = deque((pane, pane) for pane in children if pane is not None)
    documents = []
    visited = 0
    while pending:
        pane, control = pending.popleft()
        visited += 1
        if control.IsOffscreen:
            continue
        if control.ControlTypeName == "DocumentControl":
            rect = control.BoundingRectangle
            if rect.left < rect.right and rect.top < rect.bottom:
                documents.append((control, rect, pane))
            continue   # Never inspect anything inside a web page, including frames.
        child = control.GetFirstChildControl()
        while child is not None and visited + len(pending) < _MAX_SPLIT_CONTROLS:
            pending.append((pane, child))
            child = child.GetNextSiblingControl()
    if len(documents) != 2:
        return (), ()
    (left, a, left_pane), (right, b, right_pane) = sorted(documents, key=lambda doc: doc[1].left)
    if a.right > b.left or min(a.bottom, b.bottom) <= max(a.top, b.top):
        return (), ()
    verified_panes = ()
    if left_pane is not right_pane and left_pane is not left and right_pane is not right:
        verified_panes = (left_pane, right_pane)
    return tuple(url for doc in (left, right) if (url := _document_url(doc))), verified_panes


def _stage(kind, aid, cls, nav, family):
    if kind not in _EDITS:
        return None
    if ("search" in aid and aid != "address-and-search-bar") or "searchbox" in cls or "find" in aid:
        return None
    if ((family == "mozilla" and kind == "ComboBoxControl" and aid == "urlbar-input")
            or (family == "chromium" and kind == "EditControl" and cls.endswith("omniboxviewviews"))):
        return "fast-selector"
    if aid in _ADDRESS_IDS:
        return "address-id"
    if nav:
        return "navigation-value"
    return None


def _address(control, stage):
    if getattr(control, "IsOffscreen", False):
        return None, None, "bar-hidden"
    if getattr(control, "HasKeyboardFocus", False):
        return None, None, "address-edit"
    get_value = getattr(control, "GetValuePattern", None)
    pattern = get_value() if get_value else control.GetPattern(auto.PatternId.ValuePattern)
    url, host = classify_address(pattern.Value if pattern is not None else None)
    if url and stage in {"navigation-value", "selected-tab"}:
        # A generic edit needs stronger evidence than a browser address field.
        scheme, sep, _rest = url.partition(":")
        if not (sep and (host is None or scheme.casefold() in {"http", "https"})):
            return None, None, "invalid-value"
    return url, host, None if url else "invalid-value"


def _tab_items(strip):
    child = strip.GetFirstChildControl()
    for _ in range(_MAX_CONTROLS):
        if child is None:
            break
        if child.ControlTypeName == "TabItemControl":
            yield child
        child = child.GetNextSiblingControl()


def _selected(strips):
    selected = []
    for strip in strips:
        get_selection = getattr(strip, "GetSelectionPattern", None)
        pattern = get_selection() if get_selection else None
        if pattern is not None:
            selected.extend(item for item in pattern.GetSelection() if item.ControlTypeName == "TabItemControl")
        else:
            for item in _tab_items(strip):
                item_pattern = item.GetSelectionItemPattern()
                if item_pattern is not None and item_pattern.IsSelected:
                    selected.append(item)
                if len(selected) > 1:
                    return None, None
        if len(selected) > 1:
            return None, None
    if len(selected) != 1:
        return None, None
    item = selected[0]
    runtime = item.GetRuntimeId()
    token = tuple(runtime) if runtime else None
    return item, token


class _WindowControls:
    def __init__(self):
        self.generation = None
        self.title = ""
        self.tab_token = None
        self.window_class = "unknown"
        self.strips = []
        self.bar = None
        self.stage = "chrome"
        self.panels = None
        self.split_panes = ()


class _Probe:
    def __init__(self):
        self.windows = OrderedDict()

    def read(self, hwnd, generation, browser, title, sample=True, rebuild=False, include_split=False, report_split=None):
        include_split = include_split and browser.family == "mozilla"
        state = self._window(hwnd, generation, rebuild and not include_split)
        urls = ()
        if include_split:
            try:
                if state.panels is None:
                    state.panels = _find_firefox_panels(auto.ControlFromHandle(hwnd))
                if state.panels is not None:
                    urls, state.split_panes = _firefox_split_urls(state.panels, state.split_panes)
            except Exception:
                # Reacquire chrome on the next tick if Firefox replaced its pane tree.
                state.panels = None
                state.split_panes = ()
                state.title = ""
            if urls and report_split is not None:
                report_split(urls)
        read = self._read_address(hwnd, browser, title, sample, state, include_split, bool(urls))
        return replace(read, split_urls=urls) if urls else read

    def _window(self, hwnd, generation, rebuild):
        state = self.windows.get(hwnd) or _WindowControls()
        if state.generation != generation or rebuild:
            state = _WindowControls()
        state.generation = generation
        self.windows[hwnd] = state
        self.windows.move_to_end(hwnd)
        if len(self.windows) > _MAX_WINDOWS:
            self.windows.popitem(last=False)
        return state

    def _read_address(self, hwnd, browser, title, sample, state, include_split, split_visible):
        # A cached strip gives us a same-title switch signal even between address
        # samples. If a proxy was invalidated, reacquire chrome in this call.
        try:
            # Firefox's legacy provider can make a scan of all selected tab
            # items slower than the entire sampling window. With visible pane
            # URLs already known, sample the live address without that scan.
            _item, token = (None, None) if split_visible else _selected(state.strips)
            changed = not title or title != state.title or token != state.tab_token
            if not split_visible and not sample and not changed:
                return ChromeRead(tab_token=token, window_class=state.window_class, sampled=False)
            if state.bar is not None and (split_visible or not changed):
                url, host, reason = _address(state.bar, state.stage)
                if url or reason == "address-edit":
                    state.title, state.tab_token = title, token
                    return ChromeRead(url, host, token, state.window_class, state.stage, reason)
        except Exception:
            pass

        try:
            return self._discover(hwnd, browser, title, state, include_split, split_visible)
        except Exception as exc:
            state.bar = None
            state.strips = []
            state.tab_token = None
            state.panels = None
            state.split_panes = ()
            return ChromeRead(window_class=state.window_class, stage="chrome", reason=_automation_error(exc))

    def _discover(self, hwnd, browser, title, state, include_split, split_visible):
        state.title = title
        state.bar = None
        window = auto.ControlFromHandle(hwnd)
        if window is None:
            state.panels = None
            state.split_panes = ()
            return ChromeRead(reason="window-unavailable")
        state.window_class = _window_class(window)
        candidates = {stage: [] for stage in ("fast-selector", "address-id", "navigation-value")}
        state.strips = []
        if callable(getattr(window, "GetFirstChildControl", None)):
            for control, kind, aid, cls, nav in _chrome(window, include_split):
                if include_split and aid == _FIREFOX_PANELS:
                    if state.panels is None:
                        state.panels = control
                if kind == "TabControl" or aid in _TAB_IDS or cls.endswith("tabstrip"):
                    state.strips.append(control)
                stage = _stage(kind, aid, cls, nav, browser.family)
                if stage:
                    candidates[stage].append(control)
        else:
            # Compatibility with selector-only UIA adapters. The native UIA
            # object supports chrome traversal and uses the scoped path above.
            if browser.family == "mozilla":
                bar = window.ComboBoxControl(AutomationId="urlbar-input", searchDepth=SEARCH_DEPTH)
            else:
                bar = window.EditControl(searchDepth=SEARCH_DEPTH,
                                         Compare=lambda c, _depth: c.ClassName.endswith("OmniboxViewViews"))
            if bar.Exists(0, 0):
                candidates["fast-selector"].append(bar)

        try:
            item, token = (None, None) if split_visible else _selected(state.strips)
        except Exception:
            item, token = None, None
            state.strips = []
        state.tab_token = token
        stage, reason = "chrome", "bar-unavailable"
        for candidate_stage, controls in candidates.items():
            matches = []
            for control in controls:
                try:
                    url, host, failure = _address(control, candidate_stage)
                except Exception as exc:
                    url, host, failure = None, None, _automation_error(exc)
                if url or failure == "address-edit":
                    matches.append((control, url, host, failure))
                stage, reason = candidate_stage, failure
            if len(matches) == 1:
                control, url, host, failure = matches[0]
                if candidate_stage != "navigation-value" and len(controls) == 1:
                    state.bar, state.stage = control, candidate_stage
                return ChromeRead(url, host, token, state.window_class, candidate_stage, failure)
            if len(matches) > 1:
                return ChromeRead(tab_token=token, window_class=state.window_class,
                                  stage=candidate_stage, reason="ambiguous-controls")
        if item is not None and _key(item, "AutomationId") in _TAB_URL_IDS:
            url, host, failure = _address(item, "selected-tab")
            if url:
                return ChromeRead(url, host, token, state.window_class, "selected-tab")
            stage, reason = "selected-tab", failure
        return ChromeRead(tab_token=token, window_class=state.window_class, stage=stage, reason=reason)

    def count(self, hwnd, browser):
        window = auto.ControlFromHandle(hwnd)
        if window is None or browser.family != "chromium":
            return ChromeRead()
        counts = [sum(1 for _ in _tab_items(control)) for control, kind, aid, cls, _ in _chrome(window)
                  if kind == "TabControl" or aid in _TAB_IDS or cls.endswith("tabstrip")]
        counts = [count for count in counts if count]
        return ChromeRead(count=counts[0] if len(counts) == 1 else None)


def _automation_error(exc):
    if isinstance(exc, TimeoutError):
        return "uia-timeout"
    hresult = getattr(exc, "hresult", 0) or 0
    return {
        0x80040201: "element-unavailable",
        0x80010108: "provider-disconnected",
        0x80131505: "uia-timeout",
    }.get(hresult & 0xffffffff, "uia-error")


@contextmanager
def _com_probe():
    if sys.platform == "win32":
        import comtypes

        # All probe threads use the MTA. uiautomation's shared client and
        # walker can then service calls from any probe without an STA pump.
        comtypes.CoInitializeEx(comtypes.COINIT_MULTITHREADED)
        try:
            yield
        finally:
            comtypes.CoUninitialize()
    else:
        yield


@dataclass
class _Request:
    method: str
    args: tuple
    done: threading.Event = field(default_factory=threading.Event)
    result: ChromeRead | None = None
    split_urls: tuple[str, ...] = ()


class _ProbeLane:
    """One lazy COM thread per reader. A stuck provider cannot queue up more COM work."""
    def __init__(self):
        self._condition = threading.Condition()
        self._thread = None
        self._request = None

    def call(self, method, *args):
        with self._condition:
            if self._request is not None:
                return ChromeRead(stage="uia", reason="uia-busy")
            request = self._request = _Request(method, args)
            if self._thread is None:
                self._thread = threading.Thread(target=self._run, name="browser-uia", daemon=True)
                self._thread.start()
            self._condition.notify()
        if not request.done.wait(_READ_TIMEOUT):
            return ChromeRead(stage="uia", reason="uia-timeout", split_urls=request.split_urls)
        return request.result

    def _run(self):
        try:
            with _com_probe():
                probe = _Probe()
                try:
                    self._serve(probe)
                finally:
                    probe.windows.clear()
        except Exception:
            with self._condition:
                if request := self._request:
                    request.result = ChromeRead(reason="uia-init-error")
                    self._request = None
                    request.done.set()
                self._thread = None

    def _serve(self, probe):
        while True:
            with self._condition:
                if not self._condition.wait_for(lambda: self._request is not None, timeout=30):
                    self._thread = None
                    return
                request = self._request
            try:
                if request.method == "read":
                    result = probe.read(*request.args, report_split=lambda urls: setattr(request, "split_urls", urls))
                else:
                    result = getattr(probe, request.method)(*request.args)
            except Exception as exc:
                result = ChromeRead(reason=_automation_error(exc))
            with self._condition:
                # The caller never receives a late reading. Keep discovered
                # controls for the next fresh read, which checks the window
                # generation and selected tab again. Repeating cold discovery
                # after every timeout can prevent Firefox panes ever being read.
                request.result = result
                self._request = None
                request.done.set()


_legacy = threading.local()


class _LegacyCache:
    def clear(self):
        _legacy.lane = None


_cache = _LegacyCache()  # reset hook for callers testing the legacy entry points


def _lane():
    if getattr(_legacy, "lane", None) is None:
        _legacy.lane = _ProbeLane()
    return _legacy.lane


def _legacy_window(hwnd):
    from blocker.apps import start_time
    from monitor import win

    pid = win.window_pid(hwnd)
    path = win.pid_path(pid) if pid else ""
    if path:
        exe = win.exe_name(path)
    else:
        exe = win.snapshot_name(pid) if pid else ""
        if not exe:
            front, name = win.foreground()
            exe = name if front == hwnd else ""
    return identify(exe, path), (pid, start_time(pid) if pid else None), win.window_title(hwnd)


def browser_url(hwnd: int) -> str | None:
    """Read the active tab's address. Legacy callers supply their own fallback."""
    from monitor import win

    browser, generation, title = _legacy_window(hwnd)
    if browser:
        address = _lane().call("read", hwnd, generation, browser, title).url
        if win.window_pid(hwnd) == generation[0] and win.window_title(hwnd) == title:
            return address
    return None


def tab_count(hwnd: int) -> int | None:
    """Current Chromium tab count for last-tab preservation, when known."""
    browser, _, _ = _legacy_window(hwnd)
    if browser and browser.family == "chromium":
        return _lane().call("count", hwnd, browser).count
    return None
