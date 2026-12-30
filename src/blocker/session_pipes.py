"""The shared parts of the service's Windows named pipes: the session and user of this process, the sessions a SYSTEM
service serves, the logon SID a pipe admits, the security of a pipe, and the kernel's data on the other end.
Reason: the Site Pause pipe and the write pipe are made and checked with the same code.
Defines: SYSTEM_SID, ADMINS_SID, CLIENT_ACCESS, SQOS_IDENTIFICATION, Native."""
import os

SYSTEM_SID, ADMINS_SID = "S-1-5-18", "S-1-5-32-544"
# Specific rights: generic write would also let a client create pipe instances.
CLIENT_ACCESS = 0x120183  # SYNCHRONIZE, READ_CONTROL, read/write attributes and data
# Identification-only SQOS prevents an untrusted pipe owner from impersonating the client that opens it.
SQOS_IDENTIFICATION = 0x00110000
PROCESS_QUERY_LIMITED_INFORMATION = 0x1000


class Native:
    """pywin32's modules and the kernel32 calls pywin32 lacks, with this process's session, user and logon SID."""

    def __init__(self):
        import ctypes
        from ctypes import wintypes
        import pywintypes
        import win32api
        import win32file
        import win32pipe
        import win32security
        import win32ts

        self.api, self.file, self.pipe, self.sec, self.ts = win32api, win32file, win32pipe, win32security, win32ts
        self.error, self.attributes = pywintypes.error, pywintypes.SECURITY_ATTRIBUTES
        kernel = ctypes.WinDLL("kernel32", use_last_error=True)
        get_session = kernel.ProcessIdToSessionId
        get_session.argtypes = (wintypes.DWORD, ctypes.POINTER(wintypes.DWORD))
        get_session.restype = wintypes.BOOL
        session = wintypes.DWORD()
        if not get_session(os.getpid(), ctypes.byref(session)):
            raise ctypes.WinError(ctypes.get_last_error())
        self.session = session.value
        self._client_session = kernel.GetNamedPipeClientSessionId
        self._client_session.argtypes = (wintypes.HANDLE, ctypes.POINTER(wintypes.ULONG))
        self._client_session.restype = wintypes.BOOL
        self._client_pid = kernel.GetNamedPipeClientProcessId
        self._client_pid.argtypes = (wintypes.HANDLE, ctypes.POINTER(wintypes.ULONG))
        self._client_pid.restype = wintypes.BOOL
        self._open_process = kernel.OpenProcess
        self._open_process.argtypes = (wintypes.DWORD, wintypes.BOOL, wintypes.DWORD)
        self._open_process.restype = wintypes.HANDLE
        self._image_name = kernel.QueryFullProcessImageNameW
        self._image_name.argtypes = (wintypes.HANDLE, wintypes.DWORD, wintypes.LPWSTR, ctypes.POINTER(wintypes.DWORD))
        self._image_name.restype = wintypes.BOOL
        self._close = kernel.CloseHandle
        self._close.argtypes = (wintypes.HANDLE,)
        token = self.sec.OpenProcessToken(self.api.GetCurrentProcess(), 0x0008)  # TOKEN_QUERY
        try:
            self.user = self.sec.ConvertSidToStringSid(self.sec.GetTokenInformation(token, self.sec.TokenUser)[0])
            self.own_logon_sid = self.logon_sid(token)
        finally:
            token.Close()

    @property
    def is_system(self) -> bool:
        return self.user == SYSTEM_SID

    def logon_sid(self, token):
        for sid, flags in self.sec.GetTokenInformation(token, self.sec.TokenGroups):
            if flags & 0xC0000000 == 0xC0000000:  # SE_GROUP_LOGON_ID
                return self.sec.ConvertSidToStringSid(sid)
        return None

    def sessions(self) -> list:
        """The sessions to serve: every active, connected or disconnected user session for SYSTEM, else this one."""
        if self.is_system:
            return [s["SessionId"] for s in self.ts.WTSEnumerateSessions()
                    if s["SessionId"] and s["State"] in (0, 1, 4)]
        return [self.session] if self.session else []

    def session_sid(self, session):
        """The logon SID a pipe for `session` admits. LocalSystem can obtain the per-logon SID of other console and
        RDP sessions. An elevated manual service run uses the logon SID of the current interactive session."""
        if not self.is_system:
            return self.own_logon_sid
        peer = self.ts.WTSQueryUserToken(session)
        try:
            return self.logon_sid(peer)
        finally:
            peer.Close()

    def security(self, sid, owner=None):
        """Full access for SYSTEM and Administrators, client access for `sid`. The owner is SYSTEM when this process
        is SYSTEM, else Administrators. `owner` replaces the owner for a test run as a plain user."""
        sa = self.attributes()
        owner = owner or ("SY" if self.is_system else "BA")
        sa.SECURITY_DESCRIPTOR = self.sec.ConvertStringSecurityDescriptorToSecurityDescriptor(
            f"O:{owner}D:P(A;;GA;;;SY)(A;;GA;;;BA)(A;;0x{CLIENT_ACCESS:X};;;{sid})", 1)
        return sa

    def client_session(self, handle):
        import ctypes
        from ctypes import wintypes

        session = wintypes.ULONG()
        if self._client_session(int(handle), ctypes.byref(session)):
            return session.value
        return None

    def client_image(self, handle):
        """The full path of the program at the client end of a pipe, or None when Windows doesn't tell."""
        import ctypes
        from ctypes import wintypes

        pid = wintypes.ULONG()
        if not self._client_pid(int(handle), ctypes.byref(pid)):
            return None
        return self.image_of(pid.value)

    def image_of(self, pid):
        """The full path of process `pid`'s program, or None when Windows doesn't tell."""
        import ctypes
        from ctypes import wintypes

        process = self._open_process(PROCESS_QUERY_LIMITED_INFORMATION, False, pid)
        if not process:
            return None
        try:
            size = wintypes.DWORD(32768)
            buf = ctypes.create_unicode_buffer(size.value)
            return buf.value if self._image_name(process, 0, buf, ctypes.byref(size)) else None
        finally:
            self._close(process)

    def pipe_owner(self, handle):
        """The owner SID of the server end of a pipe this process opened, or None."""
        try:
            sd = self.sec.GetSecurityInfo(handle, self.sec.SE_KERNEL_OBJECT, self.sec.OWNER_SECURITY_INFORMATION)
            return self.sec.ConvertSidToStringSid(sd.GetSecurityDescriptorOwner())
        except self.error:
            return None
