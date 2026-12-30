"""ctypes bindings for the Windows Filtering Platform management API in fwpuclnt.dll.

blocker/wfp.py adds, deletes and reads Lockdown's filters through these. The file holds only C structures,
constants and function prototypes, with no block logic of its own.
Defines: GUID, guid(), guid_text(), the FWP_ and FWPM_ structures and constants, LAYERS, FIELDS, api()."""
import ctypes
import uuid

_ptr = ctypes.POINTER


class GUID(ctypes.Structure):
    _fields_ = [("Data1", ctypes.c_uint32), ("Data2", ctypes.c_uint16), ("Data3", ctypes.c_uint16),
                ("Data4", ctypes.c_ubyte * 8)]


def guid(text: str) -> GUID:
    return GUID.from_buffer_copy(uuid.UUID(text).bytes_le)


def guid_text(value: GUID) -> str:
    return str(uuid.UUID(bytes_le=bytes(value)))


# fwptypes.h / fwpmtypes.h values (FWP_DATA_TYPE, FWP_MATCH_TYPE, FWP_ACTION_TYPE and flags).
FWP_EMPTY, FWP_UINT8, FWP_UINT16, FWP_UINT32, FWP_UINT64 = 0, 1, 2, 3, 4
FWP_BYTE_ARRAY16_TYPE, FWP_BYTE_BLOB_TYPE = 11, 12
FWP_MATCH_EQUAL, FWP_MATCH_FLAGS_ALL_SET, FWP_MATCH_FLAGS_NONE_SET = 0, 6, 8
FWP_ACTION_BLOCK, FWP_ACTION_PERMIT = 0x1001, 0x1002
FWP_CONDITION_FLAG_IS_LOOPBACK = 0x1
FWPM_SESSION_FLAG_DYNAMIC = 0x1
FWP_FILTER_ENUM_OVERLAPPING = 1
RPC_C_AUTHN_WINNT = 10
ERROR_ACCESS_DENIED = 5
FWP_E_FILTER_NOT_FOUND = 0x80320003
FWP_E_ALREADY_EXISTS = 0x80320009
FWP_E_SESSION_ABORTED = 0x80320010
# Results of calls on an unusable engine handle: ERROR_INVALID_HANDLE, RPC_S_INVALID_BINDING,
# RPC_S_SERVER_UNAVAILABLE, RPC_S_CALL_FAILED, RPC_S_CALL_FAILED_DNE, EPT_S_NOT_REGISTERED, FWP_E_SESSION_ABORTED.
SESSION_GONE = frozenset({6, 1702, 1722, 1726, 1727, 1753, FWP_E_SESSION_ABORTED})

LAYERS = {
    "connect4": guid("c38d57d1-05a7-4c33-904f-7fbceee60e82"),   # FWPM_LAYER_ALE_AUTH_CONNECT_V4
    "connect6": guid("4a72393b-319f-44bc-84c3-ba54dcb3b6b4"),   # FWPM_LAYER_ALE_AUTH_CONNECT_V6
    "accept4": guid("e1cd9fe7-f4b5-4273-96c0-592e487b8650"),    # FWPM_LAYER_ALE_AUTH_RECV_ACCEPT_V4
    "accept6": guid("a3b42c97-9f04-4672-b87e-cee9c483257f"),    # FWPM_LAYER_ALE_AUTH_RECV_ACCEPT_V6
}
FIELDS = {
    "app": guid("d78e1e87-8644-4ea5-9437-d809ecefc971"),          # FWPM_CONDITION_ALE_APP_ID
    "protocol": guid("3971ef2b-623e-4f9a-8cb1-6e79b806b9a7"),     # FWPM_CONDITION_IP_PROTOCOL
    "remote_port": guid("c35a604d-d22b-4e1a-91b4-68f674ee674b"),  # FWPM_CONDITION_IP_REMOTE_PORT
    "remote_addr": guid("b235ae9a-1d64-49b8-a44c-5ff3d9095045"),  # FWPM_CONDITION_IP_REMOTE_ADDRESS
    "flags": guid("632ce23b-5167-435c-86d7-e903684aa80c"),        # FWPM_CONDITION_FLAGS
}


class FWP_BYTE_BLOB(ctypes.Structure):
    _fields_ = [("size", ctypes.c_uint32), ("data", _ptr(ctypes.c_ubyte))]


class FWP_BYTE_ARRAY16(ctypes.Structure):
    _fields_ = [("byteArray16", ctypes.c_ubyte * 16)]


class FWPM_DISPLAY_DATA0(ctypes.Structure):
    _fields_ = [("name", ctypes.c_wchar_p), ("description", ctypes.c_wchar_p)]


class _Value(ctypes.Union):
    # Pointer-sized like the C unions of FWP_VALUE0 and FWP_CONDITION_VALUE0, with only the members Lockdown uses.
    _fields_ = [("uint8", ctypes.c_uint8), ("uint16", ctypes.c_uint16), ("uint32", ctypes.c_uint32),
                ("uint64", _ptr(ctypes.c_uint64)), ("byteArray16", _ptr(FWP_BYTE_ARRAY16)),
                ("byteBlob", _ptr(FWP_BYTE_BLOB)), ("pointer", ctypes.c_void_p)]


class FWP_VALUE0(ctypes.Structure):
    _fields_ = [("type", ctypes.c_int), ("value", _Value)]


