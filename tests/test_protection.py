import urllib.error
from datetime import datetime, timedelta

import pytest

import alerts
import applog
from blocker import protection
from db import Database

NOW = datetime(2026, 9, 19, 12, 0)


def test_parse_hosts_and_plain_lists():
    text = """# comment
0.0.0.0 bad.example.com  # trailing
127.0.0.1 localhost
0.0.0.0 0.0.0.0
0.0.0.0 a.test b.test
plain-list.example.org
not a domain!
BAD.EXAMPLE.COM
"""
    assert protection.parse(text.splitlines()) == ["bad.example.com", "a.test", "b.test", "plain-list.example.org",
                                                   "bad.example.com"]


def test_due_daily_retry_and_update_now():
    cfg = {"info": {}}
    assert protection.due(cfg, "scam", NOW)
    cfg["info"]["scam"] = {"updated": (NOW - timedelta(hours=5)).isoformat()}
    assert protection.due(cfg, "scam", NOW)                                  # downloaded from other sources
    cfg["info"]["scam"]["sources"] = protection.sources("scam")
    assert not protection.due(cfg, "scam", NOW)
    assert protection.due(cfg, "scam", NOW + timedelta(hours=20))
    cfg["update_now"] = NOW.isoformat()
    assert protection.due(cfg, "scam", NOW + timedelta(minutes=1))
    cfg["info"]["scam"]["failed"] = (NOW + timedelta(minutes=1)).isoformat()   # failed: wait an hour
    assert not protection.due(cfg, "scam", NOW + timedelta(minutes=30))
    assert protection.due(cfg, "scam", NOW + timedelta(minutes=62))


def test_update_lists_exceptions_and_which(tmp_path, monkeypatch):
    db = Database(tmp_path / "t.db")
    lists = {"scam": "fake-shop.com\nwww.fake-shop.com\n", "adult": "*.adult.example\nok.example\n"}
    seen_progress = []

    def fake_download(key, folder, progress=None, _lists=None, _missing=None):
        if key not in lists:
            raise OSError("offline")
        folder.mkdir(parents=True, exist_ok=True)
        protection.list_path(key, folder).write_text(lists[key])
        progress(1, 1, 50, 100)
        seen_progress.append(protection.download_progress(db))
        return lists[key].count("\n")
    monkeypatch.setattr(protection, "download", fake_download)
    assert protection.update_due_lists(db, NOW, tmp_path)
    assert seen_progress[0] == {"key": "scam", "part": 1, "parts": 1, "done": 50, "total": 100}
    assert protection.download_progress(db) is None                                  # cleared when done
    info = protection.settings(db)["info"]
    assert info["scam"]["count"] == 2 and "failed" in info["phishing"]
    assert not protection.update_due_lists(db, NOW + timedelta(minutes=5), tmp_path)   # nothing due
    cfg = protection.settings(db)
    cfg["allowed"] = ["ok.example"]
    p = protection.Protection(tmp_path)
    assert p.refresh(cfg) and p.count() == 4
    assert p.which("www.fake-shop.com") == "scam" and p.which("FAKE-SHOP.COM.") == "scam"
    assert p.which("sub.fake-shop.com") == "scam"                                 # a listed domain: subdomains too
    assert p.which("adult.example") == p.which("a.b.adult.example") == "adult"     # "*." entry: subdomains too
    assert p.which("ok.example") is None and p.which("example") is None
    assert not p.refresh(cfg)                                                        # nothing changed
    cfg["allowed"] = ["adult.example"]              # applies at once - and counts as a change, so the service
    assert p.refresh(cfg)                           # flushes the DNS cache instead of leaving it blocked there
    assert p.which("a.b.adult.example") is None
    cfg["enabled"] = ["scam"]
    assert p.refresh(cfg) and p.count() == 2
    assert protection.lists_with("x.adult.example", ["scam", "adult"], tmp_path) == ["adult"]
    assert protection.lists_with("fake-shop.com", ["scam", "adult"], tmp_path) == ["scam"]
    assert protection.lists_with("a.b.fake-shop.com", ["scam", "adult"], tmp_path) == ["scam"]
    assert protection.lists_with("nothing.example", ["scam", "adult"], tmp_path) == []


