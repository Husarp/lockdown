"""The 2 safety rules for the cover window: Lockdown controls only its own cover window, and a visible cover with no
screen up is hidden.
Reason: a test run once found the installed app's cover by title alone and showed the cover.
Defines: STRAY_CHECK_SEC, own_window(title, user32), hide_stray(...), watch_stray(...)."""
import ctypes
import os
import threading
import time
from ctypes import wintypes

STRAY_CHECK_SEC = 2.0      # how often the agent checks for its cover on screen with no screen up


def own_window(title: str, user32) -> int:
    """This process's top-level window with exactly this title, or 0; other processes' windows are skipped."""
    mine, owner = os.getpid(), wintypes.DWORD()
    hwnd = user32.FindWindowExW(None, None, None, title)
    while hwnd:
        user32.GetWindowThreadProcessId(hwnd, ctypes.pointer(owner))
        if owner.value == mine:
            return hwnd
        hwnd = user32.FindWindowExW(None, hwnd, None, title)
    return 0


def hide_stray(overlay, host, find, visible, log) -> bool:
    """Hides the cover when it is visible while the Overlay has no screen up; True when it did."""
    if overlay.shown or overlay.on_screen:
        return False
    hwnd = find()
    if not hwnd or not visible(hwnd):
        return False
    host.hide()
    log("overlay: cover hidden (visible with no screen up)")
    return True


def watch_stray(overlay, host, find, visible, log, every: float = STRAY_CHECK_SEC) -> threading.Thread:
    """hide_stray every `every` seconds on a daemon thread, for as long as the agent runs."""
    def run():
        while True:
            time.sleep(every)
            try:
                hide_stray(overlay, host, find, visible, log)
            except Exception as error:
                log(f"overlay stray check: {error}")
    thread = threading.Thread(target=run, name="lockdown-cover-stray", daemon=True)
    thread.start()
    return thread
