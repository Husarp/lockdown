"""Windows network adapters pointed at Lockdown's DNS filter, with the upstream DNS chosen by the routing table.

Reason: the filter is the first DNS server on connected adapters (IPv4 "127.0.0.1, <own servers>", IPv6 "::1"). The
adapter's own servers are listed after the filter for lookups while the service is stopped. Tunnel and VPN adapters
are never rewritten. The filter forwards to the DNS servers of the interface for internet traffic, the tunnel while a
VPN is connected. Originals are saved for restore (uninstall, repair, all lists switched off).
Globals: SAVED_KEY, TUNNEL_IF_TYPES, set_dns, is_tunnel, adapters, best_interface, choose_upstreams, tunnel_servers,
plan, point_to_filter, network_upstreams, restore
Standard library only (runs in the service)."""
import ctypes
import ipaddress
import json
import re
import socket
import struct
import uuid
import winreg
from ctypes import wintypes

from blocker import dnsfilter

SAVED_KEY = "dns_filter.saved"   # JSON {adapter guid: {"v4": original static DNS or "" (automatic), "v6": ...}}
TUNNEL_IF_TYPES = {23, 53, 131}   # PPP, proprietary virtual (WireGuard, Wintun, TAP-Windows), tunnel
_VPN_NAMES = re.compile(r"\b(wireguard|wintun|openvpn|tap-windows|tailscale|zerotier|nordlynx|anyconnect|vpn|tun|tap)\b",
                        re.IGNORECASE)
_PROBE = {socket.AF_INET: "192.0.2.1", socket.AF_INET6: "2001:db8::1"}   # documentation addresses, never sent to
_IFACES = {False: r"SYSTEM\CurrentControlSet\Services\Tcpip\Parameters\Interfaces",
           True: r"SYSTEM\CurrentControlSet\Services\Tcpip6\Parameters\Interfaces"}
_logged = None   # (route, upstreams) last written to the log


# ---------- setting an adapter's DNS ----------

class _GUID(ctypes.Structure):
    _fields_ = [("Data1", wintypes.DWORD), ("Data2", wintypes.WORD), ("Data3", wintypes.WORD),
                ("Data4", ctypes.c_ubyte * 8)]


class _DnsInterfaceSettings(ctypes.Structure):
    _fields_ = [("Version", wintypes.ULONG), ("Flags", ctypes.c_ulonglong), ("Domain", wintypes.LPWSTR),
                ("NameServer", wintypes.LPWSTR), ("SearchList", wintypes.LPWSTR),
                ("RegistrationEnabled", wintypes.ULONG), ("RegisterAdapterName", wintypes.ULONG),
                ("EnableLLMNR", wintypes.ULONG), ("QueryAdapterName", wintypes.ULONG),
                ("ProfileNameServer", wintypes.LPWSTR)]


_DNS_SETTING_IPV6, _DNS_SETTING_NAMESERVER = 0x1, 0x2


def set_dns(guid: str, servers: str, ipv6: bool = False) -> int:
    """Set an adapter's DNS servers ("a,b"; "" = automatic). Returns the Windows error code (0 = done)."""
    fn = ctypes.windll.iphlpapi.SetInterfaceDnsSettings
    fn.argtypes = [_GUID, ctypes.POINTER(_DnsInterfaceSettings)]
    fn.restype = wintypes.DWORD
    settings = _DnsInterfaceSettings(Version=1, Flags=_DNS_SETTING_NAMESERVER | (_DNS_SETTING_IPV6 if ipv6 else 0),
                                     NameServer=servers)
    return fn(_GUID.from_buffer_copy(uuid.UUID(guid).bytes_le), ctypes.byref(settings))


def _servers(text: str) -> list[str]:
    return [s for s in text.replace(",", " ").split() if s]


def _loopback(server: str) -> bool:
    """127.0.0.0/8 or ::1: the filter itself (or another local resolver), never an adapter's own DNS."""
    try:
        return ipaddress.ip_address(server.split("%")[0]).is_loopback
    except ValueError:
        return False


