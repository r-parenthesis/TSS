"""tss_fbneo_probe.lua の相手（Windows だけ）。名前付きパイプを 2 本作り、FBNeo の Lua から届いた RAM とレジスタを読んで、
すぐ「A 0 <frame>」を返す。届いた RAM・レジスタが正しそうかも確かめる。

    python tss_fbneo_pipe_probe.py
    （その後で FBNeo で tss_fbneo_probe.lua を Run）
"""
import ctypes
import struct
import sys
import time
from ctypes import wintypes

PIPE_UP = r"\\.\pipe\tss_agent_up"       # Lua → Python
PIPE_DOWN = r"\\.\pipe\tss_agent_down"   # Python → Lua

k32 = ctypes.WinDLL("kernel32", use_last_error=True)
k32.CreateNamedPipeW.restype = wintypes.HANDLE
k32.CreateNamedPipeW.argtypes = [wintypes.LPCWSTR, wintypes.DWORD, wintypes.DWORD, wintypes.DWORD, wintypes.DWORD,
                                 wintypes.DWORD, wintypes.DWORD, wintypes.LPVOID]
k32.ConnectNamedPipe.argtypes = [wintypes.HANDLE, wintypes.LPVOID]
k32.ReadFile.argtypes = [wintypes.HANDLE, wintypes.LPVOID, wintypes.DWORD, ctypes.POINTER(wintypes.DWORD), wintypes.LPVOID]
k32.WriteFile.argtypes = [wintypes.HANDLE, wintypes.LPCVOID, wintypes.DWORD, ctypes.POINTER(wintypes.DWORD), wintypes.LPVOID]
k32.CloseHandle.argtypes = [wintypes.HANDLE]
PIPE_ACCESS_INBOUND, PIPE_ACCESS_OUTBOUND = 1, 2
PIPE_TYPE_BYTE, PIPE_READMODE_BYTE, PIPE_WAIT = 0, 0, 0
INVALID = wintypes.HANDLE(-1).value


def make(name, access):
    h = k32.CreateNamedPipeW(name, access, PIPE_TYPE_BYTE | PIPE_READMODE_BYTE | PIPE_WAIT, 1, 1 << 20, 1 << 20, 0, None)
    if h == INVALID:
        raise OSError(ctypes.get_last_error(), "CreateNamedPipe " + name)
    return h


class Reader:
    def __init__(self, h):
        self.h, self.buf = h, b""

    def _more(self):
        b = ctypes.create_string_buffer(1 << 17)
        n = wintypes.DWORD()
        if not k32.ReadFile(self.h, b, len(b), ctypes.byref(n), None) or n.value == 0:
            raise EOFError
        self.buf += b.raw[:n.value]

    def line(self):
        while b"\n" not in self.buf:
            self._more()
        i = self.buf.index(b"\n")
        s, self.buf = self.buf[:i], self.buf[i + 1:]
        return s.decode("latin-1")

    def exact(self, n):
        while len(self.buf) < n:
            self._more()
        s, self.buf = self.buf[:n], self.buf[n:]
        return s


def send(h, s):
    b = s.encode()
    n = wintypes.DWORD()
    k32.WriteFile(h, b, len(b), ctypes.byref(n), None)


def main():
    up = make(PIPE_UP, PIPE_ACCESS_INBOUND)
    down = make(PIPE_DOWN, PIPE_ACCESS_OUTBOUND)
    print("待っています: FBNeo で tss_fbneo_probe.lua を Run してください", flush=True)
    k32.ConnectNamedPipe(up, None)
    k32.ConnectNamedPipe(down, None)
    print("つながりました", flush=True)
    r = Reader(up)
    n, t_first, last = 0, None, None
    try:
        while True:
            l = r.line()
            if l == "Q":
                break
            if not l.startswith("S "):
                continue
            frame = int(l.split()[1])
            assert r.line() == "R 65536"
            ram = r.exact(65536)
            c = [int(v) for v in r.line().split()[1:]]
            assert r.line() == "E"
            send(down, f"A 0 {frame}\n")
            n += 1
            t_first = t_first or time.time()
            last = (ram, c)
    except EOFError:
        pass
    dt = time.time() - (t_first or time.time())
    print(f"受け取った局面: {n}（{dt:.1f} 秒）")
    if last:
        ram, c = last
        y, x = struct.unpack(">HH", ram[0x5900:0x5904])
        names = "d0 d1 d2 d3 d4 d5 d6 d7 a0 a1 a2 a3 a4 a5 a6 sp sr pc".split()
        print(f"最後の局面: 2P キャラクター {ram[0xD007]}、2P 自機 X={x:04X} Y={y:04X}、処理の回数 {ram[0xBB0A] * 256 + ram[0xBB0B]:04X}")
        print("レジスタ: " + " ".join(f"{a}={b:08X}" for a, b in zip(names, c)))
    k32.CloseHandle(up)
    k32.CloseHandle(down)


if __name__ == "__main__":
    if sys.platform != "win32":
        sys.exit("Windows で動かしてください（名前付きパイプ）")
    main()
