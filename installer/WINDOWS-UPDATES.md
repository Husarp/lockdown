# Windows updates and Defender

The reported virus / potentially unwanted software error makes Defender quarantine the leading explanation for
Lockdown disappearing after an update, but the affected PC's Protection history must confirm the file and time.
`installed_version()` reads only the uninstall registry entry; a missing EXE does not remove that entry. A shortcut
whose target disappeared is consistent with Windows Search losing Lockdown while setup still offers Reinstall.

The previous update path also had independent failure modes: the app quit 1.5 seconds after ShellExecute dispatched
setup, before knowing whether its onefile extraction or UI succeeded. Setup removed `_internal` before opening the
payload ZIP, extracted directly over the installation, ignored registration/start command failures and did not check
the installed files. Explorer accepting a launch request counted as a restart. Recovery swallowed errors and its UI
claimed blocking resumed even when executables were missing. File locks or a partial download could therefore leave
a broken installation without quarantine. The 0.93.1 fix already uses `errors="replace"` for Windows command output;
it is retained. Service polling uses numeric states and setup waits for a fresh enforcement heartbeat on Windows.

ShellExecute with `runas` already starts setup through Windows' shell/elevation broker independently of the agent.
The stop commands target `Lockdown.exe` and `LockdownService.exe` by image name without `/T`; they do not target setup
or kill descendant process trees. There is no evidence here of setup being killed merely because it was launched by
Lockdown. The current app keeps enforcing until setup stops it, after staging a CRC-checked payload under Program
Files with inherited permissions. It can retry when setup exits before taking over. The 0.96.0 app still quits
1.5 seconds after dispatching setup. Setup leaves the installation directory in place because the older launcher
can use it as its working directory. If preparation fails, setup allows the older app's delayed shutdown to finish
before restarting it.

Setup serializes installers and records each move as it replaces the program files. It briefly retries sharing
and access errors, checks the installed payload and uninstaller, and keeps the previous files until the service and,
for in-app updates, the main app window are ready. A failed deployment restores the files it moved before recovery.
If a lock or quarantine prevents rollback, setup keeps any remaining backups and logs their paths. Setup keeps the
rules, secrets and settings in ProgramData and uses the existing Anti-Bypass uninstall challenge.

Setup appends timestamps, process IDs, step details, command output and tracebacks to
`%ProgramFiles%\Lockdown Setup\setup.log`. Failure stays in the setup window with that path and repair guidance. Recovery
only claims success after checking the service and app. Previously, setup wrote best-effort events into the App log
in `config.db`; there was no independent setup transcript. App startup diagnostics remain in
`%TEMP%\lockdown-newui.log`, with ordinary app/service logging in `%ProgramData%\Lockdown\lockdown.log`.

## Build findings

- `installer/lockdown.spec` already uses **onedir** for the app and service: `exclude_binaries=True` plus `COLLECT`.
  Retain this layout; the main app does not need to unpack a onefile archive at every launch.
- Both build scripts deliberately keep setup **onefile**, carrying `payload.zip`. Changing this requires a different
  release/distribution format. Onefile self-extraction, unsigned binaries and the shared PyInstaller bootloader can
  contribute to antivirus heuristics; this alone does not prove a particular Defender detection is a false positive.
- The tracked PowerShell build uses Python to archive the program with forward-slash ZIP paths and include hidden files.
- UPX previously used PyInstaller's default (effective only if UPX was available). It is now explicitly disabled on
  both EXEs and `COLLECT`, and with `--noupx` for setup in both build scripts. This avoids optional binary packing;
  it cannot guarantee Defender acceptance or repair a previously quarantined build.
- All three EXEs already have CompanyName, ProductName, FileDescription, version numbers, InternalName and
  OriginalFilename, generated from `src/version.py`. The empty copyright field now matches the repository's LICENSE.
  Metadata improves identification; it is not an antivirus exemption or a signing certificate.
- The stock PyInstaller bootloader and generated manifests are retained. Setup has `--uac-admin` in both scripts;
  the app/service use PyInstaller defaults. No custom bootloader, obfuscation, Defender exclusions or protection
  changes are introduced. Neither build path signs binaries. A future release can add consistent Authenticode signing
  when a real certificate is available, and submit suspected false positives to Microsoft for analysis.
- `_build/build-windows.sh` is **git-ignored local tooling**. Its `--noupx` change exists locally; it will not travel
  with a normal tracked diff. `scripts/build.ps1` is the tracked equivalent.

## Check on the affected Windows PC

1. Before reinstalling, open **Windows Security > Virus & threat protection > Protection history**. Record the
   detection name, time, action/status and **Affected items**. Distinguish the downloaded
   `%TEMP%\LockdownSetup-X.Y.Z.exe`, setup's `%TEMP%\_MEI...` extraction, and installed `Lockdown.exe`,
   `LockdownService.exe`, `Uninstall Lockdown.exe` or `_internal` DLLs under `%ProgramFiles%\Lockdown`. Future setup
   staging paths start with `%ProgramFiles%\Lockdown-update-`. Check any other antivirus product too if Defender has
   no matching event. Do not disable protection or add an exclusion to make the update pass.
2. Check which installed EXEs and `_internal` files actually exist. Inspect the target of
   `%ProgramData%\Microsoft\Windows\Start Menu\Programs\Lockdown.lnk` (and the public desktop shortcut). Compare
   the uninstall entry at `HKLM\SOFTWARE\Microsoft\Windows\CurrentVersion\Uninstall\Lockdown`: DisplayVersion
   and InstallLocation. A registration alone does not prove the files are present.
3. With this fix, inspect `%ProgramFiles%\Lockdown Setup\setup.log`, especially the last step, Windows error/exit code,
   missing-file path, rollback and recovery result. An absent/newly unchanged log suggests setup never reached Python
   (for example, Defender blocked setup or its bootloader extraction); Protection history is then essential. For old
   releases, save the App log after repairing, plus `lockdown.log` and `%TEMP%\lockdown-newui.log` if present.
4. Check **Services > Lockdown Enforcer** (`LockdownEnforcer`) is Running. In Task Scheduler check **Lockdown
   Watchdog** is enabled and **Lockdown Agent Watchdog** has been recreated after app startup. Check Task Manager
   for `Lockdown.exe` and `LockdownService.exe`. Verify the window, tray, blocking and watchdog behavior.
5. Save the evidence, then run the official setup again. Reinstall replaces missing files while keeping
   `%ProgramData%\Lockdown\config.db`, rules, history and Anti-Bypass configuration. Test the next in-app update,
   a temporarily locked program file, and a deliberate restart failure. Verify the error stays visible, the log
   explains it, the previous install is restored when possible, and the service/watchdogs resume.

No EXE was built or run for this change. Linux tests simulate Windows commands, file removal and locks. Test both
upgrade paths on Windows with Defender enabled, including an update launched from a Start menu shortcut on 0.96.0.
If Defender blocks that setup before its Python code starts, only the older app's existing watchdog can restart it
after its delayed exit. Defender can quarantine either version after setup's checks. A power loss or forced setup
termination during the swap can also interrupt rollback. Run the official setup to repair the installation. Staging
folders have distinct names, and an interrupted setup's backup is left for repair.
