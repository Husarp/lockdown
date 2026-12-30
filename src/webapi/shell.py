"""Api for the window's shell (BLUEPRINT 3.0): the top status line, sidebar footer, banners, save bar and the look
(theme / accent / size). Everything here is cheap: `get_status` reads a handful of settings and one COUNT, so it
stays far below the 50 ms budget even on a two-year database.

Classification: the look settings are cosmetic (ui). Starting the service, switching Lockdown back on and ending a
pause only make blocking stricter, so they are free (tighten) - nothing here can loosen a block.
"""
import re
import sys
import threading
import time

import antibypass
import pause
import ui_theme
from resident import snapshot

from . import core, service_methods
from .core import ApiError

HEARTBEAT_KEY = "service_heartbeat"     # service.HEARTBEAT_KEY (not imported: service.py pulls in the whole enforcer)
SERVICE_TIMEOUT_SEC = 15                # no heartbeat for this long = the service is not running
AUTOSAVE_KEY = "ui.autosave"            # gui/draft.py AUTOSAVE_KEY; on by default
SCALES = ("auto", "100", "90", "80", "70")      # "Interface size" (percent of the full size)
HEX_RE = re.compile(r"#[0-9a-fA-F]{6}")
MAX_CLIENT_ERROR = 600                  # characters of a page error that go to the log


def _iso(value):
    return value.isoformat(timespec="seconds") if value else None


def _service_running(db) -> bool:
    try:
        return time.time() - float(db.get_setting(HEARTBEAT_KEY, "0") or 0) < SERVICE_TIMEOUT_SEC
    except ValueError:
        return False


def _draft(ctx, db) -> dict:
    """Unsaved changes. The draft itself arrives with R18, which sets `ctx.draft_state` to a function returning
    (dirty, summary); until then nothing is ever dirty."""
    dirty, summary = False, ""
    state = getattr(ctx, "draft_state", None)
    if state is not None:
        dirty, summary = state()
    return {"dirty": bool(dirty), "autosave": db.get_setting(AUTOSAVE_KEY, "1") == "1",
            "change_summary": summary or ""}


def _status(ctx) -> dict:
    """The whole shell status (also what `status` pushes carry, as deltas): the status snapshot's page part
    (resident/snapshot.py - ONE vocabulary for this answer and the pushes) plus the clock, the draft and the tray text.
    A snapshot is built for this call (about a millisecond), so a button that just changed something answers truthfully."""
    db, now = ctx.db, ctx.now()
    snap = snapshot.build(db, now)
    return {**snap.public(), "clock_now": _iso(now), "draft": _draft(ctx, db), "tray_text": snap.tray.text,
            "pause_text": _pause_text(db)}


def _pause_text(db) -> str:
    """The tooltip of the top bar's pause icon, with the saved length (pause.next_length)."""
    length = pause.next_length(db)
    return f"Pause blocks {pause.how_long(length['minutes'])}" + (" and silence notifications" if length["silent"] else "")


# ---------------------------------------------------------------- reading

@core.read
def get_status(ctx):
    """The status snapshot's page part - running, off, pause, mode, blocks, antibypass, emergency, update,
    clock_offset (resident/snapshot.py PUBLIC_KEYS, the same words the `status` pushes use) - plus clock_now, draft
    {dirty, autosave, change_summary}, tray_text and pause_text."""
    return _status(ctx)


@core.read
def get_theme(ctx):
    """The saved look: theme (dark / amoled / light / system), accent (#RRGGBB), scale (auto / 100 / 90 / 80 / 70),
    motion (true = Reduce motion)."""
    db = ctx.db
    theme = db.get_setting(ui_theme.THEME_KEY, "") or ""
    if theme not in ui_theme.BACKGROUNDS and theme != "system":
        theme = {"light": "light", "system": "system"}.get(db.get_setting("ui.appearance", "") or "", "dark")
    accent = db.get_setting(ui_theme.ACCENT_KEY, "") or ""
    scale = db.get_setting(ui_theme.SIZE_KEY, "") or "auto"
    return {"theme": theme, "accent": accent.upper() if HEX_RE.fullmatch(accent) else ui_theme.ACCENTS["Orange"],
            "scale": scale if scale in SCALES else "auto", "accents": ui_theme.ACCENTS,
            "motion": db.get_setting("ui.reduce_motion") == "1"}      # (Settings > Reduce motion: R27)


# ---------------------------------------------------------------- the look (cosmetic)

@core.ui
def set_appearance(ctx, theme):
    if theme not in ui_theme.THEMES.values():
        raise ApiError("Pick Dark, AMOLED, Light or System.")
    ctx.db.set_setting(ui_theme.THEME_KEY, theme)


@core.ui
def set_accent(ctx, color):
    if not isinstance(color, str) or not HEX_RE.fullmatch(color):
        raise ApiError("That isn't a color (use #RRGGBB).")
    ctx.db.set_setting(ui_theme.ACCENT_KEY, color.upper())


@core.ui
def set_scale(ctx, value):
    text = str(value).lower() if isinstance(value, (str, int)) and not isinstance(value, bool) else ""
    if text not in SCALES:
        raise ApiError("Pick Auto, 100, 90, 80 or 70 percent.")
    ctx.db.set_setting(ui_theme.SIZE_KEY, text)


