#!/usr/bin/env python3
"""
Twinkle Star Sprites  先読み（ゲーム本来の処理を 68000 エミュレーターで実行する）

ザコの編隊、送られた攻撃、ボスの攻撃、死神、連爆など、動きの処理は種類が多い。
1 つずつ書き写す代わりに、P ROM にある本来の処理を unicorn で実行して、数フレーム先の様子を求める。

  GameSim.predict_field(ram, frames, p2_input=..., p1_input=...)
      ゲームのロジックを丸ごと進める（主な流れの前の処理 → すべての物体の処理 → 後の処理）。
      新しく出る編隊、自機のショットで壊れるザコ、連爆も含めて再現する。2P の入力を与えられる。
  GameSim.predict_run(ram, regs, frames, p2_input=..., p1_input=...)
      MAME の CPU のレジスタ（Lua の C の行）も使い、主な流れを CPU が止まった場所からそのまま続ける。
      送られた攻撃（エキストラアタック・ボスアタックを含む）や、連爆で主な流れが途中で次のフレームを
      待つ場面も、ゲームと同じ順に進む。いちばん正確（tss_p2_agent.py の predict_field は、
      レジスタが届いていればこちらを使う）。
  GameSim.predict(ram, frames)
      ボス関係の物体（種類 20〜23）の処理だけを動かす、軽い版。

必要なもの:
    pip install unicorn
    twinspri.zip（P ROM 224-p1.p1 を読む）
    neogeo.zip（任意。BIOS の乱数の表を読む。なければ乱数を使う攻撃だけ予測がずれる）

使い方:
    sim = GameSim("twinspri.zip", "neogeo.zip")
    frames = sim.predict_field(ram, 30)    # ram: MAME から受け取った $100000-$10FFFF の 64KB
    # frames[t-1] = [(slot, kind, x, y, hp), ...]  t フレーム後の 2P 側のフィールドの物体
    frames = sim.predict_field(ram, 30, p2_input=lambda t: 8 | 16)   # 右を押しながら A を押し続けた場合

仕組み:
    受け取った RAM をエミュレーターに読み込み、2P 側のフィールドの物体のうちボス関係の枠（10〜29）を、
    ゲームの物体の処理と同じく「枠の順に、物体の +$04 に入っている処理を呼ぶ」ことを 1 フレームとして繰り返す。
    ボスの処理が新しく弾を作れば、その弾も次のフレームから動かす。
    自機の位置は、me_path を与えなければ動かないものとする。
"""
import io
import math
import struct
import zipfile
from typing import Callable, List, Optional, Tuple

from unicorn import Uc, UcError, UC_ARCH_M68K, UC_MODE_BIG_ENDIAN, UC_HOOK_MEM_UNMAPPED, UC_HOOK_CODE, UC_HOOK_INTR
from unicorn.m68k_const import (UC_CPU_M68K_M68000, UC_M68K_REG_A5, UC_M68K_REG_A6, UC_M68K_REG_A7, UC_M68K_REG_SR,
                                UC_M68K_REG_PC, UC_M68K_REG_D0, UC_M68K_REG_D1, UC_M68K_REG_D2, UC_M68K_REG_D3,
                                UC_M68K_REG_D4, UC_M68K_REG_D5, UC_M68K_REG_D6, UC_M68K_REG_D7, UC_M68K_REG_A0,
                                UC_M68K_REG_A1, UC_M68K_REG_A2, UC_M68K_REG_A3, UC_M68K_REG_A4)
_DREGS = (UC_M68K_REG_D0, UC_M68K_REG_D1, UC_M68K_REG_D2, UC_M68K_REG_D3,
          UC_M68K_REG_D4, UC_M68K_REG_D5, UC_M68K_REG_D6, UC_M68K_REG_D7)
_AREGS = (UC_M68K_REG_A0, UC_M68K_REG_A1, UC_M68K_REG_A2, UC_M68K_REG_A3,
          UC_M68K_REG_A4, UC_M68K_REG_A5, UC_M68K_REG_A6)
FRAME_WAIT = 0x00492A        # 主な流れが次のフレームを待つループ（cmp.w $206(a6),d0 / beq）

RAM_BASE = 0x100000
RAM_SIZE = 0x10000
A6 = 0x108000
P2_FIELD = 0x103400          # 2P 側のフィールドの物体 30 枠（$100 間隔）
P2_PLAYER = 0x105900         # 2P の自機
BOSS_SLOTS = range(10, 30)   # ボスの本体・部品・弾が入る枠
STOP = 0xF00000              # 呼び出しから戻ったことを知るための番地


