"""1P 側をつなぐ中継（古い版のエージェントを 1P 側で動かすため）

1P 側だと知らせる M の行（tss_p2_agent.lua の CONFIG.side = 1 か "both"）を読まない、古い版の tss_p2_agent.py を
1P 側で動かすときに、MAME の Lua と Python の間に入れます。今の版の tss_p2_agent.py は自分で入れ替えるので、
中継はいりません（直接つないでください）。

  Lua → Python: R の行の直後の RAM と、C の行のレジスタの 1P と 2P を入れ替える（tss_side.py）。
                M の行の 5 つ目（side）は 2 に書き換える（今の版をつないでも、二重に入れ替えないように）。
                S・O・K の行は、Lua が 2P 側の座標に直して送るので、そのまま。
  Python → Lua: W の行の番地を、相手側の同じ場所に直す。A の行はそのまま。

使い方（例: 1P 側に古い版、2P 側に今の版をつないで対戦させる。Lua は CONFIG.side = "both"、py_port1 = 5556）:
  python3 old/tss_p2_agent.py --port 5566 --rom twinspri.zip
  python3 tss_side_proxy.py --listen 5556 --agent 5566
  python3 tss_p2_agent.py --port 5555 --rom twinspri.zip
"""
import argparse
import socket
import sys
import threading

from tss_side import swap_ram, swap_regs, swap_addr


def _lua_to_agent(src, dst, state):
    while True:
        raw = src.readline()
        if not raw:
            break
        line = raw.decode("ascii", "replace").rstrip("\r\n")
        if line.startswith("M "):
            p = line.split()
            state["side"] = 1 if len(p) > 4 and p[4] == "1" else 2
            print(f"[proxy] Lua side={state['side']}P", file=sys.stderr, flush=True)
            if len(p) > 4:
                p[4] = "2"
            dst.write((" ".join(p) + "\n").encode())
        elif line.startswith("R "):
            dst.write(raw)
            try:
                n = int(line.split()[1])
            except (IndexError, ValueError):
                continue
            data = src.read(n)
            while len(data) < n:
                more = src.read(n - len(data))
                if not more:
                    break
                data += more
            if state["side"] == 1 and len(data) == 0x10000:
                data = swap_ram(data)
            dst.write(data)
        elif line.startswith("C ") and state["side"] == 1:
            try:
                regs = swap_regs(tuple(int(v) for v in line.split()[1:]))
                dst.write(("C " + " ".join(str(v) for v in regs) + "\n").encode())
            except ValueError:
                dst.write(raw)
        else:
            dst.write(raw)


def _agent_to_lua(src, dst, state):
    while True:
        raw = src.readline()
        if not raw:
            break
        if raw.startswith(b"W ") and state["side"] == 1:
            p = raw.split()
            try:
                raw = b"W %d %s\n" % (swap_addr(int(p[1])), p[2])
            except (IndexError, ValueError):
                pass
        dst.write(raw)


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--host", default="127.0.0.1")
    ap.add_argument("--listen", type=int, default=5556, help="Lua からの接続を待つポート")
    ap.add_argument("--agent", type=int, default=5566, help="中継先のエージェント（tss_p2_agent.py --port）のポート")
    a = ap.parse_args()
    srv = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    srv.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
    srv.bind((a.host, a.listen))
    srv.listen(1)
    print(f"[proxy] listening on {a.host}:{a.listen} -> agent {a.host}:{a.agent}", file=sys.stderr)
    while True:
        lc, addr = srv.accept()
        try:
            ac = socket.create_connection((a.host, a.agent))
        except OSError as e:
            print(f"[proxy] cannot connect to agent port {a.agent}: {e}", file=sys.stderr)
            lc.close()
            continue
        for c in (lc, ac):
            c.setsockopt(socket.IPPROTO_TCP, socket.TCP_NODELAY, 1)
        print(f"[proxy] MAME connected from {addr}", file=sys.stderr)
        # 読む側はバッファー付き（1 バイトずつ読むと遅い）、書く側はすぐ送る
        lr, ar = lc.makefile("rb"), ac.makefile("rb")
        lw, aw = lc.makefile("wb", buffering=0), ac.makefile("wb", buffering=0)
        state = {"side": 2}
        t = threading.Thread(target=_agent_to_lua, args=(ar, lw, state), daemon=True)
        t.start()
        try:
            _lua_to_agent(lr, aw, state)
        except (ConnectionResetError, BrokenPipeError):
            pass
        for c in (lc, ac):
            try:
                c.shutdown(socket.SHUT_RDWR)
            except OSError:
                pass
            c.close()
        print("[proxy] MAME disconnected", file=sys.stderr)


if __name__ == "__main__":
    main()
