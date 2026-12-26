#!/usr/bin/env python3
"""
Twinkle Star Sprites  先読みの高速版（tss_sim.GameSim と同じ使い方）

tss_sim.GameSim は unicorn で 68000 を動かし、フレームの区切りや当たり判定の箱の記録を Python で行う。
この FastSim は、それらを C の拡張モジュール _tss_fastsim（68000 の実行は Musashi）で行う。
メモリの割り当て、フレームの区切り、入力の与え方、戻り値は GameSim と同じ。

    from tss_fastsim import FastSim
    sim = FastSim("twinspri.zip", "neogeo.zip")
    frames = sim.predict_run(ram, regs, 24, p2_input=lambda t: 8)

使えるもの（GameSim と同じ）:
    predict_run / predict_field / predict / hitbox / coin / field_objects / player_pos /
    record_boxes / last_boxes / last_player_path / faults / waits / max_insn_per_frame /
    u.mem_read / u.mem_write / u.reg_read（unicorn のレジスタの番号を受け付ける）

ビルド: python3 setup_fastsim.py build_ext --inplace
"""
import math
import struct
from typing import Callable, List, Optional, Tuple

import _tss_fastsim

FRAME_WAIT = 0x00492A
RAM_BASE = 0x100000
RAM_SIZE = 0x10000
A6 = 0x108000
P2_FIELD = 0x103400
P2_PLAYER = 0x105900
BOSS_SLOTS = range(10, 30)
STOP = 0xF00000

# unicorn の m68k のレジスタの番号 → get_regs() の並び（d0..d7, a0..a6, sp, sr, pc）
_UC_TO_IDX = {9 + i: i for i in range(8)}
_UC_TO_IDX.update({1 + i: 8 + i for i in range(7)})
_UC_TO_IDX.update({8: 15, 17: 16, 18: 17})


def _p1_to_cpu(raw: bytes) -> bytes:
    b = bytearray(len(raw))
    b[0::2], b[1::2] = raw[1::2], raw[0::2]
    return bytes(b[0x100000:] + b[:0x100000])


def _read_zip(path: str, name: str) -> bytes:
    import zipfile
    with zipfile.ZipFile(path) as z:
        for n in z.namelist():
            if n.lower() == name.lower():
                return z.read(n)
    raise FileNotFoundError(f"{name} not in {path}")


class _U:
    """unicorn の Uc のうち、他のファイルが使う部分（mem_read / mem_write / reg_read / reg_write）"""

    def __init__(self, core):
        self._c = core

    def mem_read(self, addr: int, n: int) -> bytearray:
        return self._c.mem_read(addr, n)

    def mem_write(self, addr: int, data) -> None:
        self._c.mem_write(addr, bytes(data))

    def reg_read(self, reg: int) -> int:
        return self._c.get_regs()[_UC_TO_IDX[reg]]

    def reg_write(self, reg: int, value: int) -> None:
        self._c.set_reg(_UC_TO_IDX[reg], value & 0xFFFFFFFF)


# 先読みでは飛ばす、画面の表示だけのための処理（入口に RTS を置く。2026-12-04）。
# ゲーム中の 1 フレームの 68000 の命令の約 6 割がこれらで（2026-12-09 に加えた分で、残りのさらに約 3 割）、
# 飛ばしても 2P の盤面の物体・自機・当たり判定の箱・コイン・ボムの数・体力は変わらない（README_fastsim.md の「表示の処理を飛ばす」）。
SKIP_DISPLAY = (
    0x0021B0,   # 物体を表示の順に並べ替える（$108500 の一覧）
    0x00307A,   # スプライトの表示（映像の部品 $3C0000 へ書く）
    0x002FE8,   # 文字の面（FIX）への転送
    0x004744,   # 色の計算（$109000〜 の色の表）
    # 2026-12-09 に加えたもの（これで先読みの 1 フレームの命令が約 7,700 → 約 5,600）
    0x01AB5C,   # 各プレイヤーの状態の表示（表示用の欄 $10C015・$10C060〜 / $10D015・$10D060〜、$10BB70〜、文字の面）
    0x0051B6,   # 背景の面のスクロールの値を映像の部品へ書く（$0051A8 / $0051AE / $0051B4 の共通の部分）
    0x01780A,   # 背景のスクロールを進め、新しく見えた部分を描く（$108200〜 の表示の位置、$004A3C / $004A30）
    0x00CDDC,   # 文字の並びを文字の面へ書く
    0x00C358,   # クレジットの表示（「次のフレームを待つ」処理 $0048EA から呼ばれる）
    0x00C48E,   # 同上
)