# ---------------------------------------------------------------- the window talking to us

@core.ui
def ui_ready(ctx):
    """The page has painted its shell and has its first data. (R03 / R09 read ctx.ui_ready_at.)"""
    ctx.ui_ready_at = time.time()


PAGES = ("main", "overlay", "corner", "challenge")


@core.ui
def page_ready(ctx, name):
    """A window's page has loaded and its link to Python works (the cover and the corner: and it has drawn what is up).
    Only then does the agent show that window: one shown before is an empty dark rectangle - the full-screen cover a
    black screen with no way out - and a main page that never says it works makes the agent log it, tell the owner and start again."""
    if name not in PAGES:
        raise ApiError("Bad request: unknown page.")
    hook = getattr(ctx, "on_page_ready", None)
    if hook is not None:
        hook(name)


@core.ui
def window_seen(ctx):
    """The main page was clicked or typed in while it believed its window was hidden: the window IS on screen, so the
    publisher sends again (a missed "restored" would otherwise leave it silent - no update answer, no progress)."""
    hook = getattr(ctx, "on_window_seen", None)
    if hook is not None:
        hook()


CLIENT_ERRORS_PER_MIN = 20
CLIENT_ERRORS_PER_RUN = 500
_client_errors = {"minute": -1e9, "count": 0, "total": 0, "dropped": 0}
_client_lock = threading.Lock()
SERVICE_START_COOLDOWN_SEC = 30
_service_start = {"last": -1e9}


@core.ui
def log_client_error(ctx, msg):
    """An error in the page's own code goes to the Lockdown log. One line, cut short: the page is untrusted and
    must not be able to write fake log lines or fill the disk."""
    if not isinstance(msg, str):
        raise ApiError("Bad request: text expected.")
    text = " | ".join(part.strip() for part in msg.splitlines() if part.strip())
    text = "".join(c for c in text if c.isprintable())[:MAX_CLIENT_ERROR]
    if not text:
        return
    now = time.monotonic()
    with _client_lock:
        st = _client_errors
        if now - st["minute"] >= 60:
            dropped = st["dropped"]
            st.update(minute=now, count=0, dropped=0)
            if dropped:
                core.log_error(f"page error: {dropped} client errors dropped")
        if st["count"] >= CLIENT_ERRORS_PER_MIN or st["total"] >= CLIENT_ERRORS_PER_RUN:
            st["dropped"] += 1
            return
        st["count"] += 1
        st["total"] += 1
    core.log_error(f"page error: {text}")
    from supervisor_requests import record_app_fault

    code = "ui_boot" if text.startswith("boot:") else "ui_asset" if "could not load " in text else "ui_runtime"
    record_app_fault(ctx, code)


# ---------------------------------------------------------------- free actions (they only make blocking stricter)

def _run_elevated(program: str, params: str):
    """Windows' "run as administrator" (asks for the OK). Only the Windows build can do this."""
    if sys.platform != "win32":
        raise ApiError("Starting the service only works on Windows.")
    import ctypes
    ctypes.windll.shell32.ShellExecuteW(None, "runas", program, params, None, 0)


@core.tighten
def service_start(ctx):
    """(Re)start the enforcement service - the installed Windows service, or the scheduled task when run from
    source. A stuck copy is ended first (Windows ignores a start while one is still running)."""
    import os
    if _service_running(ctx.db):
        return {"starting": False, "running": True, "message": "The service is already running."}
    now = time.monotonic()
    if now - _service_start["last"] < SERVICE_START_COOLDOWN_SEC:
        return {"starting": False, "running": False, "message": "Starting was just requested. Give it a moment."}
    _service_start["last"] = now
    from paths import FROZEN, SERVICE_NAME, TASK_NAME
    if FROZEN:
        powershell = os.path.join(os.environ.get("SystemRoot", r"C:\Windows"),
                                  r"System32\WindowsPowerShell\v1.0\powershell.exe")
        _run_elevated(powershell, f"-NoProfile -Command Restart-Service -Name {SERVICE_NAME} -Force")
    else:
        _run_elevated("cmd.exe", f'/c schtasks /End /TN "{TASK_NAME}" & schtasks /Run /TN "{TASK_NAME}"')
    return {"starting": True}


def _poke(ctx):
    """Tell the status worker something changed (the tray and the mute rule then follow at once). Only the agent has one."""
    worker = getattr(getattr(ctx, "hub", None), "status_worker", None)
    if worker is not None:
        worker.poke()


def _done(reply):
    """A service operation's answer: its error as an ApiError."""
    if not reply.get("ok"):
        raise ApiError(reply.get("error") or "Not allowed.")


@core.tighten
def antibypass_switch_on(ctx):
    """Turn Lockdown back on after it was switched off. Never needs the challenge (it only adds protection). The
    service writes it (lockdown_on)."""
    _done(service_methods.service_call(ctx, "lockdown_on", []))
    _poke(ctx)
    return _status(ctx)


@core.tighten
def pause_resume(ctx):
    """End "Pause my blocks" early: blocking is back on at once. Always free. The service writes it (pause_end)."""
    _done(service_methods.service_call(ctx, "pause_end", []))
    _poke(ctx)
    return _status(ctx)
