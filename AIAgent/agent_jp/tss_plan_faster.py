#!/usr/bin/env python3
"""
Twinkle Star Sprites  今の手順より早くパーフェクトが決まる手順をオフラインで探し、開発中のエージェントに反映する道具

  1. 探す（手元の PC で。何時間でも動かしておける。途中で止めても、もう一度同じコマンドを実行すると続きから）
       python tss_plan_faster.py search --rom twinspri.zip --bios neogeo.zip --chars 3 --jobs 3
     結果は faster_<日付>_<時刻>.json（-o で変えられる）。今の手順のあるキャラクター・編隊ごとに:
       - 今の手順（エージェントがそのキャラクターで使う手順）で、パーフェクトが決まるフレームを測る
       - 候補を作る: 同じ編隊のほかの手順、逆向きの編隊の手順の左右反転、人のプレイの記録（--records）、
         シミュレーターの探索（起爆の時刻が早い順に。今の手順より早く終わりうる時刻だけを試す）
       - 候補を、エージェントと同じ動かし方（ショットの撃ち込み先の確認あり）で確かめ、今の手順より --min-gain フレーム以上
         早く終わり、確かさ（開始を 3 通りにずらしたうちの成功数・6 通りにずらしたうちの成功数）が今の手順以上で、
         オーブ入りの編隊でも今の手順で取れるなら取れ、起爆のショットを外したときの安全さ（今の手順が安全なら）も
         落ちず、編隊ザコ接触直後から始めたときの成功（6 通り）が今の手順より --dmg-tol 回を超えて少なくない手順だけを採る
  2. 結果のファイル（faster_….json）を、Claude Code の会話にアップロードし、「反映して」と頼む
  3. Claude Code（開発中のエージェントのあるところ）で反映する
       python tss_plan_faster.py merge faster_20261210_0130.json --rom twinspri.zip --bios neogeo.zip
     反映する前に、どの手順もその場でもう一度確かめる（ライブラリが変わっていても、今の手順と比べ直す）。
     新しい手順は、そのキャラクターだけが使う（"for_chars"）ように、その編隊の手順の先頭に入れる。
     自機の通り道（tss_plan_paths.json）を作り直し、手順の途中でかわしてよい時刻の表（tss_dodge_profiles.json）を
     新しい手順の分だけ作る。反映する前のライブラリは perfect/backup に残す。

  ほかに:
       python tss_plan_faster.py show faster_….json        結果の一覧（アップロードする前に見る）
       python tss_plan_faster.py nominal --rom twinspri.zip --bios neogeo.zip --jobs 4
           エージェントがそのキャラクターで選ぶ手順を、ずらさない開始（手順の待つ位置ちょうど）で確かめ、失敗する手順は
           そのキャラクターでは使わない（"chars" などを 0 にする）。ライブラリの "chars" は、開始を 3 通りにずらしたうちの
           成功数で、2 以上なら使うので、ずらさない開始で失敗する手順も使われることがあった（2026-12-11）
       python tss_plan_faster.py sides --rom twinspri.zip --bios neogeo.zip --jobs 4
           手順を、自機を正中線の同じ側・反対側（PerfectPlayer.SIDE_STARTS の 3 か所ずつ）に置いて始めたときの成功数を測り、
           ライブラリの "chars_side" に書く。エージェントは、編隊が出たときの自機の側でこれを見て手順を選び直す
           （PerfectPlayer.side_pick）。選び直す手順に、かわしてよい時刻の表と自機の通り道がなければ作る（2026-12-15）。
           接触直後の自機で始めたときの成功数も測り、"chars_side_slow" に書く（--what。2026-12-15）

接触直後: 編隊ザコに触れ、はじかれた硬直・気絶から戻って操作できるようになった後の、移動とショットが遅い間（自機の +$78 = 1。
タイマー +$76 = 299 フレームが 0 になると戻る。docs/controls.md の「移動」）。2026-12-15 までは、硬直・気絶の間の自機（MAME の
記録 perfect/hit_states.json）で測っていた。

キー: 「台本/向き」（速さ 9）または「台本/向き@速さ」。キャラクター番号は 0〜12（0 は 10 の手順を使う）。
"""
import argparse
import copy
import datetime
import glob
import hashlib
import json
import os
import shutil
import subprocess
import sys
import time
import types
import zipfile

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
LIB_PATH = os.path.join(HERE, "perfect", "tss_perfect_lib.json")
BASE_STATE = os.path.join(HERE, "perfect", "base_state.tssrec")     # キャラクター 3（ライブラリを作ったキャラクター）
BASE_DIR = os.path.join(HERE, "perfect", "char_bases")
BACKUP_DIR = os.path.join(HERE, "perfect", "backup")
DODGE_PATH = os.path.join(HERE, "perfect", "tss_dodge_profiles.json")
SLOW_TIMER = 299                   # 接触直後になったときのタイマー +$76（$105976）。docs/controls.md の「移動」。実測（キャラクター 1・3）。
                                   # 接触直後の確かめ（dmg6・side_slow_n）は、いつもこの残りで始める
# 待つ位置の選び直し（waits）: 自機の位置でザコの動きが変わらない編隊（2026-12-16 にシミュレーターで、自機を正中線から ±44 ドット
# まで 4 ドットおきに止めて置き、ザコの動きを比べた）。星コインの編隊（32〜39）は除く。編隊 0・2・4 は、自機がザコに当たる少し前に
# 数ドットの違いが出たので除いた
WAIT_FORMS = (1, 3, 5, 6, 7, 8, 9, 10, 11, 15, 17, 19, 20, 23, 24, 25, 27, 28, 29, 30)
WAIT_XS = (-36, -24, -12, 0, 12, 24, 36)     # 待つ位置の候補: 正中線からのドット
WAIT_YS = (0x5000, 0x6000, 0x7000, 0x8000)   # 待つ位置の候補: Y
WAIT_VERIFY = 8                               # 開始を 6 通りずらして確かめる候補の数（手順の待つ位置に近い順）
FORMAT = "tss-faster-1"
TOOL_VERSION = "2026-12-16"
CHAR_ALIAS = {0: 10}               # tss_perfect_play.PerfectPlayer.CHAR_ALIAS と同じ
SHIFTS = (0, 0x400, -0x400)        # キャラクターの確認（"chars"）: 開始を横にずらした 3 通り
MIN_OK = 2                         # 3 通りのうち、これ以上成功した手順だけを使う（PerfectPlayer.CHAR_MIN_OK）
MIN_GAIN = 6                       # 今の手順よりこのフレーム数以上早く終わる手順だけを採る
STAR_FORMS = set(range(32, 40))   # 編隊と同時に星コインが出る特殊な編隊（32〜35 と、同じ台本の 36〜39）。星コインを取る手順が標準
DMG_TOL = 2                        # 接触直後から始めたときの成功（6 通り）が、今の手順よりこの回数を超えて少ない手順は採らない
                                   # （実戦では、1P の攻撃で被弾した直後に編隊が来ることが多い。接触直後の自機は動きが違い、
                                   #   手順によっては失敗する。2026-12-10 の比較で、速い手順のうち 1〜2 割がはっきり弱かった）
SIM_HOLDS = (0xA400, 0xB400, 0xC400)          # シミュレーターの探索で自機が待つ位置（tss_perfect.HOLD_XS と同じ）
SIM_HOLDS_WIDE = (0x9C00, 0xA400, 0xAC00, 0xB400, 0xBC00, 0xC400, 0xCC00)   # --wide のとき
SIM_WINDOWS = 40                   # 待つ位置ごとに、ショットの並びにしてみる起爆の候補の数（早い順）
                                   # （2026-12-11 に 6 から増やした: キャラクター 1 の 24 編隊で、採れた候補は早い順の 26〜34 番目だった）
SIM_DET_TOLS = (3, 6, 10)          # 起爆のザコに当たってよいフレームの幅（窓の前後）。幅ごとに違う撃ち方が決まることがあるので、すべて試す
REFINE_CANDS = 4                   # 速いが確かさが少し足りない候補を、ショットの時刻・位置をずらして直してみる数（1 つの編隊で）
REFINE_VARIANTS = 24               # 1 つの候補につき試す、ずらした手順の数
# 候補にするとき、手順の中身以外（確かめた結果など）は落とす
META = ("chars", "chars_even", "chars_fever", "for_chars", "robust", "mame", "perfect_at", "shot_targets", "found",
        "shot_targets_by_char",
        "even_from", "faster", "orb_k", "star_at", "hurt_at", "char_speed", "chars_side",
        "chars_side_slow")


def jp_now():
    return datetime.datetime.now().strftime("%Y-%m-%d %H:%M:%S")


def load_lib(path):
    with open(path, encoding="utf-8") as f:
        return json.load(f)


def expand(paths):
    """Windows のコマンドプロンプトは * を展開しないので、ここで展開する"""
    out = []
    for p in paths or []:
        g = sorted(glob.glob(p))
        out += g if g else [p]
    return out


def parse_key(key, base_speed):
    import tss_perfect_play as PP
    return PP.PerfectPlayer.parse_key(key, base_speed)


def key_of(sc, d, sp, base_speed):
    return f"{sc}/{d}" + ("" if sp == base_speed else f"@{sp}")


def file_sha1(path):
    h = hashlib.sha1()
    with open(path, "rb") as f:
        for b in iter(lambda: f.read(1 << 20), b""):
            h.update(b)
    return h.hexdigest()


def rom_sha1(rom):
    """twinspri.zip の P ROM（224-p1.p1）の SHA-1。探した PC と反映する PC で同じ ROM かを確かめる"""
    with zipfile.ZipFile(rom) as z:
        name = next((n for n in z.namelist() if n.lower().endswith("224-p1.p1")), None)
        if name is None:
            return None
        return hashlib.sha1(z.read(name)).hexdigest()


def base_for(ch):
    c = CHAR_ALIAS.get(ch, ch)
    p = BASE_STATE if c == 3 else os.path.join(BASE_DIR, f"base_c{c}.tssrec")
    if not os.path.exists(p):
        raise SystemExit(f"キャラクター {ch} の始めの状態がありません: {p}")
    return p


def strip(e):
    """手順の中身だけを残す（確かめた結果などを落とす）"""
    e = copy.deepcopy(e)
    for k in META:
        e.pop(k, None)
    return e


def content_sig(e):
    """手順の中身の同一性（注記・出どころは見ない）"""
    k = ("type", "actions", "shots", "steer", "hold", "px", "py", "avoid", "approach", "ytol", "target", "start", "tol",
         "steps", "lead", "shot_targets")
    return json.dumps({x: e.get(x) for x in k}, sort_keys=True)


# ---------------------------------------------------------------------------------------------
# 手順を確かめる（エージェントと同じ動かし方）

