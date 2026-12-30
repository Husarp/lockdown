"""Lockdown's Windows Filtering Platform session: named sets of filters, added, deleted and read back.

The service has 1 dynamic WFP session. Windows deletes all filters of a dynamic session at the end of the session,
also after a crash of the service. blocker/firewall.py builds the FilterSpec values, and this file adds them as WFP
filters under Lockdown's own provider and sublayer and reads the filters back.
Defines: PROVIDER, SUBLAYER, FilterSpec, FilterSet, WfpError, Engine, app_id(), own_program(), session(), close_session()."""
import ctypes
import ipaddress
import json
import logging
import ntpath
import sys
import threading
from contextlib import contextmanager
from dataclasses import dataclass

from blocker import wfp_api as W

log = logging.getLogger("lockdown.service")
PROVIDER = W.guid("d9fec51e-6cb0-43b0-8175-12b28e560030")
SUBLAYER = W.guid("03863548-464f-46e8-b4b3-b6d299df3ea8")
SUBLAYER_WEIGHT = 0xFFFF   # evaluated before the sublayers of other software and their soft permits
_LAYER_NAMES = {W.guid_text(key): name for name, key in W.LAYERS.items()}
_FIELD_NAMES = {W.guid_text(key): name for name, key in W.FIELDS.items()}
_ACTIONS = {"block": W.FWP_ACTION_BLOCK, "permit": W.FWP_ACTION_PERMIT}
_BATCH = 256


@dataclass(frozen=True)
class FilterSpec:
    """1 filter: layer (connect4, connect6, accept4, accept6), action (block or permit), weight 0 to 15 inside
    Lockdown's sublayer, and (field, value) conditions. Values of the same field are alternatives, and all fields
    apply."""
    layer: str
    action: str
    weight: int
    conditions: frozenset


@dataclass(frozen=True)
class FilterSet:
    """The filters stored under one name, with the identity firewall.py saved on each of them."""
    name: str
    identity: dict | None
    specs: frozenset
    ids: tuple = ()


class WfpError(OSError):
    def __init__(self, call: str, code: int):
        super().__init__(f"{call} returned 0x{code:08X}")
        self.call, self.code = call, code


def _blob(data: bytes, keep: list) -> W.FWP_BYTE_BLOB:
    buffer = (ctypes.c_ubyte * len(data)).from_buffer_copy(data)
    keep.append(buffer)
    return W.FWP_BYTE_BLOB(len(data), ctypes.cast(buffer, ctypes.POINTER(ctypes.c_ubyte)))


def _encode_condition(slot, field: str, value, keep: list):
    slot.matchType = W.FWP_MATCH_EQUAL
    slot.fieldKey = W.FIELDS["flags" if field == "not_loopback" else field]
    cv = slot.conditionValue
    if field == "app":
        blob = _blob((value + "\0").encode("utf-16-le"), keep)
        keep.append(blob)
        cv.type, cv.value.byteBlob = W.FWP_BYTE_BLOB_TYPE, ctypes.pointer(blob)
    elif field == "protocol":
        cv.type, cv.value.uint8 = W.FWP_UINT8, value
    elif field == "remote_port":
        cv.type, cv.value.uint16 = W.FWP_UINT16, value
    elif field == "remote_addr":
        ip = ipaddress.ip_address(value)
        if ip.version == 4:
            cv.type, cv.value.uint32 = W.FWP_UINT32, int(ip)   # host order, as WFP compares IPv4 addresses
        else:
            array = W.FWP_BYTE_ARRAY16()
            array.byteArray16[:] = list(ip.packed)
            keep.append(array)
            cv.type, cv.value.byteArray16 = W.FWP_BYTE_ARRAY16_TYPE, ctypes.pointer(array)
    elif field == "not_loopback":
        slot.matchType = W.FWP_MATCH_FLAGS_NONE_SET
        cv.type, cv.value.uint32 = W.FWP_UINT32, W.FWP_CONDITION_FLAG_IS_LOOPBACK
    else:
        raise ValueError(f"unknown filter condition {field}")


