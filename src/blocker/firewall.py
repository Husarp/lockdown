"""Lockdown's network blocks as Windows Filtering Platform filters: blocked apps, browser QUIC, video hosts, DNS lock.

Each block is a named set of filters in the service's dynamic WFP session (blocker/wfp.py). Windows deletes the
filters at a stop of the service, and the next start adds them again. All sets are read back and compared.
Defines: add(), remove(), rule_name(), SiteRule, SiteRules, quic_rule(), video_rule(), inventory(), close(),
session_losses(), DNS_LOCK, dns_lock_filters(), set_dns_lock(), remove_dns_lock(), DnsLock."""
import hashlib
import ipaddress
import logging
import ntpath
from dataclasses import dataclass

from blocker import wfp
from blocker.connections import is_loopback

log = logging.getLogger("lockdown.service")
RULE_PREFIX = "Lockdown block "
QUIC_PREFIX = "Lockdown no QUIC "        # (the Windows Firewall rule names of older versions: firewall_legacy.py)
VIDEO_RULE = "Lockdown video hosts"
_CURRENT = {"quic": "Lockdown Site QUIC ", "video": "Lockdown Site Video "}
_RECHECK_SEC = 10.0
VIDEO_DOMAINS = ("googlevideo.com", "nflxvideo.net", "ttvnw.net")
UDP = 17
BLOCK_WEIGHT = 8                         # inside Lockdown's sublayer the higher weight decides
ALL_LAYERS = ("connect4", "connect6", "accept4", "accept6")
OUT_LAYERS = ("connect4", "connect6")
DNS_LOCK = "Lockdown DNS lock"
DNS_PORTS = (53, 853)                    # DNS, and DNS over TLS (and over QUIC, UDP 853)
DNS_LOCK_WEIGHT = {"block": 4, "server": 6, "app": 7}   # under BLOCK_WEIGHT: an app's own block has priority


def _engine():
    return wfp.session()


def _specs(layers, action, weight, conditions) -> frozenset:
    conditions = frozenset(conditions)
    return frozenset(wfp.FilterSpec(layer, action, weight, conditions) for layer in layers)


_WARNED = set()


def _no_app_id(name, path) -> bool:
    if (name, path) not in _WARNED:
        _WARNED.add((name, path))
        log.warning("Firewall rule %s not added: Windows has no program id for %s", name, path)
    return False


def rule_name(exe: str) -> str:
    return RULE_PREFIX + exe


def app_filters(app: str) -> frozenset:
    """Every connection of the program, out and in, loopback excepted (as with the Windows Firewall rule before)."""
    return _specs(ALL_LAYERS, "block", BLOCK_WEIGHT, {("app", app), ("not_loopback", True)})


def add(exe: str, path: str) -> bool:
    """Block all outgoing and incoming traffic of the program at `path`."""
    app = wfp.app_id(path)
    if not app:
        return _no_app_id(rule_name(exe), path)
    return _engine().install(rule_name(exe), app_filters(app), {"kind": "app", "target": program_path(path)},
                             f"Lockdown: network blocked for {exe}")


def remove(exe: str) -> bool:
    return _engine().uninstall(rule_name(exe))


def is_video_host(name: str) -> bool:
    name = name.lower().rstrip(".")
    return any(name == d or name.endswith("." + d) for d in VIDEO_DOMAINS)


def program_path(path):
    return ntpath.normcase(ntpath.normpath(path))


def _addresses(values):
    out = set()
    for value in values:
        if is_loopback(value):
            continue
        out.add(str(ipaddress.ip_address(value)))
    return tuple(sorted(out))


@dataclass(frozen=True)
class SiteRule:
    kind: str
    target: str | tuple[str, ...]

    @property
    def name(self):
        key = self.target if self.kind == "quic" else ",".join(self.target)
        return _CURRENT[self.kind] + hashlib.sha256(key.encode()).hexdigest()[:32]

    def add(self):
        if self.kind == "quic":
            return add_quic(self.name, self.target)
        return set_video_block(self.target)


def quic_rule(path):
    return SiteRule("quic", program_path(path))


def video_rule(ips):
    return SiteRule("video", _addresses(ips))


def quic_filters(app: str) -> frozenset:
    return _specs(OUT_LAYERS, "block", BLOCK_WEIGHT,
                  {("app", app), ("protocol", UDP), ("remote_port", 443), ("not_loopback", True)})


