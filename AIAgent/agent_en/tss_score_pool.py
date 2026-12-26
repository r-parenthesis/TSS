#!/usr/bin/env python3
"""
Twinkle Star Sprites  Share the evaluation of the candidates among several CPU cores (tss_p2_agent.py --workers N; 2026-12-26)

The agent compares the candidate moves (the 9 directions, dodges, moves that turn midway, etc.) by looking 24 frames ahead for each of
them, one after another (tss_fastsim.FastSim.score_plans). The candidates can be calculated separately, so N - 1 helper processes are
started, and N processes, the agent itself included, share them. The results are the same as with one process.

  - The C extension module of the lookahead can run only one at a time inside a process (the module holds only one 68000 state).
    That is why the work is shared among processes, not threads. Each helper process has its own simulator (about 30 MB each)
  - The RAM of the state (64 KB) is written once into shared memory. The inputs of the candidates and the results go through pipes
    (about 0.05 ms for one round trip)
  - The agent itself also evaluates, starting from the most important candidate (the first one). Every process keeps the same time limit
    (budget), so when time runs out, at least the candidates that a single process would have finished are evaluated
  - When the agent has finished its own part and a helper has not answered yet (e.g. other programs are using the CPU), the agent waits a
    little and then evaluates that part itself. A late helper is not used for a while. A process that has ended is removed

The older --workers (until 2026-12-26) could not be used together with evaluating all candidates at once in C (2026-12-08); giving it
switched back to the older, slower way. That way is used only with the learned value (--value), unicorn or --no-c-score
(tss_p2_agent.EVAL_POOL)
"""
import pickle
import signal
import struct
import sys
import time

RAM = 0x10000
RAM_BASE = 0x100000
WAIT_START = 30.0         # how long to wait until the helper processes are ready (seconds)


def _serve(conn, shm_name, rom, bios, options):
    """A helper process: receives work (a list of candidates), evaluates it and sends the results. Ends when the agent ends (the pipe closes)"""
    import gc
    from multiprocessing import shared_memory
    signal.signal(signal.SIGINT, signal.SIG_IGN)          # only the agent handles Ctrl+C
    from tss_fastsim import FastSim
    core = FastSim(rom, bios, **options).core
    shm = shared_memory.SharedMemory(name=shm_name)
    buf = shm.buf
    gc.disable()                                          # no garbage collection in the middle of an evaluation
    try:
        conn.send_bytes(b"ready")
        while True:
            seq, a, plans = pickle.loads(conn.recv_bytes())
            if struct.unpack_from("<Q", buf, RAM)[0] != seq:
                conn.send_bytes(pickle.dumps((seq, None)))       # the agent is already at the next state: the result would not be used
                continue
            core.mem_write(RAM_BASE, bytes(buf[:RAM]))
            try:
                res = core.score(*a[:3], plans, *a[3:])
            except Exception as e:
                res = f"{type(e).__name__}: {e}"
            conn.send_bytes(pickle.dumps((seq, res)))
    except (EOFError, OSError):
        pass
    finally:
        buf = None
        shm.close()


def _count(n):
    return f"{n} process" + ("" if n == 1 else "es")


class _Helper:
    __slots__ = ("proc", "conn", "busy", "rest", "row", "good")

    def __init__(self, proc, conn):
        self.proc, self.conn = proc, conn
        self.busy = False              # the reply to the previous work has not been received yet
        self.rest = 0                  # evaluations left to skip after being late
        self.row = self.good = 0       # times it was late (back to 0 after GOOD replies in time in a row), replies in time in a row