# ---------------------------------------------------------------------------
# unicorn（2.1）の m68k は、メモリの値を 1 ビットずらす命令（asr/asl/lsr/lsl/roxr/roxl/ror/rol の
# メモリ版）を正しく実行しない（例: asr.w $c(a5) が lsr のように符号を捨てる。爆発するザコの速さが負だと
# $7Fxx になり、ゲームの「速さが $2000 以上なら止める」点検に引っかかって、処理がそこで止まってしまう）。
# そこで、P ROM のその命令（下の一覧。プログラムとしてたどれる場所だけ）を A ライン例外の命令に置き換え、
# 例外が起きたら Python 側で正しく実行して次の命令へ進める。命令ごとのフックと違い、普段の速さは落ちない。
_MEMSHIFT_SITES = (
    0x029FB6, 0x029FDE, 0x02A0EE, 0x02A0F8, 0x02A276, 0x02A280, 0x02A442, 0x02A44C, 0x039FC0, 0x0502C2,
    0x0502C6, 0x06F6E0, 0x0895A8, 0x0895AC, 0x0895B0, 0x0895B4, 0x08A062, 0x08A066, 0x08A06A, 0x08A06E,
    0x08A072, 0x08FADA, 0x08FAFE, 0x08FB08, 0x08FB0A, 0x08FB0E, 0x08FB10, 0x08FB14, 0x08FB16, 0x08FB1A,
    0x08FB1C, 0x08FB20, 0x08FB22, 0x090F36, 0x098E8E, 0x098E92, 0x098E96, 0x098E9A, 0x098E9E, 0x09A194,
    0x09DA1A, 0x09DA7A, 0x09DA94, 0x09DAAE, 0x09DAB2, 0x09DAB6, 0x09DABA, 0x09DABE, 0x09DAC2, 0x09DAC6,
    0x09DACA, 0x09E2F0, 0x09E2F4, 0x09E2F8, 0x09E312, 0x09E316, 0x09E318, 0x09EA3C, 0x09EA56, 0x09EA5A,
    0x09EA5E, 0x09EABA, 0x09EAD4, 0x09EAD8, 0x09EADC, 0x09EAE0, 0x09EAE4, 0x09EAE8, 0x09EAEC, 0x09EAF0,
    0x09EAF4, 0x09EAF8, 0x09F352, 0x09F356, 0x09F35A, 0x09F35E, 0x09F362, 0x09F366, 0x09F36A, 0x09F36E,
    0x09FB7E, 0x0A03AC, 0x0A03C6, 0x0A03CA
)
_MS_D = [UC_M68K_REG_D0 + i for i in range(8)]
_MS_A = [UC_M68K_REG_A0 + i for i in range(8)]


def _memshift_exec(uc, addr, w):
    """メモリを 1 ビットずらす命令 w（番地 addr）を正しく実行し、PC を次の命令に進める"""
    e1, e2 = struct.unpack(">HH", uc.mem_read(addr + 2, 4))
    typ, left = (w >> 9) & 3, (w >> 8) & 1
    m, r = (w >> 3) & 7, w & 7
    n = 2
    if m == 2:
        ea = uc.reg_read(_MS_A[r])
    elif m == 3:
        ea = uc.reg_read(_MS_A[r]); uc.reg_write(_MS_A[r], (ea + 2) & 0xFFFFFFFF)
    elif m == 4:
        ea = (uc.reg_read(_MS_A[r]) - 2) & 0xFFFFFFFF; uc.reg_write(_MS_A[r], ea)
    elif m == 5:
        ea = uc.reg_read(_MS_A[r]) + (e1 - 0x10000 if e1 & 0x8000 else e1); n = 4
    elif m == 6:
        xr = (_MS_A if e1 & 0x8000 else _MS_D)[(e1 >> 12) & 7]
        xv = uc.reg_read(xr) & 0xFFFFFFFF
        if not e1 & 0x800:
            xv &= 0xFFFF
            if xv & 0x8000:
                xv -= 0x10000
        d8 = e1 & 0xFF
        if d8 & 0x80:
            d8 -= 0x100
        ea = uc.reg_read(_MS_A[r]) + xv + d8; n = 4
    elif r == 0:
        ea = e1 - 0x10000 if e1 & 0x8000 else e1; n = 4
    else:
        ea = e1 << 16 | e2; n = 6
    ea &= 0xFFFFFF
    v = struct.unpack(">H", uc.mem_read(ea, 2))[0]
    sr = uc.reg_read(UC_M68K_REG_SR)
    x = (sr >> 4) & 1
    vflag = 0
    if left:
        c = v >> 15
        if typ == 0:
            res = (v << 1) & 0xFFFF; vflag = ((v ^ res) >> 15) & 1
        elif typ == 1:
            res = (v << 1) & 0xFFFF
        elif typ == 2:
            res = ((v << 1) | x) & 0xFFFF
        else:
            res = ((v << 1) | c) & 0xFFFF
    else:
        c = v & 1
        if typ == 0:
            res = (v >> 1) | (v & 0x8000)
        elif typ == 1:
            res = v >> 1
        elif typ == 2:
            res = (v >> 1) | (x << 15)
        else:
            res = (v >> 1) | (c << 15)
    uc.mem_write(ea, struct.pack(">H", res))
    if typ != 3:
        x = c
    ccr = (x << 4) | ((res >> 15) << 3) | ((res == 0) << 2) | (vflag << 1) | c
    uc.reg_write(UC_M68K_REG_SR, (sr & 0xFFE0) | ccr)
    uc.reg_write(UC_M68K_REG_PC, addr + n)