class Checker:
    """キャラクター 1 つ分のシミュレーター。手順を、エージェントの実行と同じく demo=False・ショットの撃ち込み先の確認ありで
    動かす（tss_perfect_play.PerfectPlayer._filter_fire）。キャラクター 3 は perfect/base_state.tssrec と、台本の最初の待ちが
    0 の編隊では 1 フレーム遅れて始めた場合も確かめる（ライブラリの "chars" の 3 と同じ）"""

    def __init__(self, rom, bios, ch, lib):
        from tss_human_ref import Sim
        import tss_perfect_play as PP
        self.PP = PP
        self.ch = CHAR_ALIAS.get(ch, ch)
        self.lib = lib
        self.h = Sim(rom, bios, [base_for(ch)])
        self.env, self.sim, self.P = self.h.env, self.h.sim, self.h.P
        self.pp = PP.PerfectPlayer(lib, log=lambda *a: None)
        self.pp.agent_char = self.ch
        self._full = {}
        self.rom, self.bios = rom, bios

    def run(self, sc, d, sp, e, dx=0, dy=0, late=False, even=False, fever=False, orb=None, slow=None, keep_side=True,
            path=None, record=False):
        """戻り値 (パーフェクトで被弾なしか, 終わったフレーム)。slow: 接触直後（移動とショットが遅い間）の自機で始めるときの、
        タイマー +$76 の残り（SLOW_TIMER）。keep_side: ずらした開始が、自機の X で動きが分かれる編隊で別の動きにならないように
        寄せる（tss_perfect.start_x）。自機をその側に置いて測る側ごとの成功数では False。
        path: 手順の代わりに、その道とショット（{"path", "shots"}。path_record）の PathController で動かす。
        record: 自機の道とショットを記録する（self.last_rec に tss_perfect.ShotRecorder）"""
        PP, P, env, h = self.PP, self.P, self.env, self.h
        px = P.start_x(sc, d, e.get("px", 0xB400), dx) if keep_side else e.get("px", 0xB400) + dx
        ram = env.start_script(h.base.ram, sc, d, px=px, py=max(0x5000, e.get("py", 0x5800) + dy),
                               speed=sp, even=even, fever=fever, orb=orb)
        if slow is not None:
            # 接触直後: 編隊ザコに触れて、はじかれた硬直・気絶から戻った後の、移動とショットが遅い間（自機の +$78 = 1）。
            # 移動量・ショットの速さは +$78 で決まり、タイマー +$76 が 0 になると +$78 が 1 減る（docs/controls.md の「移動」）
            r = bytearray(ram)
            r[0x5978] = 1
            r[0x5976:0x5978] = slow.to_bytes(2, "big")
            ram = bytes(r)
        regs = h.base.regs
        life0 = ram[0xD014]
        if path is not None:
            ctl = P.PathController(self.sim, path["path"], path["shots"], avoid=e.get("avoid", False))
        else:
            ctl = PP.make_controller(e, self.sim, demo=False, robust=True)
        ns = types.SimpleNamespace(zorder=[], zorder_seen=set(), st_used=set(), SHOT_CHECK=True, agent_char=self.ch,
                                   cur_even=even, cur_fever=fever and not even, cur_orb=orb is not None and not even,
                                   log=lambda m: None)
        sim = self.sim

        star = [None, 0]                    # [星コインを取った（$10D510 = 1 になった）最初のフレーム（star_by を測る）, 進めたフレーム数]

        def inp(t):
            if star[0] is None and sim.u.mem_read(0x10D510, 1)[0]:
                star[0] = star[1] + 1    # ライブラリの star_by と同じ数え方（取ったフレームの次の番号）
            star[1] += 1             # t は env.step の 1 回分（chunk）の中のフレームの番号
            b = ctl(t)
            return PP.PerfectPlayer._filter_fire(ns, b, getattr(ctl, "frame", t), "", e, bytes(sim.u.mem_read(0x100000, 0x10000)))
        if late:
            ram, regs = env.step(ram, regs, 1, lambda t: 0)
            if hasattr(ctl, "frame"):
                ctl.frame = 1
            ns.zorder = [z[0] for z in P.Env.zako(ram)]
            ns.zorder_seen = set(ns.zorder)
        if record:
            inp = self.last_rec = P.ShotRecorder(sim, inp)
        ok, n, c, t = env.run_to_end(ram, regs, max_frames=900, chunk=3, p2_input=inp)
        self.last_star = star[0]
        hurt = bytes(sim.u.mem_read(0x10D014, 1))[0] < life0
        return bool(ok and not hurt), t

    def count(self, sc, d, sp, e, early=True, **mode):
        """開始を 3 通りにずらしたうちの成功数と、ずらさない開始で終わったフレーム（失敗なら None）。
        early: ずらさない開始で失敗したら、残りを試さない"""
        n, t0 = 0, None
        for i, dx in enumerate(SHIFTS):
            ok, t = self.run(sc, d, sp, e, dx=dx, **mode)
            if i == 0:
                t0 = t if ok else None
                if not ok and early:
                    return 0, None
            n += ok
        if self.ch == 3 and self.lib["script_waits"][sc] == 0:
            nl = sum(self.run(sc, d, sp, e, dx=dx, late=True, **mode)[0] for dx in SHIFTS)
            n = min(n, nl)
        return n, t0

    def dmg6(self, sc, d, sp, e):
        """接触直後（編隊ザコに触れ、操作できるようになった後の、移動とショットが遅い間）の自機を手順の待つ位置に置き、
        タイマーの残りを SLOW_TIMER にして、開始を 6 通りにずらした（tss_human_ref.PERTURB）うちの成功数"""
        from tss_human_ref import PERTURB
        return sum(self.run(sc, d, sp, e, dx=dx, dy=dy, slow=SLOW_TIMER)[0] for dx, dy in PERTURB)

    def star_by(self, sc, d, sp, e):
        """編隊 32〜39（星コインを取る前提の編隊）: 開始を 6 通りにずらしたうち、星コインを取ったいちばん遅いフレーム
        （ライブラリの "star_by"。エージェントは、これを STAR_MARGIN 過ぎても取れていなければ取りに行くか、あきらめる）。
        星コインを取らない開始があれば None"""
        from tss_human_ref import PERTURB
        worst = 0
        for dx, dy in PERTURB:
            self.run(sc, d, sp, e, dx=dx, dy=dy)
            if self.last_star is None:
                return None
            worst = max(worst, self.last_star)
        return worst

    def robust6(self, sc, d, sp, e):
        """開始を 6 通りにずらしたうちの成功数（tss_human_ref.PERTURB）"""
        from tss_human_ref import PERTURB
        return sum(self.run(sc, d, sp, e, dx=dx, dy=dy)[0] for dx, dy in PERTURB)

    def full_count(self, sc, d, sp):
        """何もしないで流したときの、編隊のザコの数（人の記録が欠けのある編隊かを見る）"""
        k = (sc, d, sp)
        if k not in self._full:
            ram = self.env.start_script(self.h.base.ram, sc, d, px=0xB400, py=0x5800, speed=sp)
            ok, n, c, t = self.env.run_to_end(ram, self.h.base.regs, max_frames=1500, chunk=15)
            self._full[k] = n
        return self._full[k]

    def current(self, sc, d, sp):
        """そのキャラクターでエージェントが使う手順 (キー, 手順)（通常の編隊として）"""
        return self.pp.lookup(sc, d, sp)

    def side_n(self, sc, d, sp, e, side):
        """自機をその側（PerfectPlayer.SIDE_STARTS の 3 か所）に置いて始めたときの成功数"""
        PPc = self.PP.PerfectPlayer
        px, py = e.get("px", 0xB400), e.get("py", 0x5800)
        return sum(self.run(sc, d, sp, e, dx=PPc.side_start_x(side, d, dots) - px, dy=y - py, keep_side=False)[0]
                   for dots, y in PPc.SIDE_STARTS)

    def side_slow_n(self, sc, d, sp, e, side):
        """接触直後の自機（タイマーの残り SLOW_TIMER）をその側（PerfectPlayer.SIDE_STARTS の 3 か所）に置いて始めたときの成功数"""
        PPc = self.PP.PerfectPlayer
        px, py = e.get("px", 0xB400), e.get("py", 0x5800)
        return sum(self.run(sc, d, sp, e, dx=PPc.side_start_x(side, d, dots) - px, dy=y - py, slow=SLOW_TIMER, keep_side=False)[0]
                   for dots, y in PPc.SIDE_STARTS)

    def n6_at(self, sc, d, sp, e, x, y, slow=None, path=None):
        """自機を (x, y) に置き、開始を 6 通りにずらして（tss_human_ref.PERTURB）始めたときの成功数。slow・path は run と同じ"""
        from tss_human_ref import PERTURB
        dx0, dy0 = x - e.get("px", 0xB400), y - e.get("py", 0x5800)
        return sum(self.run(sc, d, sp, e, dx=dx0 + dx, dy=dy0 + dy, slow=slow, path=path)[0] for dx, dy in PERTURB)

    def path_record(self, sc, d, sp, e):
        """手順を待つ位置から（ずらさずに）動かしたときの自機の道と、各ショットが当たったフレーム・高さ（PathController 用）。
        失敗するなら None"""
        ok, _ = self.run(sc, d, sp, e, record=True)
        if not ok:
            return None
        rec = self.last_rec
        pts = rec.pts
        return {"path": {"x": pts[0][0], "y": pts[0][1], "runs": self.P.path_runs(pts)}, "shots": rec.finish()}

    def wait_search(self, sc, d, sp, e, min_gain, use_path=True):
        """手順の待つ位置の代わりに待つと、接触直後によく成功する位置を探す（WAIT_XS × WAIT_YS の格子）。
        格子の点から 1 回ずつ（ふつう・接触直後）試し、両方成功した点を、待つ位置に近い順に WAIT_VERIFY 個まで 6 通りずつ確かめる。
        採るのは、ふつうの成功が待つ位置以上で、接触直後の成功が待つ位置より min_gain 以上多い点のうち、接触直後・ふつう・近さの順に
        いちばんよいもの。use_path なら、待つ位置で PathController（当たるフレーム・高さを基準に撃つ）に替えたものも同じ条件で比べ、
        いちばんよければそれを採る（"path", "shots" を足す。x, y は待つ位置）。
        戻り値 ({"px_n6", "px_s6"} と、採った点があれば "x", "y", "n6", "s6" を足した dict, 試した回数)"""
        DOT = self.PP.DOT
        px, py = e.get("px", 0xB400), max(0x5000, e.get("py", 0x5800))
        n0, s0 = self.n6_at(sc, d, sp, e, px, py), self.n6_at(sc, d, sp, e, px, py, slow=SLOW_TIMER)
        out, runs = {"px_n6": n0, "px_s6": s0}, 12
        if s0 + min_gain > 6:
            return out, runs
        cands = []
        for dots in WAIT_XS:
            x = 0xB400 + dots * DOT
            for y in WAIT_YS:
                dist = max(abs(x - px), abs(y - py))
                if dist <= 8 * DOT:              # 待つ位置のすぐ近く（6 通りのずらしの中）
                    continue
                dx, dy = x - e.get("px", 0xB400), y - e.get("py", 0x5800)
                runs += 2
                if self.run(sc, d, sp, e, dx=dx, dy=dy)[0] and self.run(sc, d, sp, e, dx=dx, dy=dy, slow=SLOW_TIMER)[0]:
                    cands.append((dist, x, y))
        best = None
        for dist, x, y in sorted(cands)[:WAIT_VERIFY]:
            n, s = self.n6_at(sc, d, sp, e, x, y), self.n6_at(sc, d, sp, e, x, y, slow=SLOW_TIMER)
            runs += 12
            if n >= n0 and s >= s0 + min_gain and (best is None or (s, n) > (best[0], best[1])):
                best = (s, n, x, y)
        if use_path:
            rec = self.path_record(sc, d, sp, e)
            runs += 1
            if rec is not None:
                n, s = self.n6_at(sc, d, sp, e, px, py, path=rec), self.n6_at(sc, d, sp, e, px, py, slow=SLOW_TIMER, path=rec)
                runs += 12
                # 待つ位置の格子の点と同じ成功数なら、格子の点（元の手順のまま）を採る
                if n >= n0 and s >= s0 + min_gain and (best is None or (s, n) > (best[0], best[1])):
                    out.update(x=px, y=py, n6=n, s6=s, path=rec["path"], shots=rec["shots"])
                    return out, runs
        if best is not None:
            out.update(x=best[2], y=best[3], n6=best[1], s6=best[0])
        return out, runs

    def side_plan(self, key, d, main, side):
        """その側でエージェントが使う手順（主な手順と PerfectPlayer.side_pick）"""
        e, _ = self.pp.side_pick(key, main, self.PP.PerfectPlayer.side_start_x(side, d, 20), d, y=0x7200)
        return e

    def orb_keys(self, key, sc):
        """オーブ入りの編隊で、通常の手順を使う K の一覧（オーブ入りの手順がこのキャラクターにあれば、そちらを使うので除く）"""
        marks = self.lib.get("orb_marks", {}).get(str(sc), 0)
        out = []
        for K in range(marks):
            ent = self.lib.get("orb_plans", {}).get(key, {}).get(str(K), [])
            if any(not e.get("star_at") and not e.get("hurt_at") and self.pp.char_ok(e) for e in ent):
                continue
            out.append(K)
        return out

    def shot_targets(self, sc, d, sp, e):
        """手順の各ショットの撃ち込み先（tss_shot_targets.trace。このキャラクターの始めの状態で）"""
        import tss_shot_targets as ST
        ram = self.env.start_script(self.h.base.ram, sc, d, px=e.get("px", 0xB400), py=max(0x5000, e.get("py", 0x5800)), speed=sp)
        ctl = self.PP.make_controller(e, self.sim, demo=False, robust=True)
        ok, tg = ST.trace(self.env, self.sim, ram, self.h.base.regs, ctl)
        return tg

    def measure(self, key, sc, d, sp, e, fever_too, orb_ks, early=True):
        """手順の確かさと速さをまとめて測る。戻り値 dict（ずらさない開始で失敗なら t = None）"""
        n, t = self.count(sc, d, sp, e, early=early)
        m = {"ok": n, "t": t}
        if t is None:
            return m
        m["n6"] = self.robust6(sc, d, sp, e)
        if sc < 32:
            m["even"] = self.count(sc, d, sp, e, early=False, even=True)[0]
        if fever_too:
            m["fever"] = self.count(sc, d, sp, e, early=False, fever=True)[0]
        m["orb"] = {str(K): self.count(sc, d, sp, e, early=False, orb=K)[0] for K in orb_ks}
        m["dmg"] = self.dmg6(sc, d, sp, e)
        if sc in STAR_FORMS:
            m["star_by"] = self.star_by(sc, d, sp, e)
        ms = self.h.miss_safety(sc, d, sp, e) if e.get("type") == "act" else None
        if ms is not None:
            m["miss_safe"] = not ms["hurt"]
        return m


