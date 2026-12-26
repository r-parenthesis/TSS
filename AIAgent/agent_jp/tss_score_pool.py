#!/usr/bin/env python3
"""
Twinkle Star Sprites  候補の評価を、複数の CPU コアに分ける（tss_p2_agent.py の --workers N。2026-12-26）

エージェントは、動きの候補（9 通りの方向・かわし方・途中で向きを変える動きなど）を 1 つずつ 24 フレーム先まで先読みして
比べる（tss_fastsim.FastSim.score_plans）。候補どうしは別々に計算できるので、手伝いのプロセスを N - 1 個立ち上げておき、
エージェント自身を含む N 個のプロセスで候補を分担する。結果は、1 つのプロセスで評価したときと同じ。

  ・先読みの C の拡張モジュールは、1 つのプロセスの中では同時に 1 つしか動かせない（68000 の状態を、モジュールに 1 組だけ持つ）。
    そのため、スレッドではなくプロセスで分ける。手伝いのプロセスは、それぞれ自分のシミュレーターを持つ（1 つ約 30 MB）
  ・局面の RAM（64 KB）は、共有メモリに 1 回だけ書く。候補の入力と結果は、パイプで送る（1 往復で約 0.05 ms）
  ・エージェント自身も、いちばん大事な候補（並びの最初）から順に評価する。時間の上限（budget）は、どのプロセスも同じだけ守る。
    そのため、時間切れのときに評価できている候補は、1 つのプロセスで評価したときより少なくなることはない
  ・エージェント自身の分が終わっても手伝いの返事が来ないとき（ほかのプログラムが CPU を使っているなど）は、少しだけ待ち、
    それでも来なければ、その分もエージェント自身が評価する。遅れたプロセスは、しばらく使わない。終わってしまったプロセスは外す

以前の --workers（2026-12-26 まで）は、候補を C でまとめて評価する方式（2026-12-08）と一緒に使えず、指定すると古い遅い方式に
戻っていた。古い方式は、学習済みの評価（--value）・unicorn・--no-c-score のときだけ使う（tss_p2_agent.EVAL_POOL）
"""
import pickle
import signal
import struct
import sys
import time

RAM = 0x10000
RAM_BASE = 0x100000
WAIT_START = 30.0         # 手伝いのプロセスの準備ができるまで待つ時間（秒）


def _serve(conn, shm_name, rom, bios, options):
    """手伝いのプロセス: 仕事（候補の並び）を受け取り、評価して返す。エージェントが終わる（パイプが閉じる）と終わる"""
    import gc
    from multiprocessing import shared_memory
    signal.signal(signal.SIGINT, signal.SIG_IGN)          # Ctrl+C は、エージェントだけが受ける
    from tss_fastsim import FastSim
    core = FastSim(rom, bios, **options).core
    shm = shared_memory.SharedMemory(name=shm_name)
    buf = shm.buf
    gc.disable()                                          # 評価の途中で、ごみ集めが入らないように
    try:
        conn.send_bytes(b"ready")
        while True:
            seq, a, plans = pickle.loads(conn.recv_bytes())
            if struct.unpack_from("<Q", buf, RAM)[0] != seq:
                conn.send_bytes(pickle.dumps((seq, None)))       # もう次の局面に進んでいる: 評価しても使われない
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
        self.busy = False              # 前の仕事の返事を、まだ受け取っていない
        self.rest = 0                  # 遅れた後、使わない評価の残りの回数
        self.row = self.good = 0       # 遅れた回数（GOOD 回続けて間に合ったら 0 に戻す）・続けて間に合った回数


