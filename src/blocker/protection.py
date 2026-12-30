"""Protection lists: always-on community lists of scam / phishing / malware / adult / gambling sites, kept apart from
your own blocklist (not affected by modes or the emergency unlock). The service downloads them once a day into
DATA_DIR/protection/<key>.txt (one domain per line, "*.domain" = the domain and all its subdomains) and blocks them
with its DNS filter (blocker/dnsfilter.py) - far too many for the hosts file. In memory each list is a sorted table of
64-bit hashes (a few MB for millions of domains), so a lookup takes microseconds.
Standard library only (runs in the service)."""
import json
import re
import time
import urllib.error
import urllib.request
from array import array
from bisect import bisect_left
from datetime import datetime, timedelta
from pathlib import Path
from urllib.parse import urlsplit

from blocker import list_seals
from paths import DATA_DIR

HAGEZI = "https://raw.githubusercontent.com/hagezi/dns-blocklists/main/wildcard/{}-onlydomains.txt"
BLP = "https://blocklistproject.github.io/Lists/alt-version/{}-nl.txt"
URLHAUS = "https://malware-filter.gitlab.io/malware-filter/urlhaus-filter-hosts.txt"   # malware-filter's URLhaus build
NEWS = "https://raw.githubusercontent.com/ruairidhflint/news-blocklist/main/lists/wildcard/news.txt"
# key: (name, what it blocks, [(url, blocks subdomains too)], on by default)
LISTS = {
    "scam": ("Scam", "fake shops, fake support, crypto and other scams (Block List Project + HaGeZi)",
             [(BLP.format("scam"), False), (HAGEZI.format("fake"), True)], True),
    "phishing": ("Phishing", "fake log-in pages that steal passwords (Block List Project + Phishing Army)",
                 [(BLP.format("phishing"), False), ("https://phishing.army/download/phishing_army_blocklist.txt", False)],
                 True),
    "malware": ("Malware", "viruses, malware, crypto-miners and other threats (HaGeZi Threat Intelligence + URLhaus)",
                [(HAGEZI.format("tif"), True), (URLHAUS, False)], True),
    "adult": ("Adult", "porn and other adult sites (Block List Project + HaGeZi)",
              [(BLP.format("porn"), False), (HAGEZI.format("nsfw"), True)], True),
    "gambling": ("Gambling", "betting and casino sites (HaGeZi)", [(HAGEZI.format("gambling"), True)], False),
    "anime": ("Manga & anime", "unofficial manga, manhwa, anime and other pirate streaming / download sites "
              "(HaGeZi Anti-Piracy)", [(HAGEZI.format("anti.piracy"), True)], False),
    "news": ("News", "news and current-affairs sites, from CNN, NBC and BBC to local papers (News Blocklist)",
             [(NEWS, True)], False),
}
# source names for a failed download (other addresses show the host)
_SOURCE_NAMES = ((HAGEZI.split("{}")[0], "HaGeZi"), (BLP.split("{}")[0], "Block List Project"),
                 ("https://phishing.army/", "Phishing Army"), (URLHAUS, "URLhaus"), (NEWS, "News Blocklist"))
LIST_DIR = DATA_DIR / "protection"
SETTINGS_KEY = "protection"   # JSON {"enabled": [keys], "allowed": [domains], "info": {key: {count, updated}},
#                                     "update_now": timestamp, "custom": [{key, name, url}] (your own lists),
#                                     "allowed_words": [the allowed domains that blocked words don't apply to]}
PROGRESS_KEY = "protection.progress"   # JSON {key, part, parts, done, total} while the service downloads, else ""
UPDATE_EVERY = timedelta(days=1)   # default for "update automatically"
UPDATE_CHOICES = {"every 6 hours": 6, "every 12 hours": 12, "daily": 24, "weekly": 168}   # label -> hours
RETRY_AFTER = timedelta(hours=1)
MAX_DOWNLOAD = 150 * 1024 * 1024
_DOMAIN = re.compile(r"^(?=.{1,253}$)([a-z0-9_]([a-z0-9_-]{0,61}[a-z0-9])?\.)+[a-z]{2,63}$")
_SKIP = {"localhost", "localhost.localdomain", "local", "broadcasthost", "0.0.0.0", "ip6-localhost",
         "ip6-loopback"}


