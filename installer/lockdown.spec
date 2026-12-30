# PyInstaller spec: Lockdown.exe (GUI + tray agent) and LockdownService.exe (the Windows service) in one folder,
# dist\Lockdown. Built by scripts\build.ps1.
import os
import sys

ROOT = os.path.abspath(os.path.join(SPECPATH, ".."))
SRC = os.path.join(ROOT, "src")
ICON = os.path.join(ROOT, "assets", "lockdown.ico")

# the version resource, so the .exe files show their version in Explorer (Details tab / tooltip)
sys.path.insert(0, SRC)
sys.path.insert(0, SPECPATH)
from version import VERSION
import version_res
RES = os.path.join(ROOT, "build")
os.makedirs(RES, exist_ok=True)
GUI_RES = version_res.write(os.path.join(RES, "version_Lockdown.txt"), VERSION, "Lockdown", "Lockdown")
SVC_RES = version_res.write(os.path.join(RES, "version_LockdownService.txt"), VERSION, "LockdownService",
                            "Lockdown enforcement service")

# uiautomation loads its UIAutomationClient_VC140_*.dll helpers from its own bin folder; PyInstaller misses them
from PyInstaller.utils.hooks import collect_data_files, collect_submodules
UIA_DLLS = collect_data_files("uiautomation", includes=["bin/*.dll"])
# Windows notifications (gui/toast.py, 0.84.7): windows_toasts is imported lazily and the winrt .pyd modules are
# namespace packages PyInstaller doesn't follow - name them all
TOASTS = collect_submodules("windows_toasts") + collect_submodules("winrt")
# The new window (src/agent.py, pywebview/WebView2): the agent, resident and webapi packages are imported lazily by
# name, and pywebview picks its Windows backend (edgechromium + the pythonnet/clr_loader bridge) at run time
WEB_UI = (collect_submodules("resident") + collect_submodules("webapi")
          + ["agent", "webview", "webview.platforms.edgechromium", "webview.platforms.winforms", "clr_loader",
             "pythonnet", "clr"])

# The authenticator setup's QR code (challenge_secrets.qr_svg imports segno lazily): stop here, not ship without it
import segno  # noqa: F401  (pip install -r requirements.txt)

gui = Analysis([os.path.join(SRC, "main.py")], pathex=[SRC],
               datas=[(os.path.join(ROOT, "assets"), "assets"), (os.path.join(SRC, "ui"), "ui"),
                      (os.path.join(ROOT, "CHANGELOG.md"), ".")] + UIA_DLLS
               + collect_data_files("webview"),
               hiddenimports=["comtypes.stream", "segno"] + TOASTS + WEB_UI,
               excludes=["pytest", "customtkinter"])
svc = Analysis([os.path.join(SRC, "service_win.py")], pathex=[SRC],
               hiddenimports=["win32timezone", "segno"] + collect_submodules("webapi"),  # for the write pipe
               excludes=["pytest", "customtkinter", "pystray", "uiautomation"])  # (a captcha step uses PIL)

gui_exe = EXE(PYZ(gui.pure), gui.scripts, [], exclude_binaries=True, name="Lockdown", icon=ICON, console=False,
              version=GUI_RES, upx=False)
svc_exe = EXE(PYZ(svc.pure), svc.scripts, [], exclude_binaries=True, name="LockdownService", icon=ICON,
              console=False, version=SVC_RES, upx=False)
# Keep the onedir layout and stock bootloader; UPX-packed binaries add avoidable antivirus heuristics.
COLLECT(gui_exe, gui.binaries, gui.datas, svc_exe, svc.binaries, svc.datas, name="Lockdown", upx=False)