def _memshift_install(u):
    """一覧の命令を A ライン例外の命令（$Axxx）に置き換え、例外のフックで正しく実行する"""
    orig = {}
    for a in _MEMSHIFT_SITES:
        w = struct.unpack(">H", u.mem_read(a, 2))[0]
        if (w & 0xF8C0) != 0xE0C0:      # P ROM が違う版なら置き換えない
            continue
        orig[a] = w
        u.mem_write(a, b"\xA0\x00")

    def _intr(uc, intno, ud):
        # A ライン例外（10 番）で、置き換えた番地のときだけ正しく実行する。
        # それ以外の例外（ゲームが本来は起こさないもの）は、その場で止める（同じ命令で回り続けないように）
        pc = uc.reg_read(UC_M68K_REG_PC)
        w = orig.get(pc) if intno == 10 else None
        if w is None:
            ud_faults[0] += 1
            uc.emu_stop()
            return
        _memshift_exec(uc, pc, w)
    ud_faults = [0]
    u.hook_add(UC_HOOK_INTR, _intr)
    return orig, ud_faults


def _p1_to_cpu(raw: bytes) -> bytes:
    """224-p1.p1（2MB、バイトが入れ替わった形）を CPU から見た並びにする"""
    b = bytearray(len(raw))
    b[0::2], b[1::2] = raw[1::2], raw[0::2]
    return bytes(b[0x100000:] + b[:0x100000])


def _read_zip(path: str, name: str) -> bytes:
    with zipfile.ZipFile(path) as z:
        for n in z.namelist():
            if n.lower() == name.lower():
                return z.read(n)
    raise FileNotFoundError(f"{name} not in {path}")