def _value(key, name: str) -> str:
    try:
        value = winreg.QueryValueEx(key, name)[0]
    except OSError:
        return ""
    return " ".join(value) if isinstance(value, list) else str(value or "")


# ---------- which adapters are up, and which of them are tunnels ----------

class _AdapterAddresses(ctypes.Structure):
    pass


_AdapterAddresses._fields_ = [   # only the start of IP_ADAPTER_ADDRESSES (up to Ipv6IfIndex)
    ("Length", wintypes.ULONG), ("IfIndex", wintypes.DWORD), ("Next", ctypes.POINTER(_AdapterAddresses)),
    ("AdapterName", ctypes.c_char_p), ("FirstUnicastAddress", ctypes.c_void_p),
    ("FirstAnycastAddress", ctypes.c_void_p), ("FirstMulticastAddress", ctypes.c_void_p),
    ("FirstDnsServerAddress", ctypes.c_void_p), ("DnsSuffix", wintypes.LPWSTR), ("Description", wintypes.LPWSTR),
    ("FriendlyName", wintypes.LPWSTR), ("PhysicalAddress", ctypes.c_ubyte * 8),
    ("PhysicalAddressLength", wintypes.ULONG), ("Flags", wintypes.ULONG), ("Mtu", wintypes.ULONG),
    ("IfType", wintypes.DWORD), ("OperStatus", ctypes.c_int), ("Ipv6IfIndex", wintypes.DWORD)]


def is_tunnel(if_type: int, description: str, name: str) -> bool:
    """A tunnel or VPN adapter: tunnel, PPP or virtual interface type, or a VPN driver's name (WireGuard, Wintun,
    OpenVPN TAP/TUN, ...)."""
    return if_type in TUNNEL_IF_TYPES or bool(_VPN_NAMES.search(f"{description} {name}"))


def _interfaces() -> dict[str, dict]:
    """Connected adapters by GUID ("{...}", lowercase): {"index", "name", "tunnel"}. The registry also lists unplugged
    adapters."""
    size = wintypes.ULONG(64 * 1024)
    for _ in range(3):
        buf = ctypes.create_string_buffer(size.value)
        err = ctypes.windll.iphlpapi.GetAdaptersAddresses(0, 0x0F, None, buf, ctypes.byref(size))   # skip addresses
        if err != 111:   # ERROR_BUFFER_OVERFLOW: size now holds what's needed
            break
    if err:
        return {}
    out, entry = {}, ctypes.cast(buf, ctypes.POINTER(_AdapterAddresses))
    while entry:
        a = entry.contents
        if a.OperStatus == 1:   # IfOperStatusUp
            out[a.AdapterName.decode().lower()] = {"index": a.IfIndex or a.Ipv6IfIndex, "name": a.FriendlyName or "",
                                                   "tunnel": is_tunnel(a.IfType, a.Description or "",
                                                                       a.FriendlyName or "")}
        entry = a.Next
    return out


def adapters() -> dict[str, dict]:
    """Connected network adapters that use DNS: {guid: {"v4": static IPv4 DNS, "dhcp": IPv4 DNS from the network,
    "v6": static IPv6 DNS, "index": interface index, "name": its name, "tunnel": a tunnel or VPN adapter}}."""
    out = {}
    up = _interfaces()
    with winreg.OpenKey(winreg.HKEY_LOCAL_MACHINE, _IFACES[False]) as root:
        for i in range(winreg.QueryInfoKey(root)[0]):
            guid = winreg.EnumKey(root, i)
            if guid.lower() not in up:
                continue
            with winreg.OpenKey(root, guid) as k:
                info = {"v4": _value(k, "NameServer"), "dhcp": _value(k, "DhcpNameServer"), "v6": "",
                        **up[guid.lower()]}
            if info["v4"] or info["dhcp"]:
                out[guid] = info
    for guid, info in out.items():
        try:
            with winreg.OpenKey(winreg.HKEY_LOCAL_MACHINE, rf"{_IFACES[True]}\{guid}") as k:
                info["v6"] = _value(k, "NameServer")
        except OSError:
            pass
    return out


