"""Removal of the Windows Firewall rules that Lockdown versions before WFP enforcement created.

Rules of those versions are in the Windows Firewall store until deleted. The service deletes the rules once, on the
first start with WFP enforcement, and the uninstall teardown deletes any left.
Defines: MIGRATED_KEY, legacy_names(), remove_legacy(), migrate()."""
import logging
import subprocess
import sys
from contextlib import contextmanager

log = logging.getLogger("lockdown.service")
MIGRATED_KEY = "firewall_wfp_migrated"
_OWNER = "Lockdown managed site transport rule v2"
_LEGACY_PREFIXES = ("lockdown block ", "lockdown no quic ")   # app rules, and QUIC rules before the v2 site rules
_LEGACY_NAMES = ("lockdown video hosts",)                     # the video rule before the v2 site rules
_MARKED_PREFIXES = ("lockdown site quic ", "lockdown site video ")   # v2 site rules: removed only with the marker


def _netsh(*args: str) -> bool:
    if sys.platform != "win32":
        return False
    try:
        result = subprocess.run(["netsh", "advfirewall", "firewall", *args], capture_output=True,
                                creationflags=subprocess.CREATE_NO_WINDOW, timeout=4)
    except (OSError, subprocess.TimeoutExpired) as error:
        log.warning("Firewall native %s failed: %s", " ".join(args[:2]), type(error).__name__)
        return False
    if result.returncode:
        log.warning("Firewall native %s returned status %d", " ".join(args[:2]), result.returncode)
    return result.returncode == 0


@contextmanager
def _firewall_apartment():
    if sys.platform != "win32":
        yield
        return
    import pythoncom

    initialized = False
    try:
        try:
            pythoncom.CoInitializeEx(pythoncom.COINIT_APARTMENTTHREADED)
            initialized = True
        except pythoncom.com_error as error:
            if error.hresult != -2147417850:  # RPC_E_CHANGED_MODE: this thread already has an apartment
                raise
        yield
    finally:
        if initialized:
            pythoncom.CoUninitialize()


def _native_rules():
    if sys.platform != "win32":
        return ()
    # The automation API reads names and descriptions without parsing localized netsh output.
    from win32com.client import Dispatch
    return Dispatch("HNetCfg.FwPolicy2").Rules


def legacy_names(rules) -> list[str]:
    """Names of the rules Lockdown created. netsh deletes by name. A v2 name shared with a rule without the owner
    marker is left out, as in the older versions."""
    names, foreign = {}, set()
    for rule in rules:
        name = rule.Name or ""
        key = name.casefold()
        if key.startswith(_LEGACY_PREFIXES) or key in _LEGACY_NAMES:
            names[key] = name
        elif key.startswith(_MARKED_PREFIXES):
            if getattr(rule, "Description", None) == _OWNER:
                names[key] = name
            else:
                foreign.add(key)
    return sorted(name for key, name in names.items() if key not in foreign)


def remove_legacy() -> bool:
    """Delete every Windows Firewall rule Lockdown created; True when none is left afterwards."""
    try:
        with _firewall_apartment():
            names = legacy_names(_native_rules())
            for name in names:
                _netsh("delete", "rule", f"name={name}")
            left = legacy_names(_native_rules()) if names else []
    except Exception as error:   # the COM object or the Windows Firewall service is unavailable
        log.warning("Windows Firewall rules of older Lockdown versions not read: %s", type(error).__name__)
        return False
    if names:
        log.info("Windows Firewall rules of older Lockdown versions removed: %d of %d",
                 len(names) - len(left), len(names))
    if left:
        log.warning("Windows Firewall rules of older Lockdown versions still present after removal: %d", len(left))
    return not left


def migrate(db) -> bool:
    """Once per PC, at the first service start with WFP enforcement: remove the old Windows Firewall rules."""
    if db.get_setting(MIGRATED_KEY) == "1":
        return True
    done = remove_legacy()
    if done:
        db.set_setting(MIGRATED_KEY, "1")
    return done