def _or_input(fn, mask):
    """2P の入力 fn（関数・整数の並び・整数・None）に、毎フレーム mask のボタンを足したもの（FastSim.p2_or）"""
    if not mask:
        return fn
    if fn is None:
        return mask
    if isinstance(fn, int):
        return fn | mask
    if callable(fn):
        return lambda t: fn(t) | mask
    return [b | mask for b in fn]


class FastSim:
    def __init__(self, rom_zip: str, bios_zip: Optional[str] = None, bios_name: str = "sp-s2.sp1",
                 skip_display: bool = True, hle: bool = True, dec: bool = True):
        p = _p1_to_cpu(_read_zip(rom_zip, "224-p1.p1"))
        c = self.core = _tss_fastsim.Core()
        # GameSim と同じ割り当て
        for addr, size in ((0x000000, 0x100000), (RAM_BASE, RAM_SIZE), (0x200000, 0x100000), (0x300000, 0x100000),
                           (0x400000, 0x2000), (0xC00000, 0x20000), (0xD00000, 0x10000), (STOP, 0x10000)):
            c.map(addr, size)
        # ROM の領域（P ROM の固定の領域・バンクの領域、BIOS）へのゲームの書き込みは、実機と同じく無視する。
        # 無視しないと、壊れた局面（CPU が BIOS の中にいるときなど）から先読みしたときに ROM が書き換わり、
        # それ以降の先読みがすべて狂う（2026-12-02 のテストプレイの被弾の原因）
        for addr, size in ((0x000000, 0x100000), (0x200000, 0x100000), (0xC00000, 0x20000)):
            c.map_readonly(addr, size)
        c.mem_write(0, p[:0x100000])
        c.mem_write(0x200000, p[0x100000:])
        c.mem_write(0xC00000, b"\x4e\x75" * 0x10000)       # BIOS の呼び出しは何もせず戻る
        self.skip_display = skip_display
        if skip_display:
            for a in SKIP_DISPLAY:
                c.mem_write(a, b"\x4e\x75")                   # RTS
        # 小さいループの、何も起きない回を C でまとめて進める（fastsim_src/fs_hle.c。2026-12-23。結果は同じ）。
        # 古い版の _tss_fastsim（hle がない）でも動く
        if hasattr(c, "hle"):
            c.hle = hle
        # 命令を先に解読しておき、その表から実行する（fastsim_src/fs_dec.c。2026-12-26。結果は同じ）。古い版（dec がない）でも動く。
        # 使えないビルド（MSVC など）では、dec を True にしても False のまま
        if hasattr(c, "dec"):
            c.dec = dec
        c.mem_write(STOP, b"\x4e\x71" * 8)
        sin_tab = [min(65535, round(65536 * abs(math.sin(i * math.pi / 128)))) for i in range(256)]
        for i, v in ((64, 1), (192, 1), (94, 48634), (222, 48634), (110, 26580), (238, 26580)):
            sin_tab[i] = v
        c.mem_write(0xC04000, b"".join(struct.pack(">H", v) for v in sin_tab))
        rng = None
        if bios_zip:
            try:
                import zipfile
                b = _read_zip(bios_zip, bios_name)
                sw = bytearray(len(b)); sw[0::2], sw[1::2] = b[1::2], b[0::2]
                rng = bytes(sw[0x4200:0x4300])
                c.mem_write(0xC04000, bytes(sw[0x4000:0x4200]))
            except (FileNotFoundError, KeyError, zipfile.BadZipFile):
                rng = None
        if rng is None:
            import random
            r = list(range(256)); random.Random(1).shuffle(r); rng = bytes(r)
        c.mem_write(0xC04200, rng)
        if hasattr(c, "prepare"):
            c.prepare()                                       # 表を今作っておく（最初の先読みを遅くしない）
        self.u = _U(c)
        self.max_insn_per_frame = 300000
        # 最初のフレームの区切りまで進まない局面（2026-12-09）: (ram, regs, 進まなかった命令数)。先読みが命令数の上限まで
        # 空回りした局面から、同じ上限以下で先読みするときは、すぐに同じ結果（1 フレームも進まない）を返す
        self._stuck = None
        self.stuck_skips = 0
        self.record_boxes = False
        self.last_boxes = []
        self.last_player_path = []
        self.memshift_sites = {}            # GameSim との互換（Musashi では補う必要がない）
        self.exceptions = [0]

    # GameSim と同じ名前の値
    @property
    def faults(self) -> int:
        return self.core.faults

    @faults.setter
    def faults(self, v: int):
        self.core.faults = v

    @property
    def waits(self) -> int:
        return self.core.waits

    @waits.setter
    def waits(self, v: int):
        self.core.waits = v

    @property
    def rom_writes(self) -> int:
        """無視した ROM への書き込みの回数"""
        return self.core.rom_writes

    def hitbox(self, obj: int):
        return self.core.hitbox(obj)

    def coin(self):
        return self.core.coin()

    def field_objects(self, kinds=None):
        return self.core.field_objects(kinds)

    def player_pos(self) -> Tuple[int, int]:
        y, x = struct.unpack(">HH", bytes(self.core.mem_read(P2_PLAYER, 4)))
        return x, y

    # 入力に整数の並び・整数を渡せることと、stop_on_hit を使えること（tss_sim.GameSim にはない）
    FAST_INPUTS = True

    # 2P の入力に、毎フレーム足すボタン（0 なら足さない）。オーブの溜め撃ち（tss_orb_charge）が、手順の実行中に A を押し続けて
    # いる間、手順の側の先読み（手順の入力は A を押さない）でも A を押し続けたことにする（放すと、先読みの中だけで溜め撃ちが出る）
    p2_or = 0

    def predict_run(self, ram: bytes, regs, frames: int, kinds=None,
                    p2_input: Optional[Callable[[int], int]] = None,
                    p1_input: Optional[Callable[[int], int]] = None, stop_on_hit: bool = False):
        """GameSim.predict_run と同じ。p2_input / p1_input は関数のほか、整数の並び（t = 1.. の順）と
        整数（ずっと同じ値）も受け付ける。並びや整数なら、先読みの途中で Python を呼ばないので速い。
        stop_on_hit: 2P の体力（$10D014）が減ったフレームまでで止める（戻り値はそのフレームまでの一覧）"""
        c = self.core
        p2_input = _or_input(p2_input, self.p2_or)
        cap = self.max_insn_per_frame * max(1, frames)
        if self._stuck_hit(ram, regs, cap):
            self.last_player_path, self.last_boxes = [], []
            return []
        c.mem_write(RAM_BASE, bytes(ram))
        out, ppos, boxes, _ = c.run(tuple(regs), frames, kinds, p2_input, p1_input, ram[0xFD96], ram[0xFD9C],
                                    self.max_insn_per_frame * max(1, frames), bool(self.record_boxes),
                                    ram[0xD014] if stop_on_hit else -1)
        self.last_player_path = ppos
        self.last_boxes = boxes if boxes is not None else []
        if not out and c.last_insn >= cap:
            self._stuck_note(ram, regs, c.last_insn)
        return out

    # ---- 最初のフレームの区切りまで進まない局面 ----
    # 先読みの入力（2P・1P）は、フレームの区切りで入れる（C の next_frame）。最初の区切りまでは、どの入力を与えても
    # 動きは同じなので、ある命令数で区切りに届かなかった局面は、それ以下の上限ではどの入力でも 1 フレームも進まない。
    # 記録の局面のおよそ 0.2% がこれに当たり（Lua が状態を取ったときの CPU の位置による）、先読み 1 回が上限の
    # 720 万命令（約 48 ms）まで空回りして、1 フレームで 100 ms を超えることがあった。
    # 同じ局面は、エージェントが 1 フレームの間に渡す同じ ram（bytes）と regs で見分ける（ram を持っておくので、
    # 同じ id が別の局面に使われることはない）
    def _stuck_hit(self, ram, regs, cap: int) -> bool:
        st = self._stuck
        if st is not None and st[0] is ram and st[1] == tuple(regs) and cap <= st[2]:
            self.stuck_skips += 1
            return True
        return False

    def _stuck_note(self, ram, regs, insn: int):
        if isinstance(ram, bytes):
            self._stuck = (ram, tuple(regs), insn)

    # 候補をまとめて C の中で評価できること（score_plans。tss_p2_agent.score_candidate と同じ結果）
    FAST_SCORE = True
    # 候補の評価を、複数の CPU コアに分ける（tss_score_pool.ScorePool。エージェントの --workers）。None なら、このプロセスだけで評価する
    pool = None

    def score_plans(self, ram: bytes, regs, frames: int, kinds, plans, p1_input, stop_on_hit: bool, params,
                    share: int = 0, budget: float = 0.0):
        """候補の入力の並び plans（それぞれ t = 1.. の 2P の入力。長さ frames）を評価し、
        tss_p2_agent.score_candidate と同じ形の結果の並び（plans と同じ順）を返す（2026-12-08）。
        記録（物体の一覧・箱など）を Python の値として作らず、C の中でフレームごとに評価するので速い。
        params: (margin, safe_gap, me_box, obj_box, hit_states, st_hit, (xlo, xhi, ylo, yhi), wasted_dist)
        share: 最初の share フレームの入力が同じ候補は、そこまでを 1 回だけ進め、その状態から続ける（結果は同じ）。
        share = -1 なら、候補を入力の並びの順に並べ、隣どうしで同じ入力が続く長さ（いちばん長い共通の頭）ごとに、
        そこまで進めた状態を取っておき、そこから続ける（2026-12-09。結果は同じ。最初の候補は先に評価する）。
        命令数の上限（max_insn_per_frame × frames）は、候補ごとに、共通の頭の分も含めて先読みの始めから数える（1 つずつ
        先読みした場合と同じ）。
        budget: 0 より大きければ、この秒数を過ぎたら残りの候補を評価しない（その結果は None。最初の候補は必ず評価する）。
        p1_input は整数か None。学習済みの評価（score_candidate の value）は 0.0。"""
        c = self.core
        if self._stuck_hit(ram, regs, self.max_insn_per_frame * max(1, frames)):
            # 1 フレームも進まない: どの候補も、評価を始めたときの値のまま（C の score_reset と score_result と同じ）
            return [(frames + 1, params[1], False, False, 0, 0.0, frames + 1, 0) for _ in plans]
        if self.p2_or:
            plans = [_or_input(list(pl), self.p2_or) for pl in plans]
        a = (tuple(regs), frames, kinds, p1_input, ram[0xFD96], ram[0xFD9C], self.max_insn_per_frame,
             ram[0xD014] if stop_on_hit else -1, params, share, float(budget))
        if self.pool is not None:
            return self.pool.score(c, bytes(ram), a, plans, share, budget)
        c.mem_write(RAM_BASE, bytes(ram))
        return c.score(*a[:3], plans, *a[3:])

    # ---- 1 フレームごとに処理を呼ぶ方式（GameSim.predict_field / predict と同じ） ----
    _LONG_COUNTERS = (0x108204, 0x108208, 0x10820C, 0x108220, 0x108224)
    _BYTE_COUNTERS = (0x10B924, 0x10BB0B)

    def _tick(self):
        c = self.core
        for a in self._LONG_COUNTERS:
            v = struct.unpack(">I", bytes(c.mem_read(a, 4)))[0]
            c.mem_write(a, struct.pack(">I", (v + 1) & 0xFFFFFFFF))
        for a in self._BYTE_COUNTERS:
            v = c.mem_read(a, 1)[0]
            c.mem_write(a, bytes([(v + 1) & 0xFF]))

    def _call_addr(self, addr: int, a5: int = 0, count: int = 2000000):
        if not (0x400 <= addr < 0x100000 or 0x200000 <= addr < 0x300000):
            return
        self.core.call(addr, a5, count)

    def _call(self, obj: int):
        routine = struct.unpack(">I", bytes(self.core.mem_read(obj + 4, 4)))[0]
        self._call_addr(routine, obj, 200000)

    def game_frame(self):
        self._tick()
        pre = struct.unpack(">I", bytes(self.core.mem_read(0x10B930, 4)))[0]
        if pre:
            self._call_addr(pre)
        self._call_addr(0x002238)
        post = struct.unpack(">I", bytes(self.core.mem_read(0x10B934, 4)))[0]
        if post:
            self._call_addr(post)

    def _record_boxes(self, objs, boxes):
        if not self.record_boxes:
            return
        c = self.core
        d = {s: c.hitbox(P2_FIELD + s * 0x100) for s, *_ in objs}
        d["me"] = c.hitbox(P2_PLAYER)
        d["coin"] = c.coin()
        d["bombs"] = c.mem_read(0x10D021, 1)[0]
        d["life"] = c.mem_read(0x10D014, 1)[0]
        d["pstate"] = c.mem_read(0x105940, 1)[0]
        boxes.append(d)

    def predict_field(self, ram: bytes, frames: int, kinds=None,
                      p2_input: Optional[Callable[[int], int]] = None,
                      p1_input: Optional[Callable[[int], int]] = None):
        c = self.core
        if self.p2_or:
            fn0, mask = p2_input, self.p2_or
            p2_input = lambda t: (fn0(t) if fn0 else 0) | mask
        c.mem_write(RAM_BASE, bytes(ram))
        prev = {1: ram[0xFD96], 2: ram[0xFD9C]}
        res, ppos, boxes = [], [], []
        for t in range(1, frames + 1):
            for side, fn, base in ((1, p1_input, 0x10FD94), (2, p2_input, 0x10FD9A)):
                cur = (fn(t) if fn else 0) & 0xFF
                c.mem_write(base + 1, bytes([prev[side], cur, cur & ~prev[side] & 0xFF]))
                prev[side] = cur
            self.game_frame()
            res.append(c.field_objects(kinds))
            ppos.append(self.player_pos())
            self._record_boxes(res[-1], boxes)
        self.last_player_path = ppos
        self.last_boxes = boxes
        return res

    def _snapshot(self, kinds=(20, 21, 22, 23)):
        return [(s, k, x, y) for s, k, x, y, hp in self.core.field_objects(kinds) if s in BOSS_SLOTS]

    def predict(self, ram: bytes, frames: int, me_path=None):
        c = self.core
        c.mem_write(RAM_BASE, bytes(ram))
        res = []
        for t in range(1, frames + 1):
            self._tick()
            if me_path:
                x, y = me_path(t - 1)
                c.mem_write(P2_PLAYER, struct.pack(">HH", y & 0xFFFF, x & 0xFFFF))
            for i in BOSS_SLOTS:
                obj = P2_FIELD + i * 0x100
                if c.mem_read(obj + 0x28, 1)[0] == 0 or not (20 <= c.mem_read(obj + 0x7B, 1)[0] <= 23):
                    continue
                self._call(obj)
            res.append(self._snapshot())
        return res


# tss_sim と同じ名前でも使えるように
GameSim = FastSim