def best_interface(family: int = socket.AF_INET) -> int | None:
    """Index of the interface for internet traffic: the longest matching route, then the lowest sum of route metric
    and interface metric. This selects a VPN's 0.0.0.0/0 route or 0.0.0.0/1 + 128.0.0.0/1 pair. A route lookup with no
    traffic. None without a route."""
    packed = socket.inet_pton(family, _PROBE[family])
    if family == socket.AF_INET:
        raw = struct.pack("<HH", family, 0) + packed + bytes(8)   # sockaddr_in
    else:
        raw = struct.pack("<HHI", family, 0, 0) + packed + bytes(4)   # sockaddr_in6
    addr = (ctypes.c_char * len(raw)).from_buffer_copy(raw)
    index = wintypes.DWORD()
    fn = ctypes.windll.iphlpapi.GetBestInterfaceEx
    fn.argtypes = [ctypes.c_void_p, ctypes.POINTER(wintypes.DWORD)]
    fn.restype = wintypes.DWORD
    if fn(ctypes.cast(addr, ctypes.c_void_p), ctypes.byref(index)):
        return None
    return index.value or None


# ---------- the planned changes and the upstream servers ----------

def _points_here(info: dict) -> bool:
    return _servers(info["v4"])[:1] == [dnsfilter.FILTER_V4] or info["v6"] == dnsfilter.FILTER_V6


def _own(value: str) -> list[str]:
    """An adapter's own servers: its DNS setting without the filter (or anything else on loopback)."""
    return [s for s in _servers(value) if not _loopback(s)]


def _original(value: str, old: str | None, vpn: set[str]) -> str:
    """The DNS setting to save as the adapter's own, never loopback or a VPN's servers. While a VPN's servers are set
    on the adapter, the earlier save is unchanged."""
    found = _servers(value)
    if old is not None and any(s in vpn for s in found):
        return old
    return ",".join(s for s in found if not _loopback(s) and s not in vpn)


def choose_upstreams(servers: dict[str, list[str]], current: dict[str, dict], best: int | None) -> list[str]:
    """The DNS servers to forward to: the servers of the adapter with the best route (`best`: the interface index), else
    the servers of the other adapters, tunnels last."""
    route = next((g for g, info in current.items() if best and info.get("index") == best), None)
    if route and servers.get(route):
        return list(servers[route])
    out = []
    for tunnels in (False, True):
        for guid, found in servers.items():
            if bool(current[guid].get("tunnel")) == tunnels:
                out += [s for s in found if s not in out]
        if out:
            break
    return out


def tunnel_servers(current: dict[str, dict]) -> list[str]:
    """The DNS servers set on connected tunnel and VPN adapters (static IPv4, from the network, static IPv6). A WFP
    address condition has no field for a scope id, and the list has no scope ids (fe80::1%12 is fe80::1)."""
    found = []
    for info in current.values():
        if info.get("tunnel"):
            for server in (s.split("%")[0] for s in _own(info["v4"]) + _own(info["dhcp"]) + _own(info["v6"])):
                try:
                    ipaddress.ip_address(server)
                except ValueError:
                    continue
                if server not in found:
                    found.append(server)
    return found


