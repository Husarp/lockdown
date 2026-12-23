"""The Windows notification of every supervisor request that waits for this person's decision.

It stays on the screen (Windows' "reminder" kind) until it is opened, answered or dismissed, and is taken down when the
request is answered inside Lockdown, withdrawn or expired. The inbox hands over the whole list of waiting requests
(`sync`) whenever something changed; each request is shown once per run of Lockdown, so one still unanswered comes back
after a restart but a dismissed one never nags. When Windows notifications don't work, Lockdown's own card stays instead."""
import threading

TITLE = "Supervisor request"


def _spawn(fn):
    threading.Thread(target=fn, name="lockdown-request-alerts", daemon=True).start()


class RequestAlerts:
    def __init__(self, toaster, corner, open_request, answered=None, spawn=None):
        """open_request(id): show that request in the main window. answered(): no request is waiting any more."""
        self.toaster, self.corner, self.open_request = toaster, corner, open_request
        self._answered = answered or (lambda: None)
        self._spawn = spawn or _spawn
        self._lock = threading.Lock()        # guards the wishes: the worker and the page's calls both arrive here
        self._work = threading.Lock()        # one reconciliation at a time (WinRT can be slow)
        self._waiting = {}                   # id -> {"id", "message", "minutes"}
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

    def _apply(self):
        with self._work:
            with self._lock:
                wanted = {key: request for key, request in self._waiting.items() if key not in self._opened}
            for key in [key for key in self._live if key not in wanted]:
                notice = self._live.pop(key)
                if notice is None:
                    self.corner.remove(self._card(key))
                else:
                    self.toaster.remove(notice)
            for key, request in wanted.items():
                if key not in self._seen:
                    self._seen.add(key)
                    self._live[key] = self._show(key, request)

    @staticmethod
    def _card(request_id):
        return f"notice:request-{request_id}"

    def _show(self, key, request):
        def view():
            self.open_request(key)

        actions = [("View request", view)]
        if self.toaster.enabled():
            notice = self.toaster.send(request["message"], actions, scenario="reminder", title=TITLE,
                                       expire_min=request["minutes"], replace_key=f"request-{key}", on_click=view)
            if notice is not None:
                return notice
        self.corner.notice(f"{TITLE}\n{request['message']}", actions, sticky=True, key=self._card(key))
        return None