def test_message_names_the_list():
    event = {"display_name": "fake-shop.com", "reason": "protection:scam", "until": None}
    msg = alerts.format_message(alerts.DEFAULT_MESSAGES["protection"], event, NOW)
    assert msg == "fake-shop.com is blocked - it's on the scam list."
    assert alerts.base_reason("protection:scam") == "protection"


def test_adblock_format_and_your_own_lists(tmp_path):
    text = ["! comment", "[Adblock Plus 2.0]", "||tracker.example^", "||ads.example^$third-party",
            "||site.example/path^", "*.wild.example", "plain.example", "0.0.0.0 hosts.example"]
    assert protection.parse_entries(text) == [("tracker.example", True), ("ads.example", True),
                                              ("wild.example", True), ("plain.example", False),
                                              ("hosts.example", False)]
    cfg = {"enabled": ["scam"], "allowed": [], "info": {},
           "custom": [{"key": "custom1", "name": "Crypto", "url": "https://example.org/list.txt"}]}
    lists = protection.all_lists(cfg)
    assert "scam" in lists and lists["custom1"][0] == "Crypto" and protection.new_custom_key(cfg) == "custom2"
    assert protection.due(cfg, "custom1", NOW)                                   # never downloaded
    event = {"display_name": "coin.example", "reason": "protection:custom1", "until": None}
    msg = alerts.format_message("{site} is blocked - it's {reason}.", event, NOW, lists)
    assert msg == "coin.example is blocked - it's on the crypto list."
    (tmp_path / "custom1.txt").write_text("*.coin.example\n")
    cfg["enabled"].append("custom1")
    p = protection.Protection(tmp_path)
    p.refresh(cfg)
    assert p.which("a.coin.example") == "custom1"


def test_your_own_hand_made_list(tmp_path):
    cfg = {"enabled": ["mine1"], "allowed": [], "info": {}, "custom": [],
           "manual": [{"key": "mine1", "name": "Distractions", "entries": [{"name": "Reddit", "host": "reddit.com"},
                                                                           {"name": "", "host": "tiktok.com"}]}]}
    lists = protection.all_lists(cfg)
    assert lists["mine1"][0] == "Distractions" and not lists["mine1"][2]      # no source to download
    assert not protection.due(cfg, "mine1", NOW)                             # never tries to download it
    assert protection.new_manual_key(cfg) == "mine2"
    p = protection.Protection(tmp_path)
    assert p.refresh(cfg) and p.count() == 4                                 # 2 hosts x (exact + wildcard)
    assert p.which("reddit.com") == "mine1" and p.which("old.reddit.com") == "mine1"   # domain + subdomains
    assert p.which("example.com") is None
    cfg["manual"][0]["entries"].pop()                                        # editing it reloads (content hash)
    assert p.refresh(cfg) and p.which("tiktok.com") is None


def test_update_interval_and_automatic_updates_off():
    info = {"scam": {"updated": NOW.isoformat(), "sources": protection.sources("scam")}}
    cfg = {"info": info, "auto": True, "every_hours": 6}
    assert not protection.due(cfg, "scam", NOW + timedelta(hours=5))
    assert protection.due(cfg, "scam", NOW + timedelta(hours=6))
    cfg["auto"] = False                                                   # only "Update now" (or never downloaded)
    assert not protection.due(cfg, "scam", NOW + timedelta(days=30))
    cfg["update_now"] = (NOW + timedelta(days=30)).isoformat()
    assert protection.due(cfg, "scam", NOW + timedelta(days=30, minutes=1))