def dmg_txt(m):
    """接触直後から始めたうちの成功数の表示"""
    return f"{m['dmg']}/6" if m and m.get("dmg") is not None else "未測定"


def side_txt(m):
    """自機を正中線の同じ側・反対側に置いて始めたときの成功数の表示"""
    s = m.get("side") if m else None
    t = f"同じ側 {s['same']}/3・反対側 {s['opp']}/3" if s else "未測定"
    w = m.get("side_slow") if m else None
    if w:
        n = 3
        t += f"（接触直後 同じ側 {w['same']}/{n}・反対側 {w['opp']}/{n}）"
    return t


def better(new, cur, min_gain, dmg_tol=DMG_TOL, orb_keep=False):
    """新しい手順を採るか。理由の文字列（採らないとき）か None"""
    if new.get("t") is None:
        return "ずらさない開始で失敗"
    if new["t"] > cur["t"] - min_gain:
        return f"早くない（{new['t']} F、今は {cur['t']} F）"
    if new["ok"] < max(MIN_OK, cur["ok"]):
        return f"開始を 3 通りにずらしたうちの成功が {new['ok']}（今は {cur['ok']}）"
    if new.get("n6", 0) < cur.get("n6", 0):
        return f"開始を 6 通りにずらしたうちの成功が {new.get('n6')}（今は {cur.get('n6')}）"
    for K, o in ({} if orb_keep else cur.get("orb", {})).items():      # orb_keep: その K では今の手順を使う（keep_orb_plan）
        if o >= MIN_OK and new.get("orb", {}).get(K, 0) < MIN_OK:
            return f"オーブ入り（K = {K}）で取れない（今の手順は取れる）"
    if cur.get("miss_safe") and new.get("miss_safe") is False:
        return "起爆のショットを外すと、起爆の位置で被弾する（今の手順はしない）"
    if dmg_tol is not None and "dmg" in cur and "dmg" in new and new["dmg"] < cur["dmg"] - dmg_tol:
        return f"接触直後から始めたうちの成功が {new.get('dmg')}/6（今は {cur['dmg']}/6）"
    return None


def orb_lost(new, cur):
    """オーブ入り（K）で、今の手順は取れるのに新しい手順は取れない K の一覧"""
    return [K for K, o in sorted(cur.get("orb", {}).items())
            if o >= MIN_OK and new.get("orb", {}).get(K, 0) < MIN_OK]


def keep_orb_plan(lib, key, c, cur_e, ks, cur, today):
    """新しい手順がオーブ入り（ks の K）で取れないとき、今の手順をキャラクター c のオーブ入りの手順（orb_plans）として先頭に
    入れる（merge --orb-keep）。エージェントはオーブ入りの編隊でこちらを先に探す（tss_perfect_play.lookup）"""
    for K in ks:
        oe = copy.deepcopy(cur_e)
        for f in ("chars_even", "chars_fever"):
            oe.pop(f, None)
        oe["note"] = (f"オーブ入りの編隊用（K = {K}: 印の付いたザコの {int(K) + 1} 匹目がオーブ。{today}）: "
                      "新しい手順がオーブ入りで取れないので、前の手順を使う: " + cur_e.get("note", ""))
        oe["for_chars"] = [c]
        oe["chars"] = {str(c): cur["orb"][K]}
        oe["orb_k"] = int(K)
        lib.setdefault("orb_plans", {}).setdefault(key, {}).setdefault(K, []).insert(0, oe)


# ---------------------------------------------------------------------------------------------
# 候補を作る

def cands_lib(lib, key, cur_entry):
    """同じ編隊のほかの手順"""
    out = []
    for e in lib["plans"].get(key, []):
        if e is cur_entry or e.get("star_at") or e.get("hurt_at"):
            continue
        c = strip(e)
        c["source_note"] = "同じ編隊のほかの手順"
        out.append(c)
    return out


def cands_mirror(lib, sc, d, sp):
    """逆向きの編隊の手順を左右反転したもの"""
    import tss_perfect_play as PP
    k2 = key_of(sc, 1 - d, sp, lib["speed"])
    out = []
    for e in lib["plans"].get(k2, []):
        if e.get("star_at") or e.get("hurt_at") or e.get("mirrored"):
            continue
        c = PP.mirror_entry(strip(e))
        c["source_note"] = f"逆向き（{k2}）の手順の左右反転"
        out.append(c)
    return out


def cands_human(chk, refs, sc, d, sp, log):
    """人のプレイの記録から作る（tss_plan_tool の human と同じ）"""
    import tss_plan_tool as T
    out = []
    for e in T._search_human(chk.h, refs, sc, d, sp, log):
        e["source_note"] = "人のプレイ"
        out.append(e)
    return out


def refine_variants(e, limit=REFINE_VARIANTS):
    """撃つ行動の時刻（±2・±4 フレーム）と横の位置（±$180）を 1 つずつずらした手順（generator）"""
    acts = e.get("actions") or []
    fires = [i for i, a in enumerate(acts) if a[3]]
    frames = {a[0] for a in acts}
    n = 0
    for kind, delta in (("f", 2), ("f", -2), ("f", 4), ("f", -4), ("x", 0x180), ("x", -0x180)):
        for i in reversed(fires):                 # 後のショット（起爆に近い）から
            a = list(acts[i])
            if kind == "f":
                a[0] += delta
                if a[0] < 1 or a[0] in frames:
                    continue
            else:
                a[1] += delta
            v = copy.deepcopy(e)
            v["actions"] = [list(x) for x in acts]
            v["actions"][i] = a
            v["actions"].sort(key=lambda x: x[0])
            v["source_note"] = e.get("source_note", "") + f"（直した: {kind} {delta:+d}）"
            yield v
            n += 1
            if n >= limit:
                return


def cands_sim(chk, sc, d, sp, t_limit, holds, n_windows, log):
    """シミュレーターの探索。自機が待つ位置ごとに起爆の候補（t に k を倒すとパーフェクト）を探し、起爆の早い順に
    ショットの並びにする。t_limit より後の起爆は試さない（今の手順より早く終われないので）。1 つずつ返す（generator）"""
    P, env = chk.P, chk.env
    base = chk.h.base
    for hx in holds:
        ram = env.start_script(base.ram, sc, d, px=hx, py=0x5800, speed=sp)
        try:
            wins, mon0 = P.find_windows(env, ram, base.regs, t_max=t_limit())
        except Exception as ex:
            log(f"    待つ位置 {hx:#06x}: 起爆の候補を探せなかった（{ex}）")
            continue
        order = sorted(mon0.seen, key=lambda s_: mon0.seen[s_])
        wins = sorted(wins, key=lambda w: (w[0], len(w[2])))
        log(f"    待つ位置 {hx:#06x}: {t_limit()} F までの起爆の候補 {len(wins)}")
        tried = 0
        for w in wins:
            if tried >= n_windows or w[0] > t_limit():
                break
            tried += 1
            hold = [(0, hx, 0x5800)]
            plans = []
            for tol in SIM_DET_TOLS:            # 起爆のザコに当ててよい幅（窓の前後 tol フレーム）を変えると、違う撃ち方が決まることがある。違うものはすべて試す
                try:
                    plan = P.realize_planned(env, ram, base.regs, w, hold=hold, order=order, det_tol=tol)
                except Exception:
                    plan = None
                if plan and all(plan["actions"] != p_["actions"] for p_ in plans):
                    plans.append(plan)
            t, k, preps, hp_k, delay = w
            for plan in plans:
                yield {"type": "act", "actions": plan["actions"], "hold": [list(h) for h in hold], "avoid": plan.get("avoid", False),
                       "approach": plan.get("approach"), "px": hx, "py": 0x5800,
                       "note": f"シミュレーターの探索（sim）: {k + 1} 匹目を {t} F ごろに倒して起爆、下準備 {len(preps)}、"
                               f"撃つ {sum(1 for x in plan['actions'] if x[3])} 発",
                       "source": "sim", "source_note": "シミュレーターの探索"}


# ---------------------------------------------------------------------------------------------
# search（作業者のプロセスで 1 つのキャラクター・キーを調べる）

_W = {}


def _checker(rom, bios, ch, lib_path):
    k = (ch, lib_path)
    if k not in _W:
        _W[k] = Checker(rom, bios, ch, load_lib(lib_path))
    return _W[k]


def search_task(args):
    rom, bios, lib_path, ch, key, refs, mirror_refs, opt = args
    if opt.get("side"):
        return side_search_task(args)
    lines = []
    log = lines.append
    t0 = time.time()
    chk = _checker(rom, bios, ch, lib_path)
    lib = chk.lib
    bs = lib["speed"]
    sc, d, sp = parse_key(key, bs)
    k_used, cur_e = chk.current(sc, d, sp)
    res = {"char": ch, "key": key}
    if cur_e is None or k_used != key:
        res["status"] = "no_plan"
        log("  今の手順がない（このキャラクターでは使えない）")
        return ch, key, res, lines
    fever_too = any("chars_fever" in e for e in lib["plans"].get(key, []))
    orb_ks = chk.orb_keys(key, sc)
    cur = chk.measure(key, sc, d, sp, cur_e, fever_too, orb_ks, early=False)
    res["cur"] = dict(cur, note=cur_e.get("note", "")[:80])
    if cur["t"] is None:
        res["status"] = "cur_fails"
        log(f"  今の手順が、エージェントと同じ動かし方で失敗する（開始 3 通りのうち {cur['ok']}）。探さない")
        return ch, key, res, lines
    log(f"  今の手順: {cur['t']} F（3 通りのうち {cur['ok']}、6 通りのうち {cur['n6']}、接触直後 {dmg_txt(cur)}）: "
        f"{cur_e.get('note', '')[:50]}")
    min_gain = opt["min_gain"]
    best = [None]                    # (t, -ok, -n6, 手順, 測った結果)
    seen = set()
    n_tried = [0]
    n_refined = [0]

    def t_limit():
        tb = best[0][0] if best[0] else cur["t"]
        return tb - min_gain

    def consider(e, refine=True):
        e = copy.deepcopy(e)
        try:
            e["shot_targets"] = chk.shot_targets(sc, d, sp, e)
        except Exception:
            e.pop("shot_targets", None)
        sig = content_sig(e)
        if sig in seen:
            return
        seen.add(sig)
        n_tried[0] += 1
        ok0, t = chk.count(sc, d, sp, e)
        if t is None or t > t_limit():
            return
        m = chk.measure(key, sc, d, sp, e, fever_too, orb_ks)
        why = better(m, cur, min_gain, opt.get("dmg_tol", DMG_TOL))
        src = e.get("source_note", e.get("source", ""))
        if why:
            log(f"    候補（{src}）: {why}")
            # 速いが、ずらした開始での成功だけが足りない手順は、ショットの時刻・位置を少しずつずらして直してみる
            weak = m["ok"] < max(MIN_OK, cur["ok"]) or m.get("n6", 0) < cur.get("n6", 0)
            if (refine and weak and e.get("type") == "act" and e.get("actions") and n_refined[0] < opt.get("refine", REFINE_CANDS)
                    and m["t"] <= t_limit()):
                n_refined[0] += 1
                for v in refine_variants(e):
                    consider(v, refine=False)
            return
        cand = (m["t"], -m["ok"], -m["n6"], e, m)
        if best[0] is None or cand[:3] < best[0][:3]:
            best[0] = cand
            log(f"    候補（{src}）: {m['t']} F（3 通りのうち {m['ok']}、6 通りのうち {m['n6']}、接触直後 {dmg_txt(m)}）"
                "← いちばん早い")

    methods = opt["methods"]
    if "lib" in methods:
        for e in cands_lib(lib, key, cur_e):
            consider(e)
        for e in cands_mirror(lib, sc, d, sp):
            consider(e)
    if "human" in methods and (refs or mirror_refs):
        full = chk.full_count(sc, d, sp)
        # 星コインを取った回は手本にしない（泡が外れて、たまたまパーフェクトになったことがある）。ただし編隊 32〜35 は、
        # 編隊と同時に星コインが出る特殊な編隊で、取るのが標準の取り方（2026-12-12 にいただいた決まり）
        good = lambda r: (r["perfect"] and not r.get("contaminated") and (sc in STAR_FORMS or not r.get("star"))
                          and r["n"] >= full)
        rs = [r for r in refs if good(r)][:opt["max_refs"]]
        ms = [r for r in mirror_refs if good(r)][:opt["max_refs"]]
        for e in cands_human(chk, rs, sc, d, sp, log):
            consider(e)
        if ms:
            import tss_perfect_play as PP
            for e in cands_human(chk, ms, sc, 1 - d, sp, log):
                m_ = PP.mirror_entry(e)
                m_["source_note"] = "人のプレイ（逆向きの左右反転）"
                consider(m_)
    if "sim" in methods and t_limit() > 0:
        for e in cands_sim(chk, sc, d, sp, t_limit, opt["holds"], opt["windows"], log):
            consider(e)
    if best[0] is None:
        res["status"] = "none"
        log(f"  -> 速い手順は見つからなかった（候補 {n_tried[0]}、{time.time() - t0:.0f} 秒）")
        return ch, key, res, lines
    t, _, _, e, m = best[0]
    e.pop("source_note", None)
    res["status"] = "faster"
    res["new"] = dict(m, entry=e)
    res["gain"] = cur["t"] - t
    log(f"  -> {cur['t']} F → {t} F（{cur['t'] - t} F 早い。候補 {n_tried[0]}、{time.time() - t0:.0f} 秒）")
    return ch, key, res, lines