def video_filters(ips) -> frozenset:
    specs = set()
    for layer, version in (("connect4", 4), ("connect6", 6)):
        addresses = {("remote_addr", ip) for ip in ips if ipaddress.ip_address(ip).version == version}
        if addresses:
            specs.add(wfp.FilterSpec(layer, "block", BLOCK_WEIGHT, frozenset(addresses)))
    return frozenset(specs)


def add_quic(name: str, path: str) -> bool:
    app = wfp.app_id(path)
    if not app:
        return _no_app_id(name, path)
    return _engine().install(name, quic_filters(app), {"kind": "quic", "target": path},
                             f"Lockdown: QUIC (UDP 443) off for {ntpath.basename(path)}")


def set_video_block(ips) -> bool:
    """Install an IPv4/IPv6 filter set alongside any preceding generation."""
    rule = video_rule(ips)
    if not rule.target:
        return False
    return _engine().install(rule.name, video_filters(rule.target), {"kind": "video", "target": list(rule.target)},
                             "Lockdown: video host addresses blocked")


def dns_lock_filters(apps, servers=()) -> frozenset:
    """Outbound DNS blocked for every program except `apps` (WFP program ids), loopback, and `servers` on port 53."""
    ports = {("remote_port", port) for port in DNS_PORTS}
    specs = set(_specs(OUT_LAYERS, "block", DNS_LOCK_WEIGHT["block"], ports | {("not_loopback", True)}))
    specs |= _specs(OUT_LAYERS, "permit", DNS_LOCK_WEIGHT["app"], ports | {("app", app) for app in apps})
    for layer, version in (("connect4", 4), ("connect6", 6)):
        addresses = {("remote_addr", ip) for ip in servers if ipaddress.ip_address(ip).version == version}
        if addresses:
            specs.add(wfp.FilterSpec(layer, "permit", DNS_LOCK_WEIGHT["server"],
                                     frozenset(addresses | {("remote_port", 53)})))
    return frozenset(specs)


def set_dns_lock(programs, servers=()) -> bool:
    """Install the DNS lock: DNS only from these program files, and to `servers` (DNS servers a VPN keeps)."""
    apps = sorted({app for app in (wfp.app_id(path) for path in programs) if app})
    if not apps:
        return _no_app_id(DNS_LOCK, ", ".join(programs))
    servers = _addresses(servers)
    return _engine().install(DNS_LOCK, dns_lock_filters(apps, servers), {"kind": "dns_lock", "target": list(servers)},
                             "Lockdown: DNS only through Lockdown's DNS filter")


def remove_dns_lock() -> bool:
    return _engine().uninstall(DNS_LOCK)


def _rule(kind, target):
    if kind == "quic" and isinstance(target, str) and ntpath.isabs(target):
        return quic_rule(target)
    if kind == "video" and isinstance(target, list) and all(isinstance(ip, str) for ip in target):
        try:
            return video_rule(target)
        except ValueError:
            return None
    return None


def _expected(rule):
    if rule.kind == "video":
        return video_filters(rule.target)
    app = wfp.app_id(rule.target)
    return quic_filters(app) if app else None


def inventory(kind, legacy=None):
    """Names of Lockdown's filter sets of this kind, the owned ones, and the ones with filters that match the name
    exactly. (`legacy` is for Windows Firewall rules of older versions and is always empty for WFP filters.)"""
    present, installed = set(), {}
    for name, found in _engine().inventory().items():
        key = name.casefold()
        identity = found.identity or {}
        if identity.get("kind") != kind and not key.startswith(_CURRENT[kind].casefold()):
            continue
        present.add(key)
        rule = _rule(kind, identity.get("target"))
        if rule is not None and rule.name.casefold() == key and found.specs == _expected(rule):
            installed[key] = rule
    return present, set(present), installed


def remove_site_rule(kind, name, legacy=None):
    present, _owned, _installed = inventory(kind, legacy)
    canonical = name.casefold()
    if canonical not in present:
        return True
    return _engine().uninstall(name) and canonical not in inventory(kind, legacy)[0]


def remove_video_block():
    """Remove every video filter set."""
    _, owned, _ = inventory("video", {})
    return all([remove_site_rule("video", name, {}) for name in sorted(owned)])


def close():
    """Close the service's WFP session; Windows deletes its filters with it."""
    wfp.close_session()


def session_losses() -> int:
    """How many times the service's WFP session was lost; its filters went with it each time."""
    return _engine().losses


