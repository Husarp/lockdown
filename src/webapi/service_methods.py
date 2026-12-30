"""The Api methods that run in the service: the tray app sends the calls over the write pipe, and the service runs
them with its own Context and GuardService.
Reason: only the service writes config.db, and a method listed here never writes from the tray app.
Defines: SERVICE_METHODS, TICKET_METHODS, route(), service_call(), ServiceContext, make_service_context(), Handler,
serve()."""
from contextlib import contextmanager

from . import core

SERVICE_METHODS = frozenset({
    # the Anti-Bypass page: the challenge itself, its secrets, pausing and switching Lockdown off
    "antibypass_lock", "antibypass_password_set", "antibypass_recovery_new", "antibypass_recovery_remove",
    "antibypass_save", "antibypass_secret_remove", "antibypass_totp_begin", "antibypass_totp_confirm",
    "antibypass_try", "antibypass_unlock_to_edit", "lockdown_switch_off", "pause_choose", "pause_start",
    "supervised_codes_change",
    # categories
    "category_add", "category_add_and_assign", "category_assign", "category_remove", "category_set_color",
    # reminders and breaks
    "break_allow_add", "break_allow_remove", "break_allow_restore", "reminder_delete", "reminder_save_break",
    "reminder_save_custom", "reminder_save_sleep", "reminder_set_on",
    # settings (set_search_limits is a plain settings write like set_goal)
    "emergency_settings_save", "reset_change_apply", "set_goal", "set_search_limits", "set_site_minimize_interval",
    # site protection (protection_preview and protection_connect run in the tray app, with the download of the
    # preview)
    "manual_create", "manual_remove", "manual_save_entries", "manual_set_enabled", "protection_allow",
    "protection_allow_words", "protection_remove_custom", "protection_set_list_enabled", "protection_set_updates",
    "protection_unallow", "protection_update_now", "words_update",
    # modes, added time and emergency unlocks
    "mode_delete", "mode_save", "mode_start", "mode_stop", "blocking_add_time", "emergency_unlock",
    # look and display preferences
    "set_accent", "set_appearance", "set_scale", "ui_setting", "display_set", "blocking_set_sort", "digest_set",
    "update_set_prefs", "whats_new_claim", "suggest_clear_history",
    # online approvals: a request sent again is sealed by the service like one sent the first time
    "supervisor_request_resend",
    # the online approvals inbox: pairing, decisions, read marks, pop-ups and error reports
    "supervisor_pairing_create", "supervisor_pairing_save", "supervisor_request_decide", "supervisor_requests_set_popups",
    "supervisor_request_mark_read", "supervisor_request_report_send", "supervisor_requests_auto_reports_set",
})
# A call whose first argument is a ticket runs where that ticket was issued.
TICKET_METHODS = frozenset({"challenge_begin", "challenge_submit", "challenge_cancel", "supervisor_request_send"})


def route(ctx, name, fn, args) -> dict:
    """The tray app's side of one call (core.build_api): a SERVICE_METHODS call runs in the service, a TICKET_METHODS
    call runs here when this guard issued its ticket and in the service otherwise, and every other call runs here.
    The events a method published in the service are published here, those without a key under the key "service":
    the window's Publisher drops an event whose payload equals the last one sent under its name and key, and the
    "rev" counters in those payloads count separately in each process."""
    writes = getattr(ctx, "writes", None)
    if writes is None or not (name in SERVICE_METHODS or name in TICKET_METHODS):
        return core.dispatch(ctx, fn, args)
    guard = getattr(ctx, "guard", None)
    if name in TICKET_METHODS and args and guard is not None and guard.knows(args[0]):
        return core.dispatch(ctx, fn, args)
    return _send(ctx, writes, name, args)


def service_call(ctx, name, args) -> dict:
    """Run 1 of the tray app's own writes (service_ops.OPERATIONS) in the service, sent like route() sends a call.
    Without a write pipe (a test's Context), the operation runs here and its events are delivered directly (_Here)."""
    writes = getattr(ctx, "writes", None)
    if writes is None:
        from .service_ops import OPERATIONS
        return core.dispatch(_Here(ctx), OPERATIONS[name], args)
    return _send(ctx, writes, name, args)


