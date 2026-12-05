"""Named pipes for talking to FBNeo's (Windows) Lua (tss_p2_agent.py --pipe).

FBNeo's Lua has no sockets, so Python creates two named pipes and Lua opens them with io.open.
    \\\\.\\pipe\\<name>_up    Lua -> Python (Lua opens it "wb")
    \\\\.\\pipe\\<name>_down  Python -> Lua (Lua opens it "rb")
The lines exchanged are the same as over MAME's socket. PipeConn acts like the file serve() uses:
readline / read / write / close, plus pending, which tells whether the next data has already arrived.
"""
import ctypes
import sys

if sys.platform == "win32":
    from ctypes import wintypes

    _k32 = ctypes.WinDLL("kernel32", use_last_error=True)
    _k32.CreateNamedPipeW.restype = wintypes.HANDLE
    _k32.CreateNamedPipeW.argtypes = [wintypes.LPCWSTR, wintypes.DWORD, wintypes.DWORD, wintypes.DWORD,
                                      wintypes.DWORD, wintypes.DWORD, wintypes.DWORD, wintypes.LPVOID]
    _k32.ConnectNamedPipe.argtypes = [wintypes.HANDLE, wintypes.LPVOID]
    _k32.DisconnectNamedPipe.argtypes = [wintypes.HANDLE]
    _k32.ReadFile.argtypes = [wintypes.HANDLE, wintypes.LPVOID, wintypes.DWORD,
                              ctypes.POINTER(wintypes.DWORD), wintypes.LPVOID]
    _k32.WriteFile.argtypes = [wintypes.HANDLE, wintypes.LPCVOID, wintypes.DWORD,
                               ctypes.POINTER(wintypes.DWORD), wintypes.LPVOID]
    _k32.PeekNamedPipe.argtypes = [wintypes.HANDLE, wintypes.LPVOID, wintypes.DWORD, ctypes.POINTER(wintypes.DWORD),
                                   ctypes.POINTER(wintypes.DWORD), ctypes.POINTER(wintypes.DWORD)]
    _k32.CloseHandle.argtypes = [wintypes.HANDLE]
    _INVALID = wintypes.HANDLE(-1).value

PIPE_ACCESS_INBOUND, PIPE_ACCESS_OUTBOUND = 1, 2
ERROR_PIPE_CONNECTED = 535


def _make(path, access):
    h = _k32.CreateNamedPipeW(path, access, 0, 1, 1 << 20, 1 << 20, 0, None)   # byte stream, blocking, one instance
    if h == _INVALID:
        raise OSError(ctypes.get_last_error(), "CreateNamedPipe " + path)
    return h


def _connect(h):
    if not _k32.ConnectNamedPipe(h, None):
        err = ctypes.get_last_error()
        if err != ERROR_PIPE_CONNECTED:       # the client opened it first: already connected
            raise OSError(err, "ConnectNamedPipe")


class PipeConn:
    """One connection. serve() uses it like the socket's makefile."""

    def __init__(self, up, down):
        self.up, self.down = up, down
        self.buf = bytearray()
        self.chunk = ctypes.create_string_buffer(1 << 17)
        self.closed = False

    def _more(self):
        n = wintypes.DWORD()
        if not _k32.ReadFile(self.up, self.chunk, len(self.chunk), ctypes.byref(n), None) or n.value == 0:
            return False                      # the other side closed (script stopped, FBNeo closed)
        self.buf += ctypes.string_at(self.chunk, n.value)
        return True

    def readline(self):
        while True:
            i = self.buf.find(b"\n")
            if i >= 0:
                s = bytes(self.buf[:i + 1]); del self.buf[:i + 1]
                return s
            if not self._more():
                s = bytes(self.buf); self.buf.clear()
                return s

    def read(self, n):
        while len(self.buf) < n:
            if not self._more():
                break
        s = bytes(self.buf[:n]); del self.buf[:n]
        return s

    def write(self, b):
        n = wintypes.DWORD()
        if not _k32.WriteFile(self.down, b, len(b), ctypes.byref(n), None):
            raise BrokenPipeError(ctypes.get_last_error(), "WriteFile")
        return n.value

    def pending(self):
        """Whether the next data has already arrived (instead of select on a socket)."""
        if self.buf:
            return True
        avail = wintypes.DWORD()
        if not _k32.PeekNamedPipe(self.up, None, 0, None, ctypes.byref(avail), None):
            return False
        return avail.value > 0

    def close(self):
        if not self.closed:
            self.closed = True
            _k32.DisconnectNamedPipe(self.up)
            _k32.DisconnectNamedPipe(self.down)


class PipeServer:
    """Create two named pipes and wait for FBNeo's Lua to open them. After a disconnect, wait again on the same pipes."""

    def __init__(self, name="tss_agent"):
        if sys.platform != "win32":
            raise SystemExit("--pipe works only on Windows (talking to FBNeo's Lua)")
        self.path_up = r"\\.\pipe\%s_up" % name
        self.path_down = r"\\.\pipe\%s_down" % name
        self.up = _make(self.path_up, PIPE_ACCESS_INBOUND)
        self.down = _make(self.path_down, PIPE_ACCESS_OUTBOUND)

    def accept(self):
        _connect(self.up)                     # Lua opens up, then down
        _connect(self.down)
        return PipeConn(self.up, self.down)