class DnsLock:
    """The DNS lock in step with the DNS filter: on while the filter serves, off otherwise, and added again after a
    lost WFP session."""

    def __init__(self, programs=None):
        self.programs = list(programs) if programs else [wfp.own_program()]
        self.on, self.servers, self._losses = False, (), session_losses()

    def update(self, wanted: bool, servers=()) -> bool:
        servers = _addresses(servers)
        losses = session_losses()
        if losses != self._losses:
            self._losses, self.on = losses, False
        if wanted and (not self.on or servers != self.servers):
            self.on, self.servers = set_dns_lock(self.programs, servers), servers
            if self.on:
                log.info("DNS lock on: outbound DNS is allowed only for the DNS filter")
        elif not wanted and self.on and remove_dns_lock():
            self.on = False
            log.info("DNS lock off")
        return self.on


class SiteRules:
    """Reconcile one family of rules, holding verified coverage through replacement."""

    def __init__(self, kind):
        self.kind = kind
        self.desired = {}
        self.installed = {}
        self.pending_removal = set()
        self._unsafe = frozenset()
        self._present = None
        self._retry = {}
        self._next_check = float("-inf")

    @property
    def verified(self):
        return self._present is not None

    def confirmed_absent(self, name):
        return self._present is not None and name.casefold() not in self._present

    def _later(self, operation, now):
        attempt = self._retry.get(operation, (0, 0))[0] + 1
        self._retry[operation] = attempt, now + min(30, 2 ** min(attempt, 5))

    def reconcile(self, rules, legacy, now, *, unsafe=()):
        desired = {rule.name.casefold(): rule for rule in rules}
        changed = desired != self.desired or unsafe != self._unsafe
        self.desired, self._unsafe = desired, frozenset(unsafe)
        if not changed and now < self._next_check and all(now < retry for _, retry in self._retry.values()):
            return
        self._next_check = now + _RECHECK_SEC
        try:
            self._sync(legacy, now, changed)
        except Exception as error:
            log.warning("Site firewall %s inventory/operation failed: %s", self.kind, type(error).__name__)
            self._present = None

    def _sync(self, legacy, now, changed):
        desired = self.desired
        present, owned, self.installed = inventory(self.kind, legacy)
        self._present = present
        self.pending_removal = owned - desired.keys()
        self._retry = {op: state for op, state in self._retry.items()
                       if op[0] == "add" and op[1] in desired.keys() - self.installed.keys()
                       or op[0] == "remove" and op[1] in self.pending_removal}
        attempted = []
        for name in sorted(desired.keys() - self.installed.keys()):
            op = "add", name
            if now < self._retry.get(op, (0, now))[1]:
                continue
            rule = desired[name]
            if name in present and not (name in owned and remove_site_rule(self.kind, name, legacy)):
                self._later(op, now)
                log.warning("Site firewall %s rule conflict or failed repair", self.kind)
                continue
            if rule.add():
                attempted.append(name)
            else:
                self._later(op, now)
                log.warning("Site firewall %s add failed and will retry", self.kind)
        if attempted:
            present, owned, self.installed = inventory(self.kind, legacy)
            self._present = present
            self.pending_removal = owned - desired.keys()
            for name in attempted:
                op = "add", name
                if name in self.installed:
                    self._retry.pop(op, None)
                    rule = self.installed[name]
                    if self.kind == "video":
                        ipv6 = sum(":" in ip for ip in rule.target)
                        log.info("Site firewall video IP restriction verified: IPv4=%d IPv6=%d",
                                 len(rule.target) - ipv6, ipv6)
                    else:
                        log.info("Site firewall QUIC path rule verified: %s", ntpath.basename(rule.target))
                else:
                    self._later(op, now)
                    log.warning("Site firewall %s add returned success but the rule was not verified", self.kind)
        if desired.keys() - self.installed.keys():
            # An IP found to be shared must leave even when its replacement failed.
            removable = {name for name in self.pending_removal if name in self.installed
                         and self._unsafe.intersection(self.installed[name].target)}
        else:
            removable = self.pending_removal
        if changed and not desired and self.kind == "video" and not self.pending_removal:
            remove_video_block()
        for name in sorted(removable):
            op = "remove", name
            if now < self._retry.get(op, (0, now))[1]:
                continue
            if remove_site_rule(self.kind, name, legacy):
                self._present.discard(name)
                self.pending_removal.remove(name)
                self.installed.pop(name, None)
                self._retry.pop(op, None)
                log.info("Site firewall %s rule removed", self.kind)
            else:
                self._later(op, now)
                log.warning("Site firewall %s removal failed and will retry", self.kind)