def side_search_task(args):
    """--side: 自機をその側に置いて始めたときに、今エージェントがその側で使う手順（主な手順と side_pick）より多く成功する
    手順を探す。速さより成功を優先し、主な手順より side_slack フレームまで遅い手順も採る。ふつうの開始（待つ位置から
    3 通り）で MIN_OK 回以上成功し、接触直後の成功が今の手順より dmg_tol 回を超えて少なくないものだけ"""
    rom, bios, lib_path, ch, key, refs, mirror_refs, opt = args
    side = opt["side"]
    lines = []
    log = lines.append
    t0 = time.time()
    chk = _checker(rom, bios, ch, lib_path)
    lib = chk.lib
    sc, d, sp = parse_key(key, lib["speed"])
    k_used, main = chk.current(sc, d, sp)
    res = {"char": ch, "key": key, "side": side}
    if main is None or k_used != key:
        res["status"] = "no_plan"
        log("  今の手順がない（このキャラクターでは使えない）")
        return ch, key, res, lines
    cur_e = chk.side_plan(key, d, main, side)
    n0 = chk.side_n(sc, d, sp, cur_e, side)
    t_main = chk.count(sc, d, sp, main)[1]
    fever_too = any("chars_fever" in e for e in lib["plans"].get(key, []))
    cur = chk.measure(key, sc, d, sp, cur_e, fever_too, [], early=False)
    res["cur"] = dict(cur, side_n=n0, main=cur_e is main, note=cur_e.get("note", "")[:80])
    log(f"  {side} の側で今使う手順: その側から 3 回のうち {n0} 回成功、{cur.get('t')} F（{'主な手順' if cur_e is main else '側で選ぶ手順'}）: "
        f"{cur_e.get('note', '')[:50]}")
    if n0 >= len(chk.PP.PerfectPlayer.SIDE_STARTS):
        res["status"] = "side_ok"
        log(f"  -> 今の手順で、その側から {n0}/{len(chk.PP.PerfectPlayer.SIDE_STARTS)} 回とも成功する: 探さない（side_ok）")
        return ch, key, res, lines
    t_lim = (t_main or cur.get("t") or 600) + opt.get("side_slack", 30)
    best = [None]                    # (-n, t, -ok, -n6, e, m)
    seen = set()
    n_tried = [0]
    dmg_tol = opt.get("dmg_tol", DMG_TOL)

    def consider(e, refine=True):
        e = copy.deepcopy(e)
        sig = content_sig(e)
        if sig in seen:
            return
        seen.add(sig)
        n_tried[0] += 1
        n = chk.side_n(sc, d, sp, e, side)
        nb = -best[0][0] if best[0] else n0 + 1
        if n <= n0 or n < nb:
            return
        try:
            e["shot_targets"] = chk.shot_targets(sc, d, sp, e)
        except Exception:
            e.pop("shot_targets", None)
        ok0, t = chk.count(sc, d, sp, e)
        if t is None or ok0 < MIN_OK or t > t_lim:
            return
        m = chk.measure(key, sc, d, sp, e, fever_too, [])
        src = e.get("source_note", e.get("source", ""))
        if m.get("dmg") is not None and cur.get("dmg") is not None and m["dmg"] < cur["dmg"] - dmg_tol:
            log(f"    候補（{src}）: その側から {n}/3 だが、接触直後の成功が {m['dmg']}/6（今は {cur['dmg']}/6）")
            return
        m["side_n"] = n
        cand = (-n, m["t"], -m["ok"], -m.get("n6", 0), e, m)
        if best[0] is None or cand[:4] < best[0][:4]:
            best[0] = cand
            log(f"    候補（{src}）: その側から {n}/3、{m['t']} F（3 通りのうち {m['ok']}、接触直後 {dmg_txt(m)}）← いちばんよい")

    methods = opt["methods"]
    if "lib" in methods:
        for e in cands_lib(lib, key, cur_e):
            consider(e)
        for e in cands_mirror(lib, sc, d, sp):
            consider(e)
    if "human" in methods and (refs or mirror_refs):
        full = chk.full_count(sc, d, sp)
        good = lambda r: (r["perfect"] and not r.get("contaminated") and (sc in STAR_FORMS or not r.get("star"))
                          and r["n"] >= full)
        rs = [r for r in refs if good(r)][:opt["max_refs"]]
        ms = [r for r in mirror_refs if good(r)][:opt["max_refs"]]
        for e in cands_human(chk, rs, sc, d, sp, log):
            consider(e)
        if ms:
            import tss_perfect_play as PP
            for e in cands_human(chk, ms, sc, 1 - d, sp, log):
                m_ = PP.mirror_entry(e)
                m_["source_note"] = "人のプレイ（逆向きの左右反転）"
                consider(m_)
    if "sim" in methods:
        for e in cands_sim(chk, sc, d, sp, lambda: t_lim, opt["holds"], opt["windows"], log):
            consider(e)
    if best[0] is None:
        res["status"] = "none"
        log(f"  -> その側でよく成功する手順は見つからなかった（候補 {n_tried[0]}、{time.time() - t0:.0f} 秒）")
        return ch, key, res, lines
    nn, t, _, _, e, m = best[0]
    e.pop("source_note", None)
    res["status"] = "side_better"
    res["new"] = dict(m, entry=e)
    res["gain"] = -nn - n0
    log(f"  -> その側から {n0}/3 → {-nn}/3、{cur.get('t')} F → {t} F（候補 {n_tried[0]}、{time.time() - t0:.0f} 秒）")
    return ch, key, res, lines


def _init_worker(here):
    if here not in sys.path:
        sys.path.insert(0, here)


def read_targets(a, lib):
    bs = lib["speed"]
    chars = [int(c) for c in a.chars.split(",")] if a.chars else [3]
    keys = None
    if a.keys:
        keys = [k.strip() for k in a.keys.split(",") if k.strip()]
    pairs = []
    if a.from_file:
        with open(a.from_file, encoding="utf-8") as f:
            for ln in f:
                ln = ln.split("#", 1)[0].strip()
                if ln:
                    p = ln.split()
                    pairs.append((int(p[0]), p[1]))
    else:
        ks = keys if keys is not None else sorted(lib["plans"])
        pairs = [(c, k) for c in chars for k in ks]
    lo, hi = 8, 20
    if a.speeds:
        x = a.speeds.split("-")
        lo, hi = int(x[0]), int(x[-1])
    out = []
    for c, k in pairs:
        sc, d, sp = parse_key(k, bs)
        if lo <= sp <= hi and k in lib["plans"]:
            out.append((c, k))
    return out


def cmd_search(a):
    import tss_human_ref as H
    lib = load_lib(a.lib)
    bs = lib["speed"]
    pairs = read_targets(a, lib)
    out_path = a.out or datetime.datetime.now().strftime("faster_%Y%m%d_%H%M.json")
    doc = None
    if os.path.exists(out_path):
        doc = json.load(open(out_path, encoding="utf-8"))
        if doc.get("format") != FORMAT:
            raise SystemExit(f"{out_path} はこの道具の結果のファイルではありません")
        print(f"{out_path} の続きから探します（調べ終わった {len(doc['checked'])} 組は飛ばす。最初から調べ直すなら別の -o）")
    else:
        doc = {"format": FORMAT, "tool": TOOL_VERSION, "created": jp_now(), "rom_sha1": rom_sha1(a.rom),
               "lib_sha1": file_sha1(a.lib), "settings": {}, "checked": {}, "found": []}
    doc["settings"] = {"min_gain": a.min_gain, "dmg_tol": a.dmg_tol, "refine": a.refine, "methods": a.method, "windows": a.windows, "wide": a.wide, "chars": a.chars,
                       "speeds": a.speeds, "records": len(expand(a.records)), "side": a.side, "side_slack": a.side_slack}
    ck = lambda c, k, sd: f"{c} {k}" + (f" {sd}" if sd else "")
    sides = (["same", "opp"] if a.side == "both" else [a.side]) if a.side else [None]
    pairs = [(c, k, sd) for c, k in pairs for sd in sides if ck(c, k, sd) not in doc["checked"]]
    # 今の手順のパーフェクトのフレーム（ライブラリの perfect_at）が遅い編隊から調べる（縮められる余地が大きい）
    if a.side:
        # その側で今使う手順の、ライブラリの成功数（chars_side）が少ない組から調べる
        import tss_perfect_play as PP
        pp_ = PP.PerfectPlayer(lib, log=lambda *x: None)

        def est_side(p):
            pp_.agent_char = p[0]
            sc, d, sp = parse_key(p[1], bs)
            k_, e0 = pp_.lookup(sc, d, sp)
            if e0 is None:
                return 9
            e1, _ = pp_.side_pick(p[1], e0, PP.PerfectPlayer.side_start_x(p[2], d, 20), d, y=0x7200)
            n = pp_.side_count(e1, p[2])
            return 9 if n is None else n
        pairs.sort(key=est_side)
    elif a.order == "slow":
        def est(p):
            sc, d, sp = parse_key(p[1], bs)
            pl = lib["plans"].get(p[1], [])
            return -(pl[0].get("perfect_at") or 0) if pl else 0
        pairs.sort(key=est)
    if a.limit:
        pairs = pairs[:a.limit]
    methods = {"all": ("lib", "human", "sim"), "quick": ("lib", "human")}.get(a.method, tuple(a.method.split(",")))
    refs_by_key = {}
    if "human" in methods:
        recs = [p for p in expand(a.records) if os.path.isfile(p)]
        for p in recs:
            for ref in H.scan_file(p, lib["script_ptrs"], sides=(1, 2)):
                if ref["perfect"]:
                    refs_by_key.setdefault(key_of(ref["sc"], ref["d"], ref["speed"], bs), []).append(ref)
        if recs:
            print(f"人のプレイの記録: {len(recs)} ファイル、パーフェクトだった編隊 {sum(len(v) for v in refs_by_key.values())}"
                  "（星コインを取ったもの・欠けのある編隊のものは使わない）")
    opt = {"min_gain": a.min_gain, "dmg_tol": a.dmg_tol, "refine": a.refine, "methods": methods, "holds": SIM_HOLDS_WIDE if a.wide else SIM_HOLDS, "windows": a.windows,
           "max_refs": a.max_refs, "side_slack": a.side_slack}
    tasks = []
    for ch, key, sd in pairs:
        sc, d, sp = parse_key(key, bs)
        refs = refs_by_key.get(key, [])
        mirror = refs_by_key.get(key_of(sc, 1 - d, sp, bs), [])
        tasks.append((os.path.abspath(a.rom), os.path.abspath(a.bios) if a.bios else None, os.path.abspath(a.lib), ch, key,
                      refs, mirror, dict(opt, side=sd) if sd else opt))
    print(f"調べる組（キャラクター・編隊）: {len(tasks)}（探し方: {'・'.join(methods)}、並べる数 {a.jobs}）-> {out_path}", flush=True)
    t0 = time.time()
    deadline = t0 + a.hours * 3600 if a.hours else None
    n_done = [0]

    def save():
        doc["updated"] = jp_now()
        tmp = out_path + ".tmp"
        with open(tmp, "w", encoding="utf-8") as f:
            json.dump(doc, f, ensure_ascii=False, indent=1)
        os.replace(tmp, out_path)

    def done(r):
        ch, key, res, lines = r
        n_done[0] += 1
        print(f"[{n_done[0]}/{len(tasks)}] キャラクター {ch} {key}" + (f" [{res['side']}]" if res.get("side") else ""), flush=True)
        for ln in lines:
            print(ln, flush=True)
        sd = res.get("side")
        doc["checked"][ck(ch, key, sd)] = {x: res.get(x) for x in ("status", "gain")} | {"cur_t": (res.get("cur") or {}).get("t")}
        if res.get("status") in ("faster", "side_better"):
            doc["found"] = [x for x in doc["found"] if not (x["char"] == ch and x["key"] == key and x.get("side") == sd)] + [res]
        save()

    save()
    if a.jobs > 1:
        import multiprocessing as mp
        from concurrent.futures import ProcessPoolExecutor, FIRST_COMPLETED, wait
        with ProcessPoolExecutor(max_workers=a.jobs, initializer=_init_worker, initargs=(HERE,),
                                 mp_context=mp.get_context("spawn")) as ex:
            it = iter(tasks)
            running = set()
            while True:
                while len(running) < a.jobs * 2 and (deadline is None or time.time() < deadline):
                    t = next(it, None)
                    if t is None:
                        break
                    running.add(ex.submit(search_task, t))
                if not running:
                    break
                fin, running = wait(running, return_when=FIRST_COMPLETED)
                for fu in fin:
                    done(fu.result())
    else:
        for t in tasks:
            if deadline is not None and time.time() >= deadline:
                break
            done(search_task(t))
    left = len(tasks) - n_done[0]
    print(f"\n{'時間の上限で止めた（残り ' + str(left) + ' 組。同じコマンドで続きから）' if left else '完了'}: "
          f"速い手順 {sum(not x.get('side') for x in doc['found'])} 個、側の手順 {sum(bool(x.get('side')) for x in doc['found'])} 個"
          f"（{time.time() - t0:.0f} 秒）-> {out_path}")
    print("このファイルを Claude Code の会話にアップロードし、「反映して」と頼んでください。")


