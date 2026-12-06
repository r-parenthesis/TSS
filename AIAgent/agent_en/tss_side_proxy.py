"""Relay for 1P (to run older agent versions on 1P)

Put this between MAME's Lua and Python when running an older tss_p2_agent.py, which does not read the M line telling it is
on 1P (tss_p2_agent.lua with CONFIG.side = 1 or "both"), on 1P. The current tss_p2_agent.py swaps by itself, so it does not
need the relay (connect it directly).

  Lua -> Python: swap 1P and 2P in the RAM right after the R line and in the registers of the C line (tss_side.py).
                 The 5th field (side) of the M line is rewritten to 2 (so a current version connected through it does not swap twice).
                 S, O and K lines are sent by the Lua already in 2P's coordinates, so they pass as is.
  Python -> Lua: fix the address of W lines to the same place on the other side. A lines pass as is.

Usage (e.g. an older version on 1P and the current version on 2P. Lua: CONFIG.side = "both", py_port1 = 5556):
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
    ap.add_argument("--listen", type=int, default=5556, help="port waiting for the Lua connection")
    ap.add_argument("--agent", type=int, default=5566, help="port of the agent to relay to (tss_p2_agent.py --port)")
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
        # buffered reads (reading byte by byte is slow), unbuffered writes (sent at once)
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
