"""The pop-ups of the supervisor requests: one for every request that waits for this person's decision, and one for the
decision about a request of their own.

They are Lockdown's own cards (the corner window), with a sound: Windows holds its notifications back without a word
during Do not disturb and full-screen apps. A card stays until it is answered or closed with its ✕. A request's card is
also taken down when the request is opened or answered inside Lockdown, sent again or expired. The inbox hands over the whole
list of waiting requests (`sync`) whenever something changed; each request is shown once per run of Lockdown, so one
still unanswered comes back after a restart but a dismissed one never nags. When the corner window does not work, a
Windows notification says it instead."""
import threading
import time

TITLE = "{peer} asks for your approval"
MAX_LINES = 6              # more changes than this are not listed: such a request is opened, never decided from its card
PAGE_WAIT_S = 20           # at a start the first requests may come before the corner's page is ready
TOAST_MIN = 3 * 24 * 60
DECISIONS = {"approved": ("Request approved", "ok"), "declined": ("Request declined", "bad"),
             "late": ("Approved too late", "bad"), "failed": ("Request not applied", "bad")}


def _spawn(fn):
    threading.Thread(target=fn, name="lockdown-request-alerts", daemon=True).start()


class RequestAlerts:
    def __init__(self, toaster, corner, open_request, decide, answered=None, sound=None, spawn=None, page_wait=PAGE_WAIT_S):
        """open_request(id): show that request in the main window. decide(id, "approve" / "decline"): may refuse by raising.
        answered(): no request is waiting any more."""
        self.toaster, self.corner, self.open_request, self._decide = toaster, corner, open_request, decide
        self._answered = answered or (lambda: None)
        self._sound = sound or (lambda: None)
        self._spawn = spawn or _spawn
        self._page_wait = page_wait
        self._lock = threading.Lock()        # guards the wishes: the worker and the page's calls both arrive here
        self._work = threading.Lock()        # one reconciliation at a time (WinRT can be slow)
        self._waiting = {}                   # id -> {"id", "peer", "changes", "comment", "asked_at", "can_reply"}
        self._opened = set()
        self._seen = set()                   # shown in this run: not shown again
        self._live = {}                      # id -> the Windows notification, or None for our own card
        self._stopped = False

    def sync(self, waiting):
        waiting = {request["id"]: request for request in waiting}
        with self._lock:
            if self._stopped or waiting.keys() == self._waiting.keys():
                return
            done = bool(self._waiting) and not waiting
            self._waiting = waiting
        self._spawn(self._apply)
        if done:
            self._answered()

    def close(self, request_id):
        """The request was opened inside Lockdown."""
        with self._lock:
            self._opened.add(request_id)
        self._spawn(self._apply)

    def stop(self):
        """Lockdown closes: buttons of a notification left behind would do nothing. The next start shows it again."""
        with self._lock:
            self._stopped = True
            self._waiting = {}
        self._apply()

    def decision(self, message, status, note, view, request_id):
        """The answer to this person's own request."""
        title, tone = DECISIONS[status]
        text = f"{message}\n“{note}”" if note else message
        self._spawn(lambda: self._put(f"decision-{request_id}", title, text, [("View request", view)], view, tone=tone))

    def _apply(self):
        self._wait_for_page()
        with self._work:
            with self._lock:
                wanted = {key: request for key, request in self._waiting.items() if key not in self._opened}
            for key in [key for key in self._live if key not in wanted]:
                notice = self._live.pop(key)
                if notice is None:
                    self.corner.remove(self._card(f"request-{key}"))
                else:
                    self.toaster.remove(notice)
            for key, request in wanted.items():
                if key not in self._seen:
                    self._seen.add(key)
                    self._live[key] = self._show(key, request)

    def _wait_for_page(self):
        end = time.monotonic() + self._page_wait
        while not self.corner.page_ok and not self._stopped and time.monotonic() < end:
            time.sleep(0.2)

    @staticmethod
    def _card(name):
        return f"notice:{name}"

    def _show(self, key, request):
        def view():
            self.open_request(key)

        changes, comment = request["changes"], request["comment"]
        lines = [f"• {change}" for change in changes[:MAX_LINES]] if len(changes) > 1 else [changes[0]]
        if len(changes) > MAX_LINES:
            lines.append(f"and {len(changes) - MAX_LINES} more changes")
            actions = []
        else:
            actions = [("Approve", lambda: self._answer(key, "approve"), "primary"),
                       ("Decline", lambda: self._answer(key, "decline"), "danger")]
        if comment:
            lines.append(f"“{' '.join(comment.split())}”")
        actions.append(("Comment" if request["can_reply"] else "View request", view, "outline"))
        return self._put(f"request-{key}", TITLE.format(peer=request["peer"]), "\n".join(lines), actions, view,
                         since=request["asked_at"])

    def _answer(self, key, decision):
        try:
            self._decide(key, decision)
        except Exception as error:
            from webapi.core import ApiError
            text = str(error) if isinstance(error, ApiError) else "Couldn't send your decision."
            self.corner.notice(text, [("View request", lambda: self.open_request(key))], sticky=True, tone="bad")

    def _put(self, name, title, text, actions, view, **look):
        """Our own card with a sound (-> None), or else the Windows notification (-> it)."""
        self._wait_for_page()
        if not self.corner.page_ok and self.toaster.enabled():
            # (Windows cuts a long text off: nothing is decided there, only opened)
            notice = self.toaster.send(text, [actions[-1][:2]], scenario="reminder", title=title,
                                       expire_min=TOAST_MIN, replace_key=name, on_click=view)
            if notice is not None:
                return notice
        self.corner.notice(text, actions, sticky=True, key=self._card(name), title=title, guard=True, **look)
        self._sound()
        return None