# ---------------------------------------------------------------------------------------------
# show

def cmd_show(a):
    doc = json.load(open(a.file, encoding="utf-8"))
    if doc.get("format") != FORMAT:
        raise SystemExit("この道具の結果のファイルではありません")
    st = {}
    for v in doc["checked"].values():
        st[v.get("status")] = st.get(v.get("status"), 0) + 1
    print(f"{a.file}: 作成 {doc.get('created')}、更新 {doc.get('updated')}、道具 {doc.get('tool')}")
    print(f"調べた組 {len(doc['checked'])}（速い手順あり {st.get('faster', 0)}、なし {st.get('none', 0)}、"
          f"今の手順が失敗 {st.get('cur_fails', 0)}、手順なし {st.get('no_plan', 0)}、"
          f"側の手順あり {st.get('side_better', 0)}、その側でも今の手順で足りる {st.get('side_ok', 0)}）")
    side_rows = [r for r in doc["found"] if r.get("side")]
    for r in sorted(side_rows, key=lambda r: (r["char"], r["key"], r["side"])):
        c, n = r["cur"], r["new"]
        print(f"  キャラクター {r['char']:2d} {r['key']:10s} [{r['side']:4s}] その側から {c['side_n']}/3 → {n['side_n']}/3"
              f"  {c.get('t')} F → {n['t']} F  確かさ {n['ok']}/3・{n.get('n6')}/6"
              + (f"・接触直後 {c['dmg']}/6 → {n['dmg']}/6" if "dmg" in c and "dmg" in n else "")
              + f"  {n['entry'].get('note', '')[:40]}")
    rows = sorted([r for r in doc["found"] if not r.get("side")], key=lambda r: -r["gain"])
    for r in rows:
        c, n = r["cur"], r["new"]
        print(f"  キャラクター {r['char']:2d} {r['key']:10s} {c['t']:4d} F → {n['t']:4d} F（{r['gain']:3d} F 早い）"
              f"  確かさ {c['ok']}/3・{c['n6']}/6 → {n['ok']}/3・{n['n6']}/6"
              + (f"・接触直後 {c['dmg']}/6 → {n['dmg']}/6" if "dmg" in c and "dmg" in n else "")
              + f"  {n['entry'].get('note', '')[:40]}")
    if rows:
        print(f"縮んだフレームの合計 {sum(r['gain'] for r in rows)}")


# ---------------------------------------------------------------------------------------------
# merge（開発中のエージェントのところで実行する）

def merge_side_dodge(lib, acc, checkers, prof):
    """速い手順を主な手順にしたあと、エージェントが側で選び直す手順のうち、かわしてよい時刻の表のないもの
    [(キー, 手順, キャラクター)]（元の主な手順が、その側で選ばれることがある）"""
    out, seen = [], set()
    bs = lib["speed"]
    for key, ch, e, m, cur in acc:
        chk = checkers[ch]
        sc, d, sp = parse_key(key, bs)
        k_used, main = chk.current(sc, d, sp)
        if main is None or k_used != key:
            continue
        for side in ("same", "opp"):
            pick = chk.side_plan(key, d, main, side)
            if pick is main or id(pick) in seen or _has_dodge(prof, key, pick):
                continue
            seen.add(id(pick))
            out.append((key, pick, ch))
    return out


def merge_side_check(rows, checkers, a, lib, report, main_changed):
    """--side で探した手順（側の手順）を確かめ直す。採るのは、自機をその側に置いて始めたときの成功が、今エージェントが
    その側で使う手順（主な手順と side_pick）より多く、ふつうの開始（3 通り）で MIN_OK 回以上成功し、接触直後の成功が
    今の手順より --dmg-tol 回を超えて少なくないものだけ。戻り値 [(キー, キャラクター, 側, 手順, 新しい測った結果, 今の測った結果)]"""
    bs = lib["speed"]
    out = []
    for i, r in enumerate(rows):
        ch, key, side = r["char"], r["key"], r["side"]
        other = "opp" if side == "same" else "same"
        if ch not in checkers:
            checkers[ch] = Checker(a.rom, a.bios, ch, lib)
        chk = checkers[ch]
        sc, d, sp = parse_key(key, bs)
        head = f"[側 {i + 1}/{len(rows)}] キャラクター {ch} {key} [{side}]"
        k_used, main = chk.current(sc, d, sp)
        if main is None or k_used != key:
            print(f"{head}: 今のライブラリでは、このキャラクターにこの編隊の手順がない（飛ばす）")
            report.append((ch, f"{key} [{side}]", None, None, "今の手順がない"))
            continue
        if (key, ch) in main_changed:
            print(f"{head}: 主な手順を速い手順に替えるので、側の手順は採らない（探し直してください）")
            report.append((ch, f"{key} [{side}]", None, None, "主な手順が変わる（探し直す）"))
            continue
        e = copy.deepcopy(r["new"]["entry"])
        if e.get("star_at") or e.get("hurt_at"):
            print(f"{head}: 採らない（星コインや被弾のための手順は、側では選ばない）")
            report.append((ch, f"{key} [{side}]", None, None, "星コインや被弾のための手順"))
            continue
        c = CHAR_ALIAS.get(ch, ch)
        if chk.pp.side_count(main, side) is None:      # 主な手順に側の成功数がないと、エージェントは側で選び直さない
            main.setdefault("chars_side", {})[str(c)] = {sd: chk.side_n(sc, d, sp, main, sd) for sd in ("same", "opp")}
            print(f"{head}: 主な手順に側ごとの成功数を書いた（{main['chars_side'][str(c)]}）")
        if _slow_count(main, c, side) is None:
            main.setdefault("chars_side_slow", {})[str(c)] = {sd: chk.side_slow_n(sc, d, sp, main, sd) for sd in ("same", "opp")}
        cur_e = chk.side_plan(key, d, main, side)
        n0 = chk.side_n(sc, d, sp, cur_e, side)
        fever_too = any("chars_fever" in x for x in lib["plans"].get(key, []))
        cur = chk.measure(key, sc, d, sp, cur_e, fever_too, [], early=False)
        e["shot_targets"] = chk.shot_targets(sc, d, sp, e)
        n = chk.side_n(sc, d, sp, e, side)
        m = chk.measure(key, sc, d, sp, e, fever_too, [])
        label = f"{key} [{side} {n0}/3→{n}/3]"
        why = None
        if m.get("t") is None:
            why = "ずらさない開始で失敗"
        elif m["ok"] < MIN_OK:
            why = f"開始を 3 通りにずらしたうちの成功が {m['ok']}"
        elif n <= n0:
            why = f"その側から {n}/3（今その側で使う手順は {n0}/3）"
        elif a.dmg_tol is not None and "dmg" in cur and "dmg" in m and m["dmg"] < cur["dmg"] - a.dmg_tol:
            why = f"接触直後から始めたうちの成功が {m['dmg']}/6（今は {cur['dmg']}/6）"
        elif cur.get("miss_safe") and m.get("miss_safe") is False:
            why = "起爆のショットを外すと、起爆の位置で被弾する（今の手順はしない）"
        if why:
            print(f"{head}: 採らない（{why}）")
            report.append((ch, label, cur, m, why))
            continue
        m["side"] = {side: n, other: chk.side_n(sc, d, sp, e, other)}
        m["side_slow"] = {sd: chk.side_slow_n(sc, d, sp, e, sd) for sd in ("same", "opp")}
        print(f"{head}: その側から {n0}/3 → {n}/3、{cur.get('t')} F → {m['t']} F（3 通りのうち {m['ok']}、"
              f"接触直後 {dmg_txt(cur)} → {dmg_txt(m)}）", flush=True)
        out.append((key, ch, side, e, m, cur))
        report.append((ch, label, cur, m, None))
    return out


def merge_side_add(lib, sacc, checkers, today):
    """確かめ直した側の手順を、キーの手順の最後に足す（主な手順は変わらない）。体力がそろう編隊・フィーバー中には使わない。
    戻り値は cmd_merge の new_entries と同じ形の一覧"""
    groups = {}
    for key, ch, side, e, m, cur in sacc:
        groups.setdefault((key, content_sig(e)), []).append((ch, side, e, m, cur))
    out = []
    for (key, sig), lst in groups.items():
        chars = sorted({CHAR_ALIAS.get(ch, ch) for ch, _, _, _, _ in lst})
        sides = sorted({sd for _, sd, _, _, _ in lst})
        e = copy.deepcopy(lst[0][2])
        h8 = hashlib.sha1(sig.encode()).hexdigest()[:8]
        for k in ("source_note", "faster", "star_by", "chars_side", "chars_side_slow", "chars_even", "chars_fever"):
            e.pop(k, None)
        e["note"] = f"側の手順（{today}・キャラクター {','.join(map(str, chars))}・{'/'.join(sides)}・{h8}）: " + e.get("note", "")
        e["source"] = e.get("source") or "side"
        e["for_chars"] = chars
        e["chars"] = {str(CHAR_ALIAS.get(ch, ch)): m["ok"] for ch, _, _, m, _ in lst}
        e["chars_even"] = {str(c): 0 for c in chars}
        e["chars_fever"] = {str(c): 0 for c in chars}
        e["chars_side"] = {str(CHAR_ALIAS.get(ch, ch)): m["side"] for ch, _, _, m, _ in lst}
        for ch, _, _, m, _ in lst:          # 同じ手順を両方の側で採ったときは、測った側の数をまとめる
            e["chars_side"][str(CHAR_ALIAS.get(ch, ch))].update(m["side"])
        e["chars_side_slow"] = {str(CHAR_ALIAS.get(ch, ch)): m["side_slow"] for ch, _, _, m, _ in lst}
        e["robust"] = f"{min(m.get('n6', 0) for _, _, _, m, _ in lst)}/6"
        e["perfect_at"] = min(m["t"] for _, _, _, m, _ in lst)
        e["found"] = today
        sb = [m.get("star_by") for _, _, _, m, _ in lst if m.get("star_by") is not None]
        if sb:
            e["star_by"] = max(sb)
        lib["plans"][key].append(e)
        out.append((key, e, [(ch, e, m, cur) for ch, _, _, m, cur in lst]))
        print(f"{key}: キャラクター {chars} の側（{'/'.join(sides)}）の手順を最後に足した")
    bs = lib["speed"]
    for key, ch, side, e, m, cur in sacc:       # エージェントがその側でこの手順を選ぶか
        chk = checkers[ch]
        sc, d, sp = parse_key(key, bs)
        _, main = chk.current(sc, d, sp)
        pick = chk.side_plan(key, d, main, side)
        if content_sig(pick) != content_sig(e):
            print(f"注意: キャラクター {ch} {key} [{side}]: 足した手順を、エージェントはその側で選ばない（{pick.get('note', '')[:40]}）")
    return out