def build_filter(name: str, description: str, spec: FilterSpec, data: bytes) -> tuple[W.FWPM_FILTER0, list]:
    """FWPM_FILTER0 for one spec, and the buffers it points into (they must outlive the WFP call)."""
    keep = []
    conditions = (W.FWPM_FILTER_CONDITION0 * len(spec.conditions))()
    for slot, (field, value) in zip(conditions, sorted(spec.conditions, key=repr)):
        _encode_condition(slot, field, value, keep)
    keep.append(conditions)
    f = W.FWPM_FILTER0()
    f.displayData.name, f.displayData.description = name, description
    f.providerKey = ctypes.pointer(PROVIDER)
    f.providerData = _blob(data, keep)
    f.layerKey, f.subLayerKey = W.LAYERS[spec.layer], SUBLAYER
    f.weight.type, f.weight.value.uint8 = W.FWP_UINT8, spec.weight
    f.numFilterConditions = len(conditions)
    f.filterCondition = ctypes.cast(conditions, ctypes.POINTER(W.FWPM_FILTER_CONDITION0))
    f.action.type = _ACTIONS[spec.action]
    return f, keep


def _decode_condition(c) -> tuple:
    field = _FIELD_NAMES.get(W.guid_text(c.fieldKey), "field " + W.guid_text(c.fieldKey))
    cv = c.conditionValue
    if field == "flags" and c.matchType == W.FWP_MATCH_FLAGS_NONE_SET and cv.type == W.FWP_UINT32 \
            and cv.value.uint32 == W.FWP_CONDITION_FLAG_IS_LOOPBACK:
        return "not_loopback", True
    if cv.type == W.FWP_BYTE_BLOB_TYPE and cv.value.byteBlob:
        blob = cv.value.byteBlob.contents
        return field, ctypes.string_at(blob.data, blob.size).decode("utf-16-le", "replace").rstrip("\0")
    if cv.type == W.FWP_UINT32 and field == "remote_addr":
        return field, str(ipaddress.IPv4Address(cv.value.uint32))
    if cv.type == W.FWP_BYTE_ARRAY16_TYPE and cv.value.byteArray16:
        return field, str(ipaddress.IPv6Address(bytes(cv.value.byteArray16.contents.byteArray16)))
    value = {W.FWP_UINT8: cv.value.uint8, W.FWP_UINT16: cv.value.uint16, W.FWP_UINT32: cv.value.uint32}.get(cv.type)
    return (field, value) if c.matchType == W.FWP_MATCH_EQUAL and value is not None else (field, ("match", c.matchType, cv.type))


def read_filter(f: W.FWPM_FILTER0) -> tuple[str, dict | None, FilterSpec, int] | None:
    """(name, identity, spec, filter id) of one filter as WFP holds it; None outside Lockdown's four layers."""
    layer = _LAYER_NAMES.get(W.guid_text(f.layerKey))
    if layer is None:
        return None
    identity = None
    if f.providerData.size and f.providerData.data:
        try:
            identity = json.loads(ctypes.string_at(f.providerData.data, f.providerData.size))
        except ValueError:
            identity = None
    conditions = frozenset(_decode_condition(f.filterCondition[i]) for i in range(f.numFilterConditions))
    action = next((name for name, code in _ACTIONS.items() if code == f.action.type), hex(f.action.type))
    weight = f.weight.value.uint8 if f.weight.type == W.FWP_UINT8 else None
    return f.displayData.name or "", identity, FilterSpec(layer, action, weight, conditions), f.filterId