def test_allowing_a_site_is_reported_so_the_service_can_flush_dns(tmp_path):
    """Allowing a site has to make refresh() say "something changed" - the service flushes the DNS cache on that,
    and without it a site you just allowed stays blocked for as long as clients cache the old answer."""
    (tmp_path / "adult.txt").write_text("badsite.com\n*.tracker.net\n", encoding="utf-8")
    p = protection.Protection(tmp_path)
    cfg = {"enabled": ["adult"], "allowed": [], "manual": [], "custom": []}
    assert p.refresh(cfg) is True                  # first load
    assert p.refresh(cfg) is False                 # nothing changed since
    assert p.which("badsite.com") == "adult"

    cfg["allowed"] = ["badsite.com"]
    assert p.refresh(cfg) is True                  # the allow list changed
    assert p.which("badsite.com") is None
    assert p.which("www.badsite.com") is None      # and its subdomains
    assert p.which("deep.badsite.com") is None
    assert p.which("x.tracker.net") == "adult"     # everything else stays blocked

    cfg["allowed"] = []                            # taking it back is a change too
    assert p.refresh(cfg) is True
    assert p.which("badsite.com") == "adult"


class _Response:
    """A list download as _open returns it: lines of bytes, optionally cut off before line `fail_at`."""

    def __init__(self, lines, fail_at=None):
        self.lines, self.fail_at = lines, fail_at
        self.headers = {"Content-Length": str(sum(len(line) for line in lines))}

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        return False

    def __iter__(self):
        for i, line in enumerate(self.lines):
            if i == self.fail_at:
                raise ConnectionResetError("reset by peer")
            yield line


TWO = {"two": ("Two", "", [("https://a.example/1.txt", False), ("https://b.example/2.txt", True)], True)}


def test_a_failed_source_leaves_the_other_sources_in_use(tmp_path, monkeypatch):
    def fake_open(url, timeout):
        if url.startswith("https://b."):
            raise urllib.error.HTTPError(url, 410, "Gone", None, None)
        return _Response([b"0.0.0.0 bad.example\n", b"0.0.0.0 worse.example\n"])
    monkeypatch.setattr(protection, "_open", fake_open)
    missing = []
    assert protection.download("two", tmp_path, lists=TWO, missing=missing) == 2
    assert protection.list_path("two", tmp_path).read_text().split() == ["bad.example", "worse.example"]
    assert missing == [{"source": "b.example", "error": "HTTP Error 410: Gone"}]
    with pytest.raises(urllib.error.HTTPError):                  # without `missing`, one failed source fails it
        protection.download("two", tmp_path, lists=TWO)
    assert protection.list_path("two", tmp_path).read_text().split() == ["bad.example", "worse.example"]
    assert not (tmp_path / "two.tmp").exists()


def test_a_source_cut_off_halfway_takes_its_lines_back_out(tmp_path, monkeypatch):
    def fake_open(url, timeout):
        if url.startswith("https://b."):
            return _Response([b"half.example\n", b"never.example\n"], fail_at=1)
        return _Response([b"kept.example\n"])
    monkeypatch.setattr(protection, "_open", fake_open)
    missing = []
    assert protection.download("two", tmp_path, lists=TWO, missing=missing) == 1
    assert protection.list_path("two", tmp_path).read_text().split() == ["kept.example"]
    assert missing == [{"source": "b.example", "error": "ConnectionResetError: reset by peer"}]


def test_every_source_failing_fails_the_download_and_leaves_no_file(tmp_path, monkeypatch):
    def fake_open(url, timeout):
        raise OSError(f"offline {url[-5]}")
    monkeypatch.setattr(protection, "_open", fake_open)
    missing = []
    with pytest.raises(OSError, match="offline 1"):               # the first source's error, as before
        protection.download("two", tmp_path, lists=TWO, missing=missing)
    assert missing == [] and not list(tmp_path.glob("two.*"))


def test_a_list_saved_without_a_source_is_due_again_after_an_hour():
    info = {"malware": {"count": 9, "updated": NOW.isoformat(), "sources": protection.sources("malware"),
                        "missing": [{"source": "URLhaus", "error": "HTTP Error 410: Gone"}]}}
    cfg = {"info": info, "auto": True, "every_hours": 24}
    assert not protection.due(cfg, "malware", NOW + timedelta(minutes=59))
    assert protection.due(cfg, "malware", NOW + timedelta(minutes=60))
    cfg["auto"] = False                                           # automatic updates off: only "Update now"
    assert not protection.due(cfg, "malware", NOW + timedelta(hours=3))