def _send(ctx, writes, name, args) -> dict:
    try:
        core.check_json(args)
    except core.ApiError as error:
        return {"ok": False, "error": str(error)}
    from blocker.write_pipe import ServiceUnavailable
    try:
        reply, events = writes.call(name, list(args))
    except ServiceUnavailable as error:
        return {"ok": False, "error": str(error)}
    for event, payload, key in events:
        _deliver(ctx, event, payload, key)
    worker = getattr(getattr(ctx, "hub", None), "status_worker", None)
    if worker is not None:      # the tray and the mute rule use a change from the service without a wait
        worker.poke()
    return reply


def _deliver(ctx, event, payload, key):
    """An event the service published: a draft save's outcome ("draft_outcome", draft_service.OUTCOME), an approved
    draft ("draft_approved", draft_service.APPROVED) and an imported backup ("backup_restored", backup_service.RESTORED)
    go to the tray app's own state, any other to the window, one without a key under the key "service"."""
    if event == "draft_outcome":
        from . import draft
        draft.service_outcome(ctx, payload)
        return
    if event == "draft_approved":
        from . import draft
        draft.service_approved(ctx, payload)
        return
    if event == "backup_restored":
        from . import settings
        settings.service_restored(ctx, payload)
        return
    if event == "supervisor_request_opened":
        alerts = getattr(ctx, "approval_alerts", None)
        if alerts is not None and isinstance(payload, dict) and isinstance(payload.get("id"), str):
            alerts.close(payload["id"])
        return
    if event == "supervisor_requests_changed" and getattr(ctx, "approval_alerts", None) is not None:
        import supervisor_requests
        supervisor_requests.for_context(ctx).refresh_alerts()
    publish = getattr(ctx, "publish", None)
    if publish is not None:
        publish(event, payload, "service" if key is None else key)


class _Here:
    """The tray app's Context for a service operation that runs here: the tray app's db, guard and clock, with events
    delivered by _send like the events from the pipe."""

    def __init__(self, ctx):
        self._ctx = ctx
        self.guard = ctx.guard

    @property
    def db(self):
        return self._ctx.db

    def now(self):
        return self._ctx.now()

    def publish(self, name, payload=None, key=None):
        _deliver(self._ctx, name, core.jsonable(payload), key)


class ServiceContext(core.Context):
    """The service's Context: each thread's own Database with the service's busy timeout, never the window's. The
    events a method publishes go back to the tray app with its answer (Handler)."""

    @property
    def db(self):
        db = getattr(self._local, "db", None)
        if db is None:
            from db import Database
            db = self._local.db = Database(self._path, service=True) if self._path else Database(service=True)
        return db

    def publish(self, name, payload=None, key=None):
        events = getattr(self._local, "events", None)
        if events is not None:          # (published outside a call, with no page to notify)
            events.append((name, core.jsonable(payload), key))

    @contextmanager
    def collecting(self):
        """The events published on this thread inside the block."""
        self._local.events = events = []
        try:
            yield events
        finally:
            self._local.events = None


def make_service_context(db_path=None, clock=None) -> ServiceContext:
    """The service's Context with its own GuardService. The guard reads the online supervisor's name from the
    approvals database next to config.db, like the agent's guard."""
    from .guard import GuardService
    ctx = ServiceContext(db_path, clock)
    ctx.guard = GuardService(lambda: ctx.db, clock)

    def online_peer():
        import supervisor_requests
        return supervisor_requests.for_context(ctx).paired_name()
    ctx.guard.online_peer = online_peer
    return ctx


class Handler:
    """The service's end of the write pipe: runs 1 listed call (an Api method in the 2 sets above, or 1 of
    service_ops.OPERATIONS) with the service's Context. -> (reply, events)."""

    def __init__(self, ctx):
        self.ctx = ctx

    def __call__(self, method, args):
        from .service_ops import OPERATIONS
        fn = OPERATIONS.get(method)
        if fn is None:
            if method not in SERVICE_METHODS and method not in TICKET_METHODS:
                return {"ok": False, "error": "That change is not made through the service."}, []
            entry = core.registry.get(method)
            if entry is None:
                return {"ok": False, "error": f"The service has no {method}."}, []
            fn = entry[0]
        with self.ctx.collecting() as events:
            reply = core.dispatch(self.ctx, fn, args)
        return reply, events


def serve(stop, log):
    """Starts the write pipe in the service (service.py): the tray app's calls listed here run in this process."""
    from blocker import write_pipe
    server = write_pipe.Server(Handler(make_service_context()), write_pipe.agent_program(), log=log, stop=stop)
    server.start()
    return server