def cmd_merge(a):
    doc = json.load(open(a.file, encoding="utf-8"))
    if doc.get("format") != FORMAT:
        raise SystemExit("この道具の結果のファイルではありません")
    rs = rom_sha1(a.rom)
    if doc.get("rom_sha1") and rs and doc["rom_sha1"] != rs and not a.force:
        raise SystemExit("探したときと ROM（224-p1.p1）が違います（--force で続ける）")
    lib = load_lib(a.lib)
    bs = lib["speed"]
    found = doc["found"]
    if a.chars:
        cs = {int(c) for c in a.chars.split(",")}
        found = [r for r in found if r["char"] in cs]
    side_found = [r for r in found if r.get("side")]
    found = [r for r in found if not r.get("side")]
    print(f"{a.file}: 速い手順 {len(found)} 個、側の手順 {len(side_found)} 個を確かめ直します（作成 {doc.get('created')}）", flush=True)
    checkers = {}
    acc = []                         # (key, char, 手順, 新しい測った結果, 今の測った結果)
    keep = {}                        # (key, char) → (今の手順, オーブ入りでそれを使う K の一覧, 今の測った結果)（--orb-keep）
    report = []
    for i, r in enumerate(found):
        ch, key = r["char"], r["key"]
        if ch not in checkers:
            checkers[ch] = Checker(a.rom, a.bios, ch, lib)
        chk = checkers[ch]
        sc, d, sp = parse_key(key, bs)
        k_used, cur_e = chk.current(sc, d, sp)
        head = f"[{i + 1}/{len(found)}] キャラクター {ch} {key}"
        if cur_e is None or k_used != key:
            print(f"{head}: 今のライブラリでは、このキャラクターにこの編隊の手順がない（飛ばす）")
            report.append((ch, key, None, None, "今の手順がない"))
            continue
        fever_too = any("chars_fever" in e for e in lib["plans"].get(key, []))
        orb_ks = chk.orb_keys(key, sc)
        cur = chk.measure(key, sc, d, sp, cur_e, fever_too, orb_ks, early=False)
        e = copy.deepcopy(r["new"]["entry"])
        e["shot_targets"] = chk.shot_targets(sc, d, sp, e)
        if e["shot_targets"] != r["new"]["entry"].get("shot_targets"):
            print(f"{head}: 注意: ショットの撃ち込み先が探したときと違う（こちらの結果を使う）")
        m = chk.measure(key, sc, d, sp, e, fever_too, orb_ks)
        if cur["t"] is None:
            why = None if m.get("t") is not None and m["ok"] >= MIN_OK else "新しい手順も失敗"
        else:
            why = better(m, cur, a.min_gain, a.dmg_tol, a.orb_keep)
        same = (m.get("t") == r["new"].get("t") and m.get("ok") == r["new"].get("ok"))
        if why:
            print(f"{head}: 採らない（{why}）")
            report.append((ch, key, cur, m, why))
            continue
        print(f"{head}: {cur['t']} F → {m['t']} F（3 通りのうち {cur['ok']} → {m['ok']}、6 通りのうち {cur['n6']} → {m['n6']}、"
              f"接触直後 {dmg_txt(cur)} → {dmg_txt(m)}）"
              + ("" if same else "  ※探したときの結果と違う"), flush=True)
        ks = orb_lost(m, cur) if a.orb_keep and cur["t"] is not None else []
        if ks:
            print(f"{head}: オーブ入り（K = {', '.join(ks)}）では今の手順を使う（orb_plans に入れる）")
            keep[(key, ch)] = (cur_e, ks, cur)
        m["side"] = {sd: chk.side_n(sc, d, sp, e, sd) for sd in ("same", "opp")}
        cur["side"] = {sd: chk.side_n(sc, d, sp, cur_e, sd) for sd in ("same", "opp")}
        m["side_slow"] = {sd: chk.side_slow_n(sc, d, sp, e, sd) for sd in ("same", "opp")}
        cur["side_slow"] = {sd: chk.side_slow_n(sc, d, sp, cur_e, sd) for sd in ("same", "opp")}
        print(f"{head}: その側から始めたときの成功 {side_txt(cur)} → {side_txt(m)}", flush=True)
        cur_e.setdefault("chars_side", {}).setdefault(str(CHAR_ALIAS.get(ch, ch)), cur["side"])
        cur_e.setdefault("chars_side_slow", {}).setdefault(str(CHAR_ALIAS.get(ch, ch)), cur["side_slow"])
        acc.append((key, ch, e, m, cur))
        report.append((ch, key, cur, m, None))
    sacc = merge_side_check(side_found, checkers, a, lib, report, {(k, c) for k, c, _, _, _ in acc})
    if not acc and not sacc:
        print("反映する手順はありません")
        return
    if a.dry_run:
        print(f"--dry-run: 速い手順 {len(acc)} 個、側の手順 {len(sacc)} 個を反映できます（ライブラリは変えていない）")
        return
    os.makedirs(BACKUP_DIR, exist_ok=True)
    stamp = datetime.datetime.now().strftime("%Y%m%d_%H%M%S")
    bak = os.path.join(BACKUP_DIR, f"tss_perfect_lib_{stamp}.json")
    shutil.copyfile(a.lib, bak)
    print(f"バックアップ: {bak}")
    # 同じ中身の手順は 1 つにまとめ、使うキャラクターを並べる
    groups = {}
    for key, ch, e, m, cur in acc:
        groups.setdefault((key, content_sig(e)), []).append((ch, e, m, cur))
    today = datetime.date.today().isoformat()
    new_entries = []
    for (key, sig), lst in groups.items():
        chars = sorted({CHAR_ALIAS.get(ch, ch) for ch, _, _, _ in lst})
        e = copy.deepcopy(lst[0][1])
        h8 = hashlib.sha1(sig.encode()).hexdigest()[:8]
        src = e.pop("source_note", None)
        e["note"] = f"速い手順（{today}・キャラクター {','.join(map(str, chars))}・{h8}）: " + e.get("note", "")
        e["source"] = e.get("source") or "faster"
        e["for_chars"] = chars
        e["chars"] = {str(CHAR_ALIAS.get(ch, ch)): m["ok"] for ch, _, m, _ in lst}
        e["chars_side"] = {str(CHAR_ALIAS.get(ch, ch)): m["side"] for ch, _, m, _ in lst}
        e["chars_side_slow"] = {str(CHAR_ALIAS.get(ch, ch)): m["side_slow"] for ch, _, m, _ in lst}
        if any("even" in m for _, _, m, _ in lst):
            e["chars_even"] = {str(CHAR_ALIAS.get(ch, ch)): m["even"] for ch, _, m, _ in lst if "even" in m}
        if any("fever" in m for _, _, m, _ in lst):
            e["chars_fever"] = {str(CHAR_ALIAS.get(ch, ch)): m["fever"] for ch, _, m, _ in lst if "fever" in m}
        e["robust"] = f"{min(m['n6'] for _, _, m, _ in lst)}/6"
        e["perfect_at"] = min(m["t"] for _, _, m, _ in lst)
        e["faster"] = {str(CHAR_ALIAS.get(ch, ch)): {"from": cur["t"], "to": m["t"], "from_note": cur.get("note", "")[:60]}
                       for ch, _, m, cur in lst}
        e["found"] = today
        sb = [m.get("star_by") for _, _, m, _ in lst if m.get("star_by") is not None]
        if sb:
            e["star_by"] = max(sb)
        else:
            e.pop("star_by", None)
        lib["plans"][key].insert(0, e)
        new_entries.append((key, e, lst))
        for ch, _, _, _ in lst:
            if (key, ch) in keep:
                keep_orb_plan(lib, key, CHAR_ALIAS.get(ch, ch), *keep[(key, ch)], today)
        # オーブ入りの編隊: 通常の手順が失敗するキャラクターの一覧（orb_fail）を、新しい手順の結果に合わせる
        for ch, _, m, _ in lst:
            c = CHAR_ALIAS.get(ch, ch)
            for K, o in m.get("orb", {}).items():
                fl = lib.get("orb_fail", {}).get(key, {}).get(K, [])
                if o >= MIN_OK and c in fl:
                    fl.remove(c)
                elif o < MIN_OK and c not in fl:
                    fl = lib.setdefault("orb_fail", {}).setdefault(key, {}).setdefault(K, [])
                    fl.append(c)
                    fl.sort()
        print(f"{key}: キャラクター {chars} の手順を先頭に入れた")
    new_entries += merge_side_add(lib, sacc, checkers, today)
    with open(a.lib, "w", encoding="utf-8") as f:
        json.dump(lib, f, ensure_ascii=False)
    keys = sorted({k for k, _, _ in new_entries})
    print(f"-> {a.lib}（{len(new_entries)} 手順・{len(keys)} キー）")
    if not a.no_paths:
        cmd = [sys.executable, os.path.join(HERE, "tss_plan_paths.py"), "build", "--rom", a.rom, "--keys", ",".join(keys),
               "--redo", "--lib", a.lib] + (["--bios", a.bios] if a.bios else [])
        print("自機の通り道（tss_plan_paths.json）を作り直しています…", flush=True)
        subprocess.run(cmd, check=False)
    if not a.no_dodge:
        import tss_dodge as DG
        prof = json.load(open(a.dodge, encoding="utf-8")) if os.path.exists(a.dodge) else {}
        todo = [(key, e, lst[0][0]) for key, e, lst in new_entries] + merge_side_dodge(lib, acc, checkers, prof)
        print(f"手順の途中でかわしてよい時刻の表を、新しい手順 {len(new_entries)} 個と、側で選び直す元の手順 {len(todo) - len(new_entries)} 個の分だけ作っています…", flush=True)
        for j, (key, e, ch) in enumerate(todo):
            chk = checkers[ch]
            t1 = time.time()
            res = DG.build_one(chk.h, key, e, bs, log=lambda *x: None)
            if res is None:
                res = {"step": DG.STEP, "t_end": None, "ok": {}, "base_fail": True}
            res["entry_note"] = e.get("note", "")[:60]
            prof[DG.alt_key(key, e)] = res
            free = sum(1 for v in res["ok"].values() if v)
            print(f"  [{j + 1}/{len(todo)}] {key}: 時刻 {len(res['ok'])} 個のうち、かわせる時刻 {free} 個"
                  f"（{time.time() - t1:.0f} 秒）", flush=True)
            tmp = a.dodge + ".tmp"
            json.dump(prof, open(tmp, "w"))
            os.replace(tmp, a.dodge)
    rep = os.path.join(BACKUP_DIR, f"faster_merge_{stamp}.md")
    with open(rep, "w", encoding="utf-8") as f:
        f.write(f"# 速い手順の反映（{jp_now()}、{os.path.basename(a.file)}）\n\n")
        f.write("| キャラクター | キー | 今の手順 | 新しい手順 | 結果 |\n|---|---|---|---|---|\n")
        for ch, key, cur, m, why in report:
            ct = f"{cur['t']} F（{cur['ok']}/3・{cur['n6']}/6・接触直後 {dmg_txt(cur)}）" \
                if cur and cur.get("t") is not None else "-"
            ct += f" {side_txt(cur)}" if cur and cur.get("side") else ""
            nt = f"{m['t']} F（{m['ok']}/3・{m.get('n6')}/6・接触直後 {dmg_txt(m)}）" if m and m.get("t") is not None else "-"
            nt += f" {side_txt(m)}" if m and m.get("side") else ""
            f.write(f"| {ch} | {key} | {ct} | {nt} | {why or '反映'} |\n")
    print(f"報告: {rep}")
    print(f"元に戻すには、{bak} を {a.lib} に上書きしてください（通り道・かわしの表は、そのままでも害はない）")


# ---------------------------------------------------------------------------------------------
# nominal（ずらさない開始で失敗する手順を、そのキャラクターで使わないようにする）