def test_update_saves_what_came_down_and_names_the_missing_source_once(tmp_path, monkeypatch):
    db = Database(tmp_path / "t.db")
    protection.save_settings(db, {**protection.settings(db), "enabled": ["malware"]})

    def fake_download(key, folder, progress=None, _lists=None, missing=None):
        folder.mkdir(parents=True, exist_ok=True)
        protection.list_path(key, folder).write_text("*.bad.example\n")
        missing.append({"source": "URLhaus", "error": "HTTP Error 410: Gone"})
        return 1
    monkeypatch.setattr(protection, "download", fake_download)
    assert protection.update_due_lists(db, NOW, tmp_path)
    info = protection.settings(db)["info"]["malware"]
    assert info["count"] == 1 and info["missing"] == [{"source": "URLhaus", "error": "HTTP Error 410: Gone"}]
    assert not protection.update_due_lists(db, NOW + timedelta(minutes=30), tmp_path)   # not due yet
    assert protection.update_due_lists(db, NOW + timedelta(minutes=61), tmp_path)       # retried an hour later
    texts = [e["text"] for e in applog.query(db.conn, limit=50) if e["kind"] == "list_failed"]
    assert len(texts) == 1                                        # 1 line in the App log
    assert "URLhaus" in texts[0] and "HTTP Error 410: Gone" in texts[0] and "next try is in 1 hour" in texts[0]


def test_the_malware_list_takes_urlhaus_from_malware_filter():
    sources = protection.LISTS["malware"][2]
    assert (protection.URLHAUS, False) in sources and not any("urlhaus.abuse.ch" in url for url, _ in sources)
    assert protection.source_name(protection.URLHAUS) == "URLhaus"
    assert protection.source_name(protection.HAGEZI.format("tif")) == "HaGeZi"
    assert protection.source_name("https://lists.example.org/mine.txt") == "lists.example.org"
    assert protection.parse_entries(["0.0.0.0 0807.st"]) == [("0807.st", False)]   # the hosts format it uses


def test_the_news_list_blocks_each_outlet_with_its_subdomains(tmp_path, monkeypatch):
    name, what, sources, default = protection.LISTS["news"]
    assert name == "News" and "CNN, NBC and BBC" in what and not default and sources == [(protection.NEWS, True)]
    lines = [b"# Title: News Blocklist\n", b"cnn.com\n", b"nbcnews.com\n", b"www.bbc.com\n"]
    monkeypatch.setattr(protection, "_open", lambda url, timeout: _Response(lines))
    assert protection.download("news", tmp_path) == 3
    assert protection.list_path("news", tmp_path).read_text().split() == ["*.cnn.com", "*.nbcnews.com", "*.www.bbc.com"]
    p = protection.Protection(tmp_path)
    assert p.refresh({"enabled": ["news"], "allowed": [], "manual": [], "custom": []})
    assert p.which("cnn.com") == p.which("edition.cnn.com") == p.which("www.bbc.com") == "news"
    assert p.which("bbc.com") is None                             # the list has www.bbc.com without the bare domain


def test_update_now_after_a_failed_try_downloads_without_the_hour_wait():
    cfg = {"info": {"malware": {"failed": NOW.isoformat()}}}
    assert not protection.due(cfg, "malware", NOW + timedelta(minutes=10))   # failed: the hour wait
    cfg["update_now"] = (NOW + timedelta(minutes=20)).isoformat()              # "Update now" pressed after it
    assert protection.due(cfg, "malware", NOW + timedelta(minutes=21))
    cfg["info"]["malware"]["failed"] = (NOW + timedelta(minutes=22)).isoformat()   # that try failed too: wait again
    assert not protection.due(cfg, "malware", NOW + timedelta(minutes=30))