class FWP_CONDITION_VALUE0(ctypes.Structure):
    _fields_ = [("type", ctypes.c_int), ("value", _Value)]


class FWPM_FILTER_CONDITION0(ctypes.Structure):
    _fields_ = [("fieldKey", GUID), ("matchType", ctypes.c_int), ("conditionValue", FWP_CONDITION_VALUE0)]


class _ActionTarget(ctypes.Union):
    _fields_ = [("filterType", GUID), ("calloutKey", GUID), ("bitmapIndex", ctypes.c_uint8)]


class FWPM_ACTION0(ctypes.Structure):
    _fields_ = [("type", ctypes.c_uint32), ("target", _ActionTarget)]


class _FilterContext(ctypes.Union):
    _fields_ = [("rawContext", ctypes.c_uint64), ("providerContextKey", GUID)]


class FWPM_FILTER0(ctypes.Structure):
    _fields_ = [("filterKey", GUID), ("displayData", FWPM_DISPLAY_DATA0), ("flags", ctypes.c_uint32),
                ("providerKey", _ptr(GUID)), ("providerData", FWP_BYTE_BLOB), ("layerKey", GUID),
                ("subLayerKey", GUID), ("weight", FWP_VALUE0), ("numFilterConditions", ctypes.c_uint32),
                ("filterCondition", _ptr(FWPM_FILTER_CONDITION0)), ("action", FWPM_ACTION0),
                ("context", _FilterContext), ("reserved", _ptr(GUID)), ("filterId", ctypes.c_uint64),
                ("effectiveWeight", FWP_VALUE0)]


class FWPM_SESSION0(ctypes.Structure):
    _fields_ = [("sessionKey", GUID), ("displayData", FWPM_DISPLAY_DATA0), ("flags", ctypes.c_uint32),
                ("txnWaitTimeoutInMSec", ctypes.c_uint32), ("processId", ctypes.c_uint32), ("sid", ctypes.c_void_p),
                ("username", ctypes.c_wchar_p), ("kernelMode", ctypes.c_int)]


class FWPM_PROVIDER0(ctypes.Structure):
    _fields_ = [("providerKey", GUID), ("displayData", FWPM_DISPLAY_DATA0), ("flags", ctypes.c_uint32),
                ("providerData", FWP_BYTE_BLOB), ("serviceName", ctypes.c_wchar_p)]


class FWPM_SUBLAYER0(ctypes.Structure):
    _fields_ = [("subLayerKey", GUID), ("displayData", FWPM_DISPLAY_DATA0), ("flags", ctypes.c_uint32),
                ("providerKey", _ptr(GUID)), ("providerData", FWP_BYTE_BLOB), ("weight", ctypes.c_uint16)]


class FWPM_FILTER_ENUM_TEMPLATE0(ctypes.Structure):
    _fields_ = [("providerKey", _ptr(GUID)), ("layerKey", GUID), ("enumType", ctypes.c_int), ("flags", ctypes.c_uint32),
                ("providerContextTemplate", ctypes.c_void_p), ("numFilterConditions", ctypes.c_uint32),
                ("filterCondition", _ptr(FWPM_FILTER_CONDITION0)), ("actionMask", ctypes.c_uint32),
                ("calloutKey", _ptr(GUID))]


_API = None


def api():
    """fwpuclnt.dll with argument and result types set, loaded on first use (importing needs no Windows)."""
    global _API
    if _API is None:
        dll = ctypes.WinDLL("fwpuclnt.dll")
        u32, u64, h = ctypes.c_uint32, ctypes.c_uint64, ctypes.c_void_p
        prototypes = {
            "FwpmEngineOpen0": (u32, [ctypes.c_wchar_p, u32, ctypes.c_void_p, _ptr(FWPM_SESSION0), _ptr(h)]),
            "FwpmEngineClose0": (u32, [h]),
            "FwpmTransactionBegin0": (u32, [h, u32]),
            "FwpmTransactionCommit0": (u32, [h]),
            "FwpmTransactionAbort0": (u32, [h]),
            "FwpmProviderAdd0": (u32, [h, _ptr(FWPM_PROVIDER0), ctypes.c_void_p]),
            "FwpmSubLayerAdd0": (u32, [h, _ptr(FWPM_SUBLAYER0), ctypes.c_void_p]),
            "FwpmFilterAdd0": (u32, [h, _ptr(FWPM_FILTER0), ctypes.c_void_p, _ptr(u64)]),
            "FwpmFilterDeleteById0": (u32, [h, u64]),
            "FwpmFilterCreateEnumHandle0": (u32, [h, _ptr(FWPM_FILTER_ENUM_TEMPLATE0), _ptr(h)]),
            "FwpmFilterEnum0": (u32, [h, h, u32, _ptr(ctypes.c_void_p), _ptr(u32)]),
            "FwpmFilterDestroyEnumHandle0": (u32, [h, h]),
            "FwpmFreeMemory0": (None, [_ptr(ctypes.c_void_p)]),
            "FwpmGetAppIdFromFileName0": (u32, [ctypes.c_wchar_p, _ptr(ctypes.c_void_p)]),
        }
        for name, (result, arguments) in prototypes.items():
            function = getattr(dll, name)
            function.restype, function.argtypes = result, arguments
        _API = dll
    return _API