def nominal_task(args):
    """1 つのキャラクター・キーの組。エージェントが選ぶ手順（通常・体力がそろう編隊・フィーバー中）を、ずらさない開始で
    確かめ、失敗したらその手順の結果（"chars" など）を 0 にして、次に選ばれる手順を確かめる。戻り値 (ch, [(キー, 手順の番号,
    欄, 前の値, 手順の note), ...])"""
    rom, bios, lib_path, ch, keys = args
    chk = _checker(rom, bios, ch, lib_path)
    lib = chk.lib
    c = str(chk.ch)
    out = []
    for key in keys:
        plans = lib["plans"].get(key) or []
        sc, d, sp = parse_key(key, lib["speed"])
        modes = [("chars", {})]
        if chk.PP.PerfectPlayer.EVEN_PLANS and sc < 32 and any("chars_even" in e for e in plans):
            modes.append(("chars_even", {"even": True}))
        if any("chars_fever" in e for e in plans):
            modes.append(("chars_fever", {"fever": True}))
        for field, mode in modes:
            for _ in range(len(plans)):
                ei = next((i for i, e in enumerate(plans) if not e.get("star_at") and not e.get("hurt_at")
                           and chk.pp.char_ok(e, mode.get("even", False), mode.get("fever", False))), None)
                if ei is None:
                    break
                e = plans[ei]
                if chk.run(sc, d, sp, e, **mode)[0]:
                    break
                if field not in e:                # フィーバー中の結果がない手順: 通常の結果を写して、フィーバー中だけ使わない
                    e[field] = dict(e.get("chars", {}))
                out.append((key, ei, field, e[field][c], e.get("note", "")[:60]))
                e[field][c] = 0
    return ch, out


def cmd_nominal(a):
    from concurrent.futures import ProcessPoolExecutor
    lib = load_lib(a.lib)
    chars = [int(x) for x in a.chars.split(",")] if a.chars else [c for c in range(1, 13)]
    keys = a.keys.split(",") if a.keys else sorted(lib["plans"])
    bios = a.bios or os.path.join(os.path.dirname(a.rom), "neogeo.zip")
    n_split = max(1, a.jobs)
    tasks = [(a.rom, bios, a.lib, ch, keys[i::n_split]) for ch in chars for i in range(n_split)]
    t0 = time.time()
    changes = []
    with ProcessPoolExecutor(a.jobs) as ex:
        for ch, out in ex.map(nominal_task, tasks):
            for key, ei, f, old, note in out:
                changes.append((CHAR_ALIAS.get(ch, ch), key, ei, f, old, note))
                print(f"キャラクター {ch} {key}: 手順 {ei}（{note[:40]}）はずらさない開始で失敗 → {f} を {old} から 0 に", flush=True)
    print(f"ずらさない開始で失敗した手順: {len(changes)}（{time.time() - t0:.0f} 秒）")
    if a.dry_run or not changes:
        return
    os.makedirs(BACKUP_DIR, exist_ok=True)
    stamp = datetime.datetime.now().strftime("%Y%m%d_%H%M%S")
    bak = os.path.join(BACKUP_DIR, f"tss_perfect_lib_{stamp}.json")
    shutil.copyfile(a.lib, bak)
    for c, key, ei, f, old, note in changes:
        e = lib["plans"][key][ei]
        assert e.get("note", "")[:60] == note
        e.setdefault(f, dict(e.get("chars", {})))[str(c)] = 0
    with open(a.lib, "w", encoding="utf-8") as fp:
        json.dump(lib, fp, ensure_ascii=False)
    print(f"-> {a.lib}（バックアップ: {bak}）")


def sides_task(args):
    """1 つのキャラクターとキーの組。そのキャラクターで使える手順（通常の編隊として）を、自機をその側（PerfectPlayer.SIDE_STARTS の
    3 か所）に置いて始めたときの成功数を測る。what: "normal"（ふつうの自機）・"slow"（接触直後の自機。SLOW_TIMER）・"both"。
    戻り値 (ch, [(キー, 手順の番号, note の先頭 60 文字, {"same": n, "opp": n} か None, 接触直後の {"same": n, "opp": n} か None), ...],
    試した回数)"""
    rom, bios, lib_path, ch, keys, what = args
    chk = _checker(rom, bios, ch, lib_path)
    lib = chk.lib
    PPc = chk.PP.PerfectPlayer
    out, runs = [], 0
    for key in keys:
        sc, d, sp = parse_key(key, lib["speed"])
        for i, e in enumerate(lib["plans"].get(key) or []):
            if e.get("star_at") or e.get("hurt_at") or not chk.pp.char_ok(e):
                continue
            res = slow = None
            if what in ("both", "normal"):
                res = {sd: chk.side_n(sc, d, sp, e, sd) for sd in ("same", "opp")}
                runs += 2 * len(PPc.SIDE_STARTS)
            if what in ("both", "slow"):
                slow = {sd: chk.side_slow_n(sc, d, sp, e, sd) for sd in ("same", "opp")}
                runs += 2 * len(PPc.SIDE_STARTS)
            out.append((key, i, e.get("note", "")[:60], res, slow))
    return ch, out, runs


def _slow_count(e, c, side):
    return e.get("chars_side_slow", {}).get(str(c), {}).get(side)


def slow_report(lib, chars, keys):
    """接触直後（chars_side_slow）に、自機を側に置いて始めたときの成功の集計。キャラクター・側ごとに、主な手順、エージェントが
    側で選ぶ手順（chars_side で選ぶ）、接触直後にいちばんよく成功する手順の、成功の合計（3 回 × 組の数のうち）"""
    import tss_perfect_play as PP
    pp = PP.PerfectPlayer(lib, log=lambda *x: None)
    nmax = len(PP.PerfectPlayer.SIDE_STARTS)
    tot = {}
    for c in chars:
        pp.agent_char = c
        for key in keys:
            sc, d, sp = parse_key(key, lib["speed"])
            k_, e0 = pp.lookup(sc, d, sp)
            if e0 is None or k_ != key:
                continue
            for side in ("same", "opp"):
                m0 = _slow_count(e0, c, side)
                if m0 is None:
                    continue
                e1, _ = pp.side_pick(key, e0, PP.PerfectPlayer.side_start_x(side, d, 20), d, y=0x7200)
                m1 = _slow_count(e1, c, side)
                m1 = m0 if m1 is None else m1
                best = max([_slow_count(e, c, side) or 0 for e in lib["plans"][key]
                            if not e.get("star_at") and not e.get("hurt_at") and pp.char_ok(e)] + [m0])
                t = tot.setdefault((c, side), [0, 0, 0, 0, 0])     # [組, 主な手順, 側で選ぶ手順, いちばんよい手順, よい手順がある組]
                t[0] += 1
                t[1] += m0
                t[2] += m1
                t[3] += best
                t[4] += best > m1
    pct = lambda a, n: f"{a}/{n}（{100 * a / max(1, n):.0f}%）"
    print(f"接触直後に、自機を側に置いて始めたときの成功（タイマーの残り {SLOW_TIMER}、その側の {nmax} か所）")
    for side in ("same", "opp"):
        all_ = [0, 0, 0, 0, 0]
        for c in chars:
            t = tot.get((c, side))
            if not t:
                continue
            n = t[0] * nmax
            print(f"  キャラクター {c:2d} {side:4s}: {t[0]} 組  主な手順 {pct(t[1], n)}  側で選ぶ手順 {pct(t[2], n)}  "
                  f"いちばんよい手順 {pct(t[3], n)}  よりよい手順がある組 {t[4]}")
            all_ = [x + y for x, y in zip(all_, t)]
        n = all_[0] * nmax
        print(f"  合計 {side:4s}: {all_[0]} 組  主な手順 {pct(all_[1], n)}  側で選ぶ手順 {pct(all_[2], n)}  "
              f"いちばんよい手順 {pct(all_[3], n)}  よりよい手順がある組 {all_[4]}")
    return tot


def _has_dodge(prof, key, e):
    import tss_dodge as DG
    p = prof.get(DG.alt_key(key, e))
    if p is None:
        p = prof.get(key)
        if p and p.get("entry_note") is not None and p["entry_note"] != e.get("note", "")[:60]:
            return False
    return bool(p and p.get("ok"))


def cmd_sides(a):
    """自機の側ごとの成功数（"chars_side"）を測ってライブラリに書き、エージェントが側で選び直す手順に、かわしてよい時刻の表と
    自機の通り道がなければ作る"""
    from concurrent.futures import ProcessPoolExecutor
    import tss_perfect_play as PP
    lib = load_lib(a.lib)
    chars = [int(x) for x in a.chars.split(",")] if a.chars else [c for c in range(1, 13)]
    keys = a.keys.split(",") if a.keys else sorted(lib["plans"])
    bios = a.bios or os.path.join(os.path.dirname(a.rom), "neogeo.zip")
    n_split = max(1, a.jobs) * 2
    tasks = [(a.rom, bios, a.lib, ch, keys[i::n_split], a.what) for ch in chars for i in range(n_split)]
    t0 = time.time()
    res, runs = [], 0
    with ProcessPoolExecutor(a.jobs, initializer=_init_worker, initargs=(HERE,)) as ex:
        for j, (ch, out, n) in enumerate(ex.map(sides_task, tasks)):
            res += [(CHAR_ALIAS.get(ch, ch),) + r for r in out]
            runs += n
            if (j + 1) % n_split == 0:
                print(f"キャラクター {ch}: 手順 {sum(1 for r in res if r[0] == CHAR_ALIAS.get(ch, ch))} 個を測った（{time.time() - t0:.0f} 秒）", flush=True)
    print(f"{len(res)} 組・{runs} 回（{time.time() - t0:.0f} 秒）")
    for c, key, i, note, r, rs in res:
        e = lib["plans"][key][i]
        assert e.get("note", "")[:60] == note
        if r is not None:
            e.setdefault("chars_side", {})[str(c)] = r
        if rs is not None:
            e.setdefault("chars_side_slow", {})[str(c)] = rs
    lib["side_starts"] = [list(x) for x in PP.PerfectPlayer.SIDE_STARTS]
    lib["side_slow_timer"] = SLOW_TIMER
    # エージェントが側で選び直す手順（キャラクター・側ごと）
    pp = PP.PerfectPlayer(lib, log=lambda *x: None)
    picks = {}
    gain = {"same": [0, 0, 0], "opp": [0, 0, 0]}      # [選び直す編隊の数, 主な手順の成功数, 選んだ手順の成功数]
    for c in sorted({r[0] for r in res}):
        pp.agent_char = c
        for key in keys:
            sc, d, sp = parse_key(key, lib["speed"])
            k_, e0 = pp.lookup(sc, d, sp)
            if e0 is None or k_ != key:
                continue
            for side in ("same", "opp"):
                e1, why = pp.side_pick(key, e0, PP.PerfectPlayer.side_start_x(side, d, 20), d, y=0x7200)
                if why:
                    g = gain[side]
                    g[0] += 1
                    g[1] += pp.side_count(e0, side)
                    g[2] += pp.side_count(e1, side)
                    picks.setdefault((key, id(e1)), (key, e1, c))
    for side, (n, s0, s1) in gain.items():
        print(f"{side}: 選び直す（キャラクター・編隊の）組 {n}、その側から始めた成功 {s0} → {s1}（{3 * n} 回のうち）")
    if a.what != "normal":
        slow_report(lib, sorted({r[0] for r in res}), keys)
    if a.dry_run:
        return
    os.makedirs(BACKUP_DIR, exist_ok=True)
    stamp = datetime.datetime.now().strftime("%Y%m%d_%H%M%S")
    bak = os.path.join(BACKUP_DIR, f"tss_perfect_lib_{stamp}.json")
    shutil.copyfile(a.lib, bak)
    with open(a.lib, "w", encoding="utf-8") as f:
        json.dump(lib, f, ensure_ascii=False)
    print(f"-> {a.lib}（バックアップ: {bak}）")
    # 選び直す手順の、かわしてよい時刻の表（なければ作る）と自機の通り道（なければ作る）
    import tss_dodge as DG
    from tss_plan_paths import PlanPaths, OUT_PATH as PATHS_PATH
    prof = json.load(open(a.dodge, encoding="utf-8")) if os.path.exists(a.dodge) else {}
    paths = PlanPaths(PATHS_PATH)
    need_path = sorted({key for key, e, c in picks.values() if paths.get(key, e, lib["plans"][key]) is None})
    todo = [(key, e, c) for key, e, c in picks.values() if not _has_dodge(prof, key, e)]
    print(f"かわしてよい時刻の表を {len(todo)} 個作ります（選び直す手順 {len(picks)} 個のうち、表のないもの）", flush=True)
    chks = {}
    for j, (key, e, c) in enumerate(todo):
        if c not in chks:
            chks[c] = Checker(a.rom, bios, c, lib)
        r = DG.build_one(chks[c].h, key, e, lib["speed"], log=lambda *x: None)
        if r is None:
            r = {"step": DG.STEP, "t_end": None, "ok": {}, "base_fail": True}
        r["entry_note"] = e.get("note", "")[:60]
        prof[DG.alt_key(key, e)] = r
        if (j + 1) % 20 == 0 or j + 1 == len(todo):
            print(f"  [{j + 1}/{len(todo)}]", flush=True)
            tmp = a.dodge + ".tmp"
            json.dump(prof, open(tmp, "w"))
            os.replace(tmp, a.dodge)
    if need_path:
        print(f"自機の通り道を {len(need_path)} キー分作り直しています…", flush=True)
        cmd = [sys.executable, os.path.join(HERE, "tss_plan_paths.py"), "build", "--rom", a.rom, "--keys", ",".join(need_path),
               "--redo", "--lib", a.lib, "--bios", bios]
        subprocess.run(cmd, check=False)