class GameSim:
    # 2P の入力に、毎フレーム足すボタン（0 なら足さない。tss_fastsim.FastSim.p2_or と同じ）
    p2_or = 0

    def __init__(self, rom_zip: str, bios_zip: Optional[str] = None, bios_name: str = "sp-s2.sp1"):
        p = _p1_to_cpu(_read_zip(rom_zip, "224-p1.p1"))
        u = self.u = Uc(UC_ARCH_M68K, UC_MODE_BIG_ENDIAN)
        u.ctl_set_cpu_model(UC_CPU_M68K_M68000)
        u.mem_map(0x000000, 0x100000); u.mem_write(0, p[:0x100000])
        u.mem_map(RAM_BASE, RAM_SIZE)
        u.mem_map(0x200000, 0x100000); u.mem_write(0x200000, p[0x100000:])
        u.mem_map(0x300000, 0x100000)            # 入出力・VRAM のレジスタ（書き込みは捨てる）
        u.mem_map(0x400000, 0x2000)              # パレット
        u.mem_map(0xC00000, 0x20000)             # BIOS（呼び出しはすべて何もせず戻る）
        u.mem_write(0xC00000, b"\x4e\x75" * 0x10000)
        u.mem_map(0xD00000, 0x10000)
        u.mem_map(STOP, 0x10000)                 # 戻り先と、呼び出し用のスタック
        u.mem_write(STOP, b"\x4e\x71" * 8)
        self.memshift_sites, self.exceptions = _memshift_install(u)   # unicorn の命令の誤りを補う
        # BIOS の sin の表（$C04000、256 個）: round(65536*|sin(i*pi/128)|)。ただし BIOS の表には癖があり、
        # 64 番目と 192 番目は 1、94/222 番目は 48634、110/238 番目は 26580 になっている（BIOS の実物と同じにする）
        sin_tab = [min(65535, round(65536 * abs(math.sin(i * math.pi / 128)))) for i in range(256)]
        for i, v in ((64, 1), (192, 1), (94, 48634), (222, 48634), (110, 26580), (238, 26580)):
            sin_tab[i] = v
        u.mem_write(0xC04000, b"".join(struct.pack(">H", v) for v in sin_tab))
        # BIOS の乱数の表（$C04200, 256 バイト）
        rng = None
        if bios_zip:
            try:
                b = _read_zip(bios_zip, bios_name)
                sw = bytearray(len(b)); sw[0::2], sw[1::2] = b[1::2], b[0::2]
                rng = bytes(sw[0x4200:0x4300])
                u.mem_write(0xC04000, bytes(sw[0x4000:0x4200]))      # sin の表も BIOS の実物を使う
            except (FileNotFoundError, KeyError, zipfile.BadZipFile):
                rng = None
        if rng is None:
            import random
            r = list(range(256)); random.Random(1).shuffle(r); rng = bytes(r)
        u.mem_write(0xC04200, rng)
        # ROM の領域（P ROM の固定の領域・バンクの領域、BIOS）は書き込み禁止にする。実機では書き込みは無視されるが、
        # unicorn では書き込めてしまい、壊れた局面（CPU が BIOS の中にいるときなど）から先読みしたときに ROM が書き換わって、
        # それ以降の先読みがすべて狂う（2026-12-02 のテストプレイの被弾の原因）。禁止にすると、その書き込みで先読みが止まる
        from unicorn import UC_PROT_READ, UC_PROT_EXEC
        for addr, size in ((0x000000, 0x100000), (0x200000, 0x100000), (0xC00000, 0x20000)):
            u.mem_protect(addr, size, UC_PROT_READ | UC_PROT_EXEC)
        self.faults = 0
        self.waits = 0
        # predict_run で 1 フレームあたりに実行する命令の上限（frames 倍した数で打ち切る）。
        # 対戦中の記録では 5 万でも結果は変わらなかった。場面の切り替わりなどで主な流れが
        # 先へ進まないときに、長く回り続けないようにする
        self.max_insn_per_frame = 300000
        self.record_boxes = False     # True にすると、先読みの各フレームの当たり判定の箱を last_boxes に残す
        self._boxes = []
        self.last_boxes = []          # [{slot: (ylo, yhi, xlo, xhi) or None, ..., "me": 2P の自機の箱,
                                      #   "coin": コイン（coin() と同じ）, "bombs": 2P のボムの数, "life": 2P の体力, "pstate": 2P の自機の状態 $105940（5 = はじかれた硬直、6 = 気絶）}, ...]
        self.last_player_path = []    # 先読みの各フレームの後の 2P の自機の位置 [(x, y), ...]
        # 「次のフレームを待つ」処理（$0048EA）に入ったら止める（場面の切り替わりなどで呼ばれる。
        # エミュレーターの中では次のフレームが来ないので、そのままだと回り続ける）
        def _wait_hook(uc, addr, size, ud):
            self.waits += 1
            uc.emu_stop()
        self._wait_hook_handle = u.hook_add(UC_HOOK_CODE, _wait_hook, begin=0x0048EA, end=0x0048EA)
        # 主な流れをそのまま走らせる方式（predict_run）で使う、フレームの区切りのフック
        self._run = None
        def _frame_hook(uc, addr, size, ud):
            r = self._run
            if r is None:
                return
            if r["t"] > 0 or not r["first"]:
                # 1 フレーム分のロジックが終わった
                r["out"].append(self.field_objects(r["kinds"]))
                r["ppos"].append(self.player_pos())
                self._record_boxes(r["out"][-1])
                if len(r["out"]) >= r["frames"]:
                    uc.emu_stop()
                    return
            r["first"] = False
            r["t"] += 1
            self._next_frame(r["t"], r["p1"], r["p2"], r["prev"])
        u.hook_add(UC_HOOK_CODE, _frame_hook, begin=FRAME_WAIT, end=FRAME_WAIT)

    # 物体 1 つの処理を呼ぶ
    def _call(self, obj: int):
        u = self.u
        routine = struct.unpack(">I", u.mem_read(obj + 4, 4))[0]
        if not (0x400 <= routine < 0x100000 or 0x200000 <= routine < 0x300000):
            return
        sp = STOP + 0xFF00
        u.mem_write(sp, struct.pack(">I", STOP))
        u.reg_write(UC_M68K_REG_SR, 0x2700)
        u.reg_write(UC_M68K_REG_A7, sp)
        u.reg_write(UC_M68K_REG_A6, A6)
        u.reg_write(UC_M68K_REG_A5, obj)
        try:
            u.emu_start(routine, STOP, count=200000)
        except UcError:
            self.faults += 1

    # ゲームの主な流れが毎フレーム進める値（フレームの数、乱数の位置など）を 1 つ進める
    _LONG_COUNTERS = (0x108204, 0x108208, 0x10820C, 0x108220, 0x108224)
    _BYTE_COUNTERS = (0x10B924, 0x10BB0B)

    def _tick(self):
        """主な流れと垂直帰線の割り込みが毎フレーム進める値を 1 つ進める"""
        u = self.u
        for a in self._LONG_COUNTERS:
            v = struct.unpack(">I", u.mem_read(a, 4))[0]
            u.mem_write(a, struct.pack(">I", (v + 1) & 0xFFFFFFFF))
        for a in self._BYTE_COUNTERS:
            v = bytes(u.mem_read(a, 1))[0]
            u.mem_write(a, bytes([(v + 1) & 0xFF]))

    def _call_addr(self, addr: int, a5: int = 0):
        """番地 addr の処理を呼ぶ（a6 = $108000）"""
        u = self.u
        if not (0x400 <= addr < 0x100000 or 0x200000 <= addr < 0x300000):
            return
        sp = STOP + 0xFF00
        u.mem_write(sp, struct.pack(">I", STOP))
        u.reg_write(UC_M68K_REG_SR, 0x2700)
        u.reg_write(UC_M68K_REG_A7, sp)
        u.reg_write(UC_M68K_REG_A6, A6)
        u.reg_write(UC_M68K_REG_A5, a5)
        try:
            u.emu_start(addr, STOP, count=2000000)
        except UcError:
            self.faults += 1

    def game_frame(self):
        """ゲームのロジックの 1 フレーム（主な流れ $00D3E0〜 のうち、ロジックの部分）を実行する。
        乱数の位置などを進め、前の処理（$10B930）→ すべての物体の処理（$002238）→ 後の処理（$10B934）。"""
        self._tick()
        pre = struct.unpack(">I", self.u.mem_read(0x10B930, 4))[0]
        if pre:
            self._call_addr(pre)
        self._call_addr(0x002238)
        post = struct.unpack(">I", self.u.mem_read(0x10B934, 4))[0]
        if post:
            self._call_addr(post)

    def hitbox(self, obj: int) -> Optional[Tuple[int, int, int, int]]:
        """物体（番地 obj）の今の絵の当たり判定の箱 (ylo, yhi, xlo, xhi)。物体の位置からの相対値。なければ None。
        Lua の hitbox() と同じ計算（絵の一覧表 $040000、各絵の直前 8 バイト）。"""
        u = self.u
        fid, = struct.unpack(">H", u.mem_read(obj + 0x08, 2))
        p, = struct.unpack(">I", u.mem_read(0x040000 + fid, 4))
        if p < 8 or p >= 0x300000:
            return None
        f8, f6, f4, f2 = struct.unpack(">hhhh", u.mem_read(p - 8, 8))
        if f2 == 0 and f4 == 0 and f6 == 0 and f8 == 0:
            return None
        y1, y2 = -f2, -f6
        if bytes(u.mem_read(obj + 0x21, 1))[0] >= 0x80:
            x1, x2 = -f8, -f4
        else:
            x1, x2 = f4, f8
        return (min(y1, y2), max(y1, y2), min(x1, x2), max(x1, x2))

    def _record_boxes(self, objs):
        """record_boxes が True のとき、そのフレームの自機と物体の箱を last_boxes に足す"""
        if not self.record_boxes:
            return
        d = {s: self.hitbox(P2_FIELD + s * 0x100) for s, *_ in objs}
        d["me"] = self.hitbox(P2_PLAYER)
        d["coin"] = self.coin()
        d["bombs"] = bytes(self.u.mem_read(0x10D021, 1))[0]
        d["life"] = bytes(self.u.mem_read(0x10D014, 1))[0]
        d["pstate"] = bytes(self.u.mem_read(0x105940, 1))[0]
        self._boxes.append(d)

    def coin(self):
        """2P 側のコイン（枠 31）。(x, y, state, face, type) か、なければ None。
        state 1 = 取れる（斜めに動き壁で跳ね返る）、2 = 運ばれている。face 0 点数 / 1 ボム / 2 星。type 1 = ボムコイン"""
        b = bytes(self.u.mem_read(P2_FIELD + 31 * 0x100, 0x70))
        if not b[0x28]:
            return None
        y, x = struct.unpack(">HH", b[0:4])
        return (x, y, b[0x40], b[0x65], b[0x63])

    def field_objects(self, kinds=None) -> List[Tuple[int, int, int, int, int]]:
        """2P 側のフィールドの物体 [(slot, kind, x, y, hp), ...]（kinds を与えるとその種類だけ）"""
        out = []
        blk = bytes(self.u.mem_read(P2_FIELD, 30 * 0x100))
        for i in range(30):
            o = i * 0x100
            if blk[o + 0x28] and (kinds is None or blk[o + 0x7B] in kinds):
                y, x = struct.unpack(">HH", blk[o:o + 4])
                out.append((i, blk[o + 0x7B], x, y, blk[o + 0x90]))
        return out

    def predict_field(self, ram: bytes, frames: int, kinds=None,
                      p2_input: Optional[Callable[[int], int]] = None,
                      p1_input: Optional[Callable[[int], int]] = None):
        """ゲームのロジックを丸ごと frames フレーム進め、毎フレームの 2P 側のフィールドの物体を返す。

        ザコの編隊（新しく出る編隊を含む）、送られた攻撃、ボス、死神、連爆の爆発、自機の動きと
        ショットがすべて、ゲーム本来の処理で動く。
        p2_input(t) / p1_input(t): t フレーム目（1〜frames）のパッドの入力（ビット 1=上 2=下 4=左 8=右
            16=A 32=B。エージェントの A <bits> と同じ並び）。省略すると何も押さない。
        戻り値: [t=1 の物体の一覧, ...]。各一覧は [(slot, kind, x, y, hp), ...]。
                2P の自機の位置は self.player_pos() で読める（各フレームの後に）。"""
        u = self.u
        if self.p2_or:
            fn0, mask = p2_input, self.p2_or
            p2_input = lambda t: (fn0(t) if fn0 else 0) | mask
        u.mem_write(RAM_BASE, ram)
        prev = {1: ram[0xFD96], 2: ram[0xFD9C]}
        res = []
        ppos = []
        self._boxes = []
        for t in range(1, frames + 1):
            for side, fn, base in ((1, p1_input, 0x10FD94), (2, p2_input, 0x10FD9A)):
                cur = (fn(t) if fn else 0) & 0xFF
                # BIOS の入力の値: +1 前のフレーム, +2 今押している, +3 新しく押した
                u.mem_write(base + 1, bytes([prev[side], cur, cur & ~prev[side] & 0xFF]))
                prev[side] = cur
            self.game_frame()
            res.append(self.field_objects(kinds))
            ppos.append(self.player_pos())
            self._record_boxes(res[-1])
        self.last_player_path = ppos
        self.last_boxes = self._boxes
        return res

    def _next_frame(self, t, p1_input, p2_input, prev):
        """垂直帰線の割り込みの働き: フレームの数（$108204）を 1 増やし、BIOS がパッドの入力を更新する"""
        u = self.u
        v = struct.unpack(">I", u.mem_read(0x108204, 4))[0]
        u.mem_write(0x108204, struct.pack(">I", (v + 1) & 0xFFFFFFFF))
        for side, fn, base in ((1, p1_input, 0x10FD94), (2, p2_input, 0x10FD9A)):
            cur = (fn(t) if fn else 0) & 0xFF
            u.mem_write(base + 1, bytes([prev[side], cur, cur & ~prev[side] & 0xFF]))
            prev[side] = cur

    def predict_run(self, ram: bytes, regs, frames: int, kinds=None,
                    p2_input: Optional[Callable[[int], int]] = None,
                    p1_input: Optional[Callable[[int], int]] = None):
        """MAME の CPU の状態（regs）と RAM から、主な流れをそのまま走らせて frames フレーム先まで進める。

        ゲームの途中で「次のフレームを待つ」処理が呼ばれる場面（連爆やフィーバーの演出など）も、
        ゲームと同じ順番で進む。主な流れが次のフレームを待つループ（$00492A）に来るたびに 1 フレームとする。
        regs: (d0..d7, a0..a6, sp, sr, pc) の 18 個の値（Lua から送られる C の行）。
        戻り値は predict_field と同じ。各フレームの後の 2P の自機の位置は self.last_player_path に入る。
        """
        u = self.u
        if self.p2_or:
            fn0, mask = p2_input, self.p2_or
            p2_input = lambda t: (fn0(t) if fn0 else 0) | mask
        u.mem_write(RAM_BASE, ram)
        d, a, sp, sr, pc = regs[0:8], regs[8:15], regs[15], regs[16], regs[17]
        u.reg_write(UC_M68K_REG_SR, sr | 0x2000)
        u.reg_write(UC_M68K_REG_A7, sp)
        for r, v in zip(_DREGS, d):
            u.reg_write(r, v & 0xFFFFFFFF)
        for r, v in zip(_AREGS, a):
            u.reg_write(r, v & 0xFFFFFFFF)
        self._boxes = []
        self._run = {"t": 0, "first": (pc in (FRAME_WAIT, FRAME_WAIT + 4)), "frames": frames, "kinds": kinds, "out": [], "ppos": [],
                     "p1": p1_input, "p2": p2_input,
                     # 前のフレームの入力は、スナップショットの時点で押していたボタン（BIOS の「今押している」の値）
                     "prev": {1: ram[0xFD96], 2: ram[0xFD9C]}}
        try:
            u.hook_del(self._wait_hook_handle)          # この方式では「次のフレームを待つ」処理も普通に実行する
            u.emu_start(pc, 0xFFFFFFFF, count=self.max_insn_per_frame * max(1, frames))
        except UcError:
            self.faults += 1
        finally:
            def _wait_hook(uc, addr, size, ud):
                self.waits += 1
                uc.emu_stop()
            self._wait_hook_handle = u.hook_add(UC_HOOK_CODE, _wait_hook, begin=0x0048EA, end=0x0048EA)
        r, self._run = self._run, None
        self.last_player_path = r["ppos"]
        self.last_boxes = self._boxes
        return r["out"]

    def player_pos(self) -> Tuple[int, int]:
        """2P の自機の位置 (x, y)"""
        y, x = struct.unpack(">HH", self.u.mem_read(P2_PLAYER, 4))
        return x, y

    def _snapshot(self, kinds=(20, 21, 22, 23)) -> List[Tuple[int, int, int, int]]:
        out = []
        blk = bytes(self.u.mem_read(P2_FIELD, 30 * 0x100))
        for i in BOSS_SLOTS:
            o = i * 0x100
            if blk[o + 0x28] and blk[o + 0x7B] in kinds:
                y, x = struct.unpack(">HH", blk[o:o + 4])
                out.append((i, blk[o + 0x7B], x, y))
        return out

    def predict(self, ram: bytes, frames: int,
                me_path: Optional[Callable[[int], Tuple[int, int]]] = None) -> List[List[Tuple[int, int, int, int]]]:
        """ram（$100000-$10FFFF の 64KB）から frames フレーム先まで進め、毎フレームのボス関係の物体を返す"""
        u = self.u
        u.mem_write(RAM_BASE, ram)
        res = []
        for t in range(1, frames + 1):
            self._tick()
            if me_path:
                x, y = me_path(t - 1)
                u.mem_write(P2_PLAYER, struct.pack(">HH", y & 0xFFFF, x & 0xFFFF))
            for i in BOSS_SLOTS:
                obj = P2_FIELD + i * 0x100
                hdr = bytes(u.mem_read(obj + 0x28, 1))
                if hdr[0] == 0:
                    continue
                kind = bytes(u.mem_read(obj + 0x7B, 1))[0]
                if kind < 20 or kind > 23:
                    continue
                self._call(obj)
            res.append(self._snapshot())
        return res


# 以前の名前でも使えるようにしておく
BossSim = GameSim