class ScorePool:
    """候補の評価の分担。FastSim.pool に入れておくと、score_plans がこれを使う"""
    MIN_EACH = 2          # 1 つのプロセスに、少なくともこれだけの候補を渡す（少ない候補を細かく分けると、受け渡しの分だけ遅い）
    # 手伝いの返事を待つ時間: エージェント自身の分にかかった時間の WAIT_X 倍 + WAIT 秒。過ぎたら、エージェント自身が評価する
    WAIT, WAIT_X = 0.001, 2
    # 遅れた手伝いを使わない評価の回数: REST から始めて、遅れるたびに 2 倍（REST_MAX まで）。GOOD 回続けて間に合えば元に戻す
    REST, REST_MAX, GOOD = 8, 512, 100

    def __init__(self, n, rom, bios, log=print, **options):
        """n: 分担するプロセスの数（エージェント自身を含む）。options: FastSim に渡す設定（エージェントのものと同じにする）"""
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
        # どの OS でも同じ立ち上げ方（spawn）にする。fork では、手伝いのプロセスがほかの手伝いのパイプも持ってしまい、
        # エージェントが終わっても、パイプが閉じたことに気づけない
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
        """今、分担しているプロセスの数（エージェント自身を含む）"""
        return 1 + len(self.helpers)

    def _drop(self, h, why):
        """使えなくなった手伝いのプロセスを外す（残りで続ける）"""
        self.lost += 1
        self.helpers.remove(h)
        self.log(f"[agent] a helper process {why} (exit code {h.proc.exitcode}): the evaluation goes on with {_count(len(self))}")
        try:
            h.conn.close()
            h.proc.terminate()
        except Exception:
            pass

    def _reply(self, h):
        """手伝いの返事。まだ来ていなければ False、プロセスが終わっていれば、外して None"""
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
        """仕事を渡せる手伝いのプロセス（遅れて届いた前の返事は、ここで捨てる）"""
        for h in list(self.helpers):
            if h.busy:
                self._reply(h)
            if h.rest > 0:
                h.rest -= 1
        return [h for h in self.helpers if not h.busy and not h.rest]

    @staticmethod
    def parts(plans, share, n):
        """候補の番号を n 組に分ける。最初の組を、エージェント自身が評価する。どの組も、大事な候補から順に並べる"""
        m = len(plans)
        if not share:
            # 並びの順に大事なので、1 つおきに配る（時間切れでも、大事な候補から評価が済んでいる）
            return [list(range(i, m, n)) for i in range(n)]
        # 同じ始まりを 1 回で済ませる評価（score_plans の share）: 始まりが同じ候補がなるべく同じ組に入るように、
        # C の評価と同じ順に並べて、続いた部分に分ける
        if share < 0:
            order = [0] + sorted(range(1, m), key=lambda i: plans[i])
        else:
            first = {}
            order = sorted(range(m), key=lambda i: first.setdefault(tuple(plans[i][:share]), i))
        cut = [m * i // n for i in range(n + 1)]
        big = [cut[i + 1] - cut[i] for i in range(n)]
        big.sort(reverse=True)                            # 余りの分は、エージェント自身の組から先に（手伝いには受け渡しの時間がある）
        out, k = [], 0
        for b in big:
            out.append(order[k:k + b])
            k += b
        return out

    def score(self, core, ram, a, plans, share, budget):
        """core.score と同じ結果の並び。a = (regs, n, kinds, p1_input, prev1, prev2, max_insn, stop_life, params, share, budget)"""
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
            """この番号の候補を、エージェント自身が評価する（時間の上限は、この評価の始めから数える）"""
            left = max(1e-6, budget - (time.perf_counter() - t0)) if budget > 0 else 0.0
            core.mem_write(RAM_BASE, ram)
            for i, r in zip(idx, core.score(*a[:3], [plans[i] for i in idx], *a[3:-1], left)):
                res[i] = r
        t1 = time.perf_counter()
        here(mine)
        t2 = time.perf_counter()
        end = t2 + self.WAIT_X * (t2 - t1) + self.WAIT
        # 返事は、止まって待たずに、くり返し見に行く（Windows では、時間を決めて止まって待つと、15 ms ほど余分にかかることがある）
        rest = []
        while sent:
            late = time.perf_counter() >= end
            wait = []
            for h, idx in sent:
                r = self._reply(h)
                if r is False and not late:
                    wait.append((h, idx))
                elif r is False:                          # 遅い: 返事が届くまで、次の仕事は渡さない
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