def waits_task(args):
    """1 つのキャラクターとキーの組。WAIT_FORMS の編隊で、エージェントが使う手順（通常の編隊として）に、代わりに待つ位置を探す
    （Checker.wait_search）。戻り値 (ch, [(キー, 手順の番号, note の先頭 60 文字, wait_search の結果), ...], 試した回数)"""
    rom, bios, lib_path, ch, keys, min_gain, use_path = args
    chk = _checker(rom, bios, ch, lib_path)
    lib = chk.lib
    out, runs = [], 0
    for key in keys:
        sc, d, sp = parse_key(key, lib["speed"])
        if sc not in WAIT_FORMS:
            continue
        k_used, e = chk.current(sc, d, sp)
        if e is None or k_used != key or e.get("star_at") or e.get("hurt_at"):
            continue
        i = next(j for j, x in enumerate(lib["plans"][key]) if x is e)
        r, n = chk.wait_search(sc, d, sp, e, min_gain, use_path)
        runs += n
        out.append((key, i, e.get("note", "")[:60], r))
    return ch, out, runs


def cmd_waits(a):
    """WAIT_FORMS の編隊で、エージェントが使う手順に、代わりに待つ位置（"waits"）を探してライブラリに書く。
    エージェント（PerfectPlayer.wait_pos）は、通常の編隊（体力がそろう編隊・フィーバー中・オーブ入りでない）の前に、そこで待つ。
    当たるフレーム基準の操作を採った組（"path"）では、手順の待つ位置で待ち、その操作（tss_perfect.PathController）で動く"""
    from concurrent.futures import ProcessPoolExecutor
    lib = load_lib(a.lib)
    chars = [int(x) for x in a.chars.split(",")] if a.chars else [c for c in range(1, 13)]
    keys = a.keys.split(",") if a.keys else sorted(lib["plans"])
    keys = [k for k in keys if parse_key(k, lib["speed"])[0] in WAIT_FORMS]
    bios = a.bios or os.path.join(os.path.dirname(a.rom), "neogeo.zip")
    n_split = max(1, a.jobs) * 2
    tasks = [(a.rom, bios, a.lib, ch, keys[i::n_split], a.min_gain, not a.no_path) for ch in chars for i in range(n_split)]
    t0 = time.time()
    res, runs = [], 0
    with ProcessPoolExecutor(a.jobs, initializer=_init_worker, initargs=(HERE,)) as ex:
        for j, (ch, out, n) in enumerate(ex.map(waits_task, tasks)):
            res += [(CHAR_ALIAS.get(ch, ch),) + r for r in out]
            runs += n
            if (j + 1) % n_split == 0:
                c_ = CHAR_ALIAS.get(ch, ch)
                print(f"キャラクター {ch}: 手順 {sum(1 for r in res if r[0] == c_)} 個を調べた（{time.time() - t0:.0f} 秒）", flush=True)
    print(f"{len(res)} 組・{runs} 回（{time.time() - t0:.0f} 秒）")
    tot = [0, 0, 0, 0]       # 待つ位置での ふつう・接触直後、選んだ位置（なければ待つ位置）での ふつう・接触直後
    found = paths = 0
    for c, key, i, note, r in res:
        e = lib["plans"][key][i]
        assert e.get("note", "")[:60] == note
        w = e.setdefault("waits", {})
        tot[0] += r["px_n6"]
        tot[1] += r["px_s6"]
        if "x" in r:
            w[str(c)] = r
            found += 1
            paths += "path" in r
            tot[2] += r["n6"]
            tot[3] += r["s6"]
        else:
            w.pop(str(c), None)
            tot[2] += r["px_n6"]
            tot[3] += r["px_s6"]
        if not w:
            e.pop("waits")
    n6 = 6 * len(res)
    print(f"待つ位置・操作を選び直した組 {found}/{len(res)}（うち当たるフレーム基準の操作 {paths}）。"
          f"開始を 6 通りずらした成功（{n6} 回のうち）: "
          f"ふつう {tot[0]} → {tot[2]}、接触直後 {tot[1]} → {tot[3]}")
    lib["wait_forms"] = list(WAIT_FORMS)
    if a.dry_run:
        return
    os.makedirs(BACKUP_DIR, exist_ok=True)
    stamp = datetime.datetime.now().strftime("%Y%m%d_%H%M%S")
    bak = os.path.join(BACKUP_DIR, f"tss_perfect_lib_{stamp}.json")
    shutil.copyfile(a.lib, bak)
    with open(a.lib, "w", encoding="utf-8") as f:
        json.dump(lib, f, ensure_ascii=False)
    print(f"-> {a.lib}（バックアップ: {bak}）")


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--lib", default=LIB_PATH, help="手順のライブラリ（既定 perfect/tss_perfect_lib.json）")
    sub = ap.add_subparsers(dest="cmd", required=True)
    s = sub.add_parser("search", help="今の手順より早い手順を探す")
    s.add_argument("--rom", required=True, help="twinspri.zip")
    s.add_argument("--bios", default=None, help="neogeo.zip")
    s.add_argument("--chars", default="3", help="キャラクター番号（カンマ区切り。既定 3）")
    s.add_argument("--keys", default=None, help="調べる編隊のキー（カンマ区切り。省略するとライブラリのすべて）")
    s.add_argument("--from", dest="from_file", default=None, help="「キャラクター番号 キー」の一覧のファイル")
    s.add_argument("--speeds", default=None, help="調べる速さの範囲（例 9-14）")
    s.add_argument("--method", default="all",
                   help="all（既定: ほかの手順・左右反転・人の記録・シミュレーター）、quick（シミュレーターなし）、"
                        "または lib,human,sim の組み合わせ")
    s.add_argument("--records", nargs="*", default=None, help="人のプレイの記録（*.tssrec。1P・2P どちらの側でもよい）")
    s.add_argument("--max-refs", type=int, default=4, help="1 つの編隊で使う人の記録の数の上限")
    s.add_argument("--windows", type=int, default=SIM_WINDOWS, help="シミュレーターの探索で、待つ位置ごとに試す起爆の候補の数")
    s.add_argument("--wide", action="store_true", help="シミュレーターの探索で、自機が待つ位置を 3 か所から 7 か所に増やす（遅い）")
    s.add_argument("--min-gain", type=int, default=MIN_GAIN, help=f"これだけ以上早くなる手順だけを採る（フレーム。既定 {MIN_GAIN}）")
    s.add_argument("--dmg-tol", type=int, default=DMG_TOL,
                   help=f"接触直後から始めたときの成功（6 通り）が、今の手順よりこの回数を超えて少ない手順は採らない（既定 {DMG_TOL}）")
    s.add_argument("--refine", type=int, default=REFINE_CANDS,
                   help=f"速いが確かさが少し足りない候補を、ショットをずらして直してみる数（1 つの編隊で。0 で直さない。既定 {REFINE_CANDS}）")
    s.add_argument("--order", choices=("slow", "lib"), default="slow", help="slow: 今の手順が遅い編隊から（既定）")
    s.add_argument("--limit", type=int, default=0, help="調べる組の数の上限")
    s.add_argument("--hours", type=float, default=0, help="この時間（時間）で新しい組を始めるのをやめる")
    s.add_argument("--jobs", type=int, default=1, help="並べて調べる数（CPU のコア数 - 1 くらい）")
    s.add_argument("--side", choices=("same", "opp", "both"), default=None,
                   help="速い手順の代わりに、自機をその側（same: 編隊の向きと同じ側、opp: 反対側、both: 両方）に置いて始めたときに、今その側で使う手順より多く成功する手順を探す。見つけた手順は、反映すると側で選ぶ手順として足す（主な手順は変えない）")
    s.add_argument("--side-slack", type=int, default=30,
                   help="--side: 主な手順よりこれだけ遅い手順まで採る（フレーム。既定 30）")
    s.add_argument("-o", "--out", default=None, help="結果のファイル（既定 faster_<日付>_<時刻>.json。あれば続きから）")
    w = sub.add_parser("show", help="結果の一覧")
    w.add_argument("file")
    m = sub.add_parser("merge", help="結果を確かめ直して、ライブラリに反映する")
    m.add_argument("file")
    m.add_argument("--rom", required=True)
    m.add_argument("--bios", default=None)
    m.add_argument("--chars", default=None, help="このキャラクターの分だけ反映する")
    m.add_argument("--min-gain", type=int, default=MIN_GAIN)
    m.add_argument("--dmg-tol", type=int, default=DMG_TOL, help="接触直後から始めたときの成功が、今の手順よりこの回数を超えて少ない手順は採らない")
    m.add_argument("--dry-run", action="store_true", help="確かめるだけで、ライブラリは変えない")
    m.add_argument("--orb-keep", action="store_true",
                   help="オーブ入りの編隊（K）でだけ今の手順に劣る手順も採り、その K では今の手順を使う（orb_plans に入れる）")
    m.add_argument("--no-paths", action="store_true", help="自機の通り道を作り直さない")
    m.add_argument("--no-dodge", action="store_true", help="かわしてよい時刻の表を作らない")
    m.add_argument("--dodge", default=DODGE_PATH)
    m.add_argument("--force", action="store_true", help="ROM が違っても続ける")
    n = sub.add_parser("nominal", help="ずらさない開始で失敗する手順を、そのキャラクターで使わないようにする")
    n.add_argument("--rom", required=True)
    n.add_argument("--bios", default=None)
    n.add_argument("--chars", default=None, help="キャラクター番号（カンマ区切り。既定 1〜12。0 は 10 の結果を使う）")
    n.add_argument("--keys", default=None, help="調べる編隊のキー（カンマ区切り。省略するとすべて）")
    n.add_argument("--jobs", type=int, default=1)
    n.add_argument("--dry-run", action="store_true", help="確かめるだけで、ライブラリは変えない")
    sd = sub.add_parser("sides", help="自機の側ごとの成功数（chars_side）を測ってライブラリに書く")
    sd.add_argument("--rom", required=True)
    sd.add_argument("--bios", default=None)
    sd.add_argument("--chars", default=None, help="キャラクター番号（カンマ区切り。既定 1〜12。0 は 10 の結果を使う）")
    sd.add_argument("--keys", default=None, help="調べる編隊のキー（カンマ区切り。省略するとすべて）")
    sd.add_argument("--jobs", type=int, default=1)
    sd.add_argument("--what", choices=("both", "normal", "slow"), default="both", help='"normal" はふつうの自機（chars_side）、"slow" は接触直後の自機（chars_side_slow）、"both" は両方')
    sd.add_argument("--dodge", default=DODGE_PATH)
    sd.add_argument("--dry-run", action="store_true", help="測るだけで、ライブラリは変えない")
    wt = sub.add_parser("waits", help="自機の位置でザコの動きが変わらない編隊で、接触直後によく成功する待つ位置（waits）を探して書く")
    wt.add_argument("--rom", required=True)
    wt.add_argument("--bios", default=None)
    wt.add_argument("--chars", default=None, help="キャラクター番号（カンマ区切り。既定 1〜12。0 は 10 の結果を使う）")
    wt.add_argument("--keys", default=None, help="調べる編隊のキー（カンマ区切り。省略すると WAIT_FORMS のすべて）")
    wt.add_argument("--jobs", type=int, default=1)
    wt.add_argument("--min-gain", type=int, default=2, help="接触直後の成功（6 通り）が待つ位置よりこれだけ多い位置だけ採る（既定 2）")
    wt.add_argument("--no-path", action="store_true",
                    help="当たるフレーム基準の操作（PathController）は比べず、待つ位置だけを選ぶ（2026-12-16 の最初の版と同じ）")
    wt.add_argument("--dry-run", action="store_true", help="調べるだけで、ライブラリは変えない")
    a = ap.parse_args()
    {"search": cmd_search, "show": cmd_show, "merge": cmd_merge, "nominal": cmd_nominal, "sides": cmd_sides,
     "waits": cmd_waits}[a.cmd](a)


if __name__ == "__main__":
    main()