class Engine:
    """One dynamic WFP session. Thread-safe; the session opens on first use and lasts until close()."""

    def __init__(self):
        self._handle = None
        self._lock = threading.RLock()
        self._warned = set()
        self.losses = 0            # sessions lost after an error, with all their filters

    def _call(self, name: str, *args, ok=(0,)) -> int:
        code = getattr(W.api(), name)(*args)
        if code not in ok:
            if code in W.SESSION_GONE:
                self._lose(name, code)
            raise WfpError(name, code)
        return code

    def _lose(self, call: str, code: int):
        """Drop a session that can't be used any more, with its handle and filters. The next call opens a new session,
        and the callers add the filters again (firewall.session_losses())."""
        if self._handle is None:
            return
        W.api().FwpmEngineClose0(self._handle)
        self._handle = None
        self.losses += 1
        log.warning("WFP session lost (%s returned 0x%08X). The next change opens a new session", call, code)

    @contextmanager
    def _transaction(self, handle):
        self._call("FwpmTransactionBegin0", handle, 0)
        try:
            yield
        except BaseException:
            W.api().FwpmTransactionAbort0(handle)
            raise
        self._call("FwpmTransactionCommit0", handle)

    def _open(self):
        if self._handle is not None:
            return self._handle
        session = W.FWPM_SESSION0()
        session.displayData.name = "Lockdown"
        session.displayData.description = "Lockdown blocks. Windows deletes these filters at the end of the session."
        session.flags, session.txnWaitTimeoutInMSec = W.FWPM_SESSION_FLAG_DYNAMIC, 5000
        handle = ctypes.c_void_p()
        self._call("FwpmEngineOpen0", None, W.RPC_C_AUTHN_WINNT, None, ctypes.byref(session), ctypes.byref(handle))
        try:
            with self._transaction(handle):
                provider = W.FWPM_PROVIDER0(providerKey=PROVIDER)
                provider.displayData.name, provider.displayData.description = "Lockdown", "Lockdown app and site blocks"
                self._call("FwpmProviderAdd0", handle, ctypes.byref(provider), None, ok=(0, W.FWP_E_ALREADY_EXISTS))
                sublayer = W.FWPM_SUBLAYER0(subLayerKey=SUBLAYER, weight=SUBLAYER_WEIGHT)
                sublayer.displayData.name, sublayer.displayData.description = "Lockdown", "Lockdown app and site blocks"
                sublayer.providerKey = ctypes.pointer(PROVIDER)
                self._call("FwpmSubLayerAdd0", handle, ctypes.byref(sublayer), None, ok=(0, W.FWP_E_ALREADY_EXISTS))
        except BaseException:
            W.api().FwpmEngineClose0(handle)
            raise
        self._handle = handle
        log.info("WFP session open: Lockdown's filters last while this service runs")
        return handle

    def _filters(self, handle) -> list[tuple[str, dict | None, FilterSpec, int]]:
        found = []
        for layer in W.LAYERS.values():
            template = W.FWPM_FILTER_ENUM_TEMPLATE0(layerKey=layer, enumType=W.FWP_FILTER_ENUM_OVERLAPPING,
                                                    actionMask=0xFFFFFFFF)
            template.providerKey = ctypes.pointer(PROVIDER)
            enum = ctypes.c_void_p()
            self._call("FwpmFilterCreateEnumHandle0", handle, ctypes.byref(template), ctypes.byref(enum))
            try:
                while True:
                    entries, count = ctypes.c_void_p(), ctypes.c_uint32()
                    self._call("FwpmFilterEnum0", handle, enum, _BATCH, ctypes.byref(entries), ctypes.byref(count))
                    try:
                        array = ctypes.cast(entries, ctypes.POINTER(ctypes.POINTER(W.FWPM_FILTER0)))
                        found += [item for i in range(count.value) if (item := read_filter(array[i].contents))]
                    finally:
                        if entries:
                            W.api().FwpmFreeMemory0(ctypes.byref(entries))
                    if count.value < _BATCH:
                        break
            finally:
                W.api().FwpmFilterDestroyEnumHandle0(handle, enum)
        return found

    def inventory(self) -> dict[str, FilterSet]:
        """Every filter set under Lockdown's provider, as WFP holds it. Raises OSError when WFP can't be read."""
        with self._lock:
            sets = {}
            for name, identity, spec, filter_id in self._filters(self._open()):
                old = sets.get(name.casefold())
                specs = (old.specs if old else frozenset()) | {spec}
                ids = (old.ids if old else ()) + (filter_id,)
                sets[name.casefold()] = FilterSet(old.name if old else name, identity or (old and old.identity), specs, ids)
            return {found.name: found for found in sets.values()}

    def _replace(self, name: str, specs, data: bytes | None, description: str) -> bool:
        with self._lock:
            try:
                handle = self._open()
                old = [i for n, _, _, i in self._filters(handle) if n.casefold() == name.casefold()]
                if data is None and not old:
                    return True
                with self._transaction(handle):
                    for filter_id in old:
                        self._call("FwpmFilterDeleteById0", handle, filter_id, ok=(0, W.FWP_E_FILTER_NOT_FOUND))
                    for spec in sorted(specs, key=repr):
                        f, keep = build_filter(name, description, spec, data)
                        self._call("FwpmFilterAdd0", handle, ctypes.byref(f), None, ctypes.byref(ctypes.c_uint64()))
            except (OSError, ValueError) as error:
                if (name, str(error)) not in self._warned:
                    self._warned.add((name, str(error)))
                    log.warning("Firewall rule %s: WFP change not made (%s)", name, error)
                return False
            self._warned = {item for item in self._warned if item[0] != name}
            return True

    def install(self, name: str, specs, identity: dict, description: str) -> bool:
        """Replace the filter set called `name` with `specs` in one transaction: all of them, or none."""
        data = json.dumps({"set": name, **identity}, sort_keys=True).encode()
        return self._replace(name, specs, data, description)

    def uninstall(self, name: str) -> bool:
        """Delete every filter called `name` (True when none is left)."""
        return self._replace(name, (), None, "")

    def close(self):
        with self._lock:
            if self._handle is not None:
                W.api().FwpmEngineClose0(self._handle)
                self._handle = None
                log.info("WFP session closed")