def plan(current: dict[str, dict], saved: dict[str, dict], best: int | None = None) -> tuple[dict, list, list[str]]:
    """The changes that set the filter as the first DNS server on all adapters except tunnels. `best`: interface index
    of the best route (best_interface()). Returns (saved originals, [(guid, servers, ipv6)] to set, upstream DNS
    servers)."""
    saved = dict(saved)
    changes, servers = [], {}
    vpn = {s for info in current.values() if info.get("tunnel")
           for s in _own(info["v4"]) + _own(info["dhcp"]) + _own(info["v6"])}
    for guid, info in current.items():
        if info.get("tunnel"):   # never rewritten (DNS set by an older version is undone)
            original, own = saved.pop(guid, None), info["v4"]
            if _points_here(info):
                original = original or {"v4": ",".join(_own(info["v4"])), "v6": ""}
                changes += [(guid, original["v4"], False), (guid, original["v6"], True)]
                own = original["v4"]
            servers[guid] = _own(own) or _own(info["dhcp"])
            continue
        ours = _servers(info["v4"])[:1] == [dnsfilter.FILTER_V4]
        old = saved.get(guid, {})
        saved[guid] = {"v4": ",".join(_own(old.get("v4", ""))) if ours else _original(info["v4"], old.get("v4"), vpn),
                       "v6": ",".join(_own(old.get("v6", ""))) if info["v6"] == dnsfilter.FILTER_V6
                       else _original(info["v6"], old.get("v6"), vpn)}
        upstream = _own(saved[guid]["v4"]) or _own(info["dhcp"])
        if not upstream:
            continue
        servers[guid] = upstream
        wanted = ",".join([dnsfilter.FILTER_V4] + upstream)
        if ",".join(_servers(info["v4"])) != wanted:
            changes.append((guid, wanted, False))
        if info["v6"] != dnsfilter.FILTER_V6:
            changes.append((guid, dnsfilter.FILTER_V6, True))
    return saved, changes, choose_upstreams(servers, current, best)


def _load(db) -> dict:
    try:
        return json.loads(db.get_setting(SAVED_KEY, "") or "{}")
    except ValueError:
        return {}


def _log_route(current: dict[str, dict], best: int | None, upstreams: list[str], log):
    """Log where lookups go whenever that changes (a VPN connecting or disconnecting)."""
    global _logged
    route = "no route" if best is None else next(
        (info["name"] for info in current.values() if info.get("index") == best and info["name"]), f"interface {best}")
    if log and (route, upstreams) != _logged:
        _logged = (route, list(upstreams))
        log.info("DNS filter: internet route via %s, forwarding to %s", route, ", ".join(upstreams) or "no server")


def point_to_filter(db, log=None, ready=None, vpn=None) -> list[str]:
    """Make every adapter except tunnels use the filter (new networks too). Returns the upstream DNS servers.
    `vpn(servers)` hears the connected VPN adapters' own DNS servers (tunnel_servers)."""
    current, best = adapters(), best_interface()
    saved, changes, upstreams = plan(current, _load(db), best)
    if ready is not None:
        ready(upstreams)
    if vpn is not None:
        vpn(tunnel_servers(current))
    db.set_setting(SAVED_KEY, json.dumps(saved))
    for guid, servers, ipv6 in changes:
        err = set_dns(guid, servers, ipv6)
        if log:
            if err:
                log.warning("DNS filter: couldn't set DNS of adapter %s (error %d)", guid, err)
            else:
                log.info("DNS filter: adapter %s now uses %s", guid, servers or "automatic DNS")
    _log_route(current, best, upstreams, log)
    return upstreams


def network_upstreams() -> list[str]:
    """The network's own DNS servers as the filter chooses them, read from the current settings (the filter left
    out): for asking a real DNS server directly."""
    current = adapters()
    servers = {g: found for g, info in current.items() if (found := _own(info["v4"]) or _own(info["dhcp"]))}
    return choose_upstreams(servers, current, best_interface())


def restore(db, log=None):
    """Give every adapter its original DNS settings back: automatic DNS for one still pointing at the filter whose
    original wasn't saved (a tunnel is given back the servers it had behind the filter)."""
    saved = _load(db)
    for guid, info in adapters().items():
        if guid not in saved and _points_here(info):
            saved[guid] = {"v4": ",".join(_own(info["v4"])) if info.get("tunnel") else "", "v6": ""}
    pending = {}
    for guid, original in saved.items():
        for ipv6 in (False, True):
            err = set_dns(guid, original["v6" if ipv6 else "v4"], ipv6)
            if err and err != 2:   # 2: the adapter does not exist
                pending[guid] = original
                if log:
                    log.warning("DNS filter: couldn't restore DNS of adapter %s (error %d)", guid, err)
    if saved and not pending and log:
        log.info("DNS filter: original DNS settings restored")
    db.set_setting(SAVED_KEY, json.dumps(pending))
    return not pending