class ScorePool:
    """Shares the evaluation of the candidates. Put it into FastSim.pool, and score_plans uses it"""
    MIN_EACH = 2          # each process gets at least this many candidates (splitting a few of them further only costs the handoff)
    # How long to wait for the helpers: WAIT_X times the time the agent took for its own part + WAIT seconds. Then the agent evaluates the rest itself
    WAIT, WAIT_X = 0.001, 2
    # Evaluations for which a late helper is not used: starts at REST and doubles each time it is late (up to REST_MAX); reset after GOOD replies in time in a row
    REST, REST_MAX, GOOD = 8, 512, 100

    def __init__(self, n, rom, bios, log=print, **options):
        """n: number of processes that share the work (the agent itself included). options: settings for FastSim (use the same as the agent)"""
        import atexit
        import multiprocessing as mp
        from multiprocessing import shared_memory
        self.log = log
        self.seq = 0
        self.helpers = []
        self.calls = self.split = self.late = self.lost = 0
        self.n = max(1, n)
        self.shm = shared_memory.SharedMemory(create=True, size=RAM + 8)
        atexit.register(self.close)
        # Start them in the same way (spawn) on every OS. With fork, a helper would also hold the pipes of the other helpers and could not
        # notice that a pipe was closed when the agent ends
        ctx = mp.get_context("spawn")
        for i in range(max(0, n - 1)):
            a, b = ctx.Pipe()
            p = ctx.Process(target=_serve, args=(b, self.shm.name, rom, bios, options), daemon=True, name=f"tss-score-{i + 1}")
            p.start()
            b.close()
            self.helpers.append(_Helper(p, a))
        end = time.monotonic() + WAIT_START
        for h in list(self.helpers):
            ok = False
            try:
                ok = h.conn.poll(max(0.0, end - time.monotonic())) and h.conn.recv_bytes() == b"ready"
            except (EOFError, OSError):
                pass
            if not ok:
                self._drop(h, "did not start")

    def __len__(self):
        """Number of processes sharing the work now (the agent itself included)"""
        return 1 + len(self.helpers)

    def _drop(self, h, why):
        """Remove a helper process that can no longer be used (go on with the rest)"""
        self.lost += 1
        self.helpers.remove(h)
        self.log(f"[agent] a helper process {why} (exit code {h.proc.exitcode}): the evaluation goes on with {_count(len(self))}")
        try:
            h.conn.close()
            h.proc.terminate()
        except Exception:
            pass

    def _reply(self, h):
        """The reply of a helper. False if it has not come yet; if the process has ended, removes it and returns None"""
        try:
            if not h.conn.poll(0):
                return False
            r = pickle.loads(h.conn.recv_bytes())
        except (EOFError, OSError):
            self._drop(h, "ended")
            return None
        h.busy = False
        return r

    def _free(self):
        """Helper processes that can be given work (a previous reply that came late is thrown away here)"""
        for h in list(self.helpers):
            if h.busy:
                self._reply(h)
            if h.rest > 0:
                h.rest -= 1
        return [h for h in self.helpers if not h.busy and not h.rest]

    @staticmethod
    def parts(plans, share, n):
        """Split the candidate numbers into n groups. The agent itself evaluates the first one. Every group starts from its most important candidate"""
        m = len(plans)
        if not share:
            # They are in the order of importance, so deal them out one by one (when time runs out, the important ones are done)
            return [list(range(i, m, n)) for i in range(n)]
        # Evaluation that runs a common beginning only once (share of score_plans): sort them in the same order as the C code and cut the
        # list into continuous parts, so that candidates with the same beginning fall into the same group as far as possible
        if share < 0:
            order = [0] + sorted(range(1, m), key=lambda i: plans[i])
        else:
            first = {}
            order = sorted(range(m), key=lambda i: first.setdefault(tuple(plans[i][:share]), i))
        cut = [m * i // n for i in range(n + 1)]
        big = [cut[i + 1] - cut[i] for i in range(n)]
        big.sort(reverse=True)                            # the remainder goes to the agent's own group first (helpers lose time in the handoff)
        out, k = [], 0
        for b in big:
            out.append(order[k:k + b])
            k += b
        return out

    def score(self, core, ram, a, plans, share, budget):
        """The same list of results as core.score. a = (regs, n, kinds, p1_input, prev1, prev2, max_insn, stop_life, params, share, budget)"""
        t0 = time.perf_counter()
        self.calls += 1
        n = min(len(self.helpers) + 1, len(plans) // self.MIN_EACH)
        use = self._free()[:n - 1] if n > 1 else []
        if not use:
            core.mem_write(RAM_BASE, ram)
            return core.score(*a[:3], plans, *a[3:])
        self.split += 1
        parts = self.parts(plans, share, len(use) + 1)
        self.seq += 1
        buf = self.shm.buf
        buf[:RAM] = ram
        struct.pack_into("<Q", buf, RAM, self.seq)
        sent, mine = [], parts[0]
        for h, idx in zip(use, parts[1:]):
            try:
                h.conn.send_bytes(pickle.dumps((self.seq, a, [bytes(plans[i]) for i in idx]), 5))
            except (EOFError, OSError):
                self._drop(h, "ended")
                mine = mine + idx
                continue
            h.busy = True
            sent.append((h, idx))
        res = [None] * len(plans)

        def here(idx):
            """The agent itself evaluates the candidates with these numbers (the time limit counts from the start of this evaluation)"""
            left = max(1e-6, budget - (time.perf_counter() - t0)) if budget > 0 else 0.0
            core.mem_write(RAM_BASE, ram)
            for i, r in zip(idx, core.score(*a[:3], [plans[i] for i in idx], *a[3:-1], left)):
                res[i] = r
        t1 = time.perf_counter()
        here(mine)
        t2 = time.perf_counter()
        end = t2 + self.WAIT_X * (t2 - t1) + self.WAIT
        # Look for the replies again and again instead of sleeping (on Windows, waiting with a time limit can take up to about 15 ms longer)
        rest = []
        while sent:
            late = time.perf_counter() >= end
            wait = []
            for h, idx in sent:
                r = self._reply(h)
                if r is False and not late:
                    wait.append((h, idx))
                elif r is False:                          # late: gets no new work until its reply arrives
                    self.late += 1
                    h.rest = min(self.REST << min(h.row, 8), self.REST_MAX)
                    h.row, h.good = h.row + 1, 0
                    rest += idx
                elif r is None or not isinstance(r[1], list):
                    if r is not None:
                        self.log(f"[agent] a helper process failed to evaluate ({r[1]})")
                    rest += idx
                else:
                    for i, x in zip(idx, r[1]):
                        res[i] = x
                    h.good += 1
                    if h.good >= self.GOOD:
                        h.row = 0
            sent = wait
        if rest and (budget <= 0 or time.perf_counter() - t0 < budget):
            here(sorted(rest))
        return res

    def summary(self):
        return (f"{self.split} of {self.calls} evaluations were shared by {_count(self.n)}"
                + (f"; a helper was late {self.late} times" if self.late else "")
                + (f"; {self.lost} helpers were lost" if self.lost else ""))

    def close(self):
        for h in self.helpers:
            try:
                h.conn.close()
                h.proc.terminate()
            except Exception:
                pass
        self.helpers = []
        shm, self.shm = self.shm, None
        if shm is not None:
            try:
                shm.close()
                shm.unlink()
            except Exception:
                pass


if __name__ == "__main__":
    print(__doc__)
    sys.exit(0)