def settings(db) -> dict:
    try:
        cfg = json.loads(db.get_setting(SETTINGS_KEY, "") or "{}")
    except ValueError:
        cfg = {}
    cfg.setdefault("enabled", [k for k, v in LISTS.items() if v[3]])
    cfg.setdefault("allowed", [])
    cfg["allowed_words"] = (sorted({h for h in cfg["allowed_words"] if isinstance(h, str)})   # (a backup / old file: any shape)
                            if isinstance(cfg.get("allowed_words"), list) else [])
    cfg.setdefault("info", {})
    cfg.setdefault("custom", [])
    cfg.setdefault("manual", [])                                   # your own hand-made lists (sites you type)
    cfg.setdefault("auto", True)                                   # update automatically (on by default)
    cfg.setdefault("every_hours", UPDATE_EVERY // timedelta(hours=1))
    return cfg


def _lists_of(text: str | None) -> dict:
    try:
        cfg = json.loads(text or "{}")
    except ValueError:
        cfg = {}
    return all_lists(cfg if isinstance(cfg, dict) else {})


def words_skip(cfg: dict) -> frozenset[str]:
    """The sites you allowed anyway AND chose "Blocked words don't apply here" for (a site left in allowed_words after
    it was taken off allowed counts for nothing). Older settings have none: today's behaviour."""
    words = cfg.get("allowed_words")
    if not isinstance(words, list) or not isinstance(cfg.get("allowed"), list):
        return frozenset()
    return frozenset(words) & frozenset(cfg["allowed"])


def _skip_of(text: str | None) -> frozenset[str]:
    try:
        cfg = json.loads(text or "{}")
    except ValueError:
        return frozenset()
    return words_skip(cfg) if isinstance(cfg, dict) else frozenset()


def words_skip_sites(db) -> frozenset[str]:
    """words_skip for read-only use in the word check (twice a second): parsed once per saved text."""
    return db.parsed(SETTINGS_KEY, _skip_of, "")


def list_names(db) -> dict:
    """all_lists(settings(db)) for read-only use (naming the list in a blocked-visit notice): parsed once per saved
    text instead of on every alert - the settings hold your hand-made lists, which can be thousands of sites."""
    return db.parsed(SETTINGS_KEY, _lists_of, "")


def manual_lists(cfg: dict) -> dict:
    """Your hand-made lists by key: {key: {"key", "name", "entries": [{"name", "host"}]}}."""
    return {m["key"]: m for m in cfg.get("manual", [])}


def all_lists(cfg: dict) -> dict:
    """The built-in lists + your own URL lists (format detected per line) + your own hand-made lists (no source)."""
    own = {c["key"]: (c["name"], c["url"], [(c["url"], None)], False) for c in cfg.get("custom", [])}
    made = {m["key"]: (m["name"], f"{len(m['entries'])} site{'s' * (len(m['entries']) != 1)} you added", [], False)
            for m in cfg.get("manual", [])}
    return {**LISTS, **own, **made}


def new_custom_key(cfg: dict) -> str:
    used = {c["key"] for c in cfg.get("custom", [])}
    return next(f"custom{i}" for i in range(1, 10_000) if f"custom{i}" not in used)


def new_manual_key(cfg: dict) -> str:
    used = {m["key"] for m in cfg.get("manual", [])}
    return next(f"mine{i}" for i in range(1, 10_000) if f"mine{i}" not in used)


def save_settings(db, cfg: dict):
    db.set_setting(SETTINGS_KEY, json.dumps(cfg))


def parse_entries(lines) -> list[tuple[str, bool]]:
    """(domain, with its subdomains) from hosts-file lines ("0.0.0.0 example.com"), a plain list, "*.example.com"
    or adblock-style "||example.com^" (subdomains too); comments ("#", "!") and localhost lines skipped."""
    out = []
    for line in lines:
        line = line.split("#", 1)[0].strip().lower()
        if not line or line[0] in "![":
            continue
        if line.startswith("||"):   # adblock: ||example.com^ (options after $ ignored)
            name = line[2:].split("$", 1)[0].rstrip("^|")
            if "/" not in name and name not in _SKIP and _DOMAIN.match(name):
                out.append((name, True))
            continue
        parts = line.split()
        for name in parts[1:] if len(parts) > 1 and parts[0][0].isdigit() else parts[:1]:
            wild = name.startswith("*.")
            name = name[2:] if wild else name
            if name not in _SKIP and _DOMAIN.match(name):
                out.append((name, wild))
    return out


def parse(lines) -> list[str]:
    """Domains from hosts-file lines ("0.0.0.0 example.com") or a plain list; comments and localhost lines skipped."""
    return [d for d, _wild in parse_entries(lines)]


def list_path(key: str, folder: Path = LIST_DIR) -> Path:
    return folder / f"{key}.txt"


class _WebRedirectsOnly(urllib.request.HTTPRedirectHandler):
    """Follow a redirect only to another http(s) address (urllib's default also follows one to ftp://)."""

    def redirect_request(self, req, fp, code, msg, headers, newurl):
        if urlsplit(newurl).scheme.lower() not in ("http", "https"):
            raise urllib.error.HTTPError(newurl, code, "redirected away from the web", headers, fp)
        return super().redirect_request(req, fp, code, msg, headers, newurl)


_opener = urllib.request.build_opener(_WebRedirectsOnly)


def _open(url: str, timeout: int):
    """A list address is fetched only over http(s), and redirects only lead to http(s) (R28)."""
    if urlsplit(url).scheme.lower() not in ("http", "https"):
        raise ValueError("Only http(s) list addresses can be downloaded.")
    return _opener.open(urllib.request.Request(url, headers={"User-Agent": "Lockdown/1.0"}), timeout=timeout)


def source_name(url: str) -> str:
    """The name a list source is shown with when its download fails: a built-in source by name, any other by its host."""
    return next((name for prefix, name in _SOURCE_NAMES if url.startswith(prefix)), urlsplit(url).hostname or url)


def _error_text(e: Exception) -> str:
    """What a failed source shows: urllib's own "HTTP Error 410: Gone", else the exception's type and text."""
    return (str(e) if isinstance(e, urllib.error.HTTPError) else f"{type(e).__name__}: {e}")[:120]


def download(key: str, folder: Path = LIST_DIR, progress=None, lists: dict = LISTS, missing: list | None = None) -> int:
    """Fetch a list's sources into folder/<key>.txt, streamed line by line (the big ones are ~50 MB).
    With a `missing` list, failed sources are left out and noted there as {"source", "error"}, and the download fails
    only when all sources fail. Without the list, any failed source fails the download."""
    folder.mkdir(parents=True, exist_ok=True)
    tmp = list_path(key, folder).with_suffix(".tmp")
    name, _what, sources, _default = lists[key]
    count, failures = 0, []
    try:
        with open(tmp, "w", encoding="utf-8") as out:
            for part, (url, wildcard) in enumerate(sources, 1):
                start, found = out.tell(), 0
                try:
                    with _open(url, 60) as response:
                        total, done = int(response.headers.get("Content-Length") or 0), 0
                        for raw in response:
                            done += len(raw)
                            if done > MAX_DOWNLOAD:
                                raise ValueError(f"{name} list is unexpectedly big")
                            entries = parse_entries([raw.decode("utf-8", errors="ignore")])
                            out.writelines(("*." if (wild if wildcard is None else wildcard) else "") + d + "\n"
                                           for d, wild in entries)
                            found += len(entries)
                            if progress:
                                progress(part, len(sources), done, total)
                except Exception as e:
                    if missing is None:
                        raise
                    out.seek(start)   # the lines this source wrote before it failed are cut off again
                    out.truncate()
                    failures.append((e, {"source": source_name(url), "error": _error_text(e)}))
                    continue
                count += found
        if failures and len(failures) == len(sources):
            raise failures[0][0]
        if not count:
            raise ValueError(f"{name} list came back empty")
        list_seals.record(folder, key, tmp)
    except BaseException:
        tmp.unlink(missing_ok=True)   # (a failed download leaves no half-written file behind)
        raise
    tmp.replace(list_path(key, folder))
    if missing is not None:
        missing.extend(note for _e, note in failures)
    return count


def lists_with(host: str, keys, folder: Path = LIST_DIR) -> list[str]:
    """Which of the lists (keys) block `host`: it, its www. form or a parent domain is listed - for the GUI's "check
    a site" (reads the files, keeps nothing)."""
    parents = [".".join(host.split(".")[i:]) for i in range(host.count("."))]   # host, parent, ... (not the bare TLD)
    names = {host, f"www.{host}"} | set(parents) | {"*." + p for p in parents}
    found = []
    for key in keys:
        path = list_path(key, folder)
        if path.exists():
            text = "\n" + path.read_text(encoding="utf-8") + "\n"
            if any(f"\n{n}\n" in text for n in names):
                found.append(key)
    return found


def _time(d: dict, key: str) -> datetime | None:
    return datetime.fromisoformat(d[key]) if d.get(key) else None


def sources(key: str, lists: dict = LISTS) -> str:
    return " ".join(url for url, _ in lists[key][2])


def preview(url: str, limit: int = MAX_DOWNLOAD) -> tuple[int, list[str]]:
    """A list at `url` before adding it: (how many domains, a few of them). Raises on network / format errors."""
    count, sample, done = 0, [], 0
    with _open(url, 30) as response:
        for raw in response:
            done += len(raw)
            if done > limit:
                raise ValueError("That list is too big (over 150 MB).")
            for domain, wild in parse_entries([raw.decode("utf-8", errors="ignore")]):
                count += 1
                if len(sample) < 5:
                    sample.append(("*." if wild else "") + domain)
    if not count:
        raise ValueError("No sites found at that address. Block lists are hosts files, domain lists or adblock lists.")
    return count, sample


def due(cfg: dict, key: str, now: datetime) -> bool:
    """Needs downloading: never downloaded, older than the update interval (while automatic updates are on), its
    "Update now" is pressed after it. A list saved without 1 of the sources is due again an hour later (while
    automatic updates are on)."""
    info = cfg["info"].get(key, {})
    lists = all_lists(cfg)
    if not lists[key][2]:   # a hand-made list has no source to download
        return False
    updated, failed, asked = _time(info, "updated"), _time(info, "failed"), _time(cfg, "update_now")
    if failed and (not updated or failed > updated) and now - failed < RETRY_AFTER and not (asked and asked > failed):
        return False
    if asked and (not updated or asked > updated) or updated and info.get("sources") != sources(key, lists):
        return True
    if not updated:
        return True
    if cfg.get("auto", True) and info.get("missing") and now - updated >= RETRY_AFTER:
        return True
    return cfg.get("auto", True) and now - updated >= timedelta(hours=cfg.get("every_hours", 24))


def _table(values: list[int]) -> array:
    values.sort()
    return array("q", values)


def _has(table: array, value: int) -> bool:
    i = bisect_left(table, value)
    return i < len(table) and table[i] == value


class Protection:
    """The service's view: which list (if any) blocks a host. Tables are rebuilt only for lists whose file changed;
    "allowed anyway" applies at once (checked on every lookup)."""

    def __init__(self, folder: Path = LIST_DIR, verify=None):
        self.folder = folder
        self.tables: dict[str, tuple[float, array, array]] = {}   # key -> (file time, exact hashes, wildcard hashes)
        self.allowed: frozenset[str] = frozenset()
        self.verify = verify            # verify(folder, key) -> False when a changed list file doesn't match its seal
        self.rejected: dict[str, float] = {}    # key -> the file time of a change that was refused
        self.tampered: set[str] = set()         # refused after the last take_tampered() call

    def refresh(self, cfg: dict) -> bool:
        """Load changed / newly enabled lists, drop disabled ones. Returns True when anything a lookup depends on
        changed - the lists themselves or "allowed anyway" (the caller flushes the DNS cache on that, or a site you
        just allowed would stay blocked until the answer it already handed out expires)."""
        allowed = frozenset(cfg["allowed"])
        changed_allowed = allowed != self.allowed
        self.allowed = allowed
        made = manual_lists(cfg)
        tables, changed = {}, False
        for key in (k for k in all_lists(cfg) if k in cfg["enabled"]):   # (list order: the first one names it)
            if key in made:   # a hand-made list: its sites live in settings, blocked with their subdomains too
                hosts = [e["host"] for e in made[key]["entries"] if e.get("host")]
                stamp = hash(("manual", tuple(hosts)))
                if key in self.tables and self.tables[key][0] == stamp:
                    tables[key] = self.tables[key]
                    continue
                tables[key] = (stamp, _table([hash(h) for h in hosts]), _table([hash(h) for h in hosts]))
                changed = True
                continue
            path = list_path(key, self.folder)
            stamp = path.stat().st_mtime if path.exists() else 0
            if key in self.tables and self.tables[key][0] == stamp:
                tables[key] = self.tables[key]
                continue
            if stamp and (self.rejected.get(key) == stamp or self.verify is not None
                          and self.verify(self.folder, key) is False):
                if self.rejected.get(key) != stamp:
                    self.rejected[key] = stamp
                    self.tampered.add(key)
                if key in self.tables:
                    tables[key] = self.tables[key]      # the copy from before the change is still used
                continue
            exact, wild = [], []
            if stamp:
                with open(path, encoding="utf-8") as f:
                    for line in f:
                        d = line.rstrip("\n")
                        if d.startswith("*."):
                            wild.append(hash(d[2:]))
                        elif d:
                            exact.append(hash(d))
            tables[key], changed = (stamp, _table(exact), _table(wild)), True
        changed |= tables.keys() != self.tables.keys()
        self.tables = tables
        return changed or changed_allowed

    def which(self, host: str) -> str | None:
        """The list with the host or a parent domain of the host (a listed domain also blocks the subdomains), else
        None. None also for an allowed host or parent domain."""
        host = host.lower().rstrip(".")
        parts = host.split(".")
        suffixes = [".".join(parts[i:]) for i in range(len(parts) - 1)]   # host, parent, ... (not the bare TLD)
        if any(s in self.allowed for s in suffixes):
            return None
        hashes = [hash(s) for s in suffixes]
        for key, (_stamp, exact_table, wild_table) in self.tables.items():
            if any(_has(exact_table, h) or _has(wild_table, h) for h in hashes):
                return key
        return None

    def count(self) -> int:
        return sum(len(e) + len(w) for _s, e, w in self.tables.values())

    def take_tampered(self) -> list[str]:
        """The lists refused since the last call, changed against their seal."""
        keys, self.tampered = sorted(self.tampered), set()
        return keys


def _report_missing(db, name: str, missing: list, before: list, retried: bool, log=None, key: str = ""):
    """Log each source a download left out; the App log says it once per source, not every hour it keeps failing."""
    import applog
    for m in missing:
        if log:
            log.warning("Protection list %s: source %s not downloaded: %s", key, m["source"], m["error"])
        if not any(b.get("source") == m["source"] for b in before):
            applog.record("list_failed", f"Protection list {name}: the {m['source']} source could not be downloaded "
                          f"({m['error']}). The list is in use without the sites of that source"
                          + (", and the next try is in 1 hour" if retried else ""), db)


def update_due_lists(db, now: datetime, folder: Path = LIST_DIR, log=None) -> bool:
    """Download what's due (runs in a background thread of the service). Returns True if a list changed."""
    cfg = settings(db)
    lists = all_lists(cfg)
    changed = False
    for key in cfg["enabled"]:
        if key not in lists or not due(cfg, key, now):
            continue
        last = 0.0

        def progress(part, parts, done, total, key=key):
            nonlocal last
            if time.monotonic() - last >= 0.5:
                last = time.monotonic()
                db.set_setting(PROGRESS_KEY, json.dumps({"key": key, "part": part, "parts": parts, "done": done,
                                                         "total": total}))
        missing = []
        try:
            count = download(key, folder, progress, lists, missing)
            before = cfg["info"].get(key, {}).get("missing", [])
            cfg["info"][key] = {"count": count, "updated": now.isoformat(timespec="seconds"),   # (clears "failed")
                                "sources": sources(key, lists)}
            changed = True
            if log:
                log.info("Protection list %s updated: %d domains", key, count)
            if missing:
                cfg["info"][key]["missing"] = missing
                _report_missing(db, lists[key][0], missing, before, cfg.get("auto", True), log, key)
        except Exception as e:   # offline, site down: keep the old copy, try again in an hour
            if "failed" not in cfg["info"].get(key, {}):     # (the App log says it once, not every hour it keeps failing)
                import applog
                applog.record("list_failed", f"Protection list {lists[key][0]} could not be downloaded "
                              f"({type(e).__name__}: {str(e)[:120]}); the old copy stays, Lockdown tries again in an hour", db)
            cfg["info"].setdefault(key, {})["failed"] = now.isoformat(timespec="seconds")
            if log:
                log.warning("Protection list %s not updated: %s", key, e)
        db.set_setting(PROGRESS_KEY, "")
        latest = settings(db)            # the GUI may have changed switches meanwhile: only update the info
        latest["info"] = cfg["info"]
        save_settings(db, latest)
    return changed


def download_progress(db) -> dict | None:
    """What the service is downloading right now, or None."""
    try:
        return json.loads(db.get_setting(PROGRESS_KEY, "") or "null")
    except ValueError:
        return None
