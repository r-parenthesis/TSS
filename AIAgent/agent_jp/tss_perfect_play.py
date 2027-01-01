#!/usr/bin/env python3
"""
Twinkle Star Sprites  編隊のパーフェクトの手順を、実際のゲーム（MAME）で 2P に実行させる

tss_perfect.py で見つけた手順（perfect/tss_perfect_lib.json）を、tss_p2_agent.py から使う。

  - 通常: 2P 側で編隊が始まったら（台本の位置 $10D504 が台本の最初に戻ったら）、その台本・向きの手順があり、
          編隊の速さ（$10D50B）が手順を作ったときと同じなら、手順どおりに動いて撃つ。
          死神・送られた攻撃・ボスなど、編隊以外の危ないものが近くにあるときは、手順をやめて普段の避け方に戻す。
  - デモ（--perfect-demo、Lua の CONFIG.perfect_demo = true）: 練習用 ROM などで、手順のある編隊を順番に
          2P 側へ出して（RAM を書き換えて）、手順を実行する。結果（ゲームがパーフェクトの加点をしたか）を表示する。

手順の種類（ライブラリの "type"）:
  "shoot" : 1 匹のザコを狙って撃つだけ（ShootController。古い探索の結果）
  "seq"   : 撃つ手順の並び（SequenceController。下準備・泡外しなど）
  "act"   : 決めたフレームに決めた位置から撃つ・誘導のために決めた位置へ動く（PlanController。誘導の探索の結果）
  "timed" : 各ショットが「どのザコに・何フレーム目に当たるか」で書いた手順（TimedController）。撃つフレームは
            その場で、ショットが届くまでのフレーム数から決める（起爆するザコを倒す時刻を基準にする）
どの手順も、編隊が始まった局面から 1 フレームずつ数えたフレームで書かれている。
"""
import copy
import json
import struct
import time
from typing import List, Optional, Tuple

import tss_perfect as P

S2 = 0xD000
SCRIPT_PTR = S2 + 0x504     # 台本の今の位置（long）
MARK, MARK_VAL = S2 + 0xFF, 0xA5   # デモで編隊を出したときの目印（$10D0FF。ゲームは使っていない）
BONUS = S2 + 0x22C          # 攻撃の加速の値。パーフェクトで +10
LOGIC = 0xBB0A               # ゲームの処理の回数（word。処理落ちしたフレームでは増えない）
LOGIC_CAP = 59999           # ゲーム内時間の上限（999.98 秒）。ここで止まった後は、フレーム数で数える（PerfectPlayer._logic）
LIFE = S2 + 0x14
LIFE1 = 0xC014              # 1P の体力（ラウンドの終わりの判定に使う）
SPEED = S2 + 0x50B
DOT = 128
import tss_speeds as SPD
import tss_attack_formula as AF
from tss_start_survey import StartSurvey


def attack_level(hits):
    """連爆で送る攻撃のレベル（docs/zako_and_blasts.md。Hit数 2〜5: 1、6〜10: 2、11〜15: 3、16 以上: 4）。体力はレベル + 1"""
    return 1 if hits <= 5 else (2 if hits <= 10 else (3 if hits <= 15 else 4))


class RamShim:
    """コントローラーは sim.u.mem_read / mem_write でメモリを読み書きする。それを MAME から届いた RAM で置き換える"""

    class _U:
        def __init__(self, outer):
            self.o = outer

        def mem_read(self, addr, n):
            a = addr - 0x100000
            if 0 <= a and a + n <= len(self.o.ram):
                return self.o.ram[a:a + n]
            return bytes(n)

        def mem_write(self, addr, data):
            self.o.writes.append((addr, bytes(data)))

    def __init__(self):
        self.ram = bytes(0x10000)
        self.writes: List[Tuple[int, bytes]] = []
        self.u = RamShim._U(self)


class LureController:
    """起爆の後、送られてくる攻撃の狙いを画面の端へそらすための位置（goal）へ動く操作。撃たない。
    leave_at（手順のフレーム）を過ぎたら、次の編隊の待つ位置（wait）へ向かう（次の編隊に間に合わせる）。
    sim.u.mem_read で 2P の自機の位置を読む（実際の対戦では RamShim、先読みではシミュレーター）"""
    TOL = 0x180

    def __init__(self, sim, goal, wait=None, leave_at=None):
        self.sim, self.goal, self.wait, self.leave_at, self.frame = sim, goal, wait, leave_at, 0

    def __call__(self, t):
        self.frame = t
        y, x = struct.unpack(">HH", bytes(self.sim.u.mem_read(0x105900, 4)))
        gx, gy = self.wait if (self.wait is not None and self.leave_at is not None and t >= self.leave_at) else self.goal
        b = 0
        if gx > x + self.TOL:
            b |= 8
        elif gx < x - self.TOL:
            b |= 4
        if gy > y + self.TOL:
            b |= 1
        elif gy < y - self.TOL:
            b |= 2
        return b


class _LureStop(Exception):
    pass


def no_input(sim):
    """先読みの 1P に、何も押さない入力として渡す値（整数を渡せるシミュレーターでは、毎フレーム Python を呼ばないように整数）"""
    return 0 if getattr(sim, "FAST_INPUTS", False) else (lambda _i: 0)


class OneShotController(P.PlanController):
    """1 匹撃ち（ONE_SHOT）の操作。編隊のザコを 1 匹だけショットで倒す。狙うザコを 1 匹決め（体力が少なく、今撃つと
    届くまでのフレーム数から求めた位置が近いもの）、倒れるか消えるまで変えない。その下へ動き、空中のショットが
    そのザコの体力より少ない（最大 2 発）ときだけ撃つ。体力 1 なら空中に 1 発までなので、2 匹目をショットで倒すことはない。
    連鎖の外で消えたザコ（出た数 - 爆発で倒れた数 - 残っている数）が増えたら（done）、もう撃たず、ザコに近づかない向きで
    その場にとどまる。column を与えると、狙うザコを決めずに、その X へ動いてとどまり、今撃つと当たるザコがいれば撃つ
    （斜めに速く入ってくるザコは追いつけないので、通り道で待つ）。
    sim.u.mem_read で読む（実際の対戦では RamShim、先読みではシミュレーター）"""
    AIM_TOL = 0x180

    def __init__(self, sim, column=None, lost0=0):
        super().__init__(sim, [], None, avoid=True)
        self.column, self.lost0, self.done, self.fired, self.target = column, lost0, False, 0, None

    def __call__(self, _t):
        self.frame += 1
        t = self.frame
        rd = self.sim.u.mem_read
        came, chain = rd(0x100000 + S2 + 0x50E, 2)
        blk = rd(0x100000 + P.P2F, 30 * 0x100)
        live = P.mask_slots(P.zako_mask(blk, 0))
        if came - chain - len(live) > self.lost0:
            self.done = True
        py, px = struct.unpack(">HH", rd(0x105900, 4))
        if self.done or not live:
            self.prev_fire = False
            return self._move_bits(t, px, py, px, py)
        zs, aim = {}, {}
        for k in live:
            o = k * 0x100
            zy, zx = struct.unpack_from(">HH", blk, o)
            vx, vy = struct.unpack_from(">hh", blk, o + 0x68)
            zs[k] = (zx, zy, vx, vy, blk[o + 0x90])
            kf = P.TimedController._flight(None, py, zy, vy)
            if kf is not None:
                aim[k] = zx + vx * kf
        fly = lambda: sum(1 for a in P.SHOT_OBJS if rd(a + 0x28, 1)[0])      # 空中のショットの数（撃てるときだけ調べる）
        if self.column is not None:
            bits = self._move_bits(t, px, py, self.column, None)
            hp = [] if self.prev_fire else [zs[k][4] for k, gx in aim.items() if abs(gx - px) <= self.AIM_TOL]
            if hp and fly() < min(2, max(1, max(hp))):
                bits |= 16
                self.fired += 1
            self.prev_fire = bool(bits & 16)
            return bits
        if self.target not in aim:
            self.target = min(aim, key=lambda k: (max(1, zs[k][4]), abs(aim[k] - px))) if aim else None
        if self.target is None:
            zx, zy = min(((z[0], z[1]) for z in zs.values()), key=lambda z: abs(z[0] - px))
            self.prev_fire = False
            return self._move_bits(t, px, py, zx, max(0x5000, zy - 0x1000))
        gx = aim[self.target]
        bits = self._move_bits(t, px, py, gx, None)
        if abs(gx - px) <= self.AIM_TOL and not self.prev_fire and fly() < min(2, max(1, zs[self.target][4])):
            bits |= 16
            self.fired += 1
        self.prev_fire = bool(bits & 16)
        return bits


class SpawnShotController(P.PlanController):
    """出口撃ち（FEVER_SPAWN）の操作。編隊の組のザコは、組の全員が出口（画面の上の外）に重なって作られ、1 匹ずつ経路へ
    出ていく。出ていったザコを出口のすぐ近くで倒すと、その爆風が出口に重なって待っている残りのザコを巻き込む。
    targets = [(撃ち始めるフレーム, 撃つ X, 撃つ数, 撃つ Y or None), ...]（フレームは手順の始まりから + PLAN_LEAD。
    plan_bits と同じ数え方。Y が None なら上下には動かない）。
    順に、撃つ位置へ動き、撃ち始めるフレームから、X がそろっていて空中のショットが 2 発未満なら、撃つ数だけ撃つ
    （LATE フレーム過ぎても撃てなければあきらめる）。全部終わったら（done）、撃たず、ザコに近づかない向きでその場にとどまる。
    killed: 連鎖の外で消えたザコ（出た数 - 爆発で倒れた数 - 残っている数）が増えた（ショットで倒した）。lost0 が None なら
    最初の局面の値を基準にする。次の編隊が始まったら 0 を基準にする。
    sim.u.mem_read で読む（実際の対戦では RamShim、先読みではシミュレーター）"""
    AIM_TOL = 0x180
    LATE = 4

    def __init__(self, sim, targets, frame0=0, lost0=0):
        super().__init__(sim, [], None, frame0=frame0, avoid=True)
        self.targets, self.lost0 = [tuple(g) for g in targets], lost0
        self.k, self.n, self.done, self.killed, self.fired, self.came_last = 0, 0, False, False, 0, 0

    def __call__(self, _t):
        self.frame += 1
        t = self.frame
        rd = self.sim.u.mem_read
        came, chain = rd(0x100000 + S2 + 0x50E, 2)
        alive = len(P.mask_slots(P.zako_mask(rd(0x100000 + P.P2F, 30 * 0x100), 0)))
        if self.lost0 is None:
            self.lost0 = came - chain - alive       # 最初の局面の値を基準にする
        elif came < self.came_last:
            self.lost0 = 0              # 次の編隊が始まった（出た数・爆発で倒れた数が 0 に戻った）
        self.came_last = came
        if came - chain - alive > self.lost0:
            self.killed = True
        py, px = struct.unpack(">HH", rd(0x105900, 4))
        while self.k < len(self.targets):
            tf, _x, hp, _y = self.targets[self.k]
            if self.n >= hp or t > tf + self.LATE + 2 * (hp - 1):
                self.k, self.n = self.k + 1, 0
                continue
            break
        if self.k >= len(self.targets):
            self.done = True
            self.prev_fire = False
            return self._move_bits(t, px, py, px, py)
        tf, gx, hp, gy = self.targets[self.k]
        bits = self._move_bits(t, px, py, gx, gy)
        if (t >= tf and abs(gx - px) <= self.AIM_TOL and not self.prev_fire
                and sum(1 for a in P.SHOT_OBJS if rd(a + 0x28, 1)[0]) < 2):
            bits |= 16
            self.n += 1
            self.fired += 1
        self.prev_fire = bool(bits & 16)
        return bits


class EvadeController(P.PlanController):
    """撃たずに避け続ける操作（中止する前の救済の「撃たずに避ける」）。goal = (X, Y) へ向かい（None ならその場にとどまる）、
    危ない物体に近づく向きは避ける。撃たない。
    連鎖がもう進んでいて、残りのザコは爆風で倒れる（撃つ必要がない）ときに、ザコや攻撃から離れて連鎖の終わりを待つ。
    向きの選び方: 9 通りの向きを LOOK フレーム先まで見て（物体は今の移動量 +$68 / +$6A のまま進むとする）、どの物体にも
    近づきすぎない（編隊ザコは AVOID_R、そのほかは AVOID_ATT より近づかない）向きのうち、goal にいちばん近づくもの。
    どれも近づきすぎるなら、いちばん離れるもの"""
    KINDS = (1, 2, 3, 5, 9, 10, 11, 12, 20, 21, 22, 23)   # 編隊ザコ・死神・送られた攻撃・ボス関係
    AVOID_ATT = 0xA00         # 攻撃などの中心とこれより近づく向きは避ける（10 ドット。攻撃の当たり判定は大きいものがある）
    LOOK = 12

    def __init__(self, sim, goal=None):
        super().__init__(sim, [], [(0, goal[0], goal[1])] if goal else None, avoid=True)
        self.goal = goal

    def __call__(self, _t):
        self.frame += 1
        self.prev_fire = False
        py, px = struct.unpack(">HH", bytes(self.sim.u.mem_read(0x105900, 4)))
        core = getattr(self.sim, "core", None) if P.AVOID_C else None
        if core is not None and hasattr(core, "avoid_pick"):
            gx, gy = self.goal if self.goal else (-1, -1)
            return core.avoid_pick(1, px, py, gx, gy, 0, self.SPEED, self.LOOK, self.AVOID_R, self.AVOID_ATT, self.FIELD,
                                   P.ZAKO_KINDS, self.KINDS)
        gx, gy = self.goal if self.goal else (px, py)
        blk = bytes(self.sim.u.mem_read(0x100000 + P.P2F, 30 * 0x100))
        objs = []
        for i in range(30):
            o = i * 0x100
            k = blk[o + 0x7B]
            if blk[o + 0x28] and k in self.KINDS:
                y, x = struct.unpack(">HH", blk[o:o + 4])
                vx, vy = struct.unpack(">hh", blk[o + 0x68:o + 0x6C]) if k != 5 else (0, 0)
                objs.append((x, y, vx, vy, self.AVOID_R if k in P.ZAKO_KINDS else self.AVOID_ATT))
        sp = self.SPEED
        x0, x1, y0, y1 = self.FIELD
        best = None
        for b in (0, 1, 2, 4, 8, 5, 9, 6, 10):
            vx = (sp if b & 8 else 0) - (sp if b & 4 else 0)
            vy = (sp if b & 1 else 0) - (sp if b & 2 else 0)
            margin = 1 << 30
            for kf in range(1, self.LOOK + 1):
                mx = min(max(px + vx * kf, x0), x1)
                my = min(max(py + vy * kf, y0), y1)
                for ox, oy, ovx, ovy, r in objs:
                    d = max(abs(ox + ovx * kf - mx), abs(oy + ovy * kf - my)) - r
                    if d < margin:
                        margin = d
            mx = min(max(px + vx * self.LOOK, x0), x1)
            my = min(max(py + vy * self.LOOK, y0), y1)
            gd = max(abs(gx - mx), abs(gy - my))
            key = (0, gd, -margin) if margin >= 0 else (1, -margin, gd)
            if best is None or key < best[0]:
                best = (key, b)
        return best[1]


class RobustPlanController(P.PlanController):
    """PlanController と同じだが、撃つフレームを（Python の遅れで）飛ばしてしまっても、2 フレーム以内なら撃つ"""

    def __init__(self, *a, **k):
        super().__init__(*a, **k)
        self.fired = set()

    def __call__(self, _t):
        self.frame += 1
        t = self.frame
        if self.star_at is not None and t == self.star_at:
            self.sim.u.mem_write(0x100000 + S2 + 0x510, b"\x01")
        py, px = struct.unpack(">HH", bytes(self.sim.u.mem_read(0x105900, 4)))
        nxt = next((a for a in self.actions if a[0] >= t), None)
        due = next((a for a in self.actions if a[3] and a[0] <= t <= a[0] + 2 and a[0] not in self.fired), None)
        if nxt is not None and not (self.approach and self.hold is not None and nxt[3] and nxt[0] - t > self.approach):
            gx, gy = nxt[1], nxt[2]
        else:
            gx, gy = P.hold_at(self.hold, t), P.hold_y_at(self.hold, t)
        bits = self._move_bits(t, px, py, gx, gy)
        if due is not None and not self.prev_fire:
            bits |= 16
            self.fired.add(due[0])
        self.prev_fire = bool(bits & 16)
        return bits

    def finished(self, t):
        return all(a[0] < t for a in self.actions if a[3])


class HpAwareShootController(P.ShootController):
    """ShootController と同じだが、目標のザコの残りの体力が、すでに飛んでいる自分のショット（通常のショットは 2 発まで）で
    足りるときは撃たない。
    古い探索の手順（"shoot"。編隊 2 の速さ 10 以上の手順など）は、体力 5 のザコを前提に、目標が倒れるまで 2 フレームおきに
    撃ち続ける。ザコが体力 1 で出てくると、1 発目で目標が倒れて起爆した後も、飛んでいるショットが列の次のザコを倒し、
    パーフェクトにならなかった（2026-12-02〜03 の MAME の試験で、編隊 2 の速さ 10 以上の 16 回中 12 回）"""
    SHOTS = (0x105B00, 0x105C00)     # 2P の通常のショットの物体

    def __call__(self, _t: int) -> int:
        bits = super().__call__(_t)
        if not (bits & 16):
            return bits
        slot = self.target
        if self.by_order:
            if self.target >= len(self.order):
                return bits
            slot = self.order[self.target]
        m = bytes(self.sim.u.mem_read(0x100000 + P.P2F + slot * 0x100, 0x100))
        if not (m[0x28] and m[0x7B] in P.ZAKO_KINDS):
            return bits
        need = m[0x90] + (1 if m[0x7C] == 1 else 0)          # 泡があれば、泡を割る 1 発も要る
        flying = sum(1 for a in self.SHOTS if bytes(self.sim.u.mem_read(a + 0x28, 1))[0])
        if flying >= need:
            bits &= ~16
            self.prev_fire = False
            if self.inputs:
                self.inputs[-1] = bits
        return bits


# --- ショットの時刻をずらす -------------------------------------------------------------------------
# 手順の「これから撃つショット」を一覧にし、選んだショットの時刻を数フレーム前後にずらす。
# 使い道: 中止する前の救済（PerfectPlayer._rescue。かわした分だけ後ろへずらす・少し早める/遅らせる）。
# ほかに、ショットの時刻を変えて連鎖の起こり方を変える処理（ノーマルアタックの巻き込みを避けるなど）からも使える。
#   "act"  （RobustPlanController / PlanController）: actions の撃つ行動 (フレーム, X, Y, True) のフレーム。
#           その位置へ向かうのも、ずらした時刻に合わせて動く
#   "timed"（TimedController）: shots の当たるフレーム h（撃つフレームは、ショットが届くまでのフレーム数からその場で決まる）
#   "shoot" / "seq": ずらせない（plan_shots は空の一覧を返す）
def plan_shots(ctl, t):
    """ctl がこれから撃つショット [(番号, フレーム)]（フレームの順）。番号は shift_shots に渡す。
    フレームは act なら撃つフレーム、timed なら当たるフレーム。t より前に撃つはずだったもの（撃ち済み）は含めない"""
    if isinstance(ctl, P.TimedController):
        return sorted(((i, s_["h"]) for i, s_ in enumerate(ctl.shots) if i not in ctl.done and s_["h"] + ctl.LATE >= t),
                      key=lambda x: x[1])
    if isinstance(ctl, P.PlanController):
        fired = getattr(ctl, "fired", set())
        return [(i, a[0]) for i, a in enumerate(ctl.actions) if a[3] and a[0] >= t and a[0] not in fired]
    return []


def shift_shots(ctl, ids, delta, t=None):
    """ctl（の写し）の、plan_shots の番号 ids のショットを delta フレームずらす（正なら遅く）。ctl を書き換える。
    ずらせたら True。ずらした先が t 以前になる・撃ち済みの印と重なるなら、何もせず False"""
    ids = set(ids)
    if not ids or not delta:
        return False
    if isinstance(ctl, P.TimedController):
        if t is not None and any(ctl.shots[i]["h"] + delta <= t for i in ids):
            return False
        for i in ids:
            ctl.shots[i] = dict(ctl.shots[i], h=ctl.shots[i]["h"] + delta)
        return True
    if isinstance(ctl, P.PlanController):
        fired = getattr(ctl, "fired", set())
        new = []
        for i, a in enumerate(ctl.actions):
            if i in ids:
                f = a[0] + delta
                if (t is not None and f <= t) or f in fired:
                    return False
                a = (f,) + tuple(a[1:])
            new.append(a)
        # 番号（並びの位置）が変わらないよう、並べ替えずに入れ替える（PlanController は次の行動を「フレームが t 以上の
        # 最初のもの」で選ぶので、並びの順とフレームの順が食い違わないよう、食い違うずらし方は使わない）
        if any(new[j][0] > new[j + 1][0] for j in range(len(new) - 1)):
            return False
        ctl.actions = new
        return True
    return False


def entry_shot_targets(entry, char=None):
    """そのキャラクターで使う shot_targets。ザコの出る順（同じフレームに近く出るザコの番号）はキャラクターで変わることがあり、
    キャラクター 3 で調べた shot_targets と違うキャラクターの分は "shot_targets_by_char"（tss_shot_targets.py chars）にある"""
    by = entry.get("shot_targets_by_char")
    if by and char is not None:
        tg = by.get(str(PerfectPlayer.CHAR_ALIAS.get(char, char)))
        if tg is not None:
            return tg
    return entry.get("shot_targets")


def shot_char(pp):
    """ショットの撃ち込み先（entry_shot_targets）に使うキャラクター。体力がそろう編隊とフィーバー中は、キャラクター 3 の
    shot_targets を使う（None）。shot_targets_by_char は通常の編隊の始まりで作ったもので、ザコの出る順の違うこれらの編隊では
    合わず、ずらさない開始で失敗する手順が多かった（2026-12-11）。オーブ入りの編隊も同じ（cur_orb。オーブになったザコには
    ショットが効かないので撃ち込み先がずれ、シミュレーターで 318 通りが失敗していた。キャラクター 3 の shot_targets なら
    そのうち 304 通りが成功。2026-12-11）。pp: PerfectPlayer（または同じ属性を持つもの）"""
    if getattr(pp, "cur_even", False) or getattr(pp, "cur_fever", False) or getattr(pp, "cur_orb", False):
        return None
    return getattr(pp, "agent_char", None)


def shift_shot_targets(entry, ctl, t, used, ids, delta, char=None):
    """shot_targets（_filter_fire が使う、各ショットの撃ち込み先と、撃つ前の体力）の時刻も、ずらしたショットに合わせて
    ずらした手順の写しを返す。まだ使っていない shot_targets と、これから撃つショット（plan_shots）をフレームの順に
    1 対 1 で対応させる（数が違えば、少ないほうに合わせて前から）。char: キャラクター（entry_shot_targets）"""
    tg = entry_shot_targets(entry, char)
    if not tg:
        return entry
    shots = [i for i, _f in plan_shots(ctl, t)]
    rest = sorted((j for j in range(len(tg)) if j not in used), key=lambda j: tg[j][0])
    e = dict(entry)
    tg2 = [list(x) for x in tg]
    for i, j in zip(shots, rest):
        if i in ids:
            tg2[j][0] += delta
    e["shot_targets"] = tg2
    e.pop("shot_targets_by_char", None)          # ずらした写しは、このキャラクターの分だけを持つ
    return e


def _hold(h):
    return [tuple(w) for w in h] if isinstance(h, list) else h


def make_controller(entry, sim, demo=False, robust=False):
    """ライブラリの 1 つの手順から、コントローラー（t -> 入力のビット）を作る。
    星コインを取ったことにする書き込み（star）は demo のときだけ行う（通常の対戦では使えない）"""
    typ = entry["type"]
    star_at = entry.get("star_at") if demo else None
    if typ == "shoot":
        cls = HpAwareShootController if robust else P.ShootController
        return cls(sim, entry["target"], entry["start"], entry["tol"], by_order=True, star_at=star_at)
    if typ == "seq":
        return P.SequenceController(sim, [tuple(s) for s in entry["steps"]], entry["tol"], _hold(entry["hold"]),
                                    star_at, lead=entry.get("lead", False))
    if typ == "act":
        cls = RobustPlanController if robust else P.PlanController
        return cls(sim, [tuple(a) for a in entry["actions"]], _hold(entry["hold"]), star_at,
                   avoid=entry.get("avoid", False), approach=entry.get("approach"), ytol=entry.get("ytol"))
    if typ == "timed":
        return P.TimedController(sim, entry["shots"], [tuple(w) for w in entry.get("steer", [])], _hold(entry["hold"]),
                                 star_at, avoid=entry.get("avoid", True))
    raise ValueError(typ)



MIRROR_SUM = 0x16800     # 左向きと右向きの編隊は、2P のフィールドの中央 X = $B400 を軸に（ほぼ）左右対称（x0 + x1 = $16800）


def _mx(x):
    return None if x is None else MIRROR_SUM - x


def _mhold(h):
    if h is None:
        return None
    if isinstance(h, int):
        return _mx(h)
    return [[w[0], _mx(w[1])] + list(w[2:]) for w in h]


def mirror_entry(entry):
    """手順を左右反転する（もう一方の向きの同じ編隊用）。ザコの出る順は左右で同じ。
    丸めの違いで左右が完全には対称でないことがあるので、使う前にシミュレーターで確かめること"""
    e = json.loads(json.dumps(entry))
    e["px"] = _mx(e.get("px", 0xB400))
    typ = e["type"]
    if typ == "seq":
        e["hold"] = _mhold(e["hold"])
    elif typ == "act":
        e["actions"] = [[a[0], _mx(a[1]), a[2], a[3]] for a in e["actions"]]
        e["hold"] = _mhold(e["hold"])
    elif typ == "timed":
        for s_ in e["shots"]:
            s_["dx"] = -s_["dx"]
        e["steer"] = [[w[0], _mx(w[1])] + list(w[2:]) for w in e.get("steer", [])]
        e["hold"] = _mhold(e["hold"])
    e["note"] = "左右反転: " + e.get("note", "")
    e["mirrored"] = True
    return e

def load_library(path, style=None):
    """style: "standard" なら、上級者向けの手順（style = "early"。早く起爆するが、やや危険）を後回しにする。
    "early" なら先に使う。None ならライブラリの並びのまま"""
    with open(path, encoding="utf-8") as f:
        lib = json.load(f)
    if style in ("standard", "early"):
        for k, plans in lib["plans"].items():
            plans.sort(key=lambda e: (e.get("style") == "early") == (style == "standard"))
    return lib


def plan_bits(c, tt):
    """エージェントが時刻 tt（手順の始まりからのフレーム）の局面で返す手順の入力と、そのコントローラーのフレーム u。
    返した入力は、ゲームでは次の処理（tt + 1 フレーム目）から効く。シミュレーターで手順を作り・確かめたときは、
    コントローラーの u フレーム目の入力が u フレーム目に効くので、u = tt + 1（PLAN_LEAD = 1）でそろう。
    PLAN_LEAD = 0 は 2026-12-04 までの動き（手順が実際より 1 フレーム以上遅れて進む）"""
    u = tt + PerfectPlayer.PLAN_LEAD
    if u <= 0:
        return 0, u
    c.frame = u - 1
    return c(u), u