def _long_path(path: str) -> str:
    # Windows uses the long path of a running program. All existing parts of `path` are expanded to long names.
    if sys.platform != "win32":
        return ntpath.normpath(path)
    kernel32 = ctypes.WinDLL("kernel32")
    kernel32.GetLongPathNameW.argtypes = [ctypes.c_wchar_p, ctypes.c_wchar_p, ctypes.c_uint32]
    head, tail = ntpath.normpath(ntpath.abspath(path)), []
    buffer = ctypes.create_unicode_buffer(32768)
    while True:
        if kernel32.GetLongPathNameW(head, buffer, len(buffer)):
            return ntpath.join(buffer.value, *reversed(tail))
        parent, name = ntpath.split(head)
        if not name or parent == head:
            return ntpath.normpath(ntpath.abspath(path))
        tail.append(name)
        head = parent


def _device_path(path: str) -> str | None:
    # The id Windows gives an existing file: its \device\... path in lower case (checked against the API in tests).
    drive, rest = ntpath.splitdrive(path)
    if len(drive) != 2 or not rest.startswith("\\"):
        return None
    buffer = ctypes.create_unicode_buffer(1024)
    if not ctypes.WinDLL("kernel32").QueryDosDeviceW(drive, buffer, len(buffer)):
        return None
    return (buffer.value + rest).lower()


def app_id(path: str) -> str | None:
    """The WFP application id of a program file: the long device path in lower case. A program that is not installed
    yet gets the id of the future file, and a block applies from the first start."""
    out = ctypes.c_void_p()
    try:
        path = _long_path(path)
        code = W.api().FwpmGetAppIdFromFileName0(path, ctypes.byref(out))
    except (OSError, AttributeError):
        return None
    if code == 0:
        try:
            blob = ctypes.cast(out, ctypes.POINTER(W.FWP_BYTE_BLOB)).contents
            return ctypes.string_at(blob.data, blob.size).decode("utf-16-le").rstrip("\0")
        finally:
            W.api().FwpmFreeMemory0(ctypes.byref(out))
    return _device_path(path) if code in (2, 3) else None   # ERROR_FILE_NOT_FOUND, ERROR_PATH_NOT_FOUND


def own_program() -> str:
    """This process's program file (LockdownService.exe; the real python.exe when run from source)."""
    kernel32 = ctypes.WinDLL("kernel32")
    kernel32.GetCurrentProcess.restype = ctypes.c_void_p
    kernel32.QueryFullProcessImageNameW.argtypes = [ctypes.c_void_p, ctypes.c_uint32, ctypes.c_wchar_p,
                                                    ctypes.POINTER(ctypes.c_uint32)]
    buffer = ctypes.create_unicode_buffer(32768)
    size = ctypes.c_uint32(len(buffer))
    if kernel32.QueryFullProcessImageNameW(kernel32.GetCurrentProcess(), 0, buffer, ctypes.byref(size)):
        return buffer.value
    return sys.executable


_SESSION = None
_SESSION_LOCK = threading.Lock()


def session() -> Engine:
    """The process-wide engine (one dynamic session per service process)."""
    global _SESSION
    with _SESSION_LOCK:
        if _SESSION is None:
            _SESSION = Engine()
        return _SESSION


def close_session():
    with _SESSION_LOCK:
        if _SESSION is not None:
            _SESSION.close()
