"""FBNeo（Windows 版）の Lua とのやり取りに使う名前付きパイプ（tss_p2_agent.py --pipe）。

FBNeo の Lua にはソケットがないので、Python 側で名前付きパイプを 2 本作り、Lua は io.open で開く。
    \\\\.\\pipe\\<name>_up    Lua → Python（Lua は "wb" で開く）
    \\\\.\\pipe\\<name>_down  Python → Lua（Lua は "rb" で開く）
やり取りの中身（行の並び）は MAME のソケットと同じ。PipeConn は serve() が使うファイルのように、
readline / read / write / close と、次のデータがもう届いているかを調べる pending を持つ。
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
    h = _k32.CreateNamedPipeW(path, access, 0, 1, 1 << 20, 1 << 20, 0, None)   # バイトの並び、待つ、1 つだけ
    if h == _INVALID:
        raise OSError(ctypes.get_last_error(), "CreateNamedPipe " + path)
    return h


def _connect(h):
    if not _k32.ConnectNamedPipe(h, None):
        err = ctypes.get_last_error()
        if err != ERROR_PIPE_CONNECTED:       # 先に相手が開いていたときは、もうつながっている
            raise OSError(err, "ConnectNamedPipe")


class PipeConn:
    """1 回のつながり。serve() からはソケットの makefile と同じように使う。"""

    def __init__(self, up, down):
        self.up, self.down = up, down
        self.buf = bytearray()
        self.chunk = ctypes.create_string_buffer(1 << 17)
        self.closed = False

    def _more(self):
        n = wintypes.DWORD()
        if not _k32.ReadFile(self.up, self.chunk, len(self.chunk), ctypes.byref(n), None) or n.value == 0:
            return False                      # 相手が閉じた（スクリプトを止めた、FBNeo を閉じた）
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
        """次のデータがもう届いているか（ソケットの select の代わり）。"""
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
    """名前付きパイプを 2 本作り、FBNeo の Lua が開くのを待つ。つながりが切れたら同じパイプで待ち直す。"""

    def __init__(self, name="tss_agent"):
        if sys.platform != "win32":
            raise SystemExit("--pipe は Windows だけで使えます（FBNeo の Lua とのやり取り）")
        self.path_up = r"\\.\pipe\%s_up" % name
        self.path_down = r"\\.\pipe\%s_down" % name
        self.up = _make(self.path_up, PIPE_ACCESS_INBOUND)
        self.down = _make(self.path_down, PIPE_ACCESS_OUTBOUND)

    def accept(self):
        _connect(self.up)                     # Lua は up → down の順に開く
        _connect(self.down)
        return PipeConn(self.up, self.down)