class PerfectPlayer:
    """tss_p2_agent.Agent に組み込む。毎フレーム step(state) を呼ぶと、手順を実行中なら入力のビットを、
    そうでなければ None を返す（None のときは普段の decide を使う）。pop_writes() は MAME に書き込ませる内容（デモ用）"""

    # 手順の入力を何フレーム先の分で返すか（plan_bits。tss_p2_agent.py の --plan-lead）。2026-12-04 に 0 → 1
    PLAN_LEAD = 1
    DANGER_KINDS = (5, 9, 10, 11, 12, 20, 21, 22, 23)    # 死神・送られた攻撃・ボス関係
    DANGER_DIST = 40 * DOT     # これより近くに来たら手順をやめる
    GAP = 90                   # デモ: 次の編隊を出すまでの間（フレーム）
    MAX_T = 1000
    # 次の編隊の待機位置へ先に動く（tss_formation_seq の予測を使う。通常の対戦だけ）
    PREP = False               # 待機位置（手順の始まりの自機の位置 px, py）へ先に動く
    PREP_MIN_P = 0.5           # 次の編隊の予測の確率がこれ以上のときだけ動く
    DECOY = False              # 相手の連鎖が続いている間は、待機位置から離れた「おとり」の位置にいる
    DECOY_DX = 48 * DOT        # おとりの位置: 待機位置から横にこれだけ離す（戻るのに 24 フレームほど）
    DECOY_HOLD = 30            # 相手の連鎖（爆発で倒れた数 $C50F）が増えてから、これだけのフレームは連鎖が続いているとみなす
    FIELD_X2 = (0x9800, 0xD000)   # 2P の自機が動ける横の範囲（tss_p2_agent.FIELD_X）

    # 練習 MOD の練習メニュー（C+D）: ZAKO を「BLOK」にすると、ゲームの編隊の処理を動かしたまま、選んだ編隊（本物の台本）を出せる。
    # その画面の設定（RAM $100000 からのオフセット。P ROM $02B7BC〜）。C を押すと、待っている側（$x50A = 4）に
    # 台本の番号・速さ・向き（・オーブ）を入れて出す
    ZAKO_MODE = 0xBA40         # 0 AUTO（ふだん）/ 1 ZAKO（ZAKO TEST MODE。ザコの組だけ。編隊の処理は止まる）/ 2 BLOK
    BK_SCRIPT, BK_SPEED, BK_LR, BK_ORB = 0xBA16, 0xBA17, 0xBA18, 0xBA19
    BK_HPSAME = 0xBA1D         # 改造したトレーナー ROM の HP-SAME（1 で体力がそろう編隊として出す。元の ROM では使われない）
    BK_NOFEVER = 0xBA1E        # 改造したトレーナー ROM の NOFEVER（1 でオーブを倒してもフィーバーがすぐ終わる。ログに出すだけ）

    def __init__(self, lib, demo=False, any_speed=False, keys=None, log=print, menu=False):
        self.lib, self.demo, self.any_speed, self.log = lib, demo, any_speed, log
        self.seq = None          # tss_formation_seq.SeqTracker（tss_p2_agent.py が入れる。次の編隊の予測）
        self.prep_cache = None   # (出た編隊の数, フィーバー) -> 予測
        self.prep_last = None    # 前のフレームの待機の目標（表示の切り替え用）
        self.opp_chain = (None, -999)   # 相手（1P）の連鎖の数と、最後に増えたフレーム
        self.prep_stats = []     # 手順を始めたときの、待機位置からの距離（ドット）
        self.prep_why = None     # prep_goal が待つ位置を返さなかった理由（tss_start_survey の分類 noprep:…）
        self.survey = StartSurvey(log=log)   # 編隊が出たときの自機の位置の調べ（tss_start_survey.py）
        self.started_n = 0       # 始まった編隊の数（self.seq.spawns[1] の数で数える）
        self.prev_st = None      # 前のフレームの 2P の編隊の状態 $10D50A
        self.prev_orb = (0, 0)   # 前のフレームの 2P のオーブの準備 $10D240 と残り $10D241
        self.agent_char = None   # 2P のキャラクター（$10D007）
        self.det_extra = 0       # 起爆の締め切り（DET_DEADLINE）: 救済でショットを遅らせた分だけ締め切りも遅らせる
        self.det_last, self.det_next = 0, 0   # フィーバー中: 残りのショットの分の締め切り / 次に先読みするフレーム
        self.det_why = None
        self.det_stats = {"aborted": 0, "collapsed": 0, "collapse_checked": 0, "collapse_delayed": 0}
        self.collapse_at = None  # かわした後、手順が崩れていないかをまだ確かめていない（戻った時刻）
        self.collapse_i = self.collapse_to = 0   # 次に試すショットの遅らせ方（COLLAPSE_DELAYS の番号）/ 時間切れでやり直した回数
        self.os_stats = {"checked": 0, "switched": 0, "kept": 0, "sims": 0, "bridge_checked": 0, "bridged": 0, "spawned": 0,
                         "next_checked": 0, "next_spawned": 0}
        self.xs, self.xs_job, self.xs_ctx, self.xs_ctx0, self.xs_tried = None, None, None, None, False
        # かわしてから手順に戻る（--dodge。tss_dodge.py）
        self.dodge_table = None  # tss_dodge.DodgeTable（手順ごとの、かわしてよい時刻と方向）
        self.evaluator = None    # (局面, [入力の並び]) -> 先読みの結果（tss_p2_agent.Agent.evaluate_plans。--rom のとき）
        self.plan_sim = None     # 手順の続きを先読みするシミュレーター（tss_p2_agent.GAME_SIM）
        # (sim, predict_run の戻り値) -> 自機と物体の箱のすき間の最小（tss_p2_agent.path_min_gap）と、その物体の種類
        self.path_gap = None
        self.gap_kinds = None
        # [押す方向, かわし終わるフレーム, 手順に戻るフレーム（かわし終わった後、その場で待つ）, これまでに待ったフレーム数]
        self.dodging = None
        self.verified_wait = 0   # _verify_dodges が選んだかわし方の、かわした後に待つフレーム数
        self.return_stats = {"checked": 0, "wait": 0, "unsafe": 0}
        self.n_dodges = 0
        self.safe_until = -1     # このフレームまでは「手順を続けても当たらない」と分かっている
        self.dodge_log = None
        self.dodge_stats = {"continue": 0, "dodge": 0, "none": 0, "eval_cut": 0, "carried": 0}
        self.dodge_carry = None      # (キー, t, [(方向, k), ...]): 前のフレームで時間の上限のため評価しなかった、かわし方の候補
        self.rescue_stats = {"tried": 0, "rescued": 0, "evade": 0, "dodge_checked": 0, "dodge_kept": 0,
                             "out_of_time": 0, "carried": 0}
        self.frame_deadline = None   # このフレームの返事の締め切り（time.time()。FRAME_BUDGET が None なら無し）
        self.soft_deadline = None    # このフレームの目安の締め切り（FRAME_SOFT。後回しにできる計算に使う）
        self.soft_on = False         # True の間は、_time_left が目安の締め切りまでの時間を返す
        self.rescue_resume = {}      # 時間切れで救済の候補を調べ切れなかったとき: only_dodges -> (キー, 最後に調べた t, 候補の番号, 使った時間)
        self.aim_stats = {"checked": 0, "danger": 0, "shift": 0, "no_shift": 0, "cancelled": 0, "deferred": 0,
                          "prefiltered": 0}
        # 式のふるいの見比べ（AIM_PRE_DRY のとき）: (式の見込みの区分, 先読みで AIM_SAFE より近づいたか) -> 回数。
        # 時間（秒）の合計も数える（"formula_s": 式, "sim_s": 先読み）
        self.aim_pre_stats = {"formula_s": 0.0, "sim_s": 0.0, "n_formula": 0, "n_sim": 0}
        self.move_stats = {"checked": 0, "stopped": 0}
        self.move_check_next = -1
        self.death_arrival = None  # tss_p2_agent.death_arrival（死神の到達の予測）
        self.death_skips = self.death_checks = self.death_aborts = 0
        self.side_picks = 0      # 自機の側に合わせて、主な手順の代わりに選んだ手順の数（side_pick）
        self.slow_picks = 0      # そのうち、接触直後の成功数（chars_side_slow）で選んだ数
        self.boss_skips = self.boss_checks = 0
        try:
            from tss_plan_paths import PlanPaths
            self.plan_paths = PlanPaths()
        except Exception:
            self.plan_paths = None
        self.agent = None        # tss_p2_agent.Agent（送られた攻撃の出現・飛び出しの記録 att_track を使う）
        self.aim_checked, self.pre_dodge = set(), None
        # menu: 練習メニューの ZAKO を BLOK にした画面で C を押したら、選んだ編隊（台本の番号・速さ・向き）を、手順を作ったときと
        # 同じ始まり（自機の位置など）で 2P 側へ出し直して、手順を実演する
        self.menu = menu
        self.menu_restore = False
        if menu:
            self.demo = True
        self.ptrs = lib["script_ptrs"]
        self.shim = RamShim()
        self.active = None         # (key, entry, controller, 始まりのフレーム, bonus0, life0)
        self.prev_ptr = None
        self.keys = keys or [k for k in lib["plans"]]
        self.demo_i = 0
        self.demo_wait = 300       # デモ: ラウンドが始まってから最初の編隊を出すまで
        self.pending_start = None
        self.results = {}          # key -> [成功数, 試した数]
        self.fails = {}            # key -> 失敗した回数（デモで次に使う手順を変える）
        self.award = None          # デモ: 編隊が終わった後、ゲームの加点を待っている (フレーム, 加点前, 条件を満たしたか)

    def pop_writes(self):
        w = self.shim.writes
        self.shim.writes = []
        return w

    def key_of(self, sc, d, speed):
        """ライブラリのキー: 手順を作ったときの速さ（lib["speed"]）なら「編隊/向き」、ほかの速さなら「編隊/向き@速さ」"""
        return f"{sc}/{d}" if speed == self.lib["speed"] else f"{sc}/{d}@{speed}"

    @staticmethod
    def parse_key(key, base_speed):
        k, _, sp = key.partition("@")
        sc, d = map(int, k.split("/"))
        return sc, d, (int(sp) if sp else base_speed)

    # --- デモ: 編隊を出す（tss_perfect.Env.start_script と同じ書き込み） --------------------------------
    def _inject(self, key, entry, even=None, orb=None, ship=None):
        sc, d, speed = self.parse_key(key, self.lib["speed"])
        w = self.shim.u.mem_write
        for i in range(32):
            w(0x103400 + i * 0x100 + 0x28, b"\0")
        for g in range(4):
            w(0x10DD00 + g * 0x20, b"\0")
        w(0x10D00C, b"\0")                       # 組の数（P ROM $02B224 で +1、ザコを消す処理 $029BD4 で −1）。ザコを直接消すので 0 に戻す（残ると、編隊が終わっても待ち（$x50A = 4）にならない）
        for i in range(4):
            w(0x105B00 + i * 0x100 + 0x28, b"\0")
        # 2P の連爆を終わらせる（Hit数 $10D8F1、ボスアタックの回数 $10D8F3、爆風のリスト $10D940〜 とその写し $10D900〜、
        # 物体ごとの当たった印 $10D980〜）。練習メニューでは前の編隊の連爆が続いたまま次の編隊を出すことがあり、
        # 爆風を消しても連爆が残ると、新しい爆風が前の連爆の続きになって、手順を作ったときと結果が変わる（2026-12-05: 29/0@17）
        w(0x10D8F1, b"\0")
        w(0x10D8F3, b"\0")
        w(0x10D900, bytes(0xF4))
        # 実機と同じ開始（tss_perfect.NATURAL_START）: 最初の待ちが 0 の台本は「読み込む前の局面」として書き込み、
        # 1 組目はゲームに出させる
        pos, wait8, counter, f512 = P.script_start(self.lib["script_waits"][sc], self.ptrs[sc], speed,
                                                 even=self.DEMO_EVEN if even is None else even)
        w(0x10D502, struct.pack(">H", wait8))
        w(0x10D504, struct.pack(">I", pos))
        w(0x10D500, struct.pack(">H", counter))
        for a in (0x50D, 0x50E, 0x50F, 0x510, 0x512, 0x240, 0x220):
            w(0x10D000 + a, b"\0")
        w(0x10D512, bytes([f512]))
        if orb is not None:                     # オーブ入り: 印の付いたザコの orb + 1 匹目がオーブになる
            w(0x10D240, b"\1")
            w(0x10D241, bytes([orb]))
        if self.DEMO_FEVER:                     # デモ: フィーバー中にする（泡の印のザコが普通のザコになる。タイマーは 1 フレームに 1 減る）
            w(0x10D251, b"\1")
            w(0x10D252, struct.pack(">H", 0x300))
        w(0x10D509, bytes([sc]))
        w(0x10D50A, b"\0")
        w(0x10D50C, bytes([d]))
        w(0x10D50B, bytes([speed]))
        px, py = ship if ship is not None else (entry.get("px", 0xB400), entry.get("py", 0x5800))
        w(0x105902, struct.pack(">H", px))
        w(0x105900, struct.pack(">H", py))
        w(0x10D088, b"\0\0")                    # 溜めゲージと溜め撃ちの最中を消す（押しっぱなしの名残りで溜め撃ちが出ないように）
        w(0x10D084, b"\0")
        w(0x105978, b"\0")                       # 自機の「遅くなっている」（前の被弾の名残り）を消す
        if self.DEMO_SLOW is not None:          # デモ: 自機を接触直後（移動とショットが遅い間）にする
            w(0x105978, b"\1")
            w(0x105976, struct.pack(">H", self.DEMO_SLOW))
        w(0x100000 + MARK, bytes([MARK_VAL]))   # 目印: 書き込みが行われたことを、届いた RAM で確かめる

    # 手順の時刻を、画面のフレームではなく、ゲームの処理の回数（$10BB0A。処理落ちしたフレームでは増えない）で数える。
    # 手順はシミュレーターの中で、ゲームの処理の 1 回を 1 フレームとして作り、確かめてある。画面のフレームで数えると、
    # 処理落ちの分だけ手順が先へ進み、ザコの動きと合わなくなる（2026-12-02 のテストプレイ: 編隊 30 で 200 フレームの間に 60 回の処理落ち）
    LOGIC_TIME = True

    # 起爆の後、ザコの誘導が要らなければ（先読みで、撃たずにその位置へ動いてもパーフェクトのままで、被弾もしないと分かれば）、
    # 送られてくる攻撃の狙いを画面の端へそらす位置へ動く。攻撃は、出たときの自機の位置を狙うので、待つ位置から狙いを外せる。
    # 調べる位置は順に: 画面の下の内側（2P のフィールドの左下）、画面の上の外側（右上）
    # 既定では使わない（--lure-after-trigger で使う）
    LURE = False
    LURE_GOALS = (("bottom-inner", 0x9C00, 0x5400), ("top-outer", 0xCC00, 0x9C00))   # 次の編隊が分からないとき
    # 次の編隊の待つ位置が分かるとき: この中から、待つ位置から遠い順に確かめる（内側 = 2P のフィールドの左、外側 = 右）
    LURE_CANDS = (("bottom-inner", 0x9C00, 0x5400), ("bottom-center", 0xB400, 0x5400), ("bottom-outer", 0xCC00, 0x5400),
                  ("top-inner", 0x9C00, 0x9C00), ("top-center", 0xB400, 0x9C00), ("top-outer", 0xCC00, 0x9C00))
    LURE_NEXT_GAP = 21         # 編隊が終わってから次の編隊が始まるまでのフレーム数（ふつう 21〜23）
    LURE_MIN_STAY = 16         # 移動先にとどまれるフレーム数がこれより短い候補は使わない
    LURE_MIN_AWAY = 24 * DOT   # 次の待つ位置からこれより近い候補は使わない（狙いをそらせない）

    def _next_wait(self, s):
        """次の編隊の手順の待つ位置 (x, y, キー)。分からなければ None（prep_goal と同じ予測）"""
        ram = s.ram
        if self.seq is None or ram is None:
            return None
        try:
            fever = ram[S2 + 0x251] != 0
            sp2 = self.seq.spawns[1]
            if len(sp2) > self.started_n:
                cands, d, speed = [(sp2[-1].script, 1.0)], sp2[-1].dir, ram[SPEED]
            else:
                pred = self.seq.predict(1, fever)
                cands, d, speed = pred.get("cands") or [], pred.get("dir"), self.next_speed(ram)
            for sc, pr in cands:
                if pr < self.LURE_NEXT_MIN_P:
                    break
                for sp in (speed, speed - 1, speed + 1, speed - 2, speed + 2):
                    ev_, orb_ = self.next_even(ram, sc, len(sp2) > self.started_n), self.orb_k(sc, (ram[S2 + 0x240], ram[S2 + 0x241]))
                    fev_ = self.fever_formation(ram, sc, sp)
                    key, entry = self.lookup(sc, d, sp, ev_, orb_, fev_)
                    if entry is not None:
                        gx, gy = self.wait_pos(entry, ev_, fev_, orb_)
                        if self.parse_key(key, self.lib["speed"])[0] in self.SIDE_RULE:
                            gx = self._side_x(d, gx)
                        return gx, gy, key
        except Exception:
            return None
        return None
    LURE_CHECK_MAX = 300       # 先読みで、編隊が終わるまで進める最大のフレーム数
    LURE_RETRY = 6             # 確かめ直す間隔（フレーム）
    LURE_TRIES = 4             # 1 つの編隊で確かめる回数の上限
    LURE_NEXT = True           # 次の編隊の待つ位置との兼ね合いで移動先を選ぶ（False: いつも左下 → 右上の順）
    LURE_WAIT_MAX = 150        # 端へ動いた編隊が終わった後、次の待つ位置へ向かい続ける最大のフレーム数
    # 次の編隊の待つ位置を使うのは、次の編隊がもう選ばれているか、予測の確率がこれ以上のときだけ
    # （MAME の試験で、起爆の後の時点の予測（確率 0.5 以上）は、9 回中 3 回しか当たらなかった）
    LURE_NEXT_MIN_P = 0.95

    def _lure_sim(self, s, t, ctl):
        """撃たずに ctl の操作で動いたときの先読み。(編隊が終わったフレーム（先読みの番号）or None, 被弾したか, (出た数, 爆発の数))"""
        sim = self.plan_sim
        rd = sim.u.mem_read
        life0 = s.ram[LIFE]
        st = {"over": None, "hurt": False, "i": None}

        # 先読みの i フレーム目（1 から）の前の局面は、エージェントの時刻 t + i - 1 の局面。エージェントがその時刻に返す入力は、
        # ゲームでは次の処理（= 先読みの i フレーム目）から効くので、i フレーム目には時刻 t + i - 1 の入力を与える
        # （2026-12-03: 以前は t + i の入力を与えていて、自機が実際より 1 フレーム先に動く予測になっていた）
        def inp(i):
            if rd(0x100000 + LIFE, 1)[0] < life0:
                st["hurt"] = True
                raise _LureStop()
            if rd(0x100000 + S2 + 0x50A, 1)[0] != 0 and not P.zako_mask(rd(0x100000 + P.P2F, 30 * 0x100), 0):
                st["over"], st["i"] = tuple(rd(0x100000 + S2 + 0x50E, 2)), i - 1
                raise _LureStop()
            return ctl(t + i - 1)
        try:
            P.run_quiet(sim, s.ram, s.regs, self.LURE_CHECK_MAX, inp)
        except _LureStop:
            pass
        return st["i"], st["hurt"], st["over"]

    def _lure_try(self, s, key, t):
        """今から撃たずに端の位置へ動いても、パーフェクトのままで被弾しないか。よければ (名前, (x, y), 次の待つ位置 or None, 離れる時刻)。
        次の編隊の待つ位置が分かれば、待つ位置から遠い候補から順に確かめ、次の編隊に間に合う時刻に待つ位置へ向かう
        （_lure_job を 1 回で最後まで進める）"""
        self.lure_ctx = (s, t)
        job = self._lure_job(key)
        try:
            while True:
                next(job)
        except StopIteration as e:
            return e.value

    # 先読み 1 回ごとに区切る確認（端へ動く動き・1 匹撃ち・連爆つなぎ・出口撃ち）は、1 回に数 ms かかる。目安の時間（FRAME_SOFT）の
    # 直前に次の 1 回を始めると、返事が 1 フレーム（16.7 ms）に間に合わなくなるので、このフレームでいちばん長かった 1 回の
    # JOB_MARGIN 倍が残りの時間に収まらなければ、続きは次のフレームに回す（2026-12-26。以前は、目安の時間を過ぎるまで始めていた）
    JOB_MARGIN = 1.2

    def _run_job(self, job, what):
        """先読み 1 回ごとに yield する job を、目安の時間（FRAME_SOFT）に収まる見込みの間だけ進める（先読みは少なくとも 1 回）。
        (結果, 終わったか)。what: 失敗したときにログに出す名前"""
        longest = 0.0
        try:
            while True:
                t0 = time.perf_counter()
                next(job)
                longest = max(longest, time.perf_counter() - t0)
                if self._soft_left() <= longest * self.JOB_MARGIN:
                    return None, False
        except StopIteration as e:
            return e.value, True
        except Exception as e:
            self.log(f"[perfect] {what} check failed ({e})")
            return None, True

    def _lure_job(self, key):
        """_lure_try の中身（generator）。先読み 1 回ごとに yield する。局面と時刻は、そのつど self.lure_ctx の (s, t) を使う
        （複数のフレームに分けて進めるとき、そのフレームの局面から先読みする）"""
        ok = lambda r: r[0] is not None and not r[1] and r[2][0] > 0 and r[2][1] + 1 == r[2][0]
        s, t = self.lure_ctx
        nw = self._next_wait(s) if self.LURE_NEXT else None
        if nw is not None:
            g = yield from self._lure_try_next(nw, ok)
            if g is not None:
                return g
        # 次の編隊の待つ位置が分からないか、それに合う候補がない: 決まった順（左下 → 右上）
        for name, gx, gy in self.LURE_GOALS:
            s, t = self.lure_ctx
            r = self._lure_sim(s, t, LureController(self.plan_sim, (gx, gy)))
            if ok(r):
                return name, (gx, gy), None, None
            yield
        return None

    def _lure_try_next(self, nw, ok):
        """次の編隊の待つ位置 nw = (x, y, キー) から遠い候補から順に確かめる（generator。先読み 1 回ごとに yield）。
        よければ _lure_try と同じ形、なければ None"""
        wx, wy, nkey = nw
        s, t = self.lure_ctx
        v = max(1, self.cur_speed(s.ram))
        cheb = lambda ax, ay, bx, by: max(abs(ax - bx), abs(ay - by))
        cands = sorted(self.LURE_CANDS, key=lambda c: -cheb(c[1], c[2], wx, wy))
        for name, gx, gy in cands:
            away = cheb(gx, gy, wx, wy)
            if away < self.LURE_MIN_AWAY:
                break
            # まず、移動先にとどまったまま、編隊が終わるまで先読みする
            s, t = self.lure_ctx
            r = self._lure_sim(s, t, LureController(self.plan_sim, (gx, gy)))
            yield
            if not ok(r):
                continue
            arrive = -(-cheb(s.x, s.y, gx, gy) // v)            # 移動先に着くまで
            back = -(-away // v)                                 # 移動先から次の待つ位置まで
            leave = t + r[0] + self.LURE_NEXT_GAP - back          # 次の編隊が始まるまでに待つ位置へ着く、いちばん遅い時刻
            if leave - (t + arrive) < self.LURE_MIN_STAY:
                continue                                          # とどまれる時間が短い（そらす効果が小さい）
            if leave < t + r[0]:
                # 編隊が終わる前に離れる: その動きでも、パーフェクトのままで被弾しないか確かめる
                s, t = self.lure_ctx
                r2 = self._lure_sim(s, t, LureController(self.plan_sim, (gx, gy), (wx, wy), leave))
                yield
                if not ok(r2):
                    continue
            return name, (gx, gy), (wx, wy, nkey), leave
        return None

    def _logic(self, ram, frame):
        """ゲームの処理の回数（$10BB0A）。上限（LOGIC_CAP。999.98 秒）で止まった後は、止まったときからのフレーム数を足す
        （以前は上限で手順の時刻が進まなくなり、手順が止まった）。
        Lua が数えた回数（State.ticks。上限で止まらない）が届いていれば、それを使う（step が cur_ticks に入れる）"""
        if getattr(self, "cur_ticks", None) is not None:
            return self.cur_ticks & 0xFFFF
        lc = struct.unpack(">H", ram[LOGIC:LOGIC + 2])[0]
        if lc != LOGIC_CAP:
            self.cap_frame = None
            return lc
        if getattr(self, "cap_frame", None) is None:
            self.cap_frame = frame
        return (lc + frame - self.cap_frame) & 0xFFFF

    def _start(self, key, entry, frame, ram, now=None, orb=None):
        ctl = self.make_ctl(entry, self.shim)
        self.active = [key, entry, ctl, frame, ram[BONUS], ram[LIFE]]
        # この局面が手順の何フレーム目か（now - frame。0 か 1）から、手順の 0 フレーム目のゲームの処理の回数を求める
        lc = self._logic(ram, now if now is not None else frame)
        self.lc0 = (lc - ((now - frame) if now is not None else 0)) & 0xFFFF
        self.prev_t, self.prev_bits = None, None
        self.last_lives = (ram[LIFE1], ram[LIFE])
        self.lure, self.lure_next, self.lure_tries = None, 0, 0
        self.lure_job, self.lure_ctx = None, None
        self.oneshot, self.os_next, self.os_tries, self.os_job, self.os_ctx = None, 0, 0, None, None
        self.br_tries, self.os_mode, self.os_lost0 = 0, None, 0
        self.lure_wait, self.lure_wait_plan = None, None
        self.dodging, self.n_dodges, self.safe_until, self.dodge_log = None, 0, -1, None
        self.aim_checked, self.pre_dodge = set(), None
        self.move_check_next = -1
        self.det_extra = 0
        self.det_last = self.det_next = 0
        self.collapse_at = None
        self.collapse_i = self.collapse_to = 0
        # 編隊 12: 泡の外し漏らしで分ける（tss_bubble12.Bubble12）。体力がそろう編隊には泡がないので使わない
        self.bubble12 = None
        self.cur_even = self.EVEN_PLANS and bool(ram[S2 + 0x512])
        sc_, _, sp_ = self.parse_key(key, self.lib["speed"])
        self.cur_fever = not self.cur_even and self.fever_formation(ram, sc_, sp_)
        self.cur_orb = orb is not None and not self.cur_even
        if self.BUBBLE12 and not self.cur_even and not self.cur_fever and sc_ == 12 and entry.get("bubble_pops"):
            from tss_bubble12 import Bubble12
            # 端に寄らない手順（edge_safe）で泡が残ったときに切り替える、これまでの手順（同じキー、このキャラクターで使えるもの）
            fb = next((e for e in self.lib["plans"].get(key, []) if not e.get("edge_safe") and not e.get("star_at")
                       and not e.get("hurt_at") and self.char_ok(e)), None)
            self.bubble12 = Bubble12(entry, fb)
        self.fc_prev, self.fc_chain, self.fc_lost, self.fc_last_chain, self.lost_why = None, 0, 0, None, ""
        self.chasing, self.coin_face, self.coin_flip = False, None, None
        self.zorder, self.zorder_seen, self.st_used = [], set(), set()
        self.log(f"[perfect] formation {key}: start plan ({entry['type']}, {entry.get('note', '')})")

    def _finish(self, ok, why, round_over=False):
        """round_over: 編隊の途中でラウンドが終わった。成功・失敗のどちらにも数えない（ログは「round over」）"""
        key = self.active[0]
        # 起爆の後に端へ動いた編隊: 終わった後も、次の編隊が始まるまで、選んだ次の待つ位置へ向かう（prep_goal）
        lw = getattr(self, "lure_wait_plan", None)
        self.lure_wait = (lw[0], lw[1], lw[2], self.LURE_WAIT_MAX) if (lw and getattr(self, "lure", None) is not None) else None
        r = self.results.setdefault(key, [0, 0])
        if not round_over:
            r[1] += 1
            r[0] += int(ok)
            if not ok:
                self.fails[key] = self.fails.get(key, 0) + 1
        if self.n_dodges and "dodges" not in why:
            why += f", after {self.n_dodges} dodges"
        res = "round over" if round_over else ("PERFECT" if ok else "no perfect")
        self.survey.end("round_over" if round_over else ("perfect" if ok else "fail"), why)
        self.log(f"[perfect] formation {key}: {res} ({why})  "
                 f"[{r[0]}/{r[1]}]")
        self.dodging = None
        self.active = None
        if self.menu:
            self.menu_restore = True

    def step(self, s) -> Optional[int]:
        import time
        ram = s.ram
        if ram is None:
            return None
        self.frame_deadline = (time.time() + self.FRAME_BUDGET) if self.FRAME_BUDGET else None
        self.soft_deadline = (time.time() + self.FRAME_SOFT) if (self.FRAME_BUDGET and self.FRAME_SOFT) else None
        self.soft_on = False
        self.hint_t = None
        self.cur_ticks = getattr(s, "ticks", None)
        self.shim.ram = ram
        in_round = ram[0x5928] != 0 and ram[0x597A] == 1
        ptr = struct.unpack(">I", ram[SCRIPT_PTR:SCRIPT_PTR + 4])[0]
        sc, d = ram[S2 + 0x509], ram[S2 + 0x50C]
        prev_st, self.prev_st = self.prev_st, ram[S2 + 0x50A]      # 毎フレーム覚える（手順の実行中も）
        prev_orb, self.prev_orb = self.prev_orb, (ram[S2 + 0x240], ram[S2 + 0x241])
        self.agent_char = ram[S2 + 0x007]                            # 2P のキャラクター

        if self.active:
            key, entry, ctl, f0, bonus0, life0 = self.active[:6]
            if self.LOGIC_TIME:
                t = (self._logic(ram, s.frame) - self.lc0) & 0xFFFF
            else:
                t = s.frame - f0
            self.hint_t = t
            # ラウンドの終わり: どちらかの体力が 0 になった（2 フレーム後に場面のザコが消え、操作の印 $10597A が 0 になる）、
            # ラウンドの外に出た、またはゲームの処理の回数が戻った（次のラウンドが始まった。t が大きな値になる）。
            # 決着の種類 $10BB04 は前の値が残っているので使わない。どちらが勝ったかは、体力が 0 になったフレームの値か、
            # 前に見た体力で決める
            lives = (ram[LIFE1], ram[LIFE])
            if 0 in lives or not in_round or t >= 0x8000:
                lv = lives if 0 in lives else self.last_lives
                who = {(True, True): "double K.O.", (True, False): "2P won (1P K.O.)",
                       (False, True): "2P lost (2P K.O.)"}.get((lv[0] == 0, lv[1] == 0), "ended")
                when = f"t={t}" if t < 0x8000 else "detected at the next round"
                self._finish(False, f"{when}: {who}; not counted", round_over=True)
                self.prev_ptr = ptr
                return None
            self.last_lives = lives
            if not self.demo and self.DEATH_RUN and s.deaths and t % self.DEATH_RUN_EVERY == 0:
                why = self._death_run(s, key, entry, t)
                if why:
                    # 死神が手順の途中で近く届く: 手順をやめて、ふだんの動き（ボムで死神を壊す・死神から逃げる）に任せる
                    self.death_aborts += 1
                    self._finish(False, f"reaper check at t={t}: {why} — gave up the perfect, back to normal play")
                    self.prev_ptr = ptr
                    return None
            if ((not self.demo or self.GUARD_IN_DEMO) and t >= self.STAR_CHECK_T and self.parse_key(key, self.lib["speed"])[0] in self.STAR_FORMS
                    and not ram[S2 + 0x510]):
                # 泡の特殊編隊（32〜39）は、編隊が出ると同時に星コインが出る（ほかのコインが出ているときなどを除く）。
                # 手順はどれも星コインを取って泡を外す前提（取らずにパーフェクトになる手順は見つかっていない）。
                # 星コイン（$10D510 = 1 で取った）を、次のときにあきらめる:
                #   - 星コインがない（出なかった・点数の面で取った・画面の外へ出た）
                #   - 手順をシミュレーターで確かめたときに取ったフレーム（star_by）を STAR_MARGIN 過ぎても取れていない
                why = None
                self._coin_observe(s)
                if not self._star_coin(s):
                    why = "no star coin on the field (not appeared, taken on the score face, or gone)"
                elif self.COIN_CHASE and (self.chasing or self.n_dodges
                                          or (entry.get("star_by") and t > entry["star_by"] + self.STAR_MARGIN)):
                    # 取りに行く: コインの動き（斜めに 1 ドット/フレーム、壁で跳ね返る）と面（40 フレームごとに入れ替わる）を
                    # 先読みし、星の面のときに届くいちばん早い位置へ向かう。取れたら手順に戻る
                    goal = self._coin_intercept(s)
                    if goal is None:
                        why = "the star coin cannot be reached on the star face before it leaves"
                    elif not self.demo and self._danger(s):
                        pass                      # 危ないものが近い: 下の判定（手順を続けてよいか・かわす・やめる）に任せる
                    else:
                        if not self.chasing:
                            self.log(f"[perfect] formation {key}: t={t} the star coin was not taken — go and take it "
                                     f"(at {goal[0]:#06x},{goal[1]:#06x} in {goal[2]} frames)")
                            self.chasing = True
                        b_ = self._move_to_coin(s, goal)
                        if self.COIN_SAFE_CHECK and self._zako_near(s) and not self._coin_move_safe(s, b_):
                            # 取りに行く動きで編隊ザコ（泡ザコなど）に触れる: コインをあきらめて、ふだんの動き（回避）に戻る
                            self._finish(False, f"star coin chase at t={t}: zako contact predicted on the way — gave up the perfect")
                            self.prev_ptr = ptr
                            return None
                        return b_
                elif entry.get("star_by") and t > entry["star_by"] + self.STAR_MARGIN:
                    why = f"the star coin was not taken by t={entry['star_by'] + self.STAR_MARGIN}"
                if why:
                    self._finish(False, f"star coin check at t={t}: {why} — gave up the perfect, back to normal play")
                    self.prev_ptr = ptr
                    return None
            elif self.chasing and ram[S2 + 0x510]:
                self.chasing = False
                self.log(f"[perfect] formation {key}: t={t} took the star coin — back to the plan")
            if t <= 20 and not self.demo:
                # 前の編隊のパーフェクトの加点は、次の編隊を選ぶときに行われ、この編隊の始まりと重なることがある。
                # 始まりの 20 フレームは加点を数えない（基準をそのときの値にする。MAME では 12 フレーム目に届いたこともある）
                self.active[4] = bonus0 = ram[BONUS]
            if ram[LIFE] < life0 and self.demo and len(self.active) == 6:
                self.active.append(t)
                self.log(f"[perfect] formation {key}: hit at t={t} (continue)")
            if ram[BONUS] < bonus0:
                # 加速の値は、相手のパーフェクトで 4 減り、時間とともに 1 ずつ減ることもある。減ったら基準をその値に下げる
                # （以前は (今 - 基準) % 256 >= 10 で判定していたので、減ったときにパーフェクトと取り違えて手順をやめていた）
                self.active[4] = bonus0 = ram[BONUS]
            if not self.menu and ram[BONUS] - bonus0 >= 10:
                self._finish(True, f"bonus at t={t}")
            elif ram[LIFE] < life0 and not self.demo:
                self._finish(False, f"hit at t={t}")
            elif not self.demo and self.FAIL_CHECK and self._perfect_lost(ram, t):
                # パーフェクトがもう取れない（倒し漏らしがある）: 手順をやめる。ふだんの動き（危ないものを避け、
                # 安全なら残ったザコの下へ寄って撃つ。撃つ目標があるときだけ撃つ）に任せて、残ったザコを倒すか避ける
                self._finish(False, f"perfect impossible at t={t}: {self.lost_why}, back to normal play")
                self.prev_ptr = ptr
                return None
            elif not self.demo and self.DET_DEADLINE and self._det_late(ram, entry, t, s, key, ctl):
                # 起爆の予定を過ぎても起爆していない（かわして起爆のショットを撃てなかったなど）: 手順をやめて片付けに移る
                self.det_stats["aborted"] += 1
                self._finish(False, f"detonation check at t={t}: {self.det_why}, back to normal play"
                                    + (f" (after {self.n_dodges} dodges)" if self.n_dodges else ""))
                self.prev_ptr = ptr
                return None
            elif t > self.MAX_T:
                self._finish(False, "timeout")
            elif self.demo and ram[S2 + 0x509] != self.parse_key(key, self.lib["speed"])[0]:
                self.log(f"[perfect] formation {key}: interrupted by the game (formation state reset at t={t})")
                self.active = None
                if self.menu:
                    self.menu_restore = True
            elif ram[S2 + 0x50A] != 0 and not P.Env.zako(ram):
                # 編隊が終わった。パーフェクトの条件は「爆発で倒れた数 + 1 = 出た数」（ゲームが加点するのは、
                # 終わりの待ちの後に次の編隊を選ぶとき: P ROM $02AF0E）
                n_, c_ = ram[S2 + 0x50E], ram[S2 + 0x50F]
                ok = n_ > 0 and c_ + 1 == n_
                self._finish(ok, f"formation over at t={t}: {c_} of {n_} by explosion")
                if self.demo:
                    self.award = [s.frame, bonus0, ok]
                    # 終わりの待ち（数百フレーム）を縮めて、ゲームがすぐ次の編隊を選ぶ（= パーフェクトの判定と加点をする）ようにする
                    self.shim.u.mem_write(0x100000 + S2 + 0x502, b"\0\x08")
            else:
                # 1 匹撃ち・フィーバーの連爆つなぎを確かめる（先読み 1 回ごとに区切り、目安の時間（FRAME_SOFT）に収まらなければ
                # 次のフレームで続きから。_run_job）。
                #   連爆つなぎ: フィーバー中、2P の連爆（Hit数 $D8F1）が続いている間に、この編隊のザコを 1 匹撃って
                #     連爆に加える（前の編隊の連爆が残っているうちに起爆する・止まりそうな連爆を伸ばす）
                #   1 匹撃ち: 起爆の前に、爆風が残っているか、残っていた連鎖・爆風がこの編隊のザコを倒し始めた（連鎖の外で
                #     消えたザコはまだない）: 編隊が丸ごと爆発で倒れるとパーフェクトにならない
                lost_now = ram[S2 + 0x50E] - ram[S2 + 0x50F] - len(P.Env.zako(ram))
                if (self.oneshot is None and self.lure is None and self.lure_job is None and self.os_job is None
                        and not self.demo and self.plan_sim is not None and s.regs is not None and t >= self.os_next
                        and self.parse_key(key, self.lib["speed"])[0] not in self.STAR_FORMS):
                    mode = None
                    if (self.FEVER_BRIDGE and ram[S2 + 0x251] and ram[S2 + 0x8F1] and lost_now <= 1
                            and self.br_tries < self.BRIDGE_TRIES and not self._shots_up(ram)):
                        mode = "bridge"
                        self.br_tries += 1
                        self.os_stats["bridge_checked"] += 1
                    elif (self.ONE_SHOT and lost_now == 0 and self.os_tries < self.ONE_SHOT_TRIES
                            and (ram[S2 + 0x50F] > 0 or self._blasts(ram))):
                        mode = "perfect"
                        self.os_tries += 1
                        self.os_stats["checked"] += 1
                    if mode is not None:
                        self.os_mode, self.os_lost0 = mode, lost_now
                        self.os_ctx = (s, t, ctl)
                        self.os_job = self._bridge_job() if mode == "bridge" else self._one_shot_job()
                if self.os_job is not None and lost_now != self.os_lost0:
                    self.os_job = None              # 確かめている間に、連鎖の外でザコが消えた（手順の起爆など）
                if self.os_job is not None:
                    self.os_ctx = (s, t, ctl)
                    g, done = self._run_job(self.os_job, "one-shot")
                    if done:
                        self.os_job = None
                        self.os_next = t + (self.BRIDGE_EVERY if self.os_mode == "bridge" else self.ONE_SHOT_EVERY)
                    if g and self.os_mode == "bridge" and self._shots_up(ram):
                        g = None            # 確かめている間に手順がショットを撃った（2 匹目をショットで倒しうる）: 切り替えない
                    if g:
                        if isinstance(g[0], list):
                            self.oneshot = SpawnShotController(self.shim, g[0], t, self.os_lost0)
                            self.os_stats["spawned"] += 1
                        else:
                            self.oneshot = OneShotController(self.shim, g[0], self.os_lost0)
                            self.os_stats["bridged" if self.os_mode == "bridge" else "switched"] += 1
                        self.log(f"[perfect] formation {key}: t={t} {g[1]}")
                if ((self.oneshot is None or self.oneshot.done) and self.os_job is None and self.lure is None
                        and self.lure_job is None and self.LURE and not self.demo and self.plan_sim is not None
                        and s.regs is not None and t >= self.lure_next and self.lure_tries < self.LURE_TRIES
                        and ram[S2 + 0x50F] > 0 and ram[S2 + 0x50A] != 0):
                    # 連爆が始まり、ザコが出そろった: 撃たずに端へ動いてもパーフェクトになるか、先読みで確かめる。
                    # 先読み 1 回（最大 LURE_CHECK_MAX フレーム）ごとに区切り、目安の時間（FRAME_SOFT）に収まらなければ次のフレームで
                    # 続きから確かめる（_run_job。2026-12-09: 1 フレームで続けて 8 回先読みし、77 ms かかったことがあった）
                    self.lure_next = t + self.LURE_RETRY
                    self.lure_tries += 1
                    self.lure_job = self._lure_job(key)
                g = None
                if self.lure_job is not None and self.lure is None and s.regs is not None:
                    self.lure_ctx = (s, t)
                    g, done = self._run_job(self.lure_job, "lure")
                    if done:
                        self.lure_job = None
                    if g:
                        name, goal, nw, leave = g
                        self.lure = LureController(self.shim, goal, nw[:2] if nw else None, leave)
                        self.lure_wait_plan = nw
                        self.log(f"[perfect] formation {key}: t={t} the chain needs no more help: move to the {name} "
                                 f"({goal[0]:#06x},{goal[1]:#06x}) to lure the attacks to the edge"
                                 + (f"; leave at t={leave} for the next formation {nw[2]} waiting position ({nw[0]:#06x},{nw[1]:#06x})"
                                    if nw else ""))
                if self.oneshot is not None:
                    ctl = self.oneshot
                if self.lure is not None:
                    ctl = self.lure             # ここから先は端へ動く操作を手順の続きとして扱う（危険の確認・かわす処理もこれで）
                if (self.dodging is not None and self.MOVE_RECHECK and not self.demo
                        and t < self.dodging[2] and t >= self.move_check_next):
                    # かわしている・ずれている・待っている最中も、MOVE_RECHECK フレームごとに、今の局面から残りの動きを先読みし、
                    # 体力が減るなら、その動きをやめて選び直す（2026-12-08 のテストプレイ 20261208_224930 の 4536 フレーム目の被弾:
                    # 攻撃の狙いをそらすために左へ 20 フレームずれている間に、別の送られた攻撃に当たった。ずれている間は確かめ直して
                    # いなかった。ずれ始めた局面では、止まる・右なら当たらなかった）
                    act = self._move_recheck(s, key, ctl, t)
                    if act == "stop":
                        self._finish(False, f"the side-step would be hit at t={t}, and the plan cannot go on safely: back to dodging"
                                            + (f" (after {self.n_dodges} dodges)" if self.n_dodges else ""))
                        self.prev_ptr = ptr
                        return None
                    if act is not None and act != "continue":
                        dir_, k = act
                        w = self.verified_wait if self.verified_wait else 0
                        self.verified_wait = 0
                        self.dodging = [dir_, t + k, t + k + w, w]
                        self.n_dodges += 1
                        return dir_
                if self.dodging is not None:
                    # かわしている最中: 決めた方向を押し続ける（撃たない）。その後、決めたフレーム数だけその場で待つ。
                    # 終わったら、手順に戻る動きを先読みし、攻撃に当たる・かすめるなら、もう少しその場で待ってから戻る
                    dir_, until, back, waited = self.dodging
                    if t < until:
                        return dir_
                    if t < back:
                        return 0
                    w = self._return_wait(s, key, ctl, t, waited) if self.RETURN_CHECK and not self.demo else 0
                    if w:
                        self.dodging = [0, t, t + w, waited + w]
                        return 0
                    self.dodging = None
                    self.log(f"[perfect] formation {key}: t={t} back to the plan"
                             + (f" (after waiting {waited} frames)" if waited else ""))
                    self.collapse_at = t if self.COLLAPSE_CHECK and not self.demo else None
                    self.collapse_i = self.collapse_to = 0
                if self.collapse_at is not None and self.oneshot is None and self.lure is None:
                    why = self._collapsed(s, key, ctl, entry, t)
                    if why:
                        self.det_stats["collapsed"] += 1
                        self._finish(False, f"plan check after a dodge at t={t}: {why}, back to normal play")
                        self.prev_ptr = ptr
                        return None
                    entry = self.active[1]
                if not self.demo and self.AIM_DODGE:
                    # 手順の途中で飛び出す攻撃: 手順の位置を狙って落ちてくるなら、飛び出す直前に横へずれて狙いをそらす
                    try:
                        self._aim_check(s, key, ctl, t)
                    except Exception as e:
                        self.log(f"[perfect] aim check failed ({e})")
                    if self.pre_dodge is not None:
                        a_, dir_, k_, why_ = self.pre_dodge
                        if t >= a_:
                            self.pre_dodge = None
                            if t <= a_ + 2:
                                from tss_dodge import DIR_NAME
                                if self.MOVE_RECHECK and self._shift_hits_now(s, ctl, t, dir_, k_):
                                    # ずれ始める局面で、今の位置から確かめ直す。ずれると体力が減るなら、ずれずに手順を続ける
                                    # （ずれる動きを決めたときの確認は、その局面の予定どおりに動く場合だけ。返事が遅れて位置が
                                    # 予定からずれると、安全だったずれ方が当たることがある。2026-12-08 の被弾）
                                    self.aim_stats["cancelled"] += 1
                                    self.log(f"[perfect] formation {key}: t={t} {why_}: shifting {DIR_NAME.get(dir_, dir_)} now "
                                             f"would be hit: keep the plan")
                                else:
                                    self.log(f"[perfect] formation {key}: t={t} {why_}: shift {DIR_NAME.get(dir_, dir_)} for {k_} frames, "
                                             f"then back to the plan")
                                    self.dodging = [dir_, t + k_, t + k_, 0]
                                    self.move_check_next = t + self.MOVE_RECHECK
                                    self.n_dodges += 1
                                    self.aim_stats["shift"] += 1
                                    return dir_
                if (not self.demo or self.GUARD_IN_DEMO) and self.ZAKO_GUARD and self.parse_key(key, self.lib["speed"])[0] in self.ZAKO_GUARD \
                        and self._zako_near(s):
                    # 編隊ザコとの接触が起こりやすい編隊: ザコが近いときは、手順を続けて当たらないかを先読みし、
                    # 当たるなら（かわせなければ）早めにパーフェクトをあきらめて安全を取る
                    act = self._zako_guard(s, key, ctl, t)
                    if act is None:
                        self._finish(False, f"zako guard at t={t}: contact predicted, gave up the perfect for safety")
                        self.prev_ptr = ptr
                        return None
                    if act != "continue":
                        dir_, k = act
                        w = self.verified_wait if self.verified_wait else 0
                        self.verified_wait = 0
                        self.dodging = [dir_, t + k, t + k + w, w]
                        self.n_dodges += 1
                        return dir_
                if not self.demo and self._danger(s):
                    act = self._danger_act(s, key, ctl, t)
                    if act != "continue":
                        self.prev_ptr = ptr
                        return act
                if self.bubble12 is not None and not self.demo:
                    b12 = self.bubble12.step(t, ram, self.agent_char, bool(ram[0x5978]))
                    for m in self.bubble12.log:
                        self.log(f"[perfect] formation {key}: {m}")
                    self.bubble12.log.clear()
                    if isinstance(b12, tuple) and b12[0] == "switch":
                        # これまでの手順に切り替える（手順の始まりからのフレームはそのまま）
                        entry = self.active[1] = b12[1]
                        ctl = self.active[2] = make_controller(entry, self.shim, demo=self.demo, robust=True)
                    elif isinstance(b12, tuple):
                        self._finish(False, f"bubble check at t={t}: {b12[1]} — gave up the perfect, back to normal play")
                        self.prev_ptr = ptr
                        return None
                    elif b12 is not None:
                        return b12
                if self.LOGIC_TIME and t == self.prev_t and self.prev_bits is not None:
                    return self.prev_bits    # 処理落ちでゲームが進まなかった: 手順を進めず、前の入力のまま
                b_, u_ = plan_bits(ctl, t)    # フレームを飛ばしても、編隊の始まりからのフレームに合わせる
                if ctl is self.oneshot:
                    # 1 匹撃ち・出口撃ちのショットは手順の撃ち込み先と関係ない: 取りやめない（先読みと同じ）
                    bits = self._filter_fire(b_ & ~16, u_, key, entry, ram) | (b_ & 16)
                else:
                    bits = self._filter_fire(b_, u_, key, entry, ram)
                self.prev_t, self.prev_bits = t, bits
                return bits
            if self.demo:
                self.demo_wait = self.GAP
            self.prev_ptr = ptr
            return 0 if self.demo else None

        if self.demo:
            self._clean(ram)
        if self.demo and self.award:
            # ゲームがパーフェクトの加点をするのを待つ（加点されたら表示）。待ちきれなければ次へ
            f_, b0, ok = self.award
            if ram[BONUS] != b0:
                self.log(f"[perfect]   -> the game added the perfect bonus (attack speed {b0} -> {ram[BONUS]})")
                self.award = None
            elif s.frame - f_ > 150:
                if ok:
                    self.log("[perfect]   -> (the game did not add the bonus within 150 frames)")
                self.award = None
            else:
                return 0
            self.demo_wait = self.GAP
            return 0
        if self.demo and self.pending_start:
            key, entry, f_inj = self.pending_start
            if ram[MARK] == MARK_VAL:
                # 書き込みの後の最初の局面 = 手順の 1 フレーム目
                self.pending_start = None
                self.shim.u.mem_write(0x100000 + MARK, b"\0")
                self._start(key, entry, s.frame - 1, ram, now=s.frame, orb=getattr(self, "pending_orb", None))
                if getattr(self, "pre_ctl", None) is not None:
                # 書き込んだときに作ったコントローラー（0 フレーム目の局面で 1 フレーム目の入力を返した）で続ける
                    self.active[2], self.pre_ctl = self.pre_ctl, None
                b_, u_ = plan_bits(self.active[2], 1)
                return self._filter_fire(b_, u_, key, entry, ram)
            if s.frame - f_inj > 30:
                self.pending_start = None      # 書き込まれなかった（Lua の CONFIG.perfect_demo が false など）
                self.log("[perfect] demo: injection not seen (CONFIG.perfect_demo = true ?)")
                if self.menu:
                    self.menu_restore = True
                self.demo_wait = self.GAP
            return 0
        if self.menu:
            return self._menu_step(s, ram, in_round)
        if self.demo:
            # 編隊の仕組みが動いている（ラウンドが本当に始まっている）ときだけ出す。ラウンドの始めは編隊の速さが 0 で、
            # その間に出すと、ゲームが編隊を始め直すまで（40 フレームほど）遅れて、手順のフレームがずれる
            # また、編隊と編隊の間（$10D509 = $FF）に出すと、ゲームが次の編隊を始めるまで止まったままになるので、
            # ゲームの編隊が進んでいる最中に出す（それを上書きする）
            if (not in_round or not (ram[0xBB31] & 0x80) or ram[SPEED] == 0 or ram[S2 + 0x509] == 0xFF
                    or ram[S2 + 0x50A] > 1):
                self.demo_wait = max(self.demo_wait, 60)
                return None
            self.demo_wait -= 1
            if self.demo_wait > 0:
                return 0
            key = self.keys[self.demo_i % len(self.keys)]
            self.demo_i += 1
            plans = self.lib["plans"][key]
            # うまくいかなかった編隊は、次に出すときライブラリの次の手順を使う
            # 2P のキャラクターで使える手順だけを使う（ほかのキャラクター用に足した手順 "for_chars" などは使わない。2026-12-11）。
            # --perfect-fever / --perfect-even: その編隊として確かめた手順（chars_fever / chars_even）だけを使う
            sc_, d_, sp_ = self.parse_key(key, self.lib["speed"])
            fev = self.DEMO_FEVER and not self.DEMO_EVEN and self.bubble_last(sc_, sp_) > 0
            plans = [e for e in plans if not e.get("star_at") and not e.get("hurt_at")
                     and self.char_ok(e, self.DEMO_EVEN, fev)] or plans
            entry = plans[self.fails.get(key, 0) % len(plans)]
            pos = None
            if self.DEMO_SIDE is not None:
                # --perfect-demo-side: 自機をその側に置いて編隊を出す。手順は実際の対戦と同じ選び方（主な手順と side_pick）
                side_, dots_, y_ = self.DEMO_SIDE
                pos = (self.side_start_x(side_, d_, dots_), y_)
                entry = plans[0]
                slow_ = self.DEMO_SLOW is not None and self.DEMO_SLOW >= self.SLOW_PICK_MIN
                entry2, picked = self.side_pick(key, entry, pos[0], d_, self.DEMO_EVEN, fev, y=pos[1], slow=slow_)
                if picked:
                    self.log(f"[perfect] formation {key}: {picked}")
                    self.side_picks += 1
                    self.slow_picks += slow_ and self.SLOW_SELECT
                    entry = entry2
            if pos is None and self.WAIT_SELECT:
                pos = self.wait_pos(entry, self.DEMO_EVEN, fev)
            self.set_path(entry, self.DEMO_EVEN, fev)
            if self.path_for is not None:
                self.log(f"[perfect] formation {key}: hit-frame control (PathController)")
            self._inject(key, entry, ship=pos)
            self.pending_start, self.pending_orb = (key, entry, s.frame), None
            # 書き込んだこの局面が手順の 0 フレーム目（通常の対戦の「1 組目がまだ出ていない」局面と同じ）。ここで返す入力は、
            # 編隊が出る 1 フレーム目に効く。0 を返すと 1 フレーム目の入力が抜け、自機が 1 フレーム分遅れる（2026-12-04）
            return self._pre_start(entry)

        # 次の編隊の出口撃ち（FEVER_SPAWN。SPAWN_NEXT の説明）
        xb = self._xs_step(s, ram, in_round) if self.FEVER_SPAWN and not self.demo else None
        # 通常: 編隊の始まりを見つける。ゲームは次の編隊を選ぶと状態 2 にし（$02AE98）、次のフレームで台本を読み込んで
        # 状態 0 にする（$02AF42）。最初の待ちが 0 の台本（全体の 7 割）は、読み込んだフレームのうちに 1 組目も出すので、
        # 台本の位置が「最初 + 2」の局面は見えない。そこで「状態 2 が終わったフレーム」を始まりとし、
        #   最初の待ちが 0 でない台本: その局面が手順の 0 フレーム目
        #   最初の待ちが 0 の台本    : その局面が手順の 1 フレーム目（状態 2 の局面が 0 フレーム目）
        # デモとシミュレーターの書き込み（tss_perfect.script_start）は、この数え方の 0 フレーム目の局面と同じになるように書く。
        # 以前は「1 組目が出ているか（$x50D）」で決めていたが、1 組目が空の泡の特殊編隊 32〜39 では、読み込んだ局面で $x50D = 0 の
        # ままなので、台本の最初の待ちで決める（2026-12-04）
        started = (in_round and prev_st == 2 and self.prev_st != 2 and sc < len(self.ptrs))
        self.prev_ptr = ptr
        if started:
            self.xs_tried = False
            if self.xs_job is not None:
                self.xs_job = None          # 確かめ終わる前に次の編隊が始まった: 使わない
            if self.xs is not None:
                # 出口撃ちの最中: この編隊の手順は始めない（パーフェクトは求めない）
                self.xs["started"] = True
                self.survey.start(s.frame, sc, d, ram[SPEED], s.x, s.y)
                self.log(f"[perfect] formation {sc}/{d}: spawn shot from the previous formation's end in progress (no plan)")
                self.survey.end("skip", "spawn shot")
                if self.seq is not None:
                    self.started_n = len(self.seq.spawns[1])
                self.prep_last = None
                return xb
        if not started:
            return xb
        self.survey.start(s.frame, sc, d, ram[SPEED], s.x, s.y)
        if getattr(self, "charge_hold", False):
            # 溜め撃ち（tss_charge.ChargeEX）で A を押し続けている間（と、溜め始める少し前）は、手順を始めない
            # （手順は A を押して離すので、溜めが消える）
            self.log(f"[perfect] formation {sc}/{d}: "
                     + (getattr(self, "hold_why", None) or "charging (or about to charge) a level-2 shot for an extra attack") + " (skip)")
            self.survey.end("skip", "charge")
            self.prep_last = None
            return None
        first_now = self.lib["script_waits"][sc] != 0 if P.NATURAL_START else ram[S2 + 0x50D] == 0
        if self.seq is not None:
            self.started_n = len(self.seq.spawns[1])     # ここまでに選ばれた編隊は、もう始まった
        if not self.side_ok(sc, d, s.x):
            self.log(f"[perfect] formation {sc}/{d}: the player was on the same side as the formation's direction "
                     f"(X {s.x:#06x}) — the yellow zako follow the player, so give up the perfect")
            self.survey.end("skip", "side rule")
            self.prep_last = None
            return None
        even = self.next_even(ram, sc, True)
        # オーブ: 始まりのフレームには、もう 1 組目が出て $x241 が減っていることがあるので、前のフレーム（状態 2）の値を使う
        orb = self.orb_k(sc, prev_orb)
        fever = not even and self.fever_formation(ram, sc, ram[SPEED])
        key, entry = self.lookup(sc, d, ram[SPEED], even, orb, fever)
        if entry is None:
            if key is None:
                if ram[SPEED] != self.lib["speed"]:
                    self.log(f"[perfect] formation {sc}/{d}: no plan for speed {ram[SPEED]} (skip)")
            else:
                self.log(f"[perfect] formation {key}: no plan usable in a real match (star coin / hit / too slow character) (skip)")
            self.survey.end("skip", "no plan" if key is None else "no usable plan")
            return None
        picked = None
        slow = self.is_slow(ram)
        if orb is None:
            entry2, picked = self.side_pick(key, entry, s.x, d, even, fever, y=s.y, slow=slow)
            if picked:
                self.log(f"[perfect] formation {key}: {picked}")
                self.side_picks += 1
                self.slow_picks += slow and self.SLOW_SELECT
                entry = entry2
        if not self.demo and self.DEATH_CHECK:
            why = self._death_check(s, key, entry)
            if why:
                # 死神が手順の途中で届く: 手順を始めず、ふだんの動き（死神をかわす・残った編隊ザコを追いかけて撃つ）に任せる
                self.log(f"[perfect] formation {key}: {why} — do not start the plan, stay safe instead")
                self.death_skips += 1
                self.survey.end("skip", f"reaper: {why}")
                self.prep_last = None
                return None
        if not self.demo and self.BOSS_CHECK:
            why = self._boss_check(s, key, entry, first_now)
            if why:
                # ボスが手順の通り道に来る: 手順を始めず、ふだんの動き（ボスを避ける）に任せる
                self.log(f"[perfect] formation {key}: {why} — do not start the plan, stay safe instead")
                self.boss_skips += 1
                self.survey.end("skip", f"boss: {why}")
                self.prep_last = None
                return None
        if even:
            self.log(f"[perfect] formation {key}: same-HP formation ($x512 = 1): plans checked as one (chars_even)")
        elif fever and entry.get("orb_k") is None:
            self.log(f"[perfect] formation {key}: fever (timer {self.fever_timer(ram)}): the bubble zako come as normal zako: "
                     f"plans checked in fever (chars_fever)")
        elif ram[S2 + 0x251] and self.bubble_last(sc, ram[SPEED]):
            self.log(f"[perfect] formation {key}: fever ends (timer {self.fever_timer(ram)}) before the last bubble zako "
                     f"comes (frame {self.bubble_last(sc, ram[SPEED])}): normal plans (chars)")
        if orb is not None and not even:
            self.log(f"[perfect] formation {key}: orb formation (K = {orb}: the orb is marked zako #{orb + 1}): "
                     + ("a plan checked with the orb (orb_plans)" if entry.get("orb_k") is not None else "the normal plan, which also succeeds with the orb"))
        gx, gy = self.wait_pos(entry, even, fever, orb)
        self.set_path(entry, even, fever, orb)
        if self.path_for is not None:
            self.log(f"[perfect] formation {key}: hit-frame control (PathController)")
        dist = max(abs(s.x - gx), abs(s.y - gy)) // DOT
        self.prep_stats.append(dist)
        prepared = self.prep_last[3] if self.prep_last is not None else "-"
        self.survey.plan(key, gx, gy, dist, prepared, picked=bool(picked), slow=slow)
        since = s.frame - getattr(self, "prep_since", s.frame) if self.prep_last is not None else -1
        self.log(f"[perfect] f={s.frame} formation {key}: start {dist} dots from the waiting position (prepared for {prepared}, "
                 f"last mode {self.prep_last[2] if self.prep_last else '-'} for {since} frames)")
        self.prep_last = None
        if first_now:
            self._start(key, entry, s.frame, ram, now=s.frame, orb=orb)       # この局面が 0 フレーム目。この入力は 0 → 1 フレーム目に使われる
            act = self._start_check(s, key, 0)
            if act != "continue":
                return act
            b_, u_ = plan_bits(self.active[2], 0)
            return self._filter_fire(b_, u_, key, self.active[1], ram) if u_ > 0 else 0
        self._start(key, entry, s.frame - 1, ram, now=s.frame, orb=orb)       # この局面が 1 フレーム目
        act = self._start_check(s, key, 1)
        if act != "continue":
            return act
        b_, u_ = plan_bits(self.active[2], 1)
        return self._filter_fire(b_, u_, key, self.active[1], ram)

    # キャラクター（$x007）ごとの自機の 1 フレームの移動量（通常時。P ROM $0E4CE の表。tss_speeds.py を参照）
    CHAR_SPEED = {c: v[0] for c, v in SPD.MOVE.items()}
    BASE_CHAR_SPEED = SPD.MOVE[SPD.BASE_CHAR][0]   # 手順を作ったシミュレーターの始めの状態の 2P（キャラクター 3）の速さ

    def plan_fire_done(self):
        """実行中の手順に、これから撃つショットが残っていないか（tss_orb_charge.OrbCharge が、手順の最後のショットの後に
        A を押し続けて溜めてよいかを見る）。操作の種類が分からなければ False（押し続けない）"""
        if not self.active:
            return False
        ctl = self.active[2]
        t = getattr(ctl, "frame", None)
        if t is None:
            return False
        if isinstance(ctl, (OneShotController, SpawnShotController)):
            return bool(ctl.done)
        if isinstance(ctl, (P.TimedController, P.PathController)):
            if len(ctl.done) < len(ctl.shots):
                return False
            return not any(len(a) > 3 and a[3] and a[0] >= t for a in ctl.actions)
        if isinstance(ctl, RobustPlanController):
            return not any(a[3] and a[0] not in ctl.fired and a[0] + 2 >= t for a in ctl.actions)
        if type(ctl) is P.PlanController:
            return not any(a[3] and a[0] >= t for a in ctl.actions)
        return False

    def cur_speed(self, ram=None):
        """2P の今の自機の速さ（編隊に触れた後は遅い方。P ROM の表）"""
        slowed = bool(ram[0x5978]) if ram is not None else False
        return SPD.move_speed(self.agent_char, slowed, self.BASE_CHAR_SPEED)

    # tss_char_check.py でキャラクターごとに確かめたキャラクター（perfect/char_bases にシミュレーターの始めの状態がある）。
    # キャラクター 3 は手順を作った始めの状態（perfect/base_state）で確かめた結果（"chars" の "3"）。2026-12-04 に 3 を加えた:
    # 実機と同じ編隊の開始（tss_perfect.NATURAL_START）では、キャラクター 3 でも、先頭の手順が失敗するキーがある（15 キー。
    # 成功する手順を先に並べ直した）。失敗する手順を続けると、残ったザコに当たることがある（MAME のデモで、体力がそろう編隊の
    # 13/1@15・13/1@17 は毎回同じ時刻に、12/1@11 は 8 回中 4 回被弾）
    CHECKED_CHARS = {1, 2, 3, 4, 5, 6, 7, 8, 9, 10, 11, 12}
    CHAR_MIN_OK = 2             # 3 通りの開始のうち、これ以上で成功した手順だけを使う

    # 体力がそろう編隊（$x512 = 1。ラウンドの始めに条件がそろったときの最初の 8 編隊。泡ザコが出ず、組の全員の体力がそろう。
    # P ROM $02ACC6・$02AE9E、docs/zako_and_blasts.md）では、その編隊として確かめた結果（"chars_even"）で手順を選ぶ。
    # False: ふつうの編隊と同じ手順（"chars"）を使う
    EVEN_PLANS = True
    DEMO_EVEN = False          # デモ: 編隊を体力がそろう編隊として出す（tss_p2_agent.py --perfect-even）
    DEMO_FEVER = False         # デモ: 編隊をフィーバー中に出す（tss_p2_agent.py --perfect-fever）
    DEMO_SIDE = None           # デモ: 自機を置く側 ("same" / "opp", 正中線からのドット, Y)（tss_p2_agent.py --perfect-demo-side）

    # 同じ性能のキャラクター: キャラクター 0 は、キャラクター 10 で確かめた手順を使う
    #   （速さの表が同じ。シミュレーターで、キャラクター番号だけを 0 にして 40 キーを実行し、毎フレーム完全に同じだった）
    CHAR_ALIAS = {0: 10}

    # フィーバー中（$x251 ≠ 0）に出たザコは、泡の印が付いていても普通の編隊ザコになる（P ROM $02B144〜、
    # docs/zako_and_blasts.md）。泡を割って体力を減らす前提の手順は、そのままでは連爆が途切れることがある
    # （テストプレイの F30455: フィーバー中、泡のない 5 匹目が早く倒れ、8 匹中 4 匹で途切れた）。泡ザコのある台本では、フィーバー中として
    # 確かめた結果（"chars_fever"）で手順を選ぶ。ザコごとに出たときに決まるので、泡の印のザコが最後に出るフレーム
    # （"bubble_last"、台本・速さごと）までフィーバーが続くときだけ。途中で終わるなら（泡ザコが混ざる）、ふつうの手順
    FEVER_PLANS = True
    FEVER_MARGIN = 2           # フィーバーのタイマーの余裕（フレーム）

    @staticmethod
    def fever_timer(ram):
        return struct.unpack(">H", bytes(ram[S2 + 0x252:S2 + 0x254]))[0]

    def bubble_last(self, sc, speed):
        """台本 sc・速さ speed で、泡の印のザコが最後に出るフレーム（泡ザコのない台本は 0）"""
        t = self.lib.get("bubble_last", {}).get(str(sc))
        if not t:
            return 0
        return t.get(str(speed)) or max(t.values())

    def fever_formation(self, ram, sc, speed):
        """この編隊の泡の印のザコが、すべてフィーバー中に出る（普通のザコになる）か"""
        if not self.FEVER_PLANS or ram is None or not ram[S2 + 0x251]:
            return False
        need = self.bubble_last(sc, speed)
        return need > 0 and self.fever_timer(ram) >= need + self.FEVER_MARGIN

    def char_ok(self, entry, even=False, fever=False):
        """2P のキャラクターで使える手順か。
        確かめたキャラクター（CHECKED_CHARS）: そのキャラクターの始めの状態で確かめて成功した手順だけ（"chars"）。
        確かめていないキャラクター（今はない。キャラクター 0 は 10 の結果を使う）: 手順を作ったときのキャラクターより
        自機が遅ければ使わない（char_speed）"""
        c = self.CHAR_ALIAS.get(self.agent_char, self.agent_char)
        if entry.get("for_chars") and c not in entry["for_chars"]:
            return False                      # ほかのキャラクター用に足した手順
        if c in self.CHECKED_CHARS:
            if even:
                n = entry.get("chars_even", {}).get(str(c))
            elif fever and "chars_fever" in entry:
                n = entry["chars_fever"].get(str(c))
            else:
                n = entry.get("chars", {}).get(str(c))
            return n is not None and n >= self.CHAR_MIN_OK
        need = entry.get("char_speed", self.BASE_CHAR_SPEED)
        have = self.CHAR_SPEED.get(c)
        return have is None or have >= need

    def orb_k(self, sc, orb):
        """編隊が始まる前の (オーブの準備 $x240, 残り $x241) から、この編隊でオーブになる印のザコの番号 K（0 から）。
        オーブが出ない（準備がない、または印の付いたザコが K 匹以下で、次の編隊へ持ち越す）なら None"""
        if not orb or orb[0] != 1:
            return None
        marks = self.lib.get("orb_marks", {}).get(str(sc), 0)
        return orb[1] if orb[1] < marks else None

    def lookup(self, sc, d, speed, even=False, orb=None, fever=False):
        """台本・向き・速さから (キー, 実際の対戦で使える手順)。手順がなければ (None, None)、
        あっても使えるものがなければ (キー, None)。泡の特殊編隊 36〜39 は 32〜35 と同じ台本なので、その手順も使う。
        orb: オーブ入りの編隊（K = 0〜3、orb_k）。オーブ入りで確かめた手順（"orb_plans"）を先に探し、なければ通常の手順を
        使う。ただし、通常の手順がオーブ入りで失敗すると分かっているキャラクター（"orb_fail"）では使わない。
        fever: 泡ザコが普通のザコとして出る（fever_formation）。フィーバー中として確かめた結果（"chars_fever"）で選ぶ"""
        if orb is not None and not even:
            key = self.key_of(sc, d, speed)
            entry = next((e for e in self.lib.get("orb_plans", {}).get(key, {}).get(str(orb), [])
                          if not e.get("star_at") and not e.get("hurt_at") and self.char_ok(e)), None)
            if entry is not None:
                return key, entry
            c = self.CHAR_ALIAS.get(self.agent_char, self.agent_char)
            if c in self.lib.get("orb_fail", {}).get(key, {}).get(str(orb), []):
                return key, None
        for sc_ in ([sc, sc - 4] if 36 <= sc <= 39 else [sc]):
            key = self.key_of(sc_, d, speed)
            plans = self.lib["plans"].get(key)
            if not plans and self.any_speed:
                key = f"{sc_}/{d}"
                plans = self.lib["plans"].get(key)
            if plans:
                entry = next((e for e in plans if not e.get("star_at") and not e.get("hurt_at") and self.char_ok(e, even, fever)), None)
                return key, entry
        return None, None

    def next_even(self, ram, sc, selected):
        """次の編隊が体力がそろう編隊か。selected: ゲームがもう選んだ（$x512 はその編隊の値）。まだなら、残り回数 $x511 が
        あれば立つ（P ROM $02AE9E）。泡の特殊編隊 32〜39 は、立てる処理を通らない（$02AE4C → $02AE5A）"""
        if not self.EVEN_PLANS or ram is None or sc >= 32:
            return False
        return bool(ram[S2 + 0x512]) if selected else ram[S2 + 0x511] > 0

    @staticmethod
    def next_speed(ram):
        """次の編隊の速さ（$02AE16: $x212 + $x228、フィーバー中は +3、上限 20）"""
        v = ram[S2 + 0x212] + ram[S2 + 0x228] + (3 if ram[S2 + 0x251] else 0)
        return min(v, 20)

    def prep_goal(self, s):
        """手順を実行していないときに呼ぶ。次の編隊の手順の待機位置へ先に動くなら (x, y, "wait"/"decoy", キー)、
        動かないなら None。

        - 次の編隊は self.seq（tss_formation_seq.SeqTracker）で予測する。確率 PREP_MIN_P 以上の候補のうち、
          手順のあるものを選ぶ。
        - 自分のフィールドに今の編隊のザコが残っている間に、相手（1P）の連鎖が続いているときは「おとり」:
          送られた攻撃は、出現した時点の自機の位置（X は乱数のずれつき）を狙い、その後は追いかけない。
          そこで、その間は待機位置から横に DECOY_DX 離れた位置にいて、攻撃の狙いを待機位置からそらす。
          連鎖が止まったら（または今の編隊のザコがいなくなったら）待機位置へ向かう
          （今の編隊のザコが全部いなくなってから次の編隊が始まるまでは、ふつう 21〜23 フレームしかない）。"""
        ram = s.ram
        lw = getattr(self, "lure_wait", None)
        if lw is not None and not self.active and not self.demo:
            # 起爆の後に端へ動いた編隊が終わった: 次の編隊が始まるまで、そのとき選んだ次の待つ位置へ向かう
            x, y, k, left = lw
            if left <= 0:
                self.lure_wait = None
            else:
                self.lure_wait = (x, y, k, left - 1)
                return (x, y, "wait", k)
        self.prep_why = None
        if (not self.PREP and not self.SIDE_RULE) or self.demo or self.seq is None or self.active or ram is None:
            self.prep_why = "active" if self.active else "off"
            return None
        if not (ram[0x5928] != 0 and ram[0x597A] == 1):
            self.prep_why = "state"
            return None
        # 相手の連鎖の様子
        c1 = ram[0xC50F]
        n0, f0 = self.opp_chain
        if n0 is None or c1 != n0:
            self.opp_chain = (c1, s.frame if (n0 is not None and c1 > n0) else f0)
        chain_on = s.frame - self.opp_chain[1] <= self.DECOY_HOLD
        fever = ram[S2 + 0x251] != 0
        sp2 = self.seq.spawns[1]
        if self.started_n > len(sp2):          # ラウンドが変わって記録が消えた
            self.started_n = 0
        if len(sp2) > self.started_n:
            # ゲームが次の編隊をもう選んだが、まだ始まっていない（状態 2 → 0 の間）: 選ばれた編隊そのもの
            pred = {"cands": [(sp2[-1].script, 1.0)], "dir": sp2[-1].dir}
            speed = ram[SPEED]
        else:
            ck = (len(sp2), fever, self.seq.synced)
            if self.prep_cache is None or self.prep_cache[0] != ck:
                self.prep_cache = (ck, self.seq.predict(1, fever))
            pred = self.prep_cache[1]
            speed = self.next_speed(ram)
        if not pred.get("cands"):
            self.prep_why = "no_pred"
            return None
        if not self.PREP:
            # --prep なし: 位置の条件のある編隊（16 など）だけ、自機を正しい側に置く
            for sc, pr in pred["cands"]:
                if pr < self.PREP_MIN_P:
                    break
                if sc in self.SIDE_RULE:
                    return self._side_goal(s, sc, pred["dir"], pr, None)
            self.prep_last = None
            self.prep_why = "off"
            return None
        best = None
        for sc, pr in pred["cands"]:
            if pr < self.PREP_MIN_P:
                break
            # 速さの見込みは、選ぶ瞬間に変わることがある。その速さの手順がなければ、近い速さの手順の待機位置を使う
            for sp in (speed, speed - 1, speed + 1, speed - 2, speed + 2, speed - 3, speed + 3):
                ev_, orb_ = self.next_even(ram, sc, len(sp2) > self.started_n), self.orb_k(sc, (ram[S2 + 0x240], ram[S2 + 0x241]))
                fev_ = self.fever_formation(ram, sc, sp)
                key, entry = self.lookup(sc, pred["dir"], sp, ev_, orb_, fev_)
                if entry is not None:
                    best = (key, entry, pr, ev_, orb_, fev_)
                    break
            if best:
                break
        if best is None:
            if self.prep_last is not None:
                self.prep_last = None
            self.prep_why = "low_p" if pred["cands"][0][1] < self.PREP_MIN_P else "no_plan"
            return None
        key, entry, pr, ev_, orb_, fev_ = best
        gx, gy = self.wait_pos(entry, ev_, fev_, orb_)
        sc_ = self.parse_key(key, self.lib["speed"])[0]
        if sc_ in self.SIDE_RULE:
            gx = self._side_x(pred["dir"], gx)          # 待機位置を、編隊の向きと逆側に限る
        own_zako = any(o.kind in (1, 2, 3) for o in s.objects)
        mode = "wait"
        x, y = gx, gy
        if self.DECOY and chain_on and own_zako:
            room_r, room_l = self.FIELD_X2[1] - gx, gx - self.FIELD_X2[0]
            x = gx + self.DECOY_DX if room_r >= room_l else gx - self.DECOY_DX
            x = min(max(x, self.FIELD_X2[0]), self.FIELD_X2[1])
            mode = "decoy"
        goal = (x, y, mode, key)
        if self.prep_last is None or self.prep_last[2:] != goal[2:]:
            self.prep_since = s.frame
            self.log(f"[perfect] f={s.frame} next formation {key} ({pr:.0%}): {'decoy' if mode == 'decoy' else 'go to waiting position'} "
                     f"[now {max(abs(s.x - x), abs(s.y - y)) // DOT} dots away, own zako {sum(o.kind in (1, 2, 3) for o in s.objects)}] "
                     f"({x:#06x}, {y:#06x})" + (f", waiting position ({gx:#06x}, {gy:#06x})" if mode == "decoy" else ""))
        self.prep_last = goal
        return goal

    # 編隊が出たときの自機の位置で、ザコの位置が変わる編隊（台本の番号）。
    # 編隊 16: 黄ザコ（1 組目）の位置は、出現時の自機の X で変わる。ただし自機が 2P の正中線（X = $B400）に関して
    # 編隊の向きと逆側にいる（向き 0 なら X >= $B400、向き 1 なら X <= $B400）と、黄ザコの位置は自機によらず同じになる
    # （座標の計算の不具合とみられる。シミュレーターで確認）。手順はこの「同じになる」場合で作ってあるので、
    # 待機位置を逆側に限り、出現時に同じ側にいたらパーフェクトをあきらめる。
    STAR_FORMS = set(range(32, 40))   # 星コインを取る前提の編隊（泡の特殊編隊）
    COIN_CHASE = True                 # 星コインを取りそこねそうなら、動きを先読みして取りに行く
    COIN_X = (0x9800, 0xD000)         # コインが跳ね返る範囲（2P 側。P ROM $0237B6〜）
    COIN_Y = (0x5000, 0xA800)
    COIN_FACE_PERIOD = 40             # コインの面（点数 / 星）が入れ替わる間隔（フレーム。シミュレーターで確認）
    COIN_REACH = 4 * DOT              # これだけ近ければ取れるとみなす（目標を少し手前にする分の余裕）
    COIN_LOOK = 220                   # 何フレーム先まで先読みするか

    def _coin_observe(self, s):
        c = getattr(s, "coin", None)
        if c is None:
            return
        if self.coin_face is not None and c.face != self.coin_face:
            self.coin_flip = s.frame
        self.coin_face = c.face

    def _coin_intercept(self, s):
        """星の面のときに、自機が届くいちばん早いコインの位置 (x, y, 何フレーム後)。なければ None"""
        c = getattr(s, "coin", None)
        if c is None or c.state != 1:
            return None if c is None or c.state != 2 else (c.x, max(s.y, 0x5000), 0)   # 運ばれている間は、その下で待つ
        spd = self.cur_speed(getattr(s, "ram", None))
        x, y, dx, dy, b = c.x, c.y, c.dx, c.dy, c.bounces
        face = c.face
        # 次に面が入れ替わるフレーム（入れ替わりを見ていなければ、今から 40 フレーム以内のどこか: 安全側に今すぐとみなす）
        nxt = (self.coin_flip + self.COIN_FACE_PERIOD - s.frame) if self.coin_flip is not None else 1
        while nxt <= 0:
            nxt += self.COIN_FACE_PERIOD
        for k in range(1, self.COIN_LOOK):
            x += dx; y += dy
            if not (self.COIN_X[0] <= x <= self.COIN_X[1]):
                x = min(max(x, self.COIN_X[0]), self.COIN_X[1]); dx = -dx; b += 1
            if not (self.COIN_Y[0] <= y <= self.COIN_Y[1]):
                y = min(max(y, self.COIN_Y[0]), self.COIN_Y[1]); dy = -dy; b += 1
            if b > 5:
                return None                       # 跳ね返りが 5 回を超えると外へ出て消える
            if k == nxt:
                face = 0 if face == 2 else 2
                nxt += self.COIN_FACE_PERIOD
            if face != 2 or k + 2 >= nxt or k < nxt - self.COIN_FACE_PERIOD + 3:   # 星の面の、入れ替わった直後・直前でないとき
                continue
            # 自機は上下左右とも 1 フレームに spd 動ける（斜めは両方）
            if max(abs(x - s.x), abs(y - s.y)) <= spd * k + self.COIN_REACH:
                return (x, y, k)
        return None

    COIN_KEEP = 12 * DOT              # 点数の面のコインには、これより近づかない（点数の面で取ると、泡が外れない）

    def _coin_path(self, s, n):
        """コインのこの先 n フレームの (x, y, 面)"""
        c = s.coin
        x, y, dx, dy, face = c.x, c.y, c.dx, c.dy, c.face
        nxt = (self.coin_flip + self.COIN_FACE_PERIOD - s.frame) if self.coin_flip is not None else 10 ** 6
        while nxt <= 0:
            nxt += self.COIN_FACE_PERIOD
        out = []
        for k in range(1, n + 1):
            if c.state == 1:
                x += dx; y += dy
                if not (self.COIN_X[0] <= x <= self.COIN_X[1]):
                    x = min(max(x, self.COIN_X[0]), self.COIN_X[1]); dx = -dx
                if not (self.COIN_Y[0] <= y <= self.COIN_Y[1]):
                    y = min(max(y, self.COIN_Y[0]), self.COIN_Y[1]); dy = -dy
            if k == nxt:
                face = 0 if face == 2 else 2
                nxt += self.COIN_FACE_PERIOD
            out.append((x, y, face))
        return out

    # 星コインを取りに行く動きで、編隊ザコに触れないかを先読みで確かめる（2026-12-02 の MAME の試験: 泡の特殊編隊で、
    # コインを取りに行く途中に泡ザコに触れる被弾があった）
    COIN_SAFE_CHECK = True
    COIN_HIT_H = 10            # この フレーム以内に体力が減るなら危ない
    COIN_NEAR_H = 6            # この フレーム以内に箱のすき間が Agent.MARGIN 以下になるなら危ない

    def _coin_move_safe(self, s, b):
        if self.evaluator is None or s.regs is None:
            return True
        try:
            ev = self.evaluator(s, [[b] * self.DODGE_H])[0]
        except Exception:
            return True
        return ev[6] > self.COIN_HIT_H and ev[0] > self.COIN_NEAR_H

    def _move_to_coin(self, s, goal):
        """goal へ向かう。ただし、点数の面のコインには COIN_KEEP より近づかない（9 通りの向きを 6 フレーム先まで見る）"""
        spd = self.cur_speed(getattr(s, "ram", None))
        path = self._coin_path(s, 6)
        best = None
        for b in (0, 1, 2, 4, 8, 5, 9, 6, 10):
            vx = (spd if b & 8 else 0) - (spd if b & 4 else 0)
            vy = (spd if b & 1 else 0) - (spd if b & 2 else 0)
            safe = True
            for k, (cx, cy, face) in enumerate(path, 1):
                mx = min(max(s.x + vx * k, self.COIN_X[0]), self.COIN_X[1])
                my = min(max(s.y + vy * k, 0x5000), 0xA000)
                if face != 2 and max(abs(cx - mx), abs(cy - my)) < self.COIN_KEEP:
                    safe = False
                    break
            mx, my = s.x + vx, s.y + vy
            d = max(abs(goal[0] - mx), abs(goal[1] - my))
            key = (not safe, d)
            if best is None or key < best[0]:
                best = (key, b)
        return best[1]

    def _move_to(self, s, gx, gy):
        b = 0
        tol = DOT // 2
        if gx > s.x + tol:
            b |= 8
        elif gx < s.x - tol:
            b |= 4
        if gy > s.y + tol:
            b |= 1
        elif gy < s.y - tol:
            b |= 2
        return b
    STAR_CHECK_T = 12                 # このフレームからは、星コインがなければ（取ってもいなければ）あきらめる
    STAR_MARGIN = 10                  # 手順の star_by（星コインを取るフレーム）をこれだけ過ぎても取れていなければあきらめる

    @staticmethod
    def _star_coin(s):
        c = getattr(s, "coin", None)
        return c is not None and c.type == 0 and c.state in (1, 2)

    # 編隊が出たときの自機の側（2P の正中線 CENTER_X から見て、編隊の向きと同じ側 "same" / 反対側 "opp"）に合わせて手順を選ぶ。
    # ライブラリの "chars_side"（{キャラクター: {"same": 成功数, "opp": 成功数}}。tss_plan_faster.py sides で、その側の
    # SIDE_STARTS の 3 か所から始めて測る）を使う。主な手順（lookup が選ぶもの）がその側で SIDE_KEEP 回以上成功すれば、
    # そのまま使う。足りなければ、その側での成功数がいちばん多い手順（同じならライブラリの前のもの）を、主な手順より多いときだけ使う。
    # 自機が主な手順の待つ位置の近く（SIDE_NEAR 以内）にいれば、選び直さない。ただし、成功数を測った SIDE_STARTS の点のほうが
    # 近ければ、成功数に従う（測った点で主な手順が失敗するのに、近いからと主な手順を使い続けないように。2026-12-21）。
    # 死神・ボスの確認は、こうして 1 つに決めた手順だけで行う（先読みの回数は変わらない）。2026-12-15
    SIDE_SELECT = True
    SIDE_KEEP = 3
    SIDE_CENTER_DOTS = 4
    SIDE_NEAR = 8 * DOT        # 主な手順の待つ位置にこれだけ近ければ、選び直さない（主な手順は待つ位置から ±8 ドットで確かめてある）
    SIDE_STARTS = ((12, 0x6400), (20, 0x7200), (36, 0x8000))   # (正中線からのドット, Y)。MAME の対戦で編隊が出たときの自機の位置の中ほど
    # 接触直後（編隊ザコに触れて、移動とショットが遅い間。自機の +$78 が 0 以外。はじかれた硬直・気絶の間も含む）に編隊が出たら、
    # 側で選び直すときに、接触直後の成功数（"chars_side_slow"。tss_plan_faster.py sides --what slow で、タイマーの残り 299 の
    # 自機を SIDE_STARTS の 3 か所に置いて測る）を使う。タイマー +$76 の残りが SLOW_PICK_MIN 未満なら、手順の途中で戻るので
    # ふつうの成功数を使う。2026-12-15
    SLOW_SELECT = True
    SLOW_PICK_MIN = 150
    DEMO_SLOW = None           # デモ: 自機を接触直後にして編隊を出すときの、タイマーの残り（tss_p2_agent.py --perfect-demo-slow）

    # 手順ごとの待つ位置（"waits"。tss_plan_faster.py waits）: 自機の位置でザコの動きが変わらない編隊で、手順の待つ位置
    # （px, py）の代わりに待つと、ふつうの成功は変わらず、接触直後によく成功する位置。キャラクターごと。通常の編隊（体力がそろう
    # 編隊・フィーバー中・オーブ入りでない）の前だけ使う（その位置は通常の編隊として確かめてある）。2026-12-16
    WAIT_SELECT = True
    # "waits" に当たるフレーム基準の操作（"path"・"shots"。tss_perfect.PathController）があれば、手順の代わりにそれで動く。
    # 手順の待つ位置から接触せずに始めれば元の手順と同じに動き、接触直後（移動とショットが遅い）や待つ位置からずれた開始でも、
    # 各ショットが当たるフレームをそろえる。2026-12-16
    PATH_SELECT = True

    def _wait_rec(self, entry, even=False, fever=False, orb=None):
        if self.WAIT_SELECT and not even and not fever and orb is None:
            w = entry.get("waits", {}).get(str(self.CHAR_ALIAS.get(self.agent_char, self.agent_char)))
            if w is not None and (self.PATH_SELECT or "path" not in w):
                return w
        return None

    def wait_pos(self, entry, even=False, fever=False, orb=None):
        """手順の前に待つ位置 (x, y)。このキャラクターの "waits" があり、通常の編隊ならそこ。なければ手順の待つ位置"""
        w = self._wait_rec(entry, even, fever, orb)
        if w is not None:
            return w["x"], w["y"]
        return entry.get("px", 0xB400), entry.get("py", 0x5800)

    def set_path(self, entry, even=False, fever=False, orb=None):
        """これから始める手順 entry に、当たるフレーム基準の操作を使うか決める（make_ctl が見る）"""
        w = self._wait_rec(entry, even, fever, orb)
        self.path_for = (entry, w) if w is not None and "path" in w else None

    def make_ctl(self, entry, sim):
        """手順のコントローラー。set_path で決めた手順なら PathController"""
        pf = getattr(self, "path_for", None)
        if pf is not None and pf[0] is entry:
            return P.PathController(sim, pf[1]["path"], pf[1]["shots"], entry.get("star_at") if self.demo else None,
                                    avoid=entry.get("avoid", False))
        return make_controller(entry, sim, demo=self.demo, robust=True)

    def side_of(self, x, d):
        """編隊の向き d から見た自機の側 ("same" / "opp"、正中線から SIDE_CENTER_DOTS 以内は None) と、正中線からのドット（反対側が正）"""
        off = (x - self.CENTER_X) // DOT if d == 0 else (self.CENTER_X - x) // DOT
        if abs(off) <= self.SIDE_CENTER_DOTS:
            return None, off
        return ("opp" if off > 0 else "same"), off

    @classmethod
    def side_start_x(cls, side, d, dots):
        """その側の、正中線から dots ドットの X"""
        sign = 1 if side == "opp" else -1
        return cls.CENTER_X + (sign if d == 0 else -sign) * dots * DOT

    def is_slow(self, ram):
        """接触直後（移動とショットが遅い。はじかれた硬直・気絶の間も含む）で、タイマー +$76 の残りが SLOW_PICK_MIN 以上か"""
        if ram is None or not ram[0x5978]:
            return False
        return (ram[0x5976] << 8 | ram[0x5977]) >= self.SLOW_PICK_MIN

    def side_count(self, entry, side, slow=False):
        c = self.CHAR_ALIAS.get(self.agent_char, self.agent_char)
        v = entry.get("chars_side_slow" if slow else "chars_side", {}).get(str(c))
        return None if v is None else v.get(side)

    def near_main(self, entry, x, y, d, side, even=False, fever=False):
        """自機が主な手順の待つ位置（px/py か "waits"）の SIDE_NEAR 以内にいて、しかもその側の成功数を測った
        SIDE_STARTS のどの点よりも待つ位置に近いか（同じ距離なら待つ位置に従う。それなら選び直さない）。測った点のほうが近ければ、成功数に従う。2026-12-21"""
        wx, wy = self.wait_pos(entry, even, fever)
        dm = min(max(abs(x - entry.get("px", 0xB400)), abs(y - max(0x5000, entry.get("py", 0x5800)))),
                 max(abs(x - wx), abs(y - max(0x5000, wy))))
        if dm > self.SIDE_NEAR:
            return False
        ds = min(max(abs(x - self.side_start_x(side, d, dots)), abs(y - sy)) for dots, sy in self.SIDE_STARTS)
        return dm <= ds

    def side_pick(self, key, entry, x, d, even=False, fever=False, y=None, slow=False):
        """自機の X に合わせた手順。戻り値 (手順, 説明の文字列)。主な手順のままなら説明は None。
        体力がそろう編隊・フィーバー中は、その状態で測っていないので選ばない。slow: 接触直後（is_slow）なら、接触直後の成功数で選ぶ"""
        if not self.SIDE_SELECT or entry is None or x is None or even or fever:
            return entry, None
        side, off = self.side_of(x, d)
        if side is None:
            return entry, None
        if y is not None and self.near_main(entry, x, y, d, side, even, fever):
            return entry, None
        slow = slow and self.SLOW_SELECT
        cur = self.side_count(entry, side, slow)
        if cur is None or cur >= self.SIDE_KEEP:
            return entry, None
        best, bn = None, cur
        for e in self.lib["plans"].get(key, []):
            if e is entry or e.get("star_at") or e.get("hurt_at") or not self.char_ok(e):
                continue
            n = self.side_count(e, side, slow)
            if n is not None and n > bn:
                best, bn = e, n
        if best is None:
            return entry, None
        rc = " right after contact" if slow else ""
        return best, (f"the player is on the {side} side ({off:+d} dots from the center){rc}: use the plan that succeeds {bn}/3 "
                      f"from that side{rc} ({best.get('note', '')[:40]}) instead of the main plan ({cur}/3)")

    SIDE_RULE = {16}
    CENTER_X = 0xB400
    SIDE_MARGIN = 6 * DOT      # 正中線からこれだけ内側を目標にする

    def side_ok(self, sc, d, x):
        if sc not in self.SIDE_RULE:
            return True
        return x >= self.CENTER_X if d == 0 else x <= self.CENTER_X

    def _side_x(self, d, x):
        if d == 0:
            return max(x, self.CENTER_X + self.SIDE_MARGIN)
        return min(x, self.CENTER_X - self.SIDE_MARGIN)

    def _side_goal(self, s, sc, d, pr, key):
        """自機が正しい側（の SIDE_MARGIN 内側）にいなければ、そこへ動く目標。いればNone（ふだんどおり）"""
        tx = self._side_x(d, s.x)
        if tx == s.x:
            if self.prep_last is not None and self.prep_last[2] == "side":
                self.prep_last = None
            return None
        goal = (tx, s.y, "side", key or f"{sc}/{d}")
        if self.prep_last is None or self.prep_last[2:] != goal[2:]:
            self.prep_since = s.frame
            self.log(f"[perfect] f={s.frame} next formation {sc}/{d} ({pr:.0%}): move to the {'right' if d == 0 else 'left'} "
                     f"half (formation {sc} needs the player on the side opposite to its direction)")
        self.prep_last = goal
        return goal

    def latch_menu_c(self, ram):
        """考えないフレーム（処理の途中・追いつき）でも呼ぶ。練習メニューの C が押されたフレームなら True（呼んだ側はそのフレームで step を呼ぶ。
        C は 1 フレームしか見えないので、処理落ちのときに見落とさないように。次のフレームに回すと、ゲームがもう編隊を始めていて、
        出し直した編隊が終わらなくなる（$x50A が 1 のまま）ことがある）"""
        return bool(self.menu and ram is not None and ram[self.ZAKO_MODE] == 2 and (ram[0xFD97] | ram[0xFD9D]) & 0x40)

    def _menu_step(self, s, ram, in_round):
        """練習メニュー（ZAKO = BLOK）: C が押されたら、選ばれた編隊を 2P 側へ出して手順を実演する"""
        self.menu_restore = False
        if not in_round or ram[self.ZAKO_MODE] != 2:
            return None
        if not ((ram[0xFD97] | ram[0xFD9D]) & 0x40):      # C を押したフレーム（$10FD97 / $10FD9D: 今押されたボタン）
            return None
        sc, sp, d, orb = ram[self.BK_SCRIPT], ram[self.BK_SPEED], ram[self.BK_LR] & 1, ram[self.BK_ORB]
        key = self.key_of(sc, d, sp)
        even = ram[self.BK_HPSAME] == 1
        # HOSHI（オーブ）= 1〜4: ゲームは $x240 = 1、$x241 = HOSHI − 1 にして出す（P ROM $02B948〜）。印の付いたザコの
        # HOSHI 匹目がオーブになる。2P も同じにし、オーブ入りで確かめた手順（lookup の orb）を使う
        k = self.orb_k(sc, (1, orb - 1)) if orb else None
        if orb and even:
            self.log(f"[perfect] menu: {key} with orb {orb} and HP-SAME 1 — no plans checked for both (skip)")
            return None
        if k is not None:
            key, entry = self.lookup(sc, d, sp, False, k)
            if entry is None:
                self.log(f"[perfect] menu: no usable plan for {key} with orb {orb} (BLOK {sc} SPEED {sp} L-R {d})")
                return None
            self.set_path(entry, False, False, k)
            self._inject(key, entry, even=False, orb=k)
            self.pending_start, self.pending_orb = (key, entry, s.frame), k
            b0 = self._pre_start(entry)
            self.log(f"[perfect] menu: BLOK {sc} SPEED {sp} L-R {d} HOSHI {orb} NOFEVER {ram[self.BK_NOFEVER]} -> {key} (orb K = {k})")
            return b0
        plans = self.lib["plans"].get(key)
        if not plans:
            self.log(f"[perfect] menu: no plan for {key} (BLOK {sc} SPEED {sp} L-R {d})")
            return None
        # HP-SAME = 1（改造したトレーナー ROM）: ゲームは体力がそろう編隊（$x512 = 1）として出す。2P も同じにし、
        # 体力がそろう編隊として確かめた手順（"chars_even"）だけを使う
        if even:
            plans = [e for e in plans if not e.get("star_at") and not e.get("hurt_at") and self.char_ok(e, True)]
            if not plans:
                self.log(f"[perfect] menu: no usable plan for {key} as a same-HP formation (HP-SAME 1)")
                return None
        # フィーバー中: 泡ザコが普通のザコとして出るので、フィーバー中として確かめた手順（"chars_fever"）だけを使う
        fever = not even and self.fever_formation(ram, sc, sp)
        if fever:
            plans = [e for e in plans if not e.get("star_at") and not e.get("hurt_at") and self.char_ok(e, False, True)]
            if not plans:
                self.log(f"[perfect] menu: no usable plan for {key} in fever (timer {self.fever_timer(ram)})")
                return None
        entry = plans[self.fails.get(key, 0) % len(plans)]
        # ゲームも 2P 側に同じ編隊を入れるが（待っているとき）、手順を作ったときと同じ始まりにするため、こちらで出し直す
        self.set_path(entry, even, fever)
        self._inject(key, entry, even=even)
        self.pending_start, self.pending_orb = (key, entry, s.frame), None
        b0 = self._pre_start(entry)
        self.log(f"[perfect] menu: BLOK {sc} SPEED {sp} L-R {d} HP-SAME {int(even)} -> {key}"
                 + (f" (fever, timer {self.fever_timer(ram)}: chars_fever)" if fever else ""))
        return b0

    def _pre_start(self, entry):
        """書き込んだ局面（手順の 0 フレーム目）で返す入力。この入力は編隊が出る 1 フレーム目に効く。
        0 を返すと 1 フレーム目の入力が抜ける（2026-12-05: 練習メニューでこれが抜けていて、
        29/0@17 などがシミュレーターではパーフェクトなのに実機で失敗した）"""
        self.pre_ctl = None
        if self.PLAN_LEAD <= 0:
            return 0
        self.pre_ctl = self.make_ctl(entry, self.shim)
        # 書き込んだ後の局面（自機の位置など）で入力を決める。届いた RAM は書き込む前のもので、自機は前の位置にいる
        ram0 = self.shim.ram
        r = bytearray(ram0)
        for addr, data in self.shim.writes:
            a = addr - 0x100000
            if 0 <= a and a + len(data) <= len(r):
                r[a:a + len(data)] = data
        self.shim.ram = bytes(r)
        try:
            return plan_bits(self.pre_ctl, 0)[0]
        finally:
            self.shim.ram = ram0

    def _clean(self, ram):
        """デモ: 2P のフィールドから死神・送られた攻撃を消す（手順を作ったときと同じ、編隊だけの状況にする）"""
        for i in range(30):
            o = 0x3400 + i * 0x100
            if ram[o + 0x28] and ram[o + 0x7B] in (5, 9, 10, 11, 12):
                self.shim.u.mem_write(0x100000 + o + 0x28, b"\0")

    DODGE = False              # 危ない物体が近づいたら、すぐ手順をやめず、かわしてから戻る（tss_dodge.py の表を使う）
    DODGE_H = 24               # 先読みのフレーム数（tss_p2_agent.Agent.H と同じ）
    # 危ない物体が近いときに手順を続ける条件。True: 先読みで体力が減らないことに加えて、当たり判定の箱のすき間が
    # Agent.MARGIN（3 ドット）以下にならないこと（ぎりぎりかすめる手順は続けない。先読みの入力と実際の入力の
    # わずかなずれで当たるため）。False: 体力が減らなければ続ける（以前の動き）
    CONTINUE_MARGIN = True
    # CONTINUE_MARGIN のときの、箱のすき間の下限（これ以下になるなら続けない）。以前は Agent.MARGIN（3 ドット）を使っていた。
    # 3 ドットは先読みの入力が実際より 1 フレーム早かったずれ（2026-12-03 に直した）の分の余裕で、直した後は、記録の局面からの
    # 8 フレーム先の自機の位置の予測が実際と 907 回中 907 回一致した。3 ドットのままだと、実際には当たらない 2〜3 ドットの
    # すき間でも手順をやめてしまう（MAME の試験で、続けていればパーフェクトだった場面があった）ので、小さくする
    CONTINUE_GAP = 1 * DOT
    PLAYER_SPEED = 0xD0        # 自機の 1 フレームの移動量（--rom がないときの見積もり用）

    hint_t = None

    def next_hint(self, bits=None):
        """次のフレーム（手順の時刻 t + 1）に返すと見込む入力。手順を実行していないときは None（エージェントの見込みを使う）。
        かわしている・ずれている・待っている最中は、その動きを続ける入力。それ以外は手順のコントローラーの写しを 1 フレーム
        進めた入力（ショットを撃つかの確かめ _filter_fire はしない）。コントローラーには、自機が今の入力 bits で 1 フレーム
        動いた位置を見せる（今の位置のままだと、目標の前後で左右が入れ替わる・止まる動きを見込めない）。step の後に呼ぶ"""
        if not self.active or self.hint_t is None:
            return None
        tn = self.hint_t + 1
        if self.dodging is not None:
            dir_, until, back = self.dodging[:3]
            if tn < until:
                return dir_
            if tn < back:
                return 0
        if self.pre_dodge is not None and tn >= self.pre_dodge[0]:
            return self.pre_dodge[1]
        from tss_dodge import clone_controller
        c = clone_controller(self.lure if self.lure is not None else
                             self.oneshot if getattr(self, "oneshot", None) is not None else self.active[2])
        ram0 = self.shim.ram
        if bits and bits & 0x0F and ram0 is not None and len(ram0) >= 0x10000:
            v = self.cur_speed(ram0)
            y, x = struct.unpack(">HH", ram0[0x5900:0x5904])
            x0, x1, y0, y1 = P.PlanController.FIELD
            x = min(max(x + (v if bits & 8 else 0) - (v if bits & 4 else 0), x0), x1)
            y = min(max(y + (v if bits & 1 else 0) - (v if bits & 2 else 0), y0), y1)
            m = bytearray(ram0)
            m[0x5900:0x5904] = struct.pack(">HH", y, x)
            self.shim.ram = bytes(m)
        try:
            return plan_bits(c, tn)[0]
        finally:
            self.shim.ram = ram0

    def _plan_inputs(self, s, ctl, t, n):
        """手順をそのまま続けた場合の、この先 n フレームの入力（シミュレーターでコントローラーの写しを動かして求める）"""
        from tss_dodge import clone_controller
        c = clone_controller(ctl)
        c.sim = self.plan_sim
        out = []

        # 先読みの i フレーム目（1 から）の前の局面は、エージェントの時刻 t + i - 1 の局面。エージェントがその時刻に返す入力
        # （plan_bits）は、ゲームでは次の処理（= 先読みの i フレーム目）から効くので、i フレーム目には時刻 t + i - 1 に返す入力を与える
        # （2026-12-03: 以前は t + i の入力を与えていて、自機が実際より 1 フレーム先に動く予測になっていた）
        def inp(i):
            b = plan_bits(c, t + i - 1)[0]
            out.append(b)
            return b
        P.run_quiet(self.plan_sim, s.ram, s.regs, n, inp)
        out += [0] * (n - len(out))
        return out[:n]

    # 死神: 手順を始める前に、手順の途中で死神が自機に届くかを予測する
    #   自機の動き: 手順の通り道（tss_plan_paths.py で作った perfect/tss_plan_paths.json。シミュレーターで手順を実行した
    #   ときの自機の位置）。手順の通り道がなければ、手順の始まりの位置（px, py）にとどまるとみなす。
    #   死神の動き: tss_p2_agent.death_arrival（predict_deaths。ゲーム全体が止まっている間も考える）。
    #   編隊が終わるまで（t_end + DEATH_AFTER）に、箱のすき間が DEATH_MARGIN 以下になる死神があれば、手順を始めない。
    DEATH_CHECK = True
    DEATH_MARGIN = 4 * DOT     # 手順の通り道と実際の動きのずれの分の余裕
    DEATH_AFTER = 20           # 編隊が終わった後も、これだけのフレームは調べる（手順の終わりの位置で）

    def _death_check(self, s, key, entry):
        """死神が手順の途中で届くなら、その説明の文字列。届かなければ None"""
        if not s.deaths or self.death_arrival is None:
            return None
        pp = self.plan_paths.get(key, entry, self.lib["plans"].get(key, [])) if self.plan_paths is not None else None
        if pp is not None:
            t_end, at = pp
            how = "along the plan's path"
        else:
            px, py = entry.get("px", 0xB400), max(0x5000, entry.get("py", 0x5800))
            t_end, at = (entry.get("perfect_at") or 300), (lambda t: (px, py))
            how = "at the plan's start position (no path)"
        # 手順の始まりに自機が待機位置から離れていることがある（手順は近づき方を持っている）。今の位置から、自機の速さで
        # 手順の通り道へ近づいていくとみなす（t フレームで、X・Y それぞれ速さ × t まで）
        v = self.cur_speed(s.ram)
        x0, y0 = s.x, s.y

        def me_at(t, _at=at):
            tx, ty = _at(t)
            lim = v * t
            return x0 + max(-lim, min(lim, tx - x0)), y0 + max(-lim, min(lim, ty - y0))
        ag = self.agent
        info = self.death_arrival(s, t_end + self.DEATH_AFTER, me_path=me_at, margin=self.DEATH_MARGIN,
                                  freeze=(ag.freeze_left if ag is not None else 0))
        hits = [(r["hit_t"], r["slot"]) for r in info if r["hit_t"] is not None]
        self.death_checks += 1
        if not hits:
            self.log(f"[perfect] formation {key}: {len(info)} reaper(s) on the field, but none reaches the player {how} "
                     f"before the formation ends (t={t_end}): start the plan")
            return None
        t, slot = min(hits)
        return f"a reaper (slot {slot}) would reach the player at t={t} {how} (the formation ends at t={t_end})"

    # 死神（手順の実行中）: 手順を始めるときに届かなかった死神も、手順の途中で新しく出る・かわした後で通り道がずれるなどで
    # 届くことがある（2026-12-07 の試験: 31/1 の手順の途中、t=84 にかわした後に手順へ戻り、t=111 に死神に捕まった。
    # 手順の実行中は、ふだんの動きの死神の判断（ボム・逃げる方向）が働かない）。
    # DEATH_RUN_EVERY フレームごとに、今の位置から手順の残りの通り道（_death_check と同じ近づき方）を進むとして死神の到達を
    # 予測し、DEATH_RUN_SOON フレーム以内に届くなら、手順をやめる（--no-death-run で止める）
    DEATH_RUN = True
    DEATH_RUN_EVERY = 4
    DEATH_RUN_SOON = 45
    DEATH_RUN_MARGIN = 4 * DOT

    def _death_run(self, s, key, entry, t):
        """手順の実行中: 死神が DEATH_RUN_SOON フレーム以内に届くなら、その説明の文字列。届かなければ None"""
        if self.death_arrival is None:
            return None
        pp = self.plan_paths.get(key, entry, self.lib["plans"].get(key, [])) if self.plan_paths is not None else None
        x0, y0 = s.x, s.y
        if pp is not None:
            at = pp[1]
            v = self.cur_speed(s.ram)

            def me_at(u, _at=at):
                tx, ty = _at(t + u)
                lim = v * u
                return x0 + max(-lim, min(lim, tx - x0)), y0 + max(-lim, min(lim, ty - y0))
            how = "along the rest of the plan's path"
        else:
            me_at = (lambda u: (x0, y0))
            how = "staying here (no path)"
        ag = self.agent
        info = self.death_arrival(s, self.DEATH_RUN_SOON, me_path=me_at, margin=self.DEATH_RUN_MARGIN,
                                  freeze=(ag.freeze_left if ag is not None else 0))
        hits = [(r["hit_t"], r["slot"]) for r in info if r["hit_t"] is not None]
        if not hits:
            return None
        u, slot = min(hits)
        return f"a reaper (slot {slot}) would reach the player in {u} frames {how}"

    # ボス: 手順を始める前に、手順どおりに動いたときに、ボスの本体（種類 20）・ダメージを受ける部分（21）が自機に近づくかを
    # 先読みする（2026-12-04 のテストプレイ: 次の編隊の待機位置が、真下へ降りてくるボスの通り道にあり、そのまま手順を
    # 始めて、ボスに当たった）。ボスが自機のフィールドにいるときだけ調べる。自機の動きは、手順のコントローラーを
    # シミュレーターで動かしたもの（今の位置から始まる）。先読みは編隊の終わり + BOSS_AFTER フレームまで（BOSS_LOOK まで）。
    # 箱のすき間が BOSS_MARGIN 以下になるなら、手順を始めない
    BOSS_CHECK = True
    BOSS_KINDS = (20, 21)
    BOSS_MARGIN = 6 * DOT
    BOSS_AFTER = 20
    BOSS_LOOK = 200

    def _boss_check(self, s, key, entry, first_now):
        """ボスが手順の途中で自機に近づくなら、その説明の文字列。近づかなければ None"""
        if self.plan_sim is None or s.regs is None or s.ram is None:
            return None
        if not any(o.kind in self.BOSS_KINDS for o in s.objects):
            return None
        pp = self.plan_paths.get(key, entry, self.lib["plans"].get(key, [])) if self.plan_paths is not None else None
        t_end = pp[0] if pp is not None else (entry.get("perfect_at") or 300)
        n = max(1, min(self.BOSS_LOOK, t_end + self.BOSS_AFTER))
        sim = self.plan_sim
        try:
            c = make_controller(entry, sim, demo=self.demo, robust=True)
        except Exception:
            return None
        t0 = 0 if first_now else 1                 # この局面の手順のフレーム（step と同じ）

        def inp(i):
            tt = t0 + i - 1
            return plan_bits(c, tt)[0]
        self.boss_checks += 1
        try:
            frames = sim.predict_run(s.ram, s.regs, n, kinds=self.BOSS_KINDS, p2_input=inp)
        except Exception as e:
            self.log(f"[perfect] formation {key}: boss check failed ({e})")
            return None
        path, boxes = sim.last_player_path, sim.last_boxes
        me_def = (-3 * DOT, 3 * DOT, -3 * DOT, 3 * DOT)
        ob_def = (-16 * DOT, 16 * DOT, -16 * DOT, 16 * DOT)

        def gap(ax, ay, ab, bx, by, bb):
            gx = max(bx + bb[2] - (ax + ab[3]), ax + ab[2] - (bx + bb[3]))
            gy = max(by + bb[0] - (ay + ab[1]), ay + ab[0] - (by + bb[1]))
            return max(gx, gy)
        for i, objs in enumerate(frames):
            if i >= len(path):
                break
            mx, my = path[i]
            bx = boxes[i] if i < len(boxes) else {}
            mb = bx.get("me") or me_def
            for slot, kind, ox, oy, hp in objs:
                g = gap(mx, my, mb, ox, oy, bx.get(slot) or ob_def)
                if g <= self.BOSS_MARGIN:
                    return (f"the boss (kind {kind}) would come {max(0, g) // DOT} dots near the player at t={t0 + i + 1} "
                            f"along the plan (the formation ends at t={t_end})")
        self.log(f"[perfect] formation {key}: the boss is on the field, but it does not come near the plan "
                 f"(checked {len(frames)} frames)")
        return None

    # 手順の途中で飛び出す放物線の攻撃（kind 10〜12）の狙いをそらす
    #   攻撃は、出てから 27 回待ち、飛び出したフレームの自機の X を狙う（tss_p2_agent.Agent.lure_goal を参照）。
    #   飛び出したときの横の速さは「(狙う X - 今の X) / T」（T はその攻撃が自機の高さまで来るフレーム数）、縦の速さは
    #   自機の位置によらない（シミュレーターで確かめた）。そのため、飛び出したときの自機の X が d ずれると、
    #   飛び出してから τ フレーム後の攻撃の X は d × τ / T ずれる。
    #   1. 攻撃が出たら（手順の実行中か、始まる前に出て手順の途中で飛び出すもの）、手順をそのまま続けた場合を
    #      飛び出しの後まで一度だけ先読みする（自機の通り道と攻撃の通り道）
    #   2. 攻撃が自機に AIM_SAFE より近づくなら、かわす表（tss_dodge）で許される横向きのずれ（k フレーム）のうち、
    #      飛び出す瞬間にずれ終わるものについて、上の式で攻撃の通り道を求め直し、いちばん離れるものを選ぶ
    #   3. 飛び出す k フレーム前から、その向きを押す（撃たない）。そのあと手順に戻る
    BUBBLE12 = True            # 編隊 12 の泡の外し漏らしの確認（tss_bubble12.py）
    AIM_DODGE = True
    AIM_DRY = False            # 試験用: 予測だけして、ずれない
    AIM_AFTER = 110            # 飛び出した後、何フレームまで先読みするか
    AIM_SAFE = 20 * DOT        # 攻撃との距離がこれより近づくなら、狙いをそらす
    AIM_GAIN = 6 * DOT         # そらしたときに、少なくともこれだけ離れるものだけ使う
    AIM_DIRS = (4, 8, 5, 9)    # 左・右・左上・右上
    # 式のふるい（2026-12-18。--no-aim-prefilter で止める）: 飛び出す前の攻撃（kind 10・11）が手順の通り道に近づく見込みを、
    # 先読みの前に式（tss_attack_formula.hit_chance）で出し、AIM_PRE_P より小さければ先読みしない（狙いをそらす必要がない）。
    # 式が分かるのは飛び方・飛ぶ時間・狙う位置の決まりで、狙う X の乱数のずれと、途中で壊されることは分からない
    # （見込みはその乱数を足し合わせたもの）。式 1 回は約 0.1 ms、先読み 1 回は約 5 ms（記録 7 本と先読みで確かめた）。
    # 自機の通り道は手順の通り道（tss_plan_paths。_death_run と同じく、今の位置から自機の速さで近づいていくとみなす）。
    # 通り道のずれの分、近づく距離は AIM_SAFE より AIM_PRE_PAD 広くとる。
    # AIM_PRE_DRY: 試験用。見込みを数えるだけで先読みは省かず、先読みの結果と見比べる（--aim-pre-dry）
    # AIM_PRE_DEV: 今の自機が手順の通り道からこれより離れているときは、式を使わず先読みする（2026-12-18 の試験（15 局）で、
    # 式が見逃した 5 個は、どれも待機位置から 23〜76 ドット離れて始めた手順か、かわした後の手順の途中だった）
    AIM_PREFILTER = True
    AIM_PRE_P = 0.03
    AIM_PRE_PAD = 6 * DOT
    AIM_PRE_DEV = 8 * DOT
    AIM_PRE_DRY = False

    # かわす・ずれる・待つ動きの最中の確かめ直し（MOVE_RECHECK フレームごと。0 で止める。--no-move-recheck）:
    # 今の局面から、残りの動き + MOVE_RECHECK_TAIL フレームを先読みし、体力が減るなら、その動きをやめて
    # _dodge_decision で選び直す（手順を続ける・別のかわし方・手順をやめてふだんの避け方）。
    # 攻撃の狙いをそらすずれ（AIM_DODGE）は、ずれ始める局面でも確かめ直す。今すぐずれる場合と、返事が MOVE_START_LAG フレーム
    # 遅れてずれ始める場合のどちらかで体力が減るなら、ずれない。
    # 毎フレーム確かめる（2026-12-08 の被弾の局面で、3 フレームごとでは当たると分かった次のフレームに当たり、間に合わなかった）
    MOVE_RECHECK = 1
    MOVE_RECHECK_TAIL = 4
    MOVE_START_LAG = 2
    # 攻撃の狙いをそらす検討（_aim_plan）は、1 フレームに AIM_PER_FRAME 個まで。このフレームの持ち時間（FRAME_BUDGET）の
    # 残りが AIM_MIN_LEFT 秒より少ないときは、次のフレームに回す（2026-12-08 の被弾: かわし終わりの確認・攻撃 2 つの検討・
    # 手順の確認が同じフレームに重なり、返事が 2 フレーム遅れた）
    AIM_PER_FRAME = 1
    AIM_MIN_LEFT = 0.015
    AIM_MIN_SOFT = 0.008       # 目安の時間（FRAME_SOFT）の残りがこれより少なければ、次のフレームへ回す（2026-12-09）

    def _shift_hits_now(self, s, ctl, t, d, k):
        """今（手順の t フレーム目）から d を k フレーム押して手順に戻る動きで、体力が減るか（返事が MOVE_START_LAG フレーム
        遅れて、その間は手順どおりに動く場合も調べる）"""
        if self.plan_sim is None or s.regs is None:
            return False
        try:
            lead = self._plan_inputs(s, ctl, t, self.MOVE_START_LAG) if self.MOVE_START_LAG else []
            for pre in ([d] * k, list(lead) + [d] * k):
                if self._return_run(s, ctl, t, pre, len(pre) + self.MOVE_RECHECK_TAIL)[0]:
                    return True
                if not self.MOVE_START_LAG:
                    break
        except Exception as e:
            self.log(f"[perfect] shift check failed ({e})")
        return False

    def _move_recheck(self, s, key, ctl, t):
        """かわしている・ずれている・待っている最中の確かめ直し。続けてよければ None。体力が減るなら、その動きをやめて
        _dodge_decision の答え（"continue" / (方向, k)）か、手順をやめるなら "stop" を返す"""
        if self.plan_sim is None or s.regs is None:
            return None
        self.move_check_next = t + self.MOVE_RECHECK
        dir_, until, back, waited = self.dodging
        pre = [dir_] * max(0, until - t) + [0] * max(0, back - max(t, until))
        self.move_stats["checked"] += 1
        try:
            hurt = self._return_run(s, ctl, t, pre, len(pre) + self.MOVE_RECHECK_TAIL)[0]
        except Exception as e:
            self.log(f"[perfect] move check failed ({e})")
            return None
        if not hurt:
            return None
        from tss_dodge import DIR_NAME
        self.move_stats["stopped"] += 1
        what = f"{DIR_NAME.get(dir_, dir_)} for {until - t} more frames" if t < until else f"waiting {back - t} more frames"
        self.log(f"[perfect] formation {key}: t={t} the current move ({what}) would be hit: stop it and choose again")
        self.dodging = None
        self.safe_until = -1
        act = self._dodge_decision(s, key, ctl, t, why="a hit ahead on the current move")
        return "stop" if act is None else act

    def _aim_check(self, s, key, ctl, t):
        ag = self.agent
        if ag is None or self.plan_sim is None or s.regs is None or self.dodge_table is None or self.pre_dodge is not None:
            return
        if self.AIM_PER_FRAME and (self._time_left() < self.AIM_MIN_LEFT or self._soft_left() < self.AIM_MIN_SOFT):
            self.aim_stats["deferred"] += 1
            return
        n_checked = 0
        for slot, a in list(ag.att_track.items()):
            if slot in self.aim_checked or a["launch"] is not None or a["appear"] is None:
                continue
            pre = None
            if self.AIM_PREFILTER:
                lin = a["appear"] + ag.LAUNCH_WAIT - ag.logic_t
                if lin >= 11:
                    t0 = time.perf_counter()
                    try:
                        pre = self._aim_pre(s, key, t, slot, lin)
                    except Exception as e:
                        self.log(f"[perfect] aim prefilter failed ({e})")
                    if pre is not None:
                        self.aim_pre_stats["formula_s"] += time.perf_counter() - t0
                        self.aim_pre_stats["n_formula"] += 1
                    if pre is not None and pre < self.AIM_PRE_P and not self.AIM_PRE_DRY:
                        self.aim_checked.add(slot)
                        self.aim_stats["prefiltered"] += 1
                        continue
            if self.AIM_PER_FRAME and n_checked >= self.AIM_PER_FRAME:
                self.aim_stats["deferred"] += 1
                return
            self.aim_checked.add(slot)
            lin = a["appear"] + ag.LAUNCH_WAIT - ag.logic_t          # 飛び出すまで（ゲームの処理の回数）
            if lin < 11:
                continue                                              # ずれる時間がない
            self.aim_stats["checked"] += 1
            n_checked += 1
            self._aim_last_d0 = None
            t0 = time.perf_counter()
            r = self._aim_plan(s, key, ctl, t, slot, lin)
            self.aim_pre_stats["sim_s"] += time.perf_counter() - t0
            self.aim_pre_stats["n_sim"] += 1
            if pre is not None:
                # 式の見込みと先読みの結果を見比べる（先読みで近づかなかった・飛び出しが見えなかったものは「離れる」）
                d0 = self._aim_last_d0
                near = d0 is not None and d0 < self.AIM_SAFE
                band = "p<0.03" if pre < 0.03 else ("p<0.1" if pre < 0.1 else ("p<0.3" if pre < 0.3 else "p>=0.3"))
                k_ = f"{band} sim {'near' if near else 'far'}"
                self.aim_pre_stats[k_] = self.aim_pre_stats.get(k_, 0) + 1
                if near and pre < self.AIM_PRE_P:
                    self.log(f"[perfect] formation {key}: t={t} aim prefilter would have missed attack (slot {slot}): "
                             f"formula {pre:.3f}, prediction {d0 // DOT} dots; {self._aim_pre_dbg} / sim {self._aim_last_dbg}")
            if r is not None:
                a["aim"] = "dry" if self.AIM_DRY else "shifted"
                if not self.AIM_DRY:
                    self.pre_dodge = r
                    return

    def _aim_pre(self, s, key, t, slot, lin):
        """式のふるい: 飛び出す前の攻撃（枠 slot。lin 回後に動き出す）が、手順の通り道に AIM_SAFE + AIM_PRE_PAD より
        近づく見込み（0〜1）。式で扱えない攻撃（kind 12・飛び方 3 以上）や、手順の通り道がないときは None"""
        if s.ram is None or self.active is None or self.plan_paths is None:
            return None
        o = P.P2F + slot * 0x100
        b = bytes(s.ram[o:o + 0x100])
        if not b[0x28] or b[0x7B] not in (10, 11) or b[0xA1] > 2 or AF.s(b, 0x0C) or AF.s(b, 0x0E):
            return None
        pp = self.plan_paths.get(key, self.active[1], self.lib["plans"].get(key, []))
        if pp is None:
            return None
        at = pp[1]
        v = self.cur_speed(s.ram)
        x0, y0 = s.x, s.y
        px, py = at(t)
        if max(abs(x0 - px), abs(y0 - py)) > self.AIM_PRE_DEV:
            self.aim_pre_stats["off_path"] = self.aim_pre_stats.get("off_path", 0) + 1
            return None
        n = lin + self.AIM_AFTER
        path = []
        for u in range(n + 1):
            tx, ty = at(t + u)
            lim = v * u
            path.append((x0 + max(-lim, min(lim, tx - x0)), y0 + max(-lim, min(lim, ty - y0))))
        # 先読みの「飛び出した」は、動き出したフレーム（lin）。式の rem は速さが決まる 1 フレーム前
        p, _ = AF.hit_chance(b, path, near=self.AIM_SAFE + self.AIM_PRE_PAD, n=n, rem=max(1, lin - 1))
        self._aim_pre_dbg = (f"type {b[0xA1]} kind {b[0x7B]} a3 {b[0xA3]} a8 {b[0xA8]} pos ({AF.w(b, 2):#06x},{AF.w(b, 0):#06x}) "
                             f"lin {lin} me ({x0:#06x},{y0:#06x}) path@launch ({path[lin - 2][0]:#06x},{path[lin - 2][1]:#06x}) "
                             f"path@end ({path[-1][0]:#06x},{path[-1][1]:#06x})")
        return p

    def _aim_plan(self, s, key, ctl, t, slot, lin):
        from tss_dodge import clone_controller
        c = clone_controller(ctl)
        c.sim = self.plan_sim

        # 先読みの i フレーム目（1 から）の前の局面は、エージェントの時刻 t + i - 1 の局面。エージェントがその時刻に返す入力
        # （plan_bits）は、ゲームでは次の処理（= 先読みの i フレーム目）から効くので、i フレーム目には時刻 t + i - 1 に返す入力を与える
        # （2026-12-03: 以前は t + i の入力を与えていて、自機が実際より 1 フレーム先に動く予測になっていた）
        def inp(i):
            return plan_bits(c, t + i - 1)[0]
        n = lin + self.AIM_AFTER
        sim = self.plan_sim
        keep, sim.record_boxes = sim.record_boxes, False        # 使うのは、攻撃の物体と自機の位置だけ
        try:
            pred = sim.predict_run(s.ram, s.regs, n, kinds=(10, 11, 12), p2_input=inp)
        finally:
            sim.record_boxes = keep
        me = sim.last_player_path
        att = []
        for fr in pred:
            p = [(x, y) for sl, k_, x, y, hp in fr if sl == slot]
            if not p:
                break
            att.append(p[0])
        m = min(len(att), len(me))
        L = next((i for i in range(1, m) if att[i] != att[i - 1]), None)      # 飛び出したフレーム（先読みの番号）
        if L is None:
            return None
        dist = lambda i, ax, mx_: max(abs(ax - mx_), abs(att[i][1] - me[i][1]))
        d0 = min((dist(i, att[i][0], me[i][0]) for i in range(L, m)), default=1 << 30)
        self._aim_last_d0 = d0
        i0 = min(range(L, m), key=lambda i: dist(i, att[i][0], me[i][0]), default=L)
        self._aim_last_dbg = (L, me[L - 1], i0, att[i0] if i0 < m else None, me[i0] if i0 < m else None)
        if d0 >= self.AIM_SAFE:
            return None
        self.aim_stats["danger"] += 1
        # T: 飛び出したときの自機の高さまで、攻撃が降りてくるまでのフレーム数
        my = me[L - 1][1]
        T = next((i - L for i in range(L + 1, len(att)) if att[i - 1][1] >= my > att[i][1]), None)
        if not T or T < 10:
            return None
        tL = t + L                                    # 手順のフレームでの飛び出し
        cands_ = []
        speed = self.cur_speed(s.ram)
        best = None
        for k in (10, 20):
            a0 = tL - k
            if a0 <= t:
                continue
            for d, kk in self.dodge_table.allowed(key, a0, self.active[1] if self.active else None):
                if kk != k or d not in self.AIM_DIRS:
                    continue
                sh = speed * k * (1 if d & 8 else -1)
                # ずれている間は sh まで広がり、戻る間（k フレーム）に 0 へ戻るとみなす
                def me_x(i):
                    j = i - (L - k)
                    if j <= 0:
                        return me[i][0]
                    if j <= k:
                        return me[i][0] + sh * j // k
                    return me[i][0] + sh * max(0, 2 * k - j) // k
                dmin = min(dist(i, att[i][0] + sh * (i - L) // T, me_x(i)) for i in range(max(1, L - k), m))
                cands_.append((dmin, a0, d, k))
        need = max(self.AIM_SAFE, d0 + self.AIM_GAIN)
        best = None
        unsafe = 0
        for c_ in sorted(cands_, reverse=True):
            if c_[0] < need:
                break
            if self.AIM_SAFE_CHECK and not self._shift_safe(s, ctl, t, c_[1], c_[2], c_[3]):
                unsafe += 1                   # ずれた先でザコ（や攻撃）に触れる
                continue
            best = c_
            break
        if best is None and unsafe:
            self.aim_stats["no_shift"] += 1
            self.agent.att_track[slot]["aim"] = "noshift"
            self.log(f"[perfect] formation {key}: t={t} attack (slot {slot}) launching at t={tL} will come {d0 // DOT} dots "
                     f"near the plan; every shift that helps would touch a zako ({unsafe} tried)")
            return None
        if best is None and cands_:
            best = max(cands_)
        if best is None or best[0] < need:
            self.aim_stats["no_shift"] += 1
            self.agent.att_track[slot]["aim"] = "noshift"
            self.log(f"[perfect] formation {key}: t={t} attack (slot {slot}) launching at t={tL} will come {d0 // DOT} dots "
                     f"near the plan; no shift helps" + (f" (best {best[0] // DOT} dots)" if best else ""))
            return None
        dmin, a0, d, k = best
        return (a0, d, k, f"attack (slot {slot}) launching at t={tL} would come {d0 // DOT} dots near the plan "
                          f"(after shifting: {dmin // DOT} dots)")

    # 攻撃の狙いをそらすために横へずれるとき、ずれた先でザコや攻撃に触れないかを先読みで確かめる
    # （2026-12-02 の MAME の試験: --prep で手順を待つ位置の近くから始めるようになると、ずれた先でザコに触れる被弾が増えた）
    AIM_SAFE_CHECK = True
    SHIFT_CONTACT = 7 * DOT    # ずれている間〜戻った後しばらく、編隊ザコの中心とこれより近づくなら、触れるとみなす
    # 戻った後も、これだけのフレームは調べる。12 → 24（2026-12-06 の 1.2.1 との対戦のリプレイ: ずれた・かわした後に手順へ戻り、
    # 確かめた範囲のすぐ後で、落ちてくる攻撃の下へ入って被弾していた）
    SHIFT_AFTER = 24
    # 返事が遅れると、横へずれる入力がそのまま数フレーム残る（2026-12-03 のテストプレイ: ザコの列の方へずれた後、
    # 返事の遅れで戻るのが遅れ、ザコに触れた）。ずれる長さを SHIFT_LAG フレーム延ばした場合も、同じ基準で確かめる
    SHIFT_LAG = 4

    def _shift_path(self, s, ctl, t, a0, d, k, plan_only=False, lag=0):
        """a0（手順のフレーム）から d を k フレーム押し（plan_only なら手順どおり）、その後は手順に戻る動きを先読みする。
        (体力が減ったか, a0 から a0 + k + SHIFT_AFTER までの、編隊ザコの中心との最も近い距離)"""
        from tss_dodge import clone_controller
        sim = self.plan_sim
        rd = sim.u.mem_read
        c = clone_controller(ctl)
        c.sim = sim
        life0 = s.ram[LIFE]
        st = {"hurt": False, "min": 1 << 30}
        end = a0 + k + lag + self.SHIFT_AFTER

        # 先読みの i フレーム目（1 から）の前の局面は、エージェントの時刻 t + i - 1 の局面。エージェントがその時刻に返す入力
        # （plan_bits）は、ゲームでは次の処理（= 先読みの i フレーム目）から効くので、i フレーム目には時刻 t + i - 1 に返す入力を与える
        # （2026-12-03: 以前は t + i の入力を与えていて、自機が実際より 1 フレーム先に動く予測になっていた）
        def inp(i):
            tt = t + i - 1
            if tt > a0:
                if rd(0x100000 + LIFE, 1)[0] < life0:
                    st["hurt"] = True
                    raise _LureStop()
                blk = rd(0x100000 + P.P2F, 30 * 0x100)
                py, px = struct.unpack(">HH", rd(0x105900, 4))
                for k_ in P.mask_slots(P.zako_mask(blk, 0)):
                    zy, zx = struct.unpack_from(">HH", blk, k_ * 0x100)
                    st["min"] = min(st["min"], max(abs(zx - px), abs(zy - py)))
            if not plan_only and a0 <= tt < a0 + k + lag:
                return d
            return plan_bits(c, tt)[0]
        try:
            P.run_quiet(sim, s.ram, s.regs, max(1, end - t + 1), inp)
        except _LureStop:
            pass
        return st["hurt"], st["min"]

    def _shift_safe(self, s, ctl, t, a0, d, k):
        """ずれる動きで体力が減らず、手順どおりの場合より編隊ザコに近づかない（または SHIFT_CONTACT より近づかない）か"""
        if self.plan_sim is None or s.regs is None:
            return True
        for lag in ((0, self.SHIFT_LAG) if self.SHIFT_LAG else (0,)):
            hurt, mn = self._shift_path(s, ctl, t, a0, d, k, lag=lag)
            if hurt:
                return False
            if mn >= self.SHIFT_CONTACT:
                continue
            bk = (t, a0, k + lag)
            base = self._shift_base.get(bk) if hasattr(self, "_shift_base") else None
            if base is None:
                base = self._shift_path(s, ctl, t, a0, d, k + lag, plan_only=True)[1]   # 手順どおり（同じ時間の幅で調べる）
                if not hasattr(self, "_shift_base") or any(k_[0] != t for k_ in self._shift_base):
                    self._shift_base = {}
                self._shift_base[bk] = base
            if mn < base - DOT:                                  # ずれると、手順どおりより近づく
                return False
        return True

    def _danger_act(self, s, key, ctl, t):
        """危ない物体が近いときの判定（手順の最中と、始まりのフレーム）。手順を続けてよければ "continue"、かわすならその入力、
        かわせなければ手順をやめて None"""
        act = self._dodge_decision(s, key, ctl, t) if self.DODGE else None
        if act is None:
            o = self._danger_obj(s)
            self._finish(False, f"danger at t={t}: kind {o.kind} {max(abs(o.x - s.x), abs(o.y - s.y)) // DOT} dots, "
                                f"back to dodging" + (f" (after {self.n_dodges} dodges)" if self.n_dodges else ""))
            return None
        if act != "continue":
            dir_, k = act
            w = self.verified_wait if self.verified_wait else 0
            self.verified_wait = 0
            self.dodging = [dir_, t + k, t + k + w, w]
            self.n_dodges += 1
            return dir_
        return act

    # 手順を始めるフレームの確認（--no-start-check で止める。2026-12-26）:
    # 始まりのフレームでは手順の入力をそのまま返し、危ない物体は次のフレームから確かめる。手順は撃たないことが多いので、ふだんの動きで
    # 撃ち落としている途中の攻撃が残り、次のフレームで手順をやめても、もう間に合わないことがあった（隅にいて、逃げ道が少ないとき）。
    # そこで、始まりのフレームで手順を 1 フレーム進めると逃げ道がなくなるなら、次のフレームを待たずに判断する: かわして手順を
    # 続けられるなら、すぐにかわす。だめなら手順を始めず、ふだんの動きで撃ち続ける。逃げ道が残るなら、前と同じ動きをする
    # （次のフレームで手順をやめたら、ふだんの動きはすぐに動きを選び直す。tss_p2_agent.Agent.RESUME_NOW）
    START_CHECK = True
    WAY_DIRS = (8, 4, 2, 0, 10, 6, 9, 5, 1)       # 逃げ道を調べる順（記録では、1〜3 通り調べれば見つかる）

    def _way_out(self, s, ctl, t):
        """手順を 1 フレーム進めても間に合うか: 次のフレームから、ふだんの撃ち方でどれかの向きへ動けば当たらない（DODGE_H
        フレームの先読み。見つかったらそこでやめる）"""
        H = self.DODGE_H
        b = self._plan_inputs(s, ctl, t, 1)[0]
        fires = self.agent._cand_fires(s)[:H - 1] if self.agent is not None else []
        for d in self.WAY_DIRS if fires else ():
            if self._time_left() < 0.003:
                break
            ev = self._eval_dodges(s, [[[b] + [d | f for f in fires]]])[0]
            if ev is not None and ev[6] > H:
                return True
        return False

    def _start_check(self, s, key, t):
        """手順を始めるフレームの確認。返す値は _danger_act と同じ（このまま始めてよければ "continue"）"""
        if self.demo or not self.START_CHECK or not self._danger(s):
            return "continue"
        ctl = self.active[2]
        if self.DODGE and self.evaluator is not None and self.plan_sim is not None and s.regs is not None:
            try:
                if self._way_out(s, ctl, t):
                    return "continue"
                self.log(f"[perfect] formation {key}: t={t} one more frame of the plan would leave no way out: decide now")
            except Exception as e:
                self.log(f"[perfect] formation {key}: t={t} start check failed ({e}): decide now")
        act = self._danger_act(s, key, ctl, t)
        if act == "continue":
            self.safe_until = -1            # 次のフレームでも確かめる
        return act

    def _dodge_decision(self, s, key, ctl, t, why="danger"):
        """危ない物体が近いとき: "continue"（手順を続けても当たらない）/ (方向, k)（かわす）/ None（手順をやめる）"""
        self.verified_wait = 0
        if t <= self.safe_until:
            return "continue"
        allowed = self.dodge_table.allowed(key, t, self.active[1] if self.active else None) if self.dodge_table else []
        H = self.DODGE_H
        use_sim = self.evaluator is not None and self.plan_sim is not None and s.regs is not None
        if use_sim:
            # 前のフレームで時間の上限のため評価しなかった候補を、先に評価する
            carry = self.dodge_carry
            self.dodge_carry = None
            first = [dk for dk in carry[2] if dk in allowed] if carry and carry[0] == key and carry[1] == t - 1 else []
            rest = [dk for dk in allowed if dk not in first]
            seqs = lambda lst: [[d] * min(k, H) + [0] * max(0, H - k) for d, k in lst]
            try:
                plan_seq = self._plan_inputs(s, ctl, t, H)
                evs = self._eval_dodges(s, [[plan_seq] + seqs(first), seqs(rest)])
            except Exception as e:
                self.log(f"[perfect] dodge: prediction failed ({e}); stop the plan")
                return None
            ev_of = dict(zip(first + rest, evs[1:]))
            cut = [dk for dk in allowed if ev_of.get(dk) is None]
            if cut:
                self.dodge_stats["eval_cut"] += 1
            real_hit = lambda ev: ev[6]
            if real_hit(evs[0]) > H and (not self.CONTINUE_MARGIN or evs[0][1] > self.CONTINUE_GAP):
                self.safe_until = t + 3            # 3 フレームごとに確かめ直す
                if self.dodge_log != (key, "continue"):
                    self.log(f"[perfect] formation {key}: t={t} {why} nearby, but the plan is predicted safe: continue")
                    self.dodge_log = (key, "continue")
                self.dodge_stats["continue"] += 1
                return "continue"
            best = None
            safe = []
            for (d, k) in allowed:
                ev = ev_of.get((d, k))
                if ev is None or real_hit(ev) <= H:
                    continue
                sc = (ev[0], ev[1], -k)            # 箱が近づくのが遅い・すき間が大きい・短い
                safe.append((sc, (d, k)))
                if best is None or sc > best[0]:
                    best = (sc, (d, k))
            # 救済の先読みは、手順どおりでの被弾がまだ先（次のフレームへ持ち越せる）なら、目安の時間（FRAME_SOFT）で区切る
            soft = real_hit(evs[0]) > self.RESCUE_CARRY_MIN
            if best is not None and self.RESCUE and self.RESCUE_DODGE_CHECK:
                # かわす候補を、手順に戻った後の編隊の終わりまで先読みし、パーフェクトのままのものを選ぶ
                r = self._rescue_soft(soft, s, key, ctl, t, why, dodges=[dk for _sc, dk in sorted(safe, reverse=True)],
                                      only_dodges=True)
                if r is not None and r != "pending":
                    return r
            if best is not None and self.DODGE_VERIFY:
                # 上の評価は「かわした後は止まる」とみなしている。実際は手順に戻るので、かわしてから手順に戻る動きを
                # k + DODGE_TAIL フレーム先読みし、本当に当たらないものを、よい方から選ぶ（2026-12-04 のテストプレイ:
                # 下へ 20 フレームかわした後、手順に戻って、真下へ降りてくるボスの方へ動き、画面の下端で当たった）
                best = self._verify_dodges(s, ctl, t, [dk for _sc, dk in sorted(safe, reverse=True)], key)
            if best is None and cut and real_hit(evs[0]) > self.RESCUE_CARRY_MIN:
                # 時間の上限で評価しきれなかった候補がある: 手順どおりでの被弾がまだ先なら、1 フレームだけ手順を続け、
                # 次のフレームで残りの候補から評価する（救済の "pending" と同じ考え方）
                self.dodge_carry = (key, t, cut)
                self.dodge_stats["carried"] += 1
                return "continue"
            if best is None:
                self.dodge_stats["none"] += 1
                if allowed:
                    self.log(f"[perfect] formation {key}: t={t} no safe dodge among {len(allowed)} allowed")
                if (self.RESCUE and self.RESCUE_SKIP_NEAR and real_hit(evs[0]) <= self.RESCUE_SKIP_NEAR):
                    # 手順どおりではすぐ当たる: 時間のかかる救済の先読みをせず、すぐふだんの避け方に任せる（返事を遅らせない）
                    return None
                if self.RESCUE:
                    r = self._rescue_soft(soft, s, key, ctl, t, why, dodges=list(allowed))
                    if r == "pending":
                        # このフレームの持ち時間では候補を調べ切れなかった。手順どおりでの被弾がまだ先なら、
                        # 1 フレームだけ手順を続け、次のフレームで残りの候補を調べる
                        if real_hit(evs[0]) > self.RESCUE_CARRY_MIN:
                            self.rescue_stats["carried"] += 1
                            return "continue"
                        r = None
                    if r is not None:
                        return r
                return None
        else:
            # --rom がないとき: 許される (方向, k) のうち、危ない物体からいちばん離れるもの（今の移動量でまっすぐ進むとして）
            objs = [o for o in s.objects if o.kind in self.DANGER_KINDS]
            best = None
            for d, k in allowed:
                v_ = self.cur_speed(s.ram)
                vx = (v_ if d & 8 else 0) - (v_ if d & 4 else 0)
                vy = (v_ if d & 1 else 0) - (v_ if d & 2 else 0)
                dmin = 1 << 30
                for i in range(1, H + 1):
                    j = min(i, k)
                    mx, my = s.x + vx * j, s.y + vy * j
                    for o in objs:
                        dmin = min(dmin, max(abs(o.x + o.dx * i - mx), abs(o.y + o.dy * i - my)))
                if dmin >= self.ATTACK_NEAR and (best is None or dmin > best[0]):
                    best = (dmin, (d, k))
            if best is None:
                self.dodge_stats["none"] += 1
                return None
        d, k = best[1]
        from tss_dodge import DIR_NAME
        self.dodge_stats["dodge"] += 1
        self.dodge_log = (key, "dodge", t)
        self.log(f"[perfect] formation {key}: t={t} dodge {DIR_NAME.get(d, d)} for {k} frames, then back to the plan")
        return (d, k)

    # かわし方の候補の評価（2026-12-09）: C の評価で、入力の始まりが同じ候補（同じ向きに k フレーム押す候補など）は、
    # 分かれる手前までを 1 回だけ進める（DODGE_SHARE = -1。結果は同じ）。評価は DODGE_EVAL_BUDGET 秒（このフレームの
    # 持ち時間の残りが少なければ、それまで）で打ち切る（手順どおりの候補は必ず評価する）。評価しきれなかった候補は、
    # 次のフレームで先に評価する。以前は上限がなく、1 回 14〜20 ms かかって、返事が 1 フレームに間に合わないことが多かった
    DODGE_EVAL_BUDGET = 0.010
    DODGE_SHARE = -1

    def _eval_dodges(self, s, batches):
        """batches: 候補の入力の並びの組の並び（前の組から評価する）。結果の並び（つなげた順。評価しなかった候補は None）"""
        import time
        lim = self.DODGE_EVAL_BUDGET or None
        if self.frame_deadline is not None:
            left = max(0.0, self._time_left() - 0.003)
            lim = left if lim is None else min(lim, left)
        dl = None if lim is None else time.perf_counter() + lim
        out = []
        for i, b in enumerate(batches):
            if not b:
                continue
            if out and dl is not None and time.perf_counter() >= dl:
                out += [None] * len(b)
                continue
            try:
                out += self.evaluator(s, b, share=self.DODGE_SHARE, deadline=dl)
            except TypeError:                    # share・deadline を受け取らない評価（古いつなぎ方）
                out += self.evaluator(s, b)
        return out

    DODGE_VERIFY = True
    # かわした後、手順に戻ってからも、これだけのフレームは当たらないことを確かめる。16 → 32（SHIFT_AFTER と同じ理由）。
    # 体力が減らないことに加えて、この範囲全体で箱のすき間が CONTINUE_GAP より大きいこと（ぎりぎりかすめない）も確かめる
    DODGE_TAIL = 32
    # 手順に戻る前の確認（RETURN_CHECK）: かわし終わったら、手順に戻る動きを RETURN_LOOK フレーム先読みし、体力が減るか、
    # 箱のすき間が CONTINUE_GAP 以下になる（攻撃の通り道を横切る・落ちてくる攻撃の下へ入る）なら、RETURN_WAITS の
    # フレーム数だけその場で待ってから戻る場合を順に調べ、安全なものがあれば待つ（1 回のかわしで合わせて RETURN_WAIT_MAX まで）。
    # 手順のコントローラーは、手順の次の位置へ最短で全速で向かい、攻撃を避けないため（2026-12-06 のリプレイ: 右へかわした後、
    # 左へ戻るときに攻撃の 11 ドットそばを通り、戻った先で別の攻撃の真下に止まって撃ち、被弾した）。
    # かわし方を選ぶとき（_verify_dodges）も、すぐ戻る場合で安全なものがなければ、待ってから戻る場合を調べる
    RETURN_CHECK = True
    RETURN_LOOK = 32
    RETURN_WAITS = (6, 12, 18)
    RETURN_WAIT_MAX = 24
    RESCUE_SKIP_NEAR = 6       # 手順どおりでこのフレーム数以内に当たるときは、救済の先読みをしない

    def _return_run(self, s, ctl, t, pre, n):
        """今（手順の t フレーム目）から、pre の入力（かわす・待つ）を与え、その後は手順に戻る動きを n フレーム先読みする。
        (体力が減ったか, 箱のすき間の最小（path_gap がなければ None）, 与えた入力の並び)"""
        from tss_dodge import clone_controller
        sim = self.plan_sim
        life0 = s.ram[LIFE]
        c = clone_controller(ctl)
        c.sim = sim
        out = []
        hurt = [False]

        def inp(i):
            tt = t + i - 1
            if i > 1 and sim.u.mem_read(0x100000 + LIFE, 1)[0] < life0:
                hurt[0] = True
                raise _LureStop()
            b = pre[i - 1] if i - 1 < len(pre) else plan_bits(c, tt)[0]
            out.append(b)
            return b
        frames = None
        try:
            frames = sim.predict_run(s.ram, s.regs, n, kinds=self.gap_kinds, p2_input=inp)
            if bytes(sim.u.mem_read(0x100000 + LIFE, 1))[0] < life0:
                hurt[0] = True
        except _LureStop:
            pass
        gap = None
        if not hurt[0] and frames is not None and self.path_gap is not None:
            gap = self.path_gap(sim, frames)
        return hurt[0], gap, out

    def _return_safe(self, hurt, gap):
        return not hurt and (gap is None or gap > self.CONTINUE_GAP)

    def _return_wait(self, s, key, ctl, t, waited):
        """かわし終わったとき: 手順にすぐ戻ってよければ 0、その場で待つならそのフレーム数（RETURN_CHECK の説明）"""
        if self.plan_sim is None or s.regs is None:
            return 0
        self.return_stats["checked"] += 1
        try:
            hurt, gap, _ = self._return_run(s, ctl, t, [], self.RETURN_LOOK)
            if self._return_safe(hurt, gap):
                return 0
            why = "would be hit" if hurt else f"would come within {gap / DOT:.1f} dots of an object"
            for w in self.RETURN_WAITS:
                if waited + w > self.RETURN_WAIT_MAX or self._time_left() <= 0.003:
                    break
                hurt_w, gap_w, _ = self._return_run(s, ctl, t, [0] * w, w + self.RETURN_LOOK)
                if self._return_safe(hurt_w, gap_w):
                    self.return_stats["wait"] += 1
                    self.log(f"[perfect] formation {key}: t={t} going back to the plan now {why}: "
                             f"wait {w} frames here first")
                    return w
        except Exception as e:
            self.log(f"[perfect] return check failed ({e})")
            return 0
        self.return_stats["unsafe"] += 1
        self.log(f"[perfect] formation {key}: t={t} going back to the plan now {why}, and waiting does not help: go back")
        return 0

    def _verify_dodges(self, s, ctl, t, dodges, key):
        """dodges（よい順）のうち、かわしてから手順に戻る動きを k + DODGE_TAIL フレーム先読みして、体力が減らず、
        その範囲で箱のすき間が CONTINUE_GAP より大きく、最初の DODGE_H フレームの箱のすき間も CONTINUE_GAP より大きいものを
        返す（(評価, (d, k)) の形。なければ None）。すぐ戻る場合がだめなら、かわした後に RETURN_WAITS だけ待ってから戻る場合も
        調べ、選んだ待ち時間を self.verified_wait に入れる。
        1 フレームの持ち時間（FRAME_BUDGET）を過ぎたら、それ以上は調べない（最初の 1 つは必ず調べる）"""
        H = self.DODGE_H
        self.verified_wait = 0
        waits = (0,) + (tuple(self.RETURN_WAITS) if self.RETURN_CHECK else ())
        n_ = 0
        for d, k in dodges:
            for w in waits:
                if n_ > 0 and self._time_left() <= 0.003:
                    self.dodge_stats["verify_timeout"] = self.dodge_stats.get("verify_timeout", 0) + 1
                    return None
                if w > self.RETURN_WAIT_MAX:
                    break
                n_ += 1
                hurt, gap, out = self._return_run(s, ctl, t, [d] * k + [0] * w, k + w + self.DODGE_TAIL)
                if hurt:
                    self.dodge_stats["verify_hit"] = self.dodge_stats.get("verify_hit", 0) + 1
                    continue
                if not self._return_safe(hurt, gap):
                    self.dodge_stats["verify_graze"] = self.dodge_stats.get("verify_graze", 0) + 1
                    continue
                seq = (out + [0] * H)[:H]
                ev = self.evaluator(s, [seq])[0]
                if ev[6] > H and ev[1] > self.CONTINUE_GAP:
                    self.verified_wait = w
                    if w:
                        self.dodge_stats["verify_wait"] = self.dodge_stats.get("verify_wait", 0) + 1
                        self.log(f"[perfect] formation {key}: t={t} going back right after the dodge is not safe: "
                                 f"wait {w} frames after it")
                    return ((ev[0], ev[1], -k), (d, k))
                self.dodge_stats["verify_close"] = self.dodge_stats.get("verify_close", 0) + 1
        return None

    # 中止する前の救済: 近い先（DODGE_H フレーム）の先読みで「手順を続けると当たる・かわす表のかわし方もだめ」となったとき、
    # すぐにはやめず、次の変え方を編隊の終わりまで先読みし、被弾せずパーフェクトになるものがあれば、それで続ける。
    #   1. ショットの時刻をずらす（次の 1 発だけ / これからの全部を ±1〜4 フレーム）
    #   2. かわしてから手順に戻る（かわす表で許されたもの、次に 8 方向 × RESCUE_KS フレーム）
    #   3. 2 に加えて、かわした分（k フレーム）だけショットを遅らせる（次の 1 発だけ / これからの全部）
    #   4. 撃たずに避ける（連鎖が始まっているか、残りのショットがないとき。下の RESCUE_EVADE）
    # 先読みは、実際の動き（かわす間はその方向を押し、その後はコントローラーに戻る。手順のショットは _filter_fire を通す）と
    # 同じ入力で行う。選んだものは、近い先の判定（箱のすき間が CONTINUE_GAP より大きい）も満たすことを確かめる。
    # RESCUE_DODGE_CHECK: かわす表のかわし方に安全なものがあるときも、手順に戻った後にパーフェクトのままになるものを先に選ぶ
    # （以前は、近い先の評価がいちばん良いものを選び、戻った後に連鎖が切れることがあった）。見つからなければ、以前と同じ選び方
    RESCUE = True
    RESCUE_DODGE_CHECK = True
    RESCUE_MAX = 400           # 先読みの最大のフレーム数（これまでに編隊が終わらなければ、だめとみなす）
    RESCUE_BUDGET = 0.6        # 1 回の救済で先読みに使う時間の上限（秒）
    RESCUE_SHIFTS = (1, -1, 2, -2, 3, -3, 4, -4)
    RESCUE_DIRS = (4, 8, 1, 2, 5, 9, 6, 10)    # 左・右・上・下・左上・右上・左下・右下
    RESCUE_KS = (4, 8, 12)
    # 4. 撃たずに避ける（EvadeController）: 手順をやめて、その場か端の位置（LURE_CANDS）へ、編隊ザコを避けながら動き、
    #    連鎖の終わりを待つ（かわしてからも）。連鎖がもう進んでいて、残りのショットが要らないときに効く。
    #    見つかったら、それ以降はこの操作を手順の続きとして扱う（起爆の後に端へ動く lure と同じ）
    RESCUE_EVADE = True
    RESCUE_DEBUG = False       # 試験用: 救済で試した候補と結果をすべてログに出す
    # 実時間の制限（2026-12-03 のテストプレイ: 救済の先読みが 1 回 184〜612 ms かかり、その間 MAME 側は返事を待てず
    # （Lua の py_timeout = 0.05 秒）前の入力のまま進み、6 フレーム以上入力が止まって被弾した）。
    # FRAME_BUDGET: 1 フレームで考えてよい時間（秒。step を呼んでからの時間）。None なら制限なし（ゲームが返事を待つ試験用）。
    # 救済の先読みはこの締め切りで打ち切り、候補が残っていれば、手順どおりでの被弾が RESCUE_CARRY_MIN フレームより先なら
    # 手順を 1 フレーム続け、次のフレームで続きの候補から調べる（合わせて RESCUE_BUDGET 秒まで）
    FRAME_BUDGET = None
    # 2026-12-26: 6 → 16。6 では、当たると分かってから、かわせる動きが見つからないまま手順を続け、やめたときには逃げ道がなくなって
    # ボムを使った（12/26 の記録 3 本目、編隊 13。逃げ道は、やめる 4 フレーム前まであった）。--rescue-carry で変えられる
    RESCUE_CARRY_MIN = 16
    # FRAME_SOFT: 1 フレームの目安の時間（秒。2026-12-09）。次のフレームへ持ち越せる計算（手順どおりでの被弾がまだ先のときの
    # 救済の先読み、攻撃の狙いをそらす検討、端へ動いて攻撃を誘う動きの確認）は、この時間で区切る。FRAME_BUDGET まで使うと、
    # 返事が 1 フレーム（16.7 ms）に間に合わず、ゲームの進みが遅れるため。FRAME_BUDGET が None なら使わない
    FRAME_SOFT = 0.012

    def _time_left(self):
        import time
        if self.frame_deadline is None:
            return 1e9
        dl = min(self.frame_deadline, self.soft_deadline) if (self.soft_on and self.soft_deadline) else self.frame_deadline
        return dl - time.time()

    def _rescue_soft(self, soft, *a, **k):
        """_rescue と同じ。soft なら、先読みを目安の時間（FRAME_SOFT）で区切る（残りは次のフレームで続きから）"""
        self.soft_on = bool(soft)
        try:
            return self._rescue(*a, **k)
        finally:
            self.soft_on = False

    def _soft_left(self):
        """目安の締め切り（FRAME_SOFT）までの時間（秒）"""
        import time
        return 1e9 if self.soft_deadline is None else self.soft_deadline - time.time()

    def _full_check(self, s, key, ctl, entry, t, dodge=None, ids=None, delta=0, alt=None):
        """今（手順の t フレーム目）から、dodge = (方向, k) をかわし（None ならかわさない）、ids のショットを delta ずらして
        手順を続けた場合を、編隊の終わりまで先読みする。(パーフェクトになり被弾しないか, 入力の並び, 説明)。ずらせなければ None。
        alt: 手順の代わりに使う操作（撃たずに避ける EvadeController など。かわした後はこれに従う）"""
        import types, time
        from tss_dodge import clone_controller
        sim = self.plan_sim
        rd = sim.u.mem_read
        c = clone_controller(alt if alt is not None else ctl)
        c.sim = sim
        e2 = entry
        if ids:
            e2 = shift_shot_targets(entry, c, t, self.st_used, ids, delta, shot_char(self))
            if not shift_shots(c, ids, delta, t):
                return None
        fp = self._fire_ns()
        life0 = s.ram[LIFE]
        st = {"res": None, "prev": None, "chain": None, "lost": 0}
        out = []

        dl = None if self.frame_deadline is None else time.time() + self._time_left()

        def inp(i):
            tt = t + i - 1
            if dl is not None and time.time() > dl:
                st["res"] = "out of time"
                raise _LureStop()
            # 読むのは、2P のフィールドの物体（_filter_fire もここだけを見る）と、2P の体力・編隊の値だけ
            # （広い範囲を写すと、そのぶん遅くなる）
            if rd(0x100000 + LIFE, 1)[0] < life0:
                st["res"] = f"hit at t={tt}"
                raise _LureStop()
            blk = rd(0x100000 + P.P2F, 30 * 0x100)
            cur = P.zako_mask(blk, 0)
            over, _, _, _, n_, chain = rd(0x100000 + S2 + 0x50A, 6)      # 台本が終わったか・出た数・爆発で倒れた数
            died = 0 if st["prev"] is None else st["prev"] & ~cur
            if died:
                st["lost"] += max(0, len(P.mask_slots(died)) - (chain - st["chain"]) % 256)
                if st["lost"] >= 2:
                    st["res"] = f"2 zako lost outside the chain by t={tt}"
                    raise _LureStop()
            st["prev"], st["chain"] = cur, chain
            if over != 0 and not cur:
                st["res"] = "perfect" if (n_ > 0 and chain + 1 == n_) else f"over at t={tt}: {chain} of {n_} by explosion"
                st["end"] = tt
                raise _LureStop()
            if dodge is not None and tt < t + dodge[1]:
                b = dodge[0]
            else:
                b_, u_ = plan_bits(c, tt)
                b = b_ if alt is not None else PerfectPlayer._filter_fire(fp, b_, u_, key, e2, blk, P.P2F)
            out.append(b)
            return b
        try:
            P.run_quiet(sim, s.ram, s.regs, self.RESCUE_MAX, inp)
        except _LureStop:
            pass
        res = st["res"] or f"not over by t={t + self.RESCUE_MAX}"
        if res == "out of time":
            return "timeout"
        if res != "perfect":
            return False, out, res
        # 近い先の判定（手順を続けるときと同じ基準）
        H = self.DODGE_H
        seq = (out + [0] * H)[:H]
        ev = self.evaluator(s, [seq])[0]
        if not (ev[6] > H and ev[1] > self.CONTINUE_GAP):
            return False, out, f"perfect at t={st['end']}, but too close in the next {H} frames (gap {ev[1] // DOT} dots)"
        return True, out, f"perfect at t={st['end']}"

    def _rescue(self, s, key, ctl, t, why, dodges=(), only_dodges=False):
        """中止する前の救済（上の説明）。見つかれば "continue" か (方向, k) を返し、ショットをずらすなら、実際の手順
        （コントローラーと shot_targets）もずらす。見つからなければ None"""
        import time
        if self.plan_sim is None or s.regs is None or self.evaluator is None or not self.active:
            return None
        from tss_dodge import DIR_NAME
        entry = self.active[1]
        t0 = time.time()
        shots = plan_shots(ctl, t)
        nxt = [shots[0][0]] if shots else []
        alls = [i for i, _f in shots]
        cands = []                                   # (かわし方 or None, ずらすショット, ずらす量, 説明)
        if only_dodges:
            for d, k in dodges:
                cands.append(((d, k), None, 0, ""))
        else:
            shift = [(None, nxt, dl, f"shift the next shot by {dl:+d}") for dl in self.RESCUE_SHIFTS if nxt]
            shift += [(None, alls, dl, f"shift all {len(alls)} remaining shots by {dl:+d}")
                      for dl in self.RESCUE_SHIFTS if len(alls) > 1]
            seen = set()
            table, other = [], []
            for dk in list(dodges) + [(d, k) for k in self.RESCUE_KS for d in self.RESCUE_DIRS]:
                if dk not in seen:
                    seen.add(dk)
                    (table if dk in dodges else other).append((dk, None, 0, ""))
            delay = []
            for k in self.RESCUE_KS:
                for d in self.RESCUE_DIRS:
                    if alls:
                        delay.append(((d, k), nxt, k, f"and delay the next shot by {k}"))
                    if len(alls) > 1:
                        delay.append(((d, k), alls, k, f"and delay all remaining shots by {k}"))
            evade = []
            chain = s.ram[S2 + 0x50F] > 0                # 連鎖（起爆）がもう始まっている
            if self.RESCUE_EVADE and (chain or not shots):
                # 撃たずに避ける: その場（ザコだけ避ける）と、端の位置（LURE_CANDS）。かわしてからも
                goals = [("stay", None)] + [(nm, (gx, gy)) for nm, gx, gy in self.LURE_CANDS]
                evade += [(None, None, 0, f"stop shooting and evade ({nm})", g) for nm, g in goals]
                evade += [((d, k), None, 0, "then stop shooting and evade (stay)", None)
                          for k in self.RESCUE_KS for d in self.RESCUE_DIRS]
                n_first = len(evade)                     # その場と、かわしてからその場（先に試す分）
                evade += [((d, k), None, 0, f"then stop shooting and evade ({nm})", g)
                          for nm, g in goals[1:] for k in self.RESCUE_KS for d in self.RESCUE_DIRS]
            else:
                n_first = 0
            # 試す順: 残りのショットがなければ、撃たずに避ける方を先に（手順に戻っても動くだけ）。
            # ショットが残っていれば、手順を続ける方を先に（撃たずに避けるのは、連鎖が始まっているときだけ）
            if not shots:
                cands = evade + table + other
            else:
                cands = shift + table + evade[:n_first] + other + delay + evade[n_first:]
        if not cands:
            return None
        cands = [c_ if len(c_) == 5 else c_ + (False,) for c_ in cands]     # 5 つ目: 撃たずに避けるときの目標（False: 手順を続ける）
        # 前のフレームで時間切れになった続きか（同じ編隊・同じ種類の救済・前のフレームから続いている）
        rk = (key, only_dodges)
        start, spent = 0, 0.0
        # （2026-12-26: 続きの場所は、救済の種類ごとに覚える。1 フレームに 2 回調べることもあるので、同じ t からの続きも認める。
        # 以前は場所が 1 つだけで、2 種類を交互に調べると、毎フレーム最初の候補からやり直していた）
        rr = self.rescue_resume.pop(only_dodges, None)
        if rr is not None and rr[0] == rk and 0 <= t - rr[1] <= 2:
            start, spent = rr[2], rr[3]
        else:
            self.rescue_stats["dodge_checked" if only_dodges else "tried"] += 1
        n = 0
        found = None
        last = ""
        timed_out = False
        i = start
        while i < len(cands):
            dk, ids, dl, desc, eg = cands[i]
            if time.time() - t0 + spent > self.RESCUE_BUDGET:
                break
            if self._time_left() <= 0.002:
                timed_out = True
                break
            alt = EvadeController(self.plan_sim, eg) if eg is not False else None
            r = self._full_check(s, key, ctl, entry, t, dk, ids, dl, alt=alt)
            if r == "timeout":
                timed_out = True
                if i == start:
                    i += 1             # 1 フレームの持ち時間でも調べ切れない候補は飛ばす（同じ候補で止まり続けないように）
                break
            i += 1
            if r is None:
                continue
            n += 1
            ok, _inputs, res = r
            last = res
            if self.RESCUE_DEBUG:
                self.log(f"[perfect]   rescue candidate: dodge={dk} shift={dl if ids else 0} evade={eg} {desc}: {res}")
            if ok:
                found = (dk, ids, dl, desc, res, eg)
                break
        ms = int((time.time() - t0) * 1000)
        if found is None and timed_out and i < len(cands) and time.time() - t0 + spent <= self.RESCUE_BUDGET:
            self.rescue_resume[only_dodges] = (rk, t, i, spent + time.time() - t0)
            self.rescue_stats["out_of_time"] += 1
            if self.RESCUE_DEBUG:
                self.log(f"[perfect] formation {key}: t={t} rescue ({why}): out of time after {i} of {len(cands)} ({ms} ms)")
            return "pending"
        if found is None:
            if not only_dodges:
                self.log(f"[perfect] formation {key}: t={t} rescue ({why}): none of {i} variants keeps the perfect "
                         f"({ms} ms; last: {last})")
            return None
        dk, ids, dl, desc, res, eg = found
        if eg is not False:
            # ここから先は撃たずに避ける（起爆の後の端へ動く操作 lure と同じ扱い: 危険の確認・救済もこの操作で続ける）
            self.lure = EvadeController(self.shim, eg)
            self.lure_wait_plan = None
            self.rescue_stats["evade"] += 1
        if ids:
            self.active[1] = shift_shot_targets(entry, ctl, t, self.st_used, ids, dl, shot_char(self))
            shift_shots(ctl, ids, dl, t)
            if dl > 0:
                self.det_extra += dl            # 起爆も遅れうる: 締め切り（DET_DEADLINE）も遅らせる
        if eg is not False:
            what = (f"dodge {DIR_NAME.get(dk[0], dk[0])} for {dk[1]} frames, " if dk else "") + desc
        else:
            what = (f"dodge {DIR_NAME.get(dk[0], dk[0])} for {dk[1]} frames then back to the plan" if dk else "continue the plan") \
                + (f" ({desc})" if desc else "")
        if only_dodges:
            self.rescue_stats["dodge_kept"] += 1
            self.log(f"[perfect] formation {key}: t={t} {why} nearby: {what} — the full lookahead keeps the perfect "
                     f"({res}; {n} checked, {ms} ms)")
        else:
            self.rescue_stats["rescued"] += 1
            self.log(f"[perfect] formation {key}: t={t} rescue ({why}): {what} — the full lookahead keeps the perfect "
                     f"({res}; {n} checked, {ms} ms)")
        if dk is None:
            self.safe_until = t + 3
            return "continue"
        self.dodge_stats["dodge"] += 1
        self.dodge_log = (key, "dodge", t)
        return dk

    # 編隊ザコとの接触で早めにあきらめる編隊（台本の番号）。起爆の位置の関係で、ザコとの接触が起こりやすいもの
    ZAKO_GUARD = {15, 25, 30}
    GUARD_IN_DEMO = False      # 試験用: デモでもザコとの接触で早めにあきらめる
    GUARD_NO_SIM = False       # --rom がなくても、今の移動量の見積もりであきらめる（試験では 101 回中 71 回あきらめ、多すぎた）
    GUARD_NEAR = 32 * DOT      # 編隊ザコがこれより近いときに確かめる
    GUARD_LOOK = 12            # --rom がないとき: 今の移動量で何フレーム先まで見るか
    GUARD_HIT = 7 * DOT        # --rom がないとき: これより近づくなら当たるとみなす

    def _zako_near(self, s):
        return any(o.kind in (1, 2, 3) and max(abs(o.x - s.x), abs(o.y - s.y)) < self.GUARD_NEAR for o in s.objects)

    def _zako_guard(self, s, key, ctl, t):
        """"continue" / (方向, k) / None（あきらめる）。--rom があれば先読み（泡が割れてザコが出るまでの間も、ゲームの処理どおり）"""
        if t <= self.safe_until:
            return "continue"
        if self.evaluator is not None and self.plan_sim is not None and s.regs is not None:
            return self._dodge_decision(s, key, ctl, t, why="zako")
        if not self.GUARD_NO_SIM:
            return "continue"        # --rom がないときは使わない（今の移動量での見積もりは、あきらめすぎた）
        for o in s.objects:
            if o.kind not in (1, 2, 3):
                continue
            for i in range(0, self.GUARD_LOOK + 1):
                if max(abs(o.x + o.dx * i - s.x), abs(o.y + o.dy * i - s.y)) < self.GUARD_HIT:
                    return None
        self.safe_until = t + 2
        return "continue"

    # 撃ち込み先の体力の確認（tss_shot_targets.py が手順に入れた shot_targets を使う。キャラクターで違う分は shot_targets_by_char）
    SHOT_CHECK = True

    def _filter_fire(self, bits, t, key, entry, ram, base=0):
        """手順が撃とうとしたショットの撃ち込み先のザコが、すでに目標の体力以下（または泡がもうない・もういない）なら撃たない。
        ステージ 1 の序盤など、体力が減った状態で出てくる編隊ザコに対応する。
        ram: RAM の base 番目（$100000 から）から後。見るのは 2P のフィールドの物体だけ"""
        # ザコの出た順を覚える（手順の始まりから）
        for z in P.mask_slots(P.zako_mask(ram, P.P2F - base)):
            if z not in self.zorder_seen:
                self.zorder_seen.add(z)
                self.zorder.append(z)
        if not (bits & 16) or not self.SHOT_CHECK:
            return bits
        tg = entry_shot_targets(entry, shot_char(self))
        if not tg:
            return bits
        rec = None
        for i, (f, k, hp0, bub0) in enumerate(tg):
            if i in self.st_used or abs(f - t) > 2:
                continue
            if rec is None or abs(f - t) < abs(tg[rec][0] - t):
                rec = i
        if rec is None:
            return bits
        self.st_used.add(rec)
        f, k, hp0, bub0 = tg[rec]
        if k >= len(self.zorder):
            return bits                       # 撃ち込み先がまだ出ていない（手順と違う）: そのまま撃つ
        o = P.P2F - base + self.zorder[k] * 0x100
        alive = ram[o + 0x28] and ram[o + 0x7B] in P.ZAKO_KINDS
        hp, bub = ram[o + 0x90], ram[o + 0x7C]
        skip = None
        if not alive:
            skip = "already gone"
        elif bub0 and bub != 1:
            skip = "the bubble is already off"
        elif not bub0 and hp <= hp0 - 1:
            skip = f"its health is already {hp} (the plan expects {hp0} before this shot)"
        if skip:
            self.log(f"[perfect] formation {key}: t={t} skip the shot at zako #{k + 1}: {skip}")
            return bits & ~16
        return bits

    # 倒し漏らしの判定（パーフェクトが取れなくなったら手順をやめる）
    FAIL_CHECK = True
    CHAIN_GAP = 45             # 起爆の後、連鎖で倒れるザコがこのフレーム数出なければ、連鎖は終わったとみなす
                               # （爆風は倒れて 8 フレーム後に出て、約 29 フレーム続く）

    # 1 匹撃ち（ONE_SHOT。--no-one-shot で止める。2026-12-19）: パーフェクトの条件は「爆発で倒れた数 + 1 = 出た数」なので、
    # 前の編隊の連鎖・爆風が残っていて、この編隊を丸ごと爆発で倒すと、パーフェクトにならない（12/19 の記録 5 本で 11 回。
    # 夜の 6 回はどれも手順の実行中）。手順の実行中、起爆の前に、爆風がフィールドにあるか爆発で倒れた数が増えたら、
    # ONE_SHOT_EVERY フレームごとに（最大 ONE_SHOT_TRIES 回）、1 匹撃ち（OneShotController）で編隊が終わるまで先読みし、
    # パーフェクトになり、手順を続けるとパーフェクトにならないなら、1 匹撃ちに切り替える（撃った後は、端へ動く処理（LURE）も使える）
    ONE_SHOT = True
    ONE_SHOT_EVERY = 4
    ONE_SHOT_TRIES = 6

    @staticmethod
    def _shots_up(ram):
        """2P のショットが空中にあるか"""
        return any(ram[a - 0x100000 + 0x28] for a in P.SHOT_OBJS)

    @staticmethod
    def _blasts(ram):
        """2P のフィールドに爆風（種類 0 の物体）があるか"""
        return any(ram[P.P2F + k * 0x100 + 0x28] and ram[P.P2F + k * 0x100 + 0x7B] == 0 for k in range(30))

    ONE_SHOT_CANDS = 6

    def _one_shot_job(self):
        """1 匹撃ちに切り替えるかを確かめる（generator。先読み 1 回ごとに yield）。局面・時刻・手順の操作は、そのつど
        self.os_ctx の (s, t, ctl) を使う。まず 1 匹撃ちの候補（ザコを追う動き、ザコの通り道の X で待つ動き。最大
        ONE_SHOT_CANDS 個）を先読みし、パーフェクトになるものがあれば、手順を続けた場合も先読みする。
        切り替えるなら (column, 説明)、切り替えないなら None"""
        ok = lambda r: r[0] is not None and not r[1] and r[2][0] > 0 and r[2][1] + 1 == r[2][0]
        s, t, _ = self.os_ctx
        found = None
        for col in ([None] + self._os_columns(s))[:self.ONE_SHOT_CANDS]:
            s, t, _ = self.os_ctx
            r = self._lure_sim(s, t, OneShotController(self.plan_sim, col))
            self.os_stats["sims"] += 1
            yield
            if ok(r):
                found = (col, r)
                break
        if found is None:
            return None
        from tss_dodge import clone_controller
        s, t, ctl = self.os_ctx
        c = clone_controller(ctl)
        c.sim = self.plan_sim
        ra = self._lure_sim(s, t, lambda tt: plan_bits(c, tt)[0])
        self.os_stats["sims"] += 1
        if ok(ra):
            self.os_stats["kept"] += 1
            return None
        col, rb = found
        pa = (f"{ra[2][1]} of {ra[2][0]} by explosion" if ra[2] else "not over") + (", hit" if ra[1] else "")
        how = "chase a zako" if col is None else f"wait at X {col:#06x}"
        return col, (f"a chain or blast left on the field is taking this formation before the detonation; the plan would "
                     f"end with {pa}: shoot just one zako instead ({how}; perfect predicted, "
                     f"{rb[2][1]} of {rb[2][0]} by explosion)")

    # フィーバーの連爆つなぎ（FEVER_BRIDGE。--no-fever-bridge で止める。2026-12-19）: 連爆の最中にショットで倒したザコは
    # Hit数に数えないが、その爆風は連爆の一部になり、巻き込んだザコで Hit数が増える（docs/zako_and_blasts.md 3章）。
    # フィーバー中は 2Hit目から毎Hit、速い攻撃（印付きのノーマル・リバースアタック）を送り、Hit数が大きいほど攻撃のレベル
    # （体力）が上がる（docs/attacks.md）。12/19 夜の記録では、フィーバー中に前の連爆が続いているうちに次の編隊が出ていた
    # （3 つの編隊にまたがって 35 Hit になった連爆もあった）。フィーバー中、手順の実行中に 2P の連爆が続いていれば、
    # BRIDGE_EVERY フレームごとに（最大 BRIDGE_TRIES 回）、手順を続けた場合と、1 匹撃ち（OneShotController。この編隊の
    # ザコを 1 匹だけ撃ち足す）の候補を、編隊が終わるまで先読みし、Hit数の最大が BRIDGE_MIN 以上増え、被弾せず、
    # 手順がパーフェクトになるならパーフェクトのままの候補があれば、いちばん Hit数が大きいものに切り替える。
    # 手順を続けた場合の先読みは、実際と同じくショットの取りやめを入れ、被弾するならその BRIDGE_DODGE_LEAD フレーム前にかわす
    # （かわす表の候補。最大 BRIDGE_DODGE_HITS 回）。それでも当たるなら比べない（かわさない先読みは手順が実際より悪く見え、
    # 試験で 2 回パーフェクトを失った）。選んだ候補は、1P が何もしない場合でも同じ条件を満たすかを確かめる（BRIDGE_VERIFY）
    FEVER_BRIDGE = True
    BRIDGE_EVERY = 6
    BRIDGE_TRIES = 10
    BRIDGE_MIN = 3
    BRIDGE_MIN_PERFECT = 5     # 手順がパーフェクトになる見込みのときの、Hit数の最大の増え方の下限（先読みが外れるとパーフェクトを失う）
    BRIDGE_VERIFY = 2          # 1P が何もしない場合でも確かめる候補の数の上限
    BRIDGE_DODGE_HITS = 2      # 手順を続けた場合の先読みで、かわして避ける被弾の数の上限
    BRIDGE_DODGE_LEAD = 12     # 被弾するフレームの何フレーム前からかわすか
    BRIDGE_DODGE_DEFAULT = [(d, k) for k in (8, 16) for d in (4, 8, 2, 1, 6, 10, 5, 9)]
    BRIDGE_DODGE_CANDS = 8     # 1 つの被弾について試すかわし方の数の上限
    # 出口撃ち（FEVER_SPAWN。--no-fever-spawn で止める。2026-12-19）: 連爆つなぎ（1 匹撃ち）の候補がないとき、フィーバー中は
    # パーフェクトをあきらめて、組の出口から出てきたザコをショットで倒す。編隊の組のザコは、組の全員が出口（画面の上の外。
    # 例: X $D000, Y $B800）に重なって作られ、1 匹ずつ経路へ出ていく（docs/zako_and_blasts.md 付録の「待ち」）。出口そのものは
    # ショットが届かない（ショットは Y $B250 あたりで消え、自機は X $CFA0 までしか動けない）が、出ていったザコを出口の近くで
    # 倒すと、爆風が出口に重なっている残りのザコを巻き込み、組が丸ごと連爆に加わる（シミュレーターで確かめた: 20261219_230746 の
    # 2137 フレーム目からの組（黄 3 匹）を、出てすぐに 2 発で倒すと 3 Hit）。
    # 自機が動かず撃たない先読みで組のザコの動きと連爆が終わるフレームを調べ（_spawn_tracks）、出ていってショットの届く高さに
    # 来たところに、連爆が終わる前に当たるように撃つ候補（_spawn_cands。今の高さか、上へ動いて SPAWN_UP_Y で撃つ）を
    # SPAWN_CANDS 個まで先読みし、続いている連爆に撃ち足し（最初の的）、被弾せず、送る攻撃が
    # SPAWN_MIN_SENT 以上増え、Hit数の最大が減らないもののうち、送る攻撃がいちばん多いものを選ぶ。続けて次の組も撃つと増えるなら
    # 加える（的は最大 SPAWN_MAX_TARGETS 個）。1P が何もしない場合でも増えるか、確かめ終わった今の局面からも増えるかを確かめる
    FEVER_SPAWN = True
    SPAWN_TOP = 0xB400         # ショットが届く高さの上限（ザコの Y）
    SPAWN_UP_Y = 0x9000        # 上へ動いて撃つ候補の高さ（ショットが早く届く）
    SPAWN_MAX_HP = 2           # 体力がこれ以下のザコだけ狙う（空中のショットは 2 発まで）
    SPAWN_LATER = 4            # 届く高さに来た最初のフレームのほか、その何フレーム後に当てる候補も試すか
    SPAWN_SLACK = 8            # 先読みした局面から何フレーム後より後に撃ち始めるか（確かめる時間の分。先読み 1 回は数 ms で、
                               # 1 フレームに 1〜2 回。確かめ終わったときにもう過ぎていれば使わない）
    SPAWN_CANDS = 6            # 最初の的の候補の数の上限
    SPAWN_MORE = 3             # 次の的の候補の数の上限
    SPAWN_MAX_TARGETS = 2      # 的の数の上限
    SPAWN_GAP = 12             # 次の的は、前の的を撃ち始めてから何フレームより後に撃ち始めるか
    SPAWN_MIN_SENT = 2         # 送る攻撃の数の増え方の下限
    # 次の編隊の出口撃ち（FEVER_SPAWN で一緒に止まる。2026-12-20）: フィーバー中に、2P の連爆が続いたまま編隊が終わったら、
    # 次の編隊の組の出口から出てくるザコを撃ち、前の連爆に次の編隊をつなぐ。編隊が終わってから次の編隊が選ばれてザコが
    # 出口に作られるまでは約 20 処理（$x502 の終わりの待ち）、連爆は最後の爆風の長さ（約 33 処理）で終わる。ショットが届くまで
    # 7〜20 処理かかるので、次の編隊が出る前から、その出口の下で撃ち始める必要がある。次の編隊は、その時点でシミュレーターの
    # 先読みで分かる（乱数を含めて同じに進む。記録 231840 で 22 か所すべて、台本・向き・ザコの出る位置が実際と一致した。
    # tss_formation_seq の予測も同じ時点で 45 か所すべて当たった）。
    # 編隊が終わった局面から、自機が動かず撃たない先読みで、次の編隊のザコの動きと連爆が終わるフレームを調べ（_spawn_tracks）、
    # 連爆が終わる前に当たる候補（_spawn_cands）を先読みし（_chain_sim。1P は何もしない）、続いている連爆に撃ち足し、
    # 被弾せず、送る攻撃の体力の合計（レベル + 1。レベルは積んだときの Hit数で決まる: attack_level）が、「次の編隊の手順が
    # パーフェクトになった場合」の見込み（今の連爆から送る分 + 新しい連爆の 2〜n Hit目で送る分。n は次の編隊のザコの数）より
    # SPAWN_NEXT_MIN_HP 以上大きいもののうち、いちばん大きいものを選ぶ（先読みの終わりまでに倒れなかったザコの分は数えない）。
    # 次の編隊のザコが出てから SPAWN_NEXT_FEVER_AT 処理後にフィーバーが終わっているなら、使わない（次の編隊のパーフェクトの
    # 加点の方を取る。記録 232940 の f=81091: 送る攻撃は 3 増えたが、パーフェクトを崩し、ザコを 5 匹逃がした）。
    # シミュレーターの 1P の動きでも被弾しないか、確かめ終わった今の局面からも同じ条件を満たすかを確かめる。
    # 選んだら、次の編隊の手順は始めず、的を撃ち終わった後は、撃ったザコが倒れるか、連爆が終わるか、次の編隊が終わるか、
    # SPAWN_NEXT_HOLD 処理たつまでその場にとどまり（ザコに近づかない向き）、その後はふだんの動きに任せる（とどまったままだと、
    # 残りのザコを逃がした。2026-12-20 のテスト）。危ないもの（_danger）が近づいたら、このまま DODGE_H フレーム続けても
    # 当たらないと先読みで分かるときだけ続け（_xs_safe）、そうでなければ、すぐにやめて、ふだんの動きに任せる
    SPAWN_NEXT_SLACK = 8       # 先読みした局面から何処理後より後に撃ち始めるか（確かめる時間の分）
    SPAWN_NEXT_FEVER_AT = 60   # 次の編隊のザコが出てからこの処理の数の後もフィーバーが続くときだけ使う
    SPAWN_NEXT_HOLD = 200      # 的を撃ち終わった後、その場にとどまる処理の数の上限
    SPAWN_NEXT_MIN_HP = 3      # 送る攻撃の体力の合計が、見込みより少なくともいくつ増えるか

    def _chain_sim(self, s, t, ctl, p1=None, after_over=False):
        """ctl の操作で動いたときの先読み。dict(over=編隊が終わったフレーム or None, hurt=被弾したか, came, chain=出た数・
        爆発で倒れた数, peak=2P の連爆の Hit数の最大, sent=送る攻撃の待ち行列に積んだ数, hp=送る攻撃の体力の合計（積んだときの
        Hit数から attack_level で求める）, shot=1 匹撃ちで倒した時刻)。
        p1: 1P の入力（None ならシミュレーターの決まり）。after_over: 編隊が終わった局面から、次の編隊が終わるまで先読みする
        （ザコが一度出るまでは終わりとみなさない）"""
        ram = s.ram
        sim = self.plan_sim
        rd = sim.u.mem_read
        seen = [not after_over]
        life0 = ram[LIFE]
        st = dict(over=None, hurt=False, came=0, chain=0, peak=ram[S2 + 0x8F1], sent=0, wr=ram[S2 + 0xAF1], shot=None,
                  bridge=0, hist=[ram[S2 + 0x8F1]] * 3, hp=0)

        def inp(i):
            m = rd(0x100000 + S2, 0xAF2)
            st["peak"] = max(st["peak"], m[0x8F1])
            k = (m[0xAF1] - st["wr"]) & 31
            st["sent"] += k
            st["hp"] += k * (attack_level(m[0x8F1]) + 1)
            st["wr"] = m[0xAF1]
            st["came"], st["chain"] = m[0x50E], m[0x50F]
            if m[0x14] < life0:
                st["hurt"] = True
                raise _LureStop()
            st["hist"].append(m[0x8F1])
            if st["shot"] is None and getattr(ctl, "killed", getattr(ctl, "done", False)):
                # ctl は前のフレームの局面で倒れたのを見た。その 1 つ前の局面（倒れる前）の Hit数が 0 でなければ、
                # 続いている連爆に撃ち足した（連爆がなければ、ショットで倒すと 1 Hit で始まる）
                st["bridge"] = st["hist"][-3]
                st["shot"] = t + i - 2            # 1 匹撃ちで撃ったザコが倒れた手順の時刻
            if m[0x50A] != 0 or not seen[0]:
                if P.zako_mask(rd(0x100000 + P.P2F, 30 * 0x100), 0):
                    seen[0] = True
                elif m[0x50A] != 0 and seen[0]:
                    st["over"] = i - 1
                    raise _LureStop()
            return ctl(t + i - 1)
        try:
            P.run_quiet(sim, ram, s.regs, self.LURE_CHECK_MAX, inp, p1)
        except _LureStop:
            pass
        return st

    def _fire_ns(self):
        """_filter_fire に渡す、今の手順の状態の写し（先読みの中で書き換えても、実際の状態は変わらない）"""
        import types
        return types.SimpleNamespace(zorder=list(self.zorder), zorder_seen=set(self.zorder_seen), st_used=set(self.st_used),
                                     SHOT_CHECK=self.SHOT_CHECK, agent_char=self.agent_char,
                                     cur_even=getattr(self, "cur_even", False), cur_fever=getattr(self, "cur_fever", False),
                                     cur_orb=getattr(self, "cur_orb", False),
                                     log=lambda *a: None)

    def rest_inputs(self, s, sim, hold=0):
        """実行中の手順をこのまま続けた場合の入力（先読みの i フレーム目 = 1 からの入力を返す関数）。hold: ずっと押しておくボタン。
        かわしている最中なら、その動きが終わってから手順に戻る。手順の外から先を見るときに使う（tss_boss_lure・tss_orb_charge）"""
        from tss_dodge import clone_controller
        key, entry, ctl = self.active[:3]
        for c in (self.lure, self.oneshot):
            if c is not None and not getattr(c, "done", False):
                ctl = c
                break
        # 時刻は、この局面のもの（step より先に呼ばれるので、step が覚えている回数 cur_ticks は、まだ前の局面のもの）
        ticks = getattr(s, "ticks", None)
        t = ((self._logic(s.ram, s.frame) if ticks is None else ticks) - self.lc0) & 0xFFFF
        c = clone_controller(ctl)
        c.sim = sim
        fp = self._fire_ns()
        dg = self.dodging
        keep = 16 if ctl is self.oneshot else 0     # 1 匹撃ちのショットは、手順の撃ち込み先と関係ないので、取りやめない（step と同じ）
        rd = sim.u.mem_read

        def fn(i):
            tt = t + i - 1
            if dg is not None and tt < dg[2]:
                return dg[0] if tt < dg[1] else 0
            b_, u_ = plan_bits(c, tt)
            return (PerfectPlayer._filter_fire(fp, b_ & ~keep, u_, key, entry, rd(0x100000 + P.P2F, 30 * 0x100), P.P2F)
                    | (b_ & keep) | hold)
        return fn

    def _plan_chain_sim(self, s, key, ctl, entry, t, dodges=(), p1=None):
        """手順を続けた場合の先読み（_full_check と同じく、ショットの取りやめを入れる）。dodges = [(時刻, 方向, k), ...]:
        その時刻から k フレーム、その方向へ動く（撃たない）。_chain_sim と同じ dict に、hit_t（被弾した手順の時刻）を足す"""
        from tss_dodge import clone_controller
        sim = self.plan_sim
        rd = sim.u.mem_read
        c = clone_controller(ctl)
        c.sim = sim
        fp = self._fire_ns()
        ram0 = s.ram
        life0 = ram0[LIFE]
        st = dict(over=None, hurt=False, hit_t=None, came=0, chain=0, peak=ram0[S2 + 0x8F1], sent=0, wr=ram0[S2 + 0xAF1])

        def inp(i):
            tt = t + i - 1
            m = rd(0x100000 + S2, 0xAF2)
            st["peak"] = max(st["peak"], m[0x8F1])
            st["sent"] += (m[0xAF1] - st["wr"]) & 31
            st["wr"] = m[0xAF1]
            st["came"], st["chain"] = m[0x50E], m[0x50F]
            if m[0x14] < life0:
                st["hurt"], st["hit_t"] = True, tt
                raise _LureStop()
            blk = rd(0x100000 + P.P2F, 30 * 0x100)
            if m[0x50A] != 0 and not P.zako_mask(blk, 0):
                st["over"] = i - 1
                raise _LureStop()
            for td, d, k in dodges:
                if td <= tt < td + k:
                    return d
            b_, u_ = plan_bits(c, tt)
            return PerfectPlayer._filter_fire(fp, b_, u_, key, entry, blk, P.P2F)
        try:
            P.run_quiet(sim, ram0, s.regs, self.LURE_CHECK_MAX, inp, p1)
        except _LureStop:
            pass
        return st

    def _bridge_job(self):
        """フィーバーの連爆つなぎを確かめる（generator。先読み 1 回ごとに yield）。(column, 説明) か None"""
        perfect = lambda r: r["over"] is not None and r["came"] > 0 and r["chain"] + 1 == r["came"]
        # 手順を続けた場合: 実際と同じくショットの取りやめ（_filter_fire）を入れ、被弾するなら、その少し前に
        # かわす（かわす表の候補。手順の実行中にかわすのと同じ）。かわしても当たるなら比べない
        s, t, ctl = self.os_ctx
        key, entry = self.active[0], self.active[1]
        dodges = []
        rp = self._plan_chain_sim(s, key, ctl, entry, t)
        self.os_stats["sims"] += 1
        yield
        for _ in range(self.BRIDGE_DODGE_HITS):
            if not rp["hurt"]:
                break
            th = rp["hit_t"]
            td = max(t, th - self.BRIDGE_DODGE_LEAD)
            cands = (self.dodge_table.allowed(key, td, entry) if self.dodge_table else []) or self.BRIDGE_DODGE_DEFAULT
            nxt = None
            for d, k in cands[:self.BRIDGE_DODGE_CANDS]:
                r = self._plan_chain_sim(s, key, ctl, entry, t, dodges + [(td, d, k)])
                self.os_stats["sims"] += 1
                yield
                if not r["hurt"] or r["hit_t"] > th + self.BRIDGE_DODGE_LEAD:
                    nxt = (td, d, k, r)
                    break
            if nxt is None:
                break
            dodges.append(nxt[:3])
            rp = nxt[3]
        if rp["hurt"]:
            return None      # かわしても当たる: 比べられない
        need = self.BRIDGE_MIN_PERFECT if perfect(rp) else self.BRIDGE_MIN
        good = []
        for col in ([None] + self._os_columns(s))[:self.ONE_SHOT_CANDS]:
            r = self._chain_sim(s, t, OneShotController(self.plan_sim, col, self.os_lost0))
            self.os_stats["sims"] += 1
            yield
            # 続いている連爆に撃ち足したものだけ（連爆が終わってから撃つ候補は、新しい連爆が送られた攻撃を巻き込む
            # 見込みで Hit数が大きく見えることがあるが、送られた攻撃の狙いは乱数で決まるので外れやすい）
            if (r["hurt"] or r["over"] is None or not r["bridge"] or (perfect(rp) and not perfect(r))
                    or r["peak"] < rp["peak"] + need):
                continue
            good.append((r["peak"], r["sent"], col is None, col, r))
        if not good:
            if self.FEVER_SPAWN:
                res = yield from self._spawn_search(s, t, ctl, dodges, rp)
                if res is not None:
                    return res
            return None
        # 1P が何もしない場合でも確かめる（1P の連爆から送られてくる攻撃は先読みで分からず、それを巻き込んで連爆が続く
        # 見込みは外れうる。試験で、前の連爆が続く見込みで撃ったが、実際は先に終わり、パーフェクトを失った）
        idle = no_input(self.plan_sim)
        rq = self._plan_chain_sim(s, key, ctl, entry, t, dodges, p1=idle)
        self.os_stats["sims"] += 1
        yield
        best = None
        for _pk, _sn, _ch, col, r in sorted(good, key=lambda g: g[:3], reverse=True)[:self.BRIDGE_VERIFY]:
            r2 = self._chain_sim(s, t, OneShotController(self.plan_sim, col, self.os_lost0), p1=idle)
            self.os_stats["sims"] += 1
            yield
            if (r2["hurt"] or r2["over"] is None or not r2["bridge"] or ((perfect(rp) or perfect(rq)) and not perfect(r2))
                    or (not rq["hurt"] and r2["peak"] < rq["peak"] + need)):
                continue
            best = (col, r)
            break
        if best is None:
            return None
        col, r = best
        how = "chase a zako" if col is None else f"wait at X {col:#06x}"
        return col, (f"fever chain bridge: shoot one zako of this formation into the chain ({how}): top hit count "
                     f"{rp['peak']} -> {r['peak']}, attacks sent {rp['sent']} -> {r['sent']}"
                     + (f", shot at t={r['shot']} into the chain at {r['bridge']} hits" if r["shot"] is not None else "")
                     + (f" (the plan with {len(dodges)} dodges)" if dodges else "")
                     + (" (still a perfect)" if perfect(r) else ""))

    def _spawn_tracks(self, s, after_over=False):
        """自機が動かず撃たない場合の先読みで、編隊ザコの動きと、2P の連爆が終わるフレーム（終わらなければ None）。
        ([[枠, 種類, 体力, 出ていくフレーム, [(フレーム, X, Y), ...]], ...], 連爆が終わるフレーム)。
        フレームは先読みの入力の番号（1 から）。出ていくフレームは、作られた位置から初めて動いたフレーム。
        after_over: 編隊が終わった局面から、次の編隊が終わるまで先読みする（ザコが一度出るまでは終わりとみなさない）。
        3 つ目に dict(made=ザコが初めて出たフレーム, sent=送る攻撃の待ち行列に積んだ数, hp=その体力の合計（attack_level）,
        peak=Hit数の最大, fever=[各フレームのフィーバー中か]) も返す"""
        sim = self.plan_sim
        rd = sim.u.mem_read
        tr, out, end = {}, [], [None]
        info = dict(made=None, sent=0, hp=0, peak=s.ram[S2 + 0x8F1], fever=[], wr=s.ram[S2 + 0xAF1])

        def inp(i):
            m = rd(0x100000 + P.P2F, 30 * 0x100)
            live = P.mask_slots(P.zako_mask(m, 0))
            for k in live:
                o = k * 0x100
                y, x = struct.unpack_from(">HH", m, o)
                if k not in tr:
                    tr[k] = [k, m[o + 0x7B], m[o + 0x90], None, []]
                    out.append(tr[k])
                g = tr[k]
                if g[3] is None and g[4] and (x, y) != g[4][-1][1:]:
                    g[3] = i
                g[4].append((i, x, y))
            for k in [k for k in tr if k not in live]:
                del tr[k]
            w = rd(0x100000 + S2, 0xAF2)
            if end[0] is None and not w[0x8F1]:
                end[0] = i
            info["peak"] = max(info["peak"], w[0x8F1])
            k = (w[0xAF1] - info["wr"]) & 31
            info["sent"] += k
            info["hp"] += k * (attack_level(w[0x8F1]) + 1)
            info["wr"] = w[0xAF1]
            info["fever"].append(bool(w[0x251]))
            if live and info["made"] is None:
                info["made"] = i
            if w[0x50A] != 0 and not live and (info["made"] is not None or not after_over):
                raise _LureStop()
            return 0
        try:
            P.run_quiet(sim, s.ram, s.regs, self.LURE_CHECK_MAX, inp)
        except _LureStop:
            pass
        return out, end[0], info

    def _spawn_cands(self, tracks, px, py, after, end=None):
        """出口撃ちの的の候補 [(撃ち始めるフレーム, X, 撃つ数, 撃つ Y or None, 当たるフレーム), ...]（撃ち始めるフレームの早い順）。
        after: これより後に撃ち始める（自機が今の位置から動く時間も足す）。end: 当たるフレームをこれより前にする（None: 決めない）。
        体力 SPAWN_MAX_HP 以下の普通の編隊ザコ（泡ザコ・オーブは除く）が、出ていってから、ショットの届く高さ（SPAWN_TOP 以下）に
        来た最初のフレームと、その SPAWN_LATER フレーム後に当たるように撃つ。X は当たるフレームのザコの X。撃つ高さは、今の高さと、
        SPAWN_UP_Y（今より上なら。上で撃つとショットが早く届く）"""
        out = []
        for gy in (None, self.SPAWN_UP_Y):
            fy = py if gy is None else gy
            if gy is not None and gy <= py:
                continue
            for _k, kind, hp, leave, pts in tracks:
                if kind != 1 or hp > self.SPAWN_MAX_HP or leave is None:
                    continue
                first = None
                for i, x, y in pts:
                    if i < leave or y > self.SPAWN_TOP:
                        continue
                    if y < fy + 0x1000 or (end is not None and i > end - 2):
                        break                   # 自機に近い（もう出口の近くではない）・連爆が終わる
                    if first is not None and i < first + self.SPAWN_LATER:
                        continue
                    f = max(1, -(-(y - 0x300 - fy) // P.SHOT_VY))      # ショットが届くまでのフレーム数（見込み）
                    tf = i - f
                    if tf < after + max(abs(x - px), abs(fy - py)) // P.PlanController.SPEED + 1:
                        continue
                    if all(abs(tf - c[0]) > 1 or abs(x - c[1]) >= 0x200 or c[3] != gy for c in out):
                        out.append((tf, x, hp, gy, i))
                    if first is not None:
                        break
                    first = i
        out.sort(key=lambda c: c[0])
        return out

    def _spawn_search(self, s, t, ctl, dodges, rp):
        """出口撃ち（FEVER_SPAWN）の候補を先読みで選ぶ（generator。先読み 1 回ごとに yield）。(的の並び, 説明) か None。
        的の並びは [(撃ち始めるフレーム, X, 撃つ数, 撃つ Y or None), ...]（フレームは手順の始まりから + PLAN_LEAD）。
        パーフェクトは求めない。最初の的は、続いている連爆に撃ち足す（bridge）ものに限る"""
        tracks, end, _info = self._spawn_tracks(s)
        self.os_stats["sims"] += 1
        first = self._spawn_cands(tracks, s.x, s.y, self.SPAWN_SLACK, end)[:self.SPAWN_CANDS]
        if not first:
            return None             # 連爆が終わる前に当たる候補がない
        yield
        px, py = s.x, s.y
        lost0 = self.os_lost0
        key = lambda r: (r["sent"], r["peak"])

        def run(tg, s_=s, t_=t, p1=None):
            return self._chain_sim(s_, t_, SpawnShotController(self.plan_sim, [(t + g[0],) + g[1:] for g in tg], t_, lost0),
                                   p1=p1)

        def gain(r, base):
            return (not r["hurt"] and r["over"] is not None and r["sent"] >= base["sent"] + self.SPAWN_MIN_SENT
                    and r["peak"] >= base["peak"])
        best = None
        for c in first:
            r = run([c[:4]])
            self.os_stats["sims"] += 1
            yield
            if r["bridge"] and gain(r, rp) and (best is None or key(r) > key(best[1])):
                best = ([c[:4]], r)
        if best is None:
            return None
        # 次の組も撃つ（前の的を撃ち始めてから SPAWN_GAP フレームより後）。送る攻撃・Hit数が増えるなら加える
        for _ in range(self.SPAWN_MAX_TARGETS - 1):
            last = best[0][-1]
            add = None
            ly = py if last[3] is None else last[3]
            for c in self._spawn_cands(tracks, last[1], ly, last[0] + self.SPAWN_GAP)[:self.SPAWN_MORE]:
                tg = best[0] + [c[:4]]
                r = run(tg)
                self.os_stats["sims"] += 1
                yield
                if (not r["hurt"] and r["over"] is not None and r["bridge"] and key(r) > key(best[1])
                        and (add is None or key(r) > key(add[1]))):
                    add = (tg, r)
            if add is None:
                break
            best = add
        tg, r = best
        # 1P が何もしない場合でも、送る攻撃が増えるか（1P から送られてくる攻撃を巻き込む見込みに頼らない）
        idle = no_input(self.plan_sim)
        rq = self._plan_chain_sim(s, self.active[0], ctl, self.active[1], t, dodges, p1=idle)
        self.os_stats["sims"] += 1
        yield
        r2 = run(tg, p1=idle)
        self.os_stats["sims"] += 1
        yield
        if not r2["bridge"] or not gain(r2, rq if not rq["hurt"] else dict(sent=0, peak=0)):
            return None
        # 確かめている間にゲームは進んだ: 今の局面からもう一度先読みし、最初の的にまだ間に合い、被弾せず、送る攻撃が増えるか
        s2, t2, _c = self.os_ctx
        if t2 + 2 > t + tg[0][0]:
            return None
        k0 = (s2.ram[S2 + 0xAF1] - s.ram[S2 + 0xAF1]) & 31      # 確かめている間に送った攻撃
        r3 = run(tg, s2, t2)
        self.os_stats["sims"] += 1
        if r3["hurt"] or r3["over"] is None or r3["sent"] + k0 < rp["sent"] + self.SPAWN_MIN_SENT:
            return None
        where = ", ".join(f"X {x:#06x}" + (f" Y {y:#06x}" if y is not None else "") + f" from t={t + a}"
                          + (f" ({h} shots)" if h > 1 else "") for a, x, h, y in tg)
        return ([(t + g[0],) + g[1:] for g in tg],
                f"fever spawn shot (gives up the perfect): shoot {len(tg)} zako just out of the spawn point ({where}): "
                f"top hit count {rp['peak']} -> {r['peak']}, attacks sent {rp['sent']} -> {r['sent']}"
                + (f", first kill at t={r['shot']} into the chain at {r['bridge']} hits" if r["shot"] is not None else ""))

    def _xs_job(self):
        """次の編隊の出口撃ちの候補を先読みで選ぶ（generator。先読み 1 回ごとに yield）。(的の並び, 説明) か None。
        的の並びのフレームは、編隊が終わった局面（xs_ctx0）からの処理の数 + 1"""
        s, _L0 = self.xs_ctx0
        tracks, end, info = self._spawn_tracks(s, after_over=True)
        self.os_stats["sims"] += 1
        made = info["made"]
        if made is None:
            return None
        cands = self._spawn_cands(tracks, s.x, s.y, self.SPAWN_NEXT_SLACK, end)[:self.SPAWN_CANDS]
        if not cands:
            return None                     # 連爆が終わる前に当たる候補がない
        yield
        n = len(tracks)
        fv = info["fever"]
        k = made + self.SPAWN_NEXT_FEVER_AT
        fever_later = fv[min(k, len(fv)) - 1] if fv else False
        if not fever_later:
            return None                     # フィーバーがすぐ終わる: 次の編隊はパーフェクト（攻撃の加速）を取る
        # 次の編隊の手順がパーフェクトになった場合の見込み: 新しい連爆が 1〜n Hit になり、2 Hit目から送る
        base_sent = info["sent"] + n - 1
        base_hp = info["hp"] + sum(attack_level(h) + 1 for h in range(2, n + 1))
        base_peak = max(info["peak"], n)
        idle = no_input(self.plan_sim)
        key = lambda r: (r["hp"], r["peak"])

        def run(tg, s_=s, t_=0, p1=idle):
            return self._chain_sim(s_, t_, SpawnShotController(self.plan_sim, tg, t_, None), p1=p1, after_over=True)

        def ok(r, k0=0):
            return not r["hurt"] and r["bridge"] and r["hp"] + k0 >= base_hp + self.SPAWN_NEXT_MIN_HP
        best = None
        for c in cands:
            r = run([c[:4]])
            self.os_stats["sims"] += 1
            yield
            if ok(r) and (best is None or key(r) > key(best[1])):
                best = ([c[:4]], r)
        if best is None:
            return None
        for _ in range(self.SPAWN_MAX_TARGETS - 1):
            last = best[0][-1]
            ly = s.y if last[3] is None else last[3]
            add = None
            for c in self._spawn_cands(tracks, last[1], ly, last[0] + self.SPAWN_GAP)[:self.SPAWN_MORE]:
                tg = best[0] + [c[:4]]
                r = run(tg)
                self.os_stats["sims"] += 1
                yield
                if ok(r) and key(r) > key(best[1]) and (add is None or key(r) > key(add[1])):
                    add = (tg, r)
            if add is None:
                break
            best = add
        tg, r = best
        # シミュレーターの 1P の動き（送られてくる攻撃）でも被弾しないか
        r2 = run(tg, p1=None)
        self.os_stats["sims"] += 1
        yield
        if r2["hurt"]:
            return None
        # 確かめている間にゲームは進んだ: 今の局面からもう一度先読みし、最初の的にまだ間に合い、同じ条件を満たすか
        s2, L2 = self.xs_ctx
        t2 = (L2 - _L0) & 0xFFFF
        if t2 + 2 > tg[0][0]:
            return None
        k0 = ((s2.ram[S2 + 0xAF1] - s.ram[S2 + 0xAF1]) & 31) * (attack_level(s2.ram[S2 + 0x8F1]) + 1)  # 確かめている間に送った分
        r3 = run(tg, s2, t2)
        self.os_stats["sims"] += 1
        if not ok(r3, k0):
            return None
        where = ", ".join(f"X {x:#06x}" + (f" Y {y:#06x}" if y is not None else "") + f" from t={a}"
                          + (f" ({h} shots)" if h > 1 else "") for a, x, h, y in tg)
        perf = r["over"] is not None and r["came"] > 0 and r["chain"] + 1 == r["came"]
        return tg, (f"fever spawn shot into the next formation (the chain is still going at {s.ram[S2 + 0x8F1]} hits; "
                    f"the next formation comes at t={made}): shoot {len(tg)} zako just out of the spawn point ({where}): "
                    f"top hit count {base_peak} -> {r['peak']}, attacks sent {base_sent} -> {r['sent']}, their health "
                    f"{base_hp} -> {r['hp']} (vs. a perfect plan)"
                    + (f", first kill at t={r['shot']} into the chain at {r['bridge']} hits" if r["shot"] is not None else "")
                    + (" (the next formation is still a perfect)" if perf else ""))

    def _xs_step(self, s, ram, in_round):
        """手順を実行していないときに毎フレーム呼ぶ。次の編隊の出口撃ちを確かめ始め・続け、撃っている最中なら入力を返す
        （それ以外は None）"""
        L = self._logic(ram, s.frame) if self.LOGIC_TIME else s.frame
        if self.xs is None and self.xs_job is None:
            if (not self.xs_tried and in_round and self.plan_sim is not None and s.regs is not None
                    and ram[S2 + 0x251] and ram[S2 + 0x8F1] and ram[S2 + 0x50A] != 0 and not P.Env.zako(ram)):
                # フィーバー中に、連爆が続いたまま編隊が終わった
                self.xs_tried = True
                self.xs_ctx0 = self.xs_ctx = (s, L)
                self.xs_life = ram[LIFE]
                self.xs_job = self._xs_job()
                self.os_stats["next_checked"] += 1
            return None
        if not in_round or ram[LIFE] < self.xs_life or (self.xs is not None and self._danger(s)
                                                         and not self._xs_safe(s, ram)):
            if self.xs is not None:
                o = self._danger_obj(s)
                self.log(f"[perfect] spawn shot into the next formation stopped: "
                         + (f"danger (kind {o.kind})" if o is not None else "hit or the round is over"))
            self.xs, self.xs_job = None, None
            return None
        if self.xs_job is not None:
            self.xs_ctx = (s, L)
            g, done = self._run_job(self.xs_job, "spawn shot")
            if done:
                self.xs_job = None
            if g:
                tg, msg = g
                self.xs = dict(ctl=SpawnShotController(self.shim, tg, 0, None), L0=self.xs_ctx0[1], prev=None, bits=None,
                               done_t=None, started=False)
                self.os_stats["next_spawned"] += 1
                self.log(f"[perfect] f={s.frame} {msg}")
            if self.xs is None:
                return None
        x = self.xs
        t = (L - x["L0"]) & 0xFFFF
        if self.LOGIC_TIME and t == x["prev"] and x["bits"] is not None:
            return x["bits"]                # 処理落ちでゲームが進まなかった: 前の入力のまま
        c = x["ctl"]
        if c.done:
            if x["done_t"] is None:
                x["done_t"] = t
            over = x["started"] and ram[S2 + 0x50A] != 0 and not P.Env.zako(ram)
            if c.killed or not ram[S2 + 0x8F1] or over or t - x["done_t"] > self.SPAWN_NEXT_HOLD:
                self.log(f"[perfect] f={s.frame} spawn shot into the next formation done (t={t}, hits {ram[S2 + 0x8F1]}, "
                         f"{ram[S2 + 0x50F]} of {ram[S2 + 0x50E]} by explosion so far)")
                self.xs = None
                return None
        c.frame = t
        bits = c(t + 1)
        x["prev"], x["bits"] = t, bits
        return bits

    def _xs_safe(self, s, ram):
        """危ない物体が近いとき、次の編隊の出口撃ちをこのまま DODGE_H フレーム続けても当たらないか（手順の "continue" と同じ
        確かめ方。確かめたら 3 処理の間は確かめ直さない）"""
        x = self.xs
        L = self._logic(ram, s.frame) if self.LOGIC_TIME else s.frame
        t = (L - x["L0"]) & 0xFFFF
        if t <= x.get("safe_until", -1):
            return True
        if self.evaluator is None or self.plan_sim is None or s.regs is None:
            return False
        try:
            seq = self._plan_inputs(s, x["ctl"], t, self.DODGE_H)
            ev = self._eval_dodges(s, [[seq]])[0]
        except Exception as e:
            self.log(f"[perfect] spawn shot into the next formation: prediction failed ({e})")
            return False
        if ev is None or ev[6] <= self.DODGE_H or (self.CONTINUE_MARGIN and ev[1] <= self.CONTINUE_GAP):
            return False
        x["safe_until"] = t + 3
        if not x.get("safe_logged"):
            x["safe_logged"] = True
            self.log(f"[perfect] f={s.frame} spawn shot into the next formation: danger nearby, but predicted safe: continue")
        return True

    def _os_columns(self, s):
        """1 匹撃ちで待つ X の候補（ザコの今の X。自機に近い順、8 ドット以上離れたもの）"""
        x0, x1 = P.PlanController.FIELD[:2]
        o = [min(max(z[1], x0), x1) for z in P.Env.zako(s.ram)]
        o.sort(key=lambda x: abs(x - s.x))
        out = []
        for x in o:
            if all(abs(x - y) >= 8 * DOT for y in out):
                out.append(x)
        return out

    # 起爆の締め切り（DET_DEADLINE。--no-det-deadline で止める。2026-12-19）: 手順をシミュレーターで実行したときの起爆の時刻
    # （ライブラリの "det_at"。tss_shot_targets.py det）に DET_GRACE を足しても、最初のザコがまだ消えていなければ、手順は崩れている
    # とみなしてやめ、ふだんの動き（残ったザコの片付け）に任せる。12/19 のテストプレイの記録では、かわしたことで起爆のショットを
    # 撃てず、起爆の予定から 120〜300 フレームも撃たずに待ち続け、その間にザコが自機より下へ抜けて逃げた（編隊 3/1・5/0）
    DET_DEADLINE = True
    DET_GRACE = 30
    # フィーバー中の編隊でも締め切りを使う（DET_FEVER。--no-det-fever で止める。2026-12-28）: 以前は使わなかったので、12/27 のテストプレイの
    # 編隊 11/1 で、起爆のショットが返ってきたリバースアタックに遮られた後、約 270 フレーム撃たずに待ち続けた。フィーバー中は泡ザコが
    # 普通のザコとして出て、起爆の時刻が変わる（ふつうの編隊の "det_at" では、成功する手順まで誤ってやめるものがある）ので、
    # フィーバー中の編隊として測った "det_at_fever" を使う
    # 予定を過ぎても、まだ撃つショットが残っていれば、すぐにはやめない（同じ手順でも、体力の具合で遅いほうのショットで起爆することがある）:
    # 手順の続きを、最後のショット + DET_GRACE まで DET_FEVER_EVERY フレームごとに先読みし、起爆しないと分かったらやめる。
    # 1 匹撃ち・連爆つなぎの間は、手順の予定と関係ないので使わない
    DET_FEVER = True
    DET_FEVER_EVERY = 8

    def _det_plan(self, entry):
        """手順の起爆の時刻（ずらす前）。使わない編隊（測っていない）なら None"""
        even, orb = getattr(self, "cur_even", False), getattr(self, "cur_orb", False)
        fever = getattr(self, "cur_fever", False)
        if fever and (orb or not self.DET_FEVER):
            return None
        d = entry.get("det_at_fever" if fever else "det_at_even" if even else "det_at_orb" if orb else "det_at")
        if not d:
            return None
        ch = self.agent_char
        det = d.get(str(self.CHAR_ALIAS.get(ch, ch))) if ch is not None else None
        if det is None:
            det = max(d.values())   # このキャラクターで測れていなければ、いちばん遅いキャラクターの時刻
        return det

    def _det_limit(self, entry, ctl=None, t=None):
        """起爆の締め切り。使わない編隊なら None。フィーバー中は、残りのショット（plan_shots）の最後 + DET_GRACE まで延ばす"""
        det = self._det_plan(entry)
        if det is None:
            return None
        limit = det + self.det_extra + self.DET_GRACE
        if self.cur_fever and ctl is not None:
            shots = plan_shots(ctl, t)
            if shots:
                self.det_last = max(self.det_last, max(f for _i, f in shots) + self.DET_GRACE)
            limit = max(limit, self.det_last)
        return limit

    def _det_late(self, ram, entry, t, s=None, key=None, ctl=None):
        """起爆の締め切りを過ぎたのに起爆していなければ True（理由は self.det_why）。
        体力がそろう編隊は "det_at_even"、オーブ入りの編隊はオーブ入りの手順（orb_plans）の "det_at_orb" を使う（ふつうの手順を
        オーブ入りの編隊で使うときは、オーブで起爆の時刻が変わるので使わない）。フィーバー中の編隊は "det_at_fever"（DET_FEVER）"""
        det = self._det_plan(entry)
        if det is None:
            return False
        fever = self.cur_fever
        if fever and self.oneshot is not None:
            return False
        first = det + self.det_extra + self.DET_GRACE
        limit = self._det_limit(entry, ctl, t) if fever else first
        if t <= first:
            return False
        if ram[S2 + 0x50F] or ram[S2 + 0x50E] > len(P.Env.zako(ram)):
            return False            # 起爆した（爆発で倒れた・消えたザコがいる）
        if t <= limit and not self._det_fever_dead(s, key, ctl, entry, t, limit):
            return False
        self.det_why = (f"no detonation by t={limit} (planned at t={det}"
                        + (f", shots delayed by {self.det_extra}" if self.det_extra else "") + ")")
        return True

    def _det_fever_dead(self, s, key, ctl, entry, t, limit):
        """フィーバー中、手順の起爆の予定 + DET_GRACE は過ぎたが、残りのショットの分の締め切り（limit）はまだのとき: 手順の続きを先読みし、
        起爆しないと分かれば True。先読みは DET_FEVER_EVERY フレームごと（時間がなければ次のフレームに回す。かわしている間は確かめない）"""
        if self.dodging is not None or t < self.det_next or self.plan_sim is None or s.regs is None or self._time_left() <= 0.006:
            return False
        self.det_next = t + self.DET_FEVER_EVERY
        s = copy.copy(s)                # 1P は避けないので、K.O. されないように体力を満タンにする（_collapsed と同じ）
        ram = bytearray(s.ram)
        ram[LIFE1] = 40
        s.ram = bytes(ram)
        try:
            r = self._plan_until_detonation(s, key, ctl, entry, t, limit)
        except Exception as e:
            self.log(f"[perfect] detonation check failed ({e})")
            return False
        return r is not None and r[0].startswith("nothing")

    # 手順が崩れていないかの確認（COLLAPSE_CHECK。--no-collapse-check で止める。2026-12-24）: かわした後に手順へ戻るとき、まだ起爆して
    # いなければ、手順の続きを起爆の締め切りまで先読みする。残りのショットをすべて撃っても 1 匹も爆発で倒れず、締め切りを過ぎるか
    # 当たるなら、手順は崩れている。残りのショットを遅らせれば（COLLAPSE_DELAYS）パーフェクトになるならそうし、だめなら、
    # それまで COLLAPSE_LEAD フレームを切ったところで手順をやめる（余裕があるうちに、ふだんの動きでザコを倒す）。12/24 のテストプレイの編隊 15 では、かわして戻るのが遅れ、移動の途中で
    # 撃ったショットがすべて外れたのに、手順どおりに隅へ動いて待ち、降りてきたザコに追いつめられてボムを使った
    COLLAPSE_CHECK = True
    COLLAPSE_DELAYS = (6, 12, 18, 24)
    COLLAPSE_LEAD = 60         # 当たる・締め切りを過ぎるまでがこれより長ければ、まだやめず、COLLAPSE_EVERY フレーム後に確かめ直す
    COLLAPSE_EVERY = 8
    COLLAPSE_WITHIN = 6        # 時間が足りなければ、このフレーム数までは次のフレームに回す

    def _collapsed(self, s, key, ctl, entry, t):
        """手順が崩れていれば理由、崩れていなければ None（上の説明）。ショットを遅らせて直せるなら、遅らせて None"""
        ram = s.ram
        if t < self.collapse_at:
            return None
        t0, self.collapse_at = self.collapse_at, None
        if (self.plan_sim is None or s.regs is None or self.evaluator is None or ram[S2 + 0x50F]
                or ram[S2 + 0x50E] > len(P.Env.zako(ram))):
            return None
        if self._time_left() <= 0.006 and t - t0 < self.COLLAPSE_WITHIN:
            self.collapse_at = t0
            return None
        self.det_stats["collapse_checked"] += 1
        limit = self._det_limit(entry, ctl, t)
        if limit is None:
            return None
        # 先読みの中の 1P は避けないので、体力が少ないと K.O. されてフィールドのザコがすべて消える: 体力を満タンにして確かめる
        s = copy.copy(s)
        ram = bytearray(ram)
        ram[LIFE1] = 40
        s.ram = bytes(ram)
        try:
            r = self._plan_until_detonation(s, key, ctl, entry, t, limit)
            if r is None:
                return None
            shots = [i for i, _f in plan_shots(ctl, t)]
            delays = self.COLLAPSE_DELAYS if shots else ()
            longest = 0.0
            while self.collapse_i < len(delays):
                if r[1] - t > self.COLLAPSE_WITHIN and (self._time_left() <= 0.004
                                                        or (longest and self._soft_left() <= longest * self.JOB_MARGIN)):
                    self.collapse_at = t + 1              # 時間切れ（か、次の 1 回が目安の時間に収まらない）: 次のフレームで続きから試す
                    return None
                dl = delays[self.collapse_i]
                self.collapse_i += 1
                t1 = time.perf_counter()
                c = self._full_check(s, key, ctl, entry, t, None, shots, dl)
                longest = max(longest, time.perf_counter() - t1)
                if c == "timeout" and self.collapse_to < len(delays):
                    self.collapse_i -= 1                  # 途中で時間切れ: 次のフレームで同じ量から
                    self.collapse_to += 1
                    self.collapse_at = t + 1
                    return None
                if c and c != "timeout" and c[0]:
                    self.active[1] = shift_shot_targets(entry, ctl, t, self.st_used, shots, dl, shot_char(self))
                    shift_shots(ctl, shots, dl, t)
                    self.det_extra += dl
                    self.det_stats["collapse_delayed"] += 1
                    self.log(f"[perfect] formation {key}: t={t} the plan would not detonate after the dodge ({r[0]}): "
                             f"delay the {len(shots)} remaining shots by {dl} ({c[2]})")
                    return None
            self.collapse_i = self.collapse_to = 0
            if r[1] - t > self.COLLAPSE_LEAD:
                self.collapse_at = t + self.COLLAPSE_EVERY     # まだ先: 手順を続けて、後で確かめ直す（その間に直ることがある）
                return None
            return f"it would not detonate any more ({r[0]})"
        except Exception as e:
            self.log(f"[perfect] collapse check failed ({e})")
            return None

    def _plan_until_detonation(self, s, key, ctl, entry, t, limit):
        """手順の続きを、起爆（1 匹でも連鎖で倒れる・消える）まで先読みする。起爆するなら None、残りのショットを撃ち終えても
        起爆せず、limit を過ぎるか当たるなら、(その説明, 時刻)。撃ち終える前か、ショットが飛んでいる間に当たる（かわす処理に任せる）なら None"""
        from tss_dodge import clone_controller
        sim = self.plan_sim
        rd = sim.u.mem_read
        c = clone_controller(ctl)
        c.sim = sim
        fp = self._fire_ns()
        life0 = s.ram[LIFE]
        shots = plan_shots(ctl, t)
        last = max((f for _i, f in shots), default=t)
        st = {"res": None}

        def inp(i):
            tt = t + i - 1
            if rd(0x100000 + LIFE, 1)[0] < life0:
                st["res"] = (f"hit at t={tt}", tt) if tt > last and not PerfectPlayer._shots_up(rd(0x100000, 0x6000)) else None
                raise _LureStop()
            blk = rd(0x100000 + P.P2F, 30 * 0x100)
            came, chain = rd(0x100000 + S2 + 0x50E, 2)
            if chain or came > len(P.mask_slots(P.zako_mask(blk, 0))):
                raise _LureStop()
            if tt > limit:
                st["res"] = (f"nothing destroyed by t={limit}", limit)
                raise _LureStop()
            b_, u_ = plan_bits(c, tt)
            return PerfectPlayer._filter_fire(fp, b_, u_, key, entry, blk, P.P2F)
        try:
            P.run_quiet(sim, s.ram, s.regs, max(1, limit - t + 3), inp)
        except _LureStop:
            pass
        return st["res"]

    def _perfect_lost(self, ram, t):
        """パーフェクトの条件は「爆発で倒れた数 + 1 = 出た数」。連鎖以外で消えたザコ（ショットで倒した・画面の外へ出た）が
        2 匹以上になるか、起爆の後に連鎖が止まったのにザコが残って（またはまだ出てくる途中で）いれば、もう取れない"""
        cur = {z[0] for z in P.Env.zako(ram)}
        chain = ram[S2 + 0x50F]
        if self.fc_prev is None or t <= 1:
            self.fc_prev, self.fc_chain, self.fc_lost, self.fc_last_chain = cur, chain, 0, None
            return False
        died = self.fc_prev - cur
        dchain = (chain - self.fc_chain) % 256
        nonchain = max(0, len(died) - dchain)
        self.fc_lost += nonchain
        if dchain:
            self.fc_last_chain = t
        if nonchain and self.fc_last_chain is None:
            self.fc_last_chain = t            # 起爆（連鎖はここから）
        self.fc_prev, self.fc_chain = cur, chain
        if self.fc_lost >= 2:
            self.lost_why = f"{self.fc_lost} zako were lost outside the chain (shot or escaped)"
            return True
        still_coming = ram[S2 + 0x50A] == 0           # 台本がまだ進んでいる（これから出るザコがいる）
        if self.fc_lost >= 1 and self.fc_last_chain is not None and t - self.fc_last_chain > self.CHAIN_GAP \
                and (cur or still_coming):
            self.lost_why = f"the chain stopped {t - self.fc_last_chain} frames ago with {len(cur)} zako left" \
                            + (" (more to come)" if still_coming else "")
            return True
        return False

    ATTACK_KINDS = (9, 10, 11, 12)
    ATTACK_LOOK = 24           # 送られた攻撃: 今の移動量のまま何フレーム先まで見るか
    ATTACK_NEAR = 14 * DOT     # 送られた攻撃: その間にこれより近づくなら危ない
    # "path": 送られた攻撃は進む先で判定 / "dist": 昔の判定（DANGER_DIST 以内なら危ない）/
    # "both": DANGER_DIST 以内か、進む先で ATTACK_NEAR より近づくなら危ない（既定。2026-12-03 のテストプレイで、真下へ速く
    # 落ちてくる攻撃に 40 ドット（約 6 フレーム前）まで気づかず被弾したため。気づいた後は、先読みで手順を続けて当たらないかを
    # 確かめるので、早く気づいても、当たらない攻撃で手順をやめることはない）
    DANGER_MODE = "both"

    def _danger_obj(self, s):
        """手順をやめるべき危ない物体（なければ None）。
        死神・ボス関係は DANGER_DIST 以内なら危ない。送られた攻撃は、狙う位置が出現したときに決まり、その後は自機を
        追わない（まっすぐか放物線で進む）ので、今の移動量のまま ATTACK_LOOK フレーム進めて、ATTACK_NEAR より
        近づくときだけ危ないとする（そばを通り過ぎるだけの攻撃で手順をやめない）"""
        mode = self.DANGER_MODE
        if mode == "both" and not (self.DODGE and self.plan_sim is not None):
            mode = "dist"              # 先読みで確かめられないときは、早く気づくと手順をやめすぎる
        for o in s.objects:
            if o.kind not in self.DANGER_KINDS:
                continue
            d0 = max(abs(o.x - s.x), abs(o.y - s.y))
            if o.kind in self.ATTACK_KINDS and mode in ("path", "both"):
                if d0 < (self.DANGER_DIST if mode == "both" else self.ATTACK_NEAR):
                    return o
                if d0 > self.DANGER_DIST + self.ATTACK_LOOK * 6 * DOT:
                    continue
                for t in range(1, self.ATTACK_LOOK + 1):
                    if max(abs(o.x + o.dx * t - s.x), abs(o.y + o.dy * t - s.y)) < self.ATTACK_NEAR:
                        return o
            elif d0 < self.DANGER_DIST:
                return o
        return None

    def _danger(self, s):
        return self._danger_obj(s) is not None


# ---------------------------------------------------------------------------------------------
# 練習: 指定した編隊を 1P 側へ順に出す（人が 1P で練習し、--record で記録して tss_human_ref.py で手順にする）

S1 = 0xC000                    # 1P 側の値（$10C000〜）
P1F = 0x0000                   # 1P のフィールドの物体


class Practice1P:
    """PerfectPlayer と同じ使い方（step / pop_writes）。2P は普段どおりエージェントが操作し（step は None を返す）、
    1P 側へ、ライブラリのキーの形（"21/0@15" など）で指定した編隊を順に出す。人の練習の邪魔にならないよう、
    1P のフィールドに来た死神・送られた攻撃は消す。結果（パーフェクトか）を表示する。Lua の CONFIG.perfect_demo = true が必要"""

    GAP = 120
    MAX_T = 1200

    def __init__(self, lib, keys, log=print):
        self.lib, self.keys, self.log = lib, keys, log
        self.ptrs = lib["script_ptrs"]
        self.shim = RamShim()
        self.demo = True               # Lua の書き込みの許可の確かめ（tss_p2_agent）に使う
        self.i = 0
        self.wait = 300
        self.active = None             # (key, 始まりのフレーム)
        self.pending = None
        self.results = {}

    def pop_writes(self):
        w = self.shim.writes
        self.shim.writes = []
        return w

    def _inject(self, key):
        sc, d, speed = PerfectPlayer.parse_key(key, self.lib["speed"])
        w = self.shim.u.mem_write
        for i in range(32):
            w(0x100000 + P1F + i * 0x100 + 0x28, b"\0")
        for g in range(4):
            w(0x10CD00 + g * 0x20, b"\0")
        w(0x10C00C, b"\0")                       # 組の数（P ROM $02B224 で +1、ザコを消す処理 $029BD4 で −1）。ザコを直接消すので 0 に戻す（残ると、編隊が終わっても待ち（$x50A = 4）にならない）
        # 実機と同じ開始（tss_perfect.NATURAL_START）: 最初の待ちが 0 の台本は「読み込む前の局面」として書き込み、
        # 1 組目はゲームに出させる
        pos, wait8, counter, f512 = P.script_start(self.lib["script_waits"][sc], self.ptrs[sc], speed)
        w(0x10C502, struct.pack(">H", wait8))
        w(0x10C504, struct.pack(">I", pos))
        w(0x10C500, struct.pack(">H", counter))
        for a in (0x50D, 0x50E, 0x50F, 0x510, 0x512, 0x240, 0x220):
            w(0x10C000 + a, b"\0")
        w(0x10C512, bytes([f512]))
        w(0x10C509, bytes([sc]))
        w(0x10C50A, b"\0")
        w(0x10C50C, bytes([d]))
        w(0x10C50B, bytes([speed]))
        w(0x100000 + MARK, bytes([MARK_VAL]))

    def _clean(self, ram):
        for i in range(30):
            o = P1F + i * 0x100
            if ram[o + 0x28] and ram[o + 0x7B] in (5, 9, 10, 11, 12):
                self.shim.u.mem_write(0x100000 + o + 0x28, b"\0")

    def step(self, s):
        ram = s.ram
        if ram is None:
            return None
        self.shim.ram = ram
        in_round = ram[0x2528] != 0 and ram[0x5928] != 0
        if in_round:
            self._clean(ram)
        if self.active:
            key, f0 = self.active
            t = s.frame - f0
            zs = [i for i in range(30) if ram[P1F + i * 0x100 + 0x28] and ram[P1F + i * 0x100 + 0x7B] in (1, 2, 3)]
            sc = PerfectPlayer.parse_key(key, self.lib["speed"])[0]
            if ram[S1 + 0x509] != sc or t > self.MAX_T:
                self.log(f"[practice] {key}: interrupted (t={t})")
                self.active = None
            elif ram[S1 + 0x50A] != 0 and not zs:
                n_, c_ = ram[S1 + 0x50E], ram[S1 + 0x50F]
                ok = n_ > 0 and c_ + 1 == n_
                r = self.results.setdefault(key, [0, 0])
                r[0] += ok
                r[1] += 1
                self.log(f"[practice] {key}: {'PERFECT' if ok else 'no perfect'} ({c_} of {n_} by explosion, t={t})  [{r[0]}/{r[1]}]")
                self.shim.u.mem_write(0x100000 + S1 + 0x502, b"\0\x08")
                self.active = None
                self.wait = self.GAP
            return None
        if self.pending:
            key, f_inj = self.pending
            if ram[MARK] == MARK_VAL:
                self.pending = None
                self.shim.u.mem_write(0x100000 + MARK, b"\0")
                self.active = (key, s.frame - 1)
                self.log(f"[practice] {key}: start")
            elif s.frame - f_inj > 30:
                self.pending = None
                self.log("[practice] injection not seen (CONFIG.perfect_demo = true ?)")
                self.wait = self.GAP
            return None
        if (not in_round or not (ram[0xBB31] & 0x80) or ram[S1 + 0x50B] == 0 or ram[S1 + 0x509] == 0xFF
                or ram[S1 + 0x50A] > 1):
            self.wait = max(self.wait, 60)
            return None
        self.wait -= 1
        if self.wait > 0:
            return None
        key = self.keys[self.i % len(self.keys)]
        self.i += 1
        self._inject(key)
        self.pending = (key, s.frame)
        return None
