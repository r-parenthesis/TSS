#!/usr/bin/env python3
"""
Twinkle Star Sprites  Tool that searches offline for plans that finish the perfect earlier than the current ones, and merges them
into the agent under development

  1. Search (on your own PC. It can run for hours. If you stop it, running the same command again continues where it stopped)
       python tss_plan_faster.py search --rom twinspri.zip --bios neogeo.zip --chars 3 --jobs 3
     The result is faster_<date>_<time>.json (change it with -o). For each character and formation that has a current plan:
       - measure the frame where the perfect is decided with the current plan (the plan the agent uses for that character)
       - make candidates: other plans of the same formation, mirrored plans of the other-direction formation, human play
         records (--records), and the simulator search (in order of earliest detonation; only times that could end earlier
         than the current plan are tried)
       - check the candidates the same way the agent runs them (with the shot target check) and keep only plans that end at
         least --min-gain frames earlier than the current plan, whose robustness (successes out of 3 and out of 6 shifted
         starts) is at least the current plan's, that get orb formations whenever the current plan does, and whose safety when
         the detonating shot misses does not get worse (if the current plan is safe), and whose successes when started right
         after formation-zako contact (6 starts) are not more than --dmg-tol below the current plan's
  2. Upload the result file (faster_....json) to the Claude Code conversation and ask it to merge the plans
  3. Merge in Claude Code (where the agent under development is)
       python tss_plan_faster.py merge faster_20261210_0130.json --rom twinspri.zip --bios neogeo.zip
     Before merging, every plan is checked again on the spot (compared again with the current plan even if the library changed).
     A new plan is put at the head of the formation's plans so that only that character uses it ("for_chars").
     The player paths (tss_plan_paths.json) are rebuilt, and the table of times when dodging during a plan is allowed
     (tss_dodge_profiles.json) is built for the new plans only. The library before merging is kept in perfect/backup.

  Also:
       python tss_plan_faster.py show faster_....json        list of the results (to look at before uploading)
       python tss_plan_faster.py nominal --rom twinspri.zip --bios neogeo.zip --jobs 4
           Checks the plan the agent picks for each character with the unshifted start (exactly at the plan's waiting position);
           a plan that fails is not used for that character ("chars" etc. set to 0). The library's "chars" is the number of
           successes out of 3 sideways-shifted starts and a plan is used at 2 or more, so plans failing from the unshifted start
           could be used (2026-12-11)
       python tss_plan_faster.py sides --rom twinspri.zip --bios neogeo.zip --jobs 4
           Measures the successes of plans when the player starts on the same side or the opposite side of the center line
           (3 PerfectPlayer.SIDE_STARTS each) and writes them to "chars_side" of the library. The agent uses them to choose
           the plan by the player's side when a formation appears (PerfectPlayer.side_pick). Builds dodge tables and player
           paths for the plans chosen by side if missing (2026-12-15). Also measures the successes when started with the
           player right after contact and writes them to "chars_side_slow" (--what, 2026-12-15)

Right after contact: after touching a formation zako and getting control back from the knock-back and the stun, while
movement and shots are slow (player +$78 = 1; it ends when timer +$76 = 299 frames reaches 0; "Movement" in
docs/controls.md). Until 2026-12-15 this was measured with the player during the knock-back and the stun (MAME records in
perfect/hit_states.json).

Key: "script/direction" (speed 9) or "script/direction@speed". Character numbers are 0-12 (0 uses the plans of 10).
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
BASE_STATE = os.path.join(HERE, "perfect", "base_state.tssrec")     # character 3 (the character the library was made with)
BASE_DIR = os.path.join(HERE, "perfect", "char_bases")
BACKUP_DIR = os.path.join(HERE, "perfect", "backup")
DODGE_PATH = os.path.join(HERE, "perfect", "tss_dodge_profiles.json")
SLOW_TIMER = 299                   # timer +$76 ($105976) when the player gets into the state right after contact. "Movement" in docs/controls.md. Measured (characters 1, 3).
                                   # The checks right after contact (dmg6, side_slow_n) always start with this much left
# Choosing other waiting positions (waits): formations whose zako do not move differently with the player's position (checked
# in the simulator on 2026-12-16 with the player standing still at every 4 dots up to +-44 dots from the center line, comparing
# the zako). Star-coin formations (32-39) are excluded. Formations 0, 2 and 4 are excluded because a few dots of difference showed
# up shortly before the player touched a zako
WAIT_FORMS = (1, 3, 5, 6, 7, 8, 9, 10, 11, 15, 17, 19, 20, 23, 24, 25, 27, 28, 29, 30)
WAIT_XS = (-36, -24, -12, 0, 12, 24, 36)     # candidate waiting positions: dots from the center line
WAIT_YS = (0x5000, 0x6000, 0x7000, 0x8000)   # candidate waiting positions: Y
WAIT_VERIFY = 8                               # number of candidates checked with 6 shifted starts (nearest to the plan's waiting position first)
FORMAT = "tss-faster-1"
TOOL_VERSION = "2026-12-16"
CHAR_ALIAS = {0: 10}               # same as tss_perfect_play.PerfectPlayer.CHAR_ALIAS
SHIFTS = (0, 0x400, -0x400)        # character check ("chars"): 3 starts shifted sideways
MIN_OK = 2                         # only plans with at least this many successes out of 3 are used (PerfectPlayer.CHAR_MIN_OK)
MIN_GAIN = 6                       # only plans that end at least this many frames earlier than the current plan are taken
STAR_FORMS = set(range(32, 40))   # special formations whose star coin appears with the formation (32-35, and 36-39 with the same scripts). Plans that take the star coin are the standard
DMG_TOL = 2                        # plans whose successes when started right after contact (6 starts) are more than this below the
                                   # current plan's are not taken (in a real match, a formation often comes right after the player is hit
                                   #   by a 1P attack. The player moves differently right after contact, and some plans fail. In the
                                   #   2026-12-10 comparison, 10-20% of the faster plans were clearly weaker)
SIM_HOLDS = (0xA400, 0xB400, 0xC400)          # where the player waits in the simulator search (same as tss_perfect.HOLD_XS)
SIM_HOLDS_WIDE = (0x9C00, 0xA400, 0xAC00, 0xB400, 0xBC00, 0xC400, 0xCC00)   # with --wide
SIM_WINDOWS = 40                   # detonation candidates turned into shot sequences per waiting position (earliest first)
                                   # (raised from 6 on 2026-12-11: for 24 character-1 formations the usable ones were ranked 26th-34th)
SIM_DET_TOLS = (3, 6, 10)          # frames before/after the window in which the detonating zako may be hit; each can give different shots, so all are tried
REFINE_CANDS = 4                   # fast candidates slightly short on robustness to try fixing by shifting shot times/positions (per formation)
REFINE_VARIANTS = 24               # shifted plans tried per candidate
# when making candidates, everything but the plan itself (check results etc.) is dropped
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
    """The Windows command prompt does not expand *, so expand it here"""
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
    """SHA-1 of the P ROM (224-p1.p1) in twinspri.zip. Checks that the searching PC and the merging PC use the same ROM"""
    with zipfile.ZipFile(rom) as z:
        name = next((n for n in z.namelist() if n.lower().endswith("224-p1.p1")), None)
        if name is None:
            return None
        return hashlib.sha1(z.read(name)).hexdigest()


def base_for(ch):
    c = CHAR_ALIAS.get(ch, ch)
    p = BASE_STATE if c == 3 else os.path.join(BASE_DIR, f"base_c{c}.tssrec")
    if not os.path.exists(p):
        raise SystemExit(f"No start state for character {ch}: {p}")
    return p


def strip(e):
    """Keep only the plan itself (drop check results etc.)"""
    e = copy.deepcopy(e)
    for k in META:
        e.pop(k, None)
    return e


def content_sig(e):
    """Identity of a plan's content (the note and source are not looked at)"""
    k = ("type", "actions", "shots", "steer", "hold", "px", "py", "avoid", "approach", "ytol", "target", "start", "tol",
         "steps", "lead", "shot_targets")
    return json.dumps({x: e.get(x) for x in k}, sort_keys=True)


# ---------------------------------------------------------------------------------------------
# Checking plans (run the same way as the agent)

class Checker:
    """Simulator for one character. Plans run as in the agent: demo=False, with the shot target check
    (tss_perfect_play.PerfectPlayer._filter_fire). Character 3 uses perfect/base_state.tssrec, and for formations whose first
    script wait is 0 also checks a start one frame late (same as "3" in the library's "chars")"""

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
        """Returns (perfect without being hit, frame where it ended). slow: start with the player right after contact (while
        movement and shots are slow), with this much left on timer +$76 (SLOW_TIMER). keep_side: move a shifted start so that a
        formation that changes with the player's X does not change (tss_perfect.start_x). False for the counts by side, which put
        the player on that side on purpose.
        path: instead of the plan, move with PathController on that path and those shots ({"path", "shots"}; path_record).
        record: record the player's path and the shots (tss_perfect.ShotRecorder in self.last_rec)"""
        PP, P, env, h = self.PP, self.P, self.env, self.h
        px = P.start_x(sc, d, e.get("px", 0xB400), dx) if keep_side else e.get("px", 0xB400) + dx
        ram = env.start_script(h.base.ram, sc, d, px=px, py=max(0x5000, e.get("py", 0x5800) + dy),
                               speed=sp, even=even, fever=fever, orb=orb)
        if slow is not None:
            # right after contact: after touching a formation zako and coming back from the knock-back and the stun, while
            # movement and shots are slow (player +$78 = 1). The movement and shot speeds depend on +$78, which is decreased
            # by 1 when timer +$76 reaches 0 ("Movement" in docs/controls.md)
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

        star = [None, 0]                    # [first frame the star coin was taken ($10D510 = 1) (to measure star_by), frames run]

        def inp(t):
            if star[0] is None and sim.u.mem_read(0x10D510, 1)[0]:
                star[0] = star[1] + 1    # same counting as the library's star_by (the number after the frame it was taken)
            star[1] += 1             # t is the frame number within one env.step call (chunk)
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
        """Successes out of 3 shifted starts, and the frame where the unshifted start ended (None if it failed).
        early: if the unshifted start fails, the rest are not tried"""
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
        """Successes when the player right after contact (after touching a formation zako and getting control back, while
        movement and shots are slow; SLOW_TIMER left on the timer) starts from the 6 shifted starts (tss_human_ref.PERTURB)"""
        from tss_human_ref import PERTURB
        return sum(self.run(sc, d, sp, e, dx=dx, dy=dy, slow=SLOW_TIMER)[0] for dx, dy in PERTURB)

    def star_by(self, sc, d, sp, e):
        """Formations 32-39 (formations that assume taking the star coin): the latest frame the star coin was taken among the 6 shifted
        starts (the library's "star_by". If the agent has not taken it STAR_MARGIN after this, it goes to take it or gives up).
        None if some start does not take the star coin"""
        from tss_human_ref import PERTURB
        worst = 0
        for dx, dy in PERTURB:
            self.run(sc, d, sp, e, dx=dx, dy=dy)
            if self.last_star is None:
                return None
            worst = max(worst, self.last_star)
        return worst

    def robust6(self, sc, d, sp, e):
        """Successes out of 6 shifted starts (tss_human_ref.PERTURB)"""
        from tss_human_ref import PERTURB
        return sum(self.run(sc, d, sp, e, dx=dx, dy=dy)[0] for dx, dy in PERTURB)

    def full_count(self, sc, d, sp):
        """Number of zako in the formation when nothing is done (to see whether a human record is of an incomplete formation)"""
        k = (sc, d, sp)
        if k not in self._full:
            ram = self.env.start_script(self.h.base.ram, sc, d, px=0xB400, py=0x5800, speed=sp)
            ok, n, c, t = self.env.run_to_end(ram, self.h.base.regs, max_frames=1500, chunk=15)
            self._full[k] = n
        return self._full[k]

    def current(self, sc, d, sp):
        """The plan the agent uses for this character, (key, plan) (as a normal formation)"""
        return self.pp.lookup(sc, d, sp)

    def side_n(self, sc, d, sp, e, side):
        """Successes when the player starts on that side (the 3 PerfectPlayer.SIDE_STARTS)"""
        PPc = self.PP.PerfectPlayer
        px, py = e.get("px", 0xB400), e.get("py", 0x5800)
        return sum(self.run(sc, d, sp, e, dx=PPc.side_start_x(side, d, dots) - px, dy=y - py, keep_side=False)[0]
                   for dots, y in PPc.SIDE_STARTS)

    def side_slow_n(self, sc, d, sp, e, side):
        """Successes when the player right after contact (SLOW_TIMER left on the timer) starts on that side (the 3
        PerfectPlayer.SIDE_STARTS)"""
        PPc = self.PP.PerfectPlayer
        px, py = e.get("px", 0xB400), e.get("py", 0x5800)
        return sum(self.run(sc, d, sp, e, dx=PPc.side_start_x(side, d, dots) - px, dy=y - py, slow=SLOW_TIMER, keep_side=False)[0]
                   for dots, y in PPc.SIDE_STARTS)

    def n6_at(self, sc, d, sp, e, x, y, slow=None, path=None):
        """Successes from 6 shifted starts (tss_human_ref.PERTURB) with the player put at (x, y). slow and path as in run"""
        from tss_human_ref import PERTURB
        dx0, dy0 = x - e.get("px", 0xB400), y - e.get("py", 0x5800)
        return sum(self.run(sc, d, sp, e, dx=dx0 + dx, dy=dy0 + dy, slow=slow, path=path)[0] for dx, dy in PERTURB)

    def path_record(self, sc, d, sp, e):
        """The player's path when the plan is followed from its waiting position (no shift), and the frame and height where
        each shot hit (for PathController). None if it fails"""
        ok, _ = self.run(sc, d, sp, e, record=True)
        if not ok:
            return None
        rec = self.last_rec
        pts = rec.pts
        return {"path": {"x": pts[0][0], "y": pts[0][1], "runs": self.P.path_runs(pts)}, "shots": rec.finish()}

    def wait_search(self, sc, d, sp, e, min_gain, use_path=True):
        """Look for a position to wait at instead of the plan's waiting position that succeeds more often right after contact
        (grid WAIT_XS x WAIT_YS). Each grid point is tried once (normal and right after contact); points where both succeed
        are checked with 6 starts each, nearest to the waiting position first, up to WAIT_VERIFY of them.
        A point is taken if its normal successes are at least the waiting position's and its successes right after contact are
        at least min_gain more; the best one by successes right after contact, then normal successes, then nearness.
        With use_path, PathController (firing by the hit frame and height) at the waiting position is compared with the same
        conditions, and taken if it is the best ("path" and "shots" are added; x, y are the waiting position).
        Returns (dict with "px_n6", "px_s6", plus "x", "y", "n6", "s6" if a point was taken, number of runs)"""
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
                if dist <= 8 * DOT:              # right next to the waiting position (inside the 6 shifted starts)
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
                # with the same successes as a grid point, take the grid point (the plan as it is)
                if n >= n0 and s >= s0 + min_gain and (best is None or (s, n) > (best[0], best[1])):
                    out.update(x=px, y=py, n6=n, s6=s, path=rec["path"], shots=rec["shots"])
                    return out, runs
        if best is not None:
            out.update(x=best[2], y=best[3], n6=best[1], s6=best[0])
        return out, runs

    def side_plan(self, key, d, main, side):
        """The plan the agent uses on that side (the main plan and PerfectPlayer.side_pick)"""
        e, _ = self.pp.side_pick(key, main, self.PP.PerfectPlayer.side_start_x(side, d, 20), d, y=0x7200)
        return e

    def orb_keys(self, key, sc):
        """K values for which orb formations use the normal plan (left out when this character has an orb plan, which is used instead)"""
        marks = self.lib.get("orb_marks", {}).get(str(sc), 0)
        out = []
        for K in range(marks):
            ent = self.lib.get("orb_plans", {}).get(key, {}).get(str(K), [])
            if any(not e.get("star_at") and not e.get("hurt_at") and self.pp.char_ok(e) for e in ent):
                continue
            out.append(K)
        return out

    def shot_targets(self, sc, d, sp, e):
        """Target of each shot of the plan (tss_shot_targets.trace, from this character's start state)"""
        import tss_shot_targets as ST
        ram = self.env.start_script(self.h.base.ram, sc, d, px=e.get("px", 0xB400), py=max(0x5000, e.get("py", 0x5800)), speed=sp)
        ctl = self.PP.make_controller(e, self.sim, demo=False, robust=True)
        ok, tg = ST.trace(self.env, self.sim, ram, self.h.base.regs, ctl)
        return tg

    def measure(self, key, sc, d, sp, e, fever_too, orb_ks, early=True):
        """Measure a plan's robustness and speed. Returns a dict (t = None if the unshifted start fails)"""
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
    """Display of the successes out of the starts right after contact"""
    return f"{m['dmg']}/6" if m and m.get("dmg") is not None else "not measured"


def side_txt(m):
    """successes when started with the player on the same side / opposite side of the center line"""
    s = m.get("side") if m else None
    t = f"same side {s['same']}/3, opposite side {s['opp']}/3" if s else "not measured"
    w = m.get("side_slow") if m else None
    if w:
        n = 3
        t += f" (right after contact: same side {w['same']}/{n}, opposite side {w['opp']}/{n})"
    return t


def better(new, cur, min_gain, dmg_tol=DMG_TOL, orb_keep=False):
    """Whether to take the new plan. A reason string (when not taken) or None"""
    if new.get("t") is None:
        return "fails from the unshifted start"
    if new["t"] > cur["t"] - min_gain:
        return f"not faster ({new['t']} F, now {cur['t']} F)"
    if new["ok"] < max(MIN_OK, cur["ok"]):
        return f"{new['ok']} successes out of 3 shifted starts (now {cur['ok']})"
    if new.get("n6", 0) < cur.get("n6", 0):
        return f"{new.get('n6')} successes out of 6 shifted starts (now {cur.get('n6')})"
    for K, o in ({} if orb_keep else cur.get("orb", {})).items():      # orb_keep: the current plan is used for that K (keep_orb_plan)
        if o >= MIN_OK and new.get("orb", {}).get(K, 0) < MIN_OK:
            return f"fails with an orb (K = {K}) (the current plan succeeds)"
    if cur.get("miss_safe") and new.get("miss_safe") is False:
        return "if the detonating shot misses, the player is hit at the detonation position (not with the current plan)"
    if dmg_tol is not None and "dmg" in cur and "dmg" in new and new["dmg"] < cur["dmg"] - dmg_tol:
        return f"{new.get('dmg')}/6 successes when started right after contact (now {cur['dmg']}/6)"
    return None


def orb_lost(new, cur):
    """The K values of orb formations that the current plan gets but the new plan does not"""
    return [K for K, o in sorted(cur.get("orb", {}).items())
            if o >= MIN_OK and new.get("orb", {}).get(K, 0) < MIN_OK]


def keep_orb_plan(lib, key, c, cur_e, ks, cur, today):
    """When the new plan fails orb formations (each K in ks), put the current plan at the head of character c's orb plans
    (orb_plans) (merge --orb-keep). The agent looks there first in orb formations (tss_perfect_play.lookup)"""
    for K in ks:
        oe = copy.deepcopy(cur_e)
        for f in ("chars_even", "chars_fever"):
            oe.pop(f, None)
        oe["note"] = (f"For orb formations (K = {K}: marked zako #{int(K) + 1} is the orb; {today}): "
                      "the new plan fails with the orb, so the previous plan is used: " + cur_e.get("note", ""))
        oe["for_chars"] = [c]
        oe["chars"] = {str(c): cur["orb"][K]}
        oe["orb_k"] = int(K)
        lib.setdefault("orb_plans", {}).setdefault(key, {}).setdefault(K, []).insert(0, oe)


# ---------------------------------------------------------------------------------------------
# Making candidates

def cands_lib(lib, key, cur_entry):
    """Other plans of the same formation"""
    out = []
    for e in lib["plans"].get(key, []):
        if e is cur_entry or e.get("star_at") or e.get("hurt_at"):
            continue
        c = strip(e)
        c["source_note"] = "another plan of the same formation"
        out.append(c)
    return out


def cands_mirror(lib, sc, d, sp):
    """Plans of the other-direction formation, mirrored"""
    import tss_perfect_play as PP
    k2 = key_of(sc, 1 - d, sp, lib["speed"])
    out = []
    for e in lib["plans"].get(k2, []):
        if e.get("star_at") or e.get("hurt_at") or e.get("mirrored"):
            continue
        c = PP.mirror_entry(strip(e))
        c["source_note"] = f"mirrored plan of the other direction ({k2})"
        out.append(c)
    return out


def cands_human(chk, refs, sc, d, sp, log):
    """Made from human play records (same as human in tss_plan_tool)"""
    import tss_plan_tool as T
    out = []
    for e in T._search_human(chk.h, refs, sc, d, sp, log):
        e["source_note"] = "human play"
        out.append(e)
    return out


def refine_variants(e, limit=REFINE_VARIANTS):
    """Plans with one firing action shifted in time (+-2, +-4 frames) or horizontally (+-$180) (generator)"""
    acts = e.get("actions") or []
    fires = [i for i, a in enumerate(acts) if a[3]]
    frames = {a[0] for a in acts}
    n = 0
    for kind, delta in (("f", 2), ("f", -2), ("f", 4), ("f", -4), ("x", 0x180), ("x", -0x180)):
        for i in reversed(fires):                 # later shots (closer to the detonation) first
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
            v["source_note"] = e.get("source_note", "") + f" (fixed: {kind} {delta:+d})"
            yield v
            n += 1
            if n >= limit:
                return


def cands_sim(chk, sc, d, sp, t_limit, holds, n_windows, log):
    """Simulator search. For each waiting position, find detonation candidates (destroying k at t gives a perfect) and turn
    them into shot sequences, earliest detonation first. Detonations after t_limit are not tried (they cannot end earlier than
    the current plan). Yields one at a time (generator)"""
    P, env = chk.P, chk.env
    base = chk.h.base
    for hx in holds:
        ram = env.start_script(base.ram, sc, d, px=hx, py=0x5800, speed=sp)
        try:
            wins, mon0 = P.find_windows(env, ram, base.regs, t_max=t_limit())
        except Exception as ex:
            log(f"    waiting position {hx:#06x}: could not find detonation candidates ({ex})")
            continue
        order = sorted(mon0.seen, key=lambda s_: mon0.seen[s_])
        wins = sorted(wins, key=lambda w: (w[0], len(w[2])))
        log(f"    waiting position {hx:#06x}: {len(wins)} detonation candidates up to {t_limit()} F")
        tried = 0
        for w in wins:
            if tried >= n_windows or w[0] > t_limit():
                break
            tried += 1
            hold = [(0, hx, 0x5800)]
            plans = []
            for tol in SIM_DET_TOLS:            # a different hit width for the detonating zako (tol frames around the window) can give different shots; try every distinct one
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
                       "note": f"simulator search (sim): detonate by destroying zako #{k + 1} around {t} F, {len(preps)} preparations, "
                               f"{sum(1 for x in plan['actions'] if x[3])} shots",
                       "source": "sim", "source_note": "simulator search"}


# ---------------------------------------------------------------------------------------------
# search (a worker process checks one character and key)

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
        log("  no current plan (none usable for this character)")
        return ch, key, res, lines
    fever_too = any("chars_fever" in e for e in lib["plans"].get(key, []))
    orb_ks = chk.orb_keys(key, sc)
    cur = chk.measure(key, sc, d, sp, cur_e, fever_too, orb_ks, early=False)
    res["cur"] = dict(cur, note=cur_e.get("note", "")[:80])
    if cur["t"] is None:
        res["status"] = "cur_fails"
        log(f"  the current plan fails when run as in the agent ({cur['ok']} of 3 starts). Not searched")
        return ch, key, res, lines
    log(f"  current plan: {cur['t']} F ({cur['ok']} of 3, {cur['n6']} of 6, right after contact {dmg_txt(cur)}): "
        f"{cur_e.get('note', '')[:50]}")
    min_gain = opt["min_gain"]
    best = [None]                    # (t, -ok, -n6, plan, measurements)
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
            log(f"    candidate ({src}): {why}")
            # a fast plan that only lacks successes from shifted starts: try shifting its shot times/positions a little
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
            log(f"    candidate ({src}): {m['t']} F ({m['ok']} of 3, {m['n6']} of 6, right after contact {dmg_txt(m)})"
                " <- fastest so far")

    methods = opt["methods"]
    if "lib" in methods:
        for e in cands_lib(lib, key, cur_e):
            consider(e)
        for e in cands_mirror(lib, sc, d, sp):
            consider(e)
    if "human" in methods and (refs or mirror_refs):
        full = chk.full_count(sc, d, sp)
        # Runs that took the star coin are not used as models (the bubbles came off and the perfect happened by chance). But formations 32-35
        # are special formations whose star coin appears with the formation, and taking it is the standard way (rule given on 2026-12-12)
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
                m_["source_note"] = "human play (mirrored from the other direction)"
                consider(m_)
    if "sim" in methods and t_limit() > 0:
        for e in cands_sim(chk, sc, d, sp, t_limit, opt["holds"], opt["windows"], log):
            consider(e)
    if best[0] is None:
        res["status"] = "none"
        log(f"  -> no faster plan found ({n_tried[0]} candidates, {time.time() - t0:.0f} s)")
        return ch, key, res, lines
    t, _, _, e, m = best[0]
    e.pop("source_note", None)
    res["status"] = "faster"
    res["new"] = dict(m, entry=e)
    res["gain"] = cur["t"] - t
    log(f"  -> {cur['t']} F -> {t} F ({cur['t'] - t} F earlier; {n_tried[0]} candidates, {time.time() - t0:.0f} s)")
    return ch, key, res, lines


def side_search_task(args):
    """--side: search for plans that succeed more often, when the player starts on that side, than the plan the agent uses
    there now (the main plan and side_pick). Success comes before speed: plans up to side_slack frames slower than the main
    plan are accepted. Only plans that succeed MIN_OK times or more from the usual starts (3 around the waiting position)
    and whose successes after zako contact are not more than dmg_tol below the current plan's"""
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
        log("  no current plan (not usable for this character)")
        return ch, key, res, lines
    cur_e = chk.side_plan(key, d, main, side)
    n0 = chk.side_n(sc, d, sp, cur_e, side)
    t_main = chk.count(sc, d, sp, main)[1]
    fever_too = any("chars_fever" in e for e in lib["plans"].get(key, []))
    cur = chk.measure(key, sc, d, sp, cur_e, fever_too, [], early=False)
    res["cur"] = dict(cur, side_n=n0, main=cur_e is main, note=cur_e.get("note", "")[:80])
    log(f"  plan used on the {side} side now: {n0} of 3 from that side, {cur.get('t')} F ({'main plan' if cur_e is main else 'chosen by side'}): "
        f"{cur_e.get('note', '')[:50]}")
    if n0 >= len(chk.PP.PerfectPlayer.SIDE_STARTS):
        res["status"] = "side_ok"
        log(f"  -> the current plan succeeds {n0}/{len(chk.PP.PerfectPlayer.SIDE_STARTS)} from that side: no search needed (side_ok)")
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
            log(f"    candidate ({src}): {n}/3 from that side, but {m['dmg']}/6 after zako contact (now {cur['dmg']}/6)")
            return
        m["side_n"] = n
        cand = (-n, m["t"], -m["ok"], -m.get("n6", 0), e, m)
        if best[0] is None or cand[:4] < best[0][:4]:
            best[0] = cand
            log(f"    candidate ({src}): {n}/3 from that side, {m['t']} F ({m['ok']} of 3, after contact {dmg_txt(m)}) <- best")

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
                m_["source_note"] = "human play (mirrored from the other direction)"
                consider(m_)
    if "sim" in methods:
        for e in cands_sim(chk, sc, d, sp, lambda: t_lim, opt["holds"], opt["windows"], log):
            consider(e)
    if best[0] is None:
        res["status"] = "none"
        log(f"  -> no plan that succeeds more often from that side (candidates {n_tried[0]}, {time.time() - t0:.0f} s)")
        return ch, key, res, lines
    nn, t, _, _, e, m = best[0]
    e.pop("source_note", None)
    res["status"] = "side_better"
    res["new"] = dict(m, entry=e)
    res["gain"] = -nn - n0
    log(f"  -> from that side {n0}/3 -> {-nn}/3, {cur.get('t')} F -> {t} F (candidates {n_tried[0]}, {time.time() - t0:.0f} s)")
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
            raise SystemExit(f"{out_path} is not a result file of this tool")
        print(f"Continuing {out_path} (skipping the {len(doc['checked'])} pairs already checked; use another -o to start over)")
    else:
        doc = {"format": FORMAT, "tool": TOOL_VERSION, "created": jp_now(), "rom_sha1": rom_sha1(a.rom),
               "lib_sha1": file_sha1(a.lib), "settings": {}, "checked": {}, "found": []}
    doc["settings"] = {"min_gain": a.min_gain, "dmg_tol": a.dmg_tol, "refine": a.refine, "methods": a.method, "windows": a.windows, "wide": a.wide, "chars": a.chars,
                       "speeds": a.speeds, "records": len(expand(a.records)), "side": a.side, "side_slack": a.side_slack}
    ck = lambda c, k, sd: f"{c} {k}" + (f" {sd}" if sd else "")
    sides = (["same", "opp"] if a.side == "both" else [a.side]) if a.side else [None]
    pairs = [(c, k, sd) for c, k in pairs for sd in sides if ck(c, k, sd) not in doc["checked"]]
    # check formations whose current perfect frame (perfect_at in the library) is late first (more room to shorten)
    if a.side:
        # start from the pairs whose current plan on that side has the fewest successes in the library (chars_side)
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
            print(f"human play records: {len(recs)} files, {sum(len(v) for v in refs_by_key.values())} perfect formations"
                  " (those where the star coin was taken or the formation was incomplete are not used)")
    opt = {"min_gain": a.min_gain, "dmg_tol": a.dmg_tol, "refine": a.refine, "methods": methods, "holds": SIM_HOLDS_WIDE if a.wide else SIM_HOLDS, "windows": a.windows,
           "max_refs": a.max_refs, "side_slack": a.side_slack}
    tasks = []
    for ch, key, sd in pairs:
        sc, d, sp = parse_key(key, bs)
        refs = refs_by_key.get(key, [])
        mirror = refs_by_key.get(key_of(sc, 1 - d, sp, bs), [])
        tasks.append((os.path.abspath(a.rom), os.path.abspath(a.bios) if a.bios else None, os.path.abspath(a.lib), ch, key,
                      refs, mirror, dict(opt, side=sd) if sd else opt))
    print(f"pairs to check (character, formation): {len(tasks)} (methods: {', '.join(methods)}, jobs {a.jobs}) -> {out_path}", flush=True)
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
        print(f"[{n_done[0]}/{len(tasks)}] character {ch} {key}" + (f" [{res['side']}]" if res.get("side") else ""), flush=True)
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
    print(f"\n{'stopped at the time limit (' + str(left) + ' pairs left; the same command continues)' if left else 'done'}: "
          f"{sum(not x.get('side') for x in doc['found'])} faster plans, {sum(bool(x.get('side')) for x in doc['found'])} side plans"
          f" ({time.time() - t0:.0f} s) -> {out_path}")
    print("Upload this file to the Claude Code conversation and ask it to merge the plans.")


# ---------------------------------------------------------------------------------------------
# show

def cmd_show(a):
    doc = json.load(open(a.file, encoding="utf-8"))
    if doc.get("format") != FORMAT:
        raise SystemExit("not a result file of this tool")
    st = {}
    for v in doc["checked"].values():
        st[v.get("status")] = st.get(v.get("status"), 0) + 1
    print(f"{a.file}: created {doc.get('created')}, updated {doc.get('updated')}, tool {doc.get('tool')}")
    print(f"pairs checked {len(doc['checked'])} (faster plan {st.get('faster', 0)}, none {st.get('none', 0)}, "
          f"current plan fails {st.get('cur_fails', 0)}, no plan {st.get('no_plan', 0)}, "
          f"side plan {st.get('side_better', 0)}, current plan enough on that side {st.get('side_ok', 0)})")
    side_rows = [r for r in doc["found"] if r.get("side")]
    for r in sorted(side_rows, key=lambda r: (r["char"], r["key"], r["side"])):
        c, n = r["cur"], r["new"]
        print(f"  character {r['char']:2d} {r['key']:10s} [{r['side']:4s}] from that side {c['side_n']}/3 -> {n['side_n']}/3"
              f"  {c.get('t')} F -> {n['t']} F  robustness {n['ok']}/3, {n.get('n6')}/6"
              + (f", after contact {c['dmg']}/6 -> {n['dmg']}/6" if "dmg" in c and "dmg" in n else "")
              + f"  {n['entry'].get('note', '')[:40]}")
    rows = sorted([r for r in doc["found"] if not r.get("side")], key=lambda r: -r["gain"])
    for r in rows:
        c, n = r["cur"], r["new"]
        print(f"  character {r['char']:2d} {r['key']:10s} {c['t']:4d} F -> {n['t']:4d} F ({r['gain']:3d} F earlier)"
              f"  robustness {c['ok']}/3, {c['n6']}/6 -> {n['ok']}/3, {n['n6']}/6"
              + (f", right after contact {c['dmg']}/6 -> {n['dmg']}/6" if "dmg" in c and "dmg" in n else "")
              + f"  {n['entry'].get('note', '')[:40]}")
    if rows:
        print(f"total frames saved {sum(r['gain'] for r in rows)}")


# ---------------------------------------------------------------------------------------------
# merge (run where the agent under development is)

def merge_side_dodge(lib, acc, checkers, prof):
    """After the faster plans became the main plans: the plans the agent chooses by side that have no dodge table
    [(key, plan, character)] (the former main plan may be chosen on a side)"""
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
    """Check again the plans found with --side (side plans). A plan is taken only if, started with the player on that side, it
    succeeds more often than the plan the agent now uses on that side (the main plan and side_pick), succeeds at least MIN_OK
    times from the normal starts (3), and right after contact does not succeed more than --dmg-tol times less than the current
    plan. Returns [(key, character, side, plan, new measurements, current measurements)]"""
    bs = lib["speed"]
    out = []
    for i, r in enumerate(rows):
        ch, key, side = r["char"], r["key"], r["side"]
        other = "opp" if side == "same" else "same"
        if ch not in checkers:
            checkers[ch] = Checker(a.rom, a.bios, ch, lib)
        chk = checkers[ch]
        sc, d, sp = parse_key(key, bs)
        head = f"[side {i + 1}/{len(rows)}] character {ch} {key} [{side}]"
        k_used, main = chk.current(sc, d, sp)
        if main is None or k_used != key:
            print(f"{head}: the current library has no plan of this formation for this character (skipped)")
            report.append((ch, f"{key} [{side}]", None, None, "no current plan"))
            continue
        if (key, ch) in main_changed:
            print(f"{head}: the main plan is being replaced by a faster plan, so the side plan is not taken (search again)")
            report.append((ch, f"{key} [{side}]", None, None, "the main plan changes (search again)"))
            continue
        e = copy.deepcopy(r["new"]["entry"])
        if e.get("star_at") or e.get("hurt_at"):
            print(f"{head}: not taken (plans for the star coin or for being hit are not chosen by side)")
            report.append((ch, f"{key} [{side}]", None, None, "a plan for the star coin or for being hit"))
            continue
        c = CHAR_ALIAS.get(ch, ch)
        if chk.pp.side_count(main, side) is None:      # without side counts on the main plan, the agent does not choose by side
            main.setdefault("chars_side", {})[str(c)] = {sd: chk.side_n(sc, d, sp, main, sd) for sd in ("same", "opp")}
            print(f"{head}: wrote the side counts on the main plan ({main['chars_side'][str(c)]})")
        if _slow_count(main, c, side) is None:
            main.setdefault("chars_side_slow", {})[str(c)] = {sd: chk.side_slow_n(sc, d, sp, main, sd) for sd in ("same", "opp")}
        cur_e = chk.side_plan(key, d, main, side)
        n0 = chk.side_n(sc, d, sp, cur_e, side)
        fever_too = any("chars_fever" in x for x in lib["plans"].get(key, []))
        cur = chk.measure(key, sc, d, sp, cur_e, fever_too, [], early=False)
        e["shot_targets"] = chk.shot_targets(sc, d, sp, e)
        n = chk.side_n(sc, d, sp, e, side)
        m = chk.measure(key, sc, d, sp, e, fever_too, [])
        label = f"{key} [{side} {n0}/3->{n}/3]"
        why = None
        if m.get("t") is None:
            why = "fails from the unshifted start"
        elif m["ok"] < MIN_OK:
            why = f"succeeds {m['ok']} times out of the 3 shifted starts"
        elif n <= n0:
            why = f"{n}/3 from that side (the plan now used on that side: {n0}/3)"
        elif a.dmg_tol is not None and "dmg" in cur and "dmg" in m and m["dmg"] < cur["dmg"] - a.dmg_tol:
            why = f"succeeds {m['dmg']}/6 when started right after contact (now {cur['dmg']}/6)"
        elif cur.get("miss_safe") and m.get("miss_safe") is False:
            why = "if the detonating shot misses, the player is hit at the detonation spot (the current plan is not)"
        if why:
            print(f"{head}: not taken ({why})")
            report.append((ch, label, cur, m, why))
            continue
        m["side"] = {side: n, other: chk.side_n(sc, d, sp, e, other)}
        m["side_slow"] = {sd: chk.side_slow_n(sc, d, sp, e, sd) for sd in ("same", "opp")}
        print(f"{head}: from that side {n0}/3 -> {n}/3, {cur.get('t')} F -> {m['t']} F ({m['ok']} of 3 starts, "
              f"right after contact {dmg_txt(cur)} -> {dmg_txt(m)})", flush=True)
        out.append((key, ch, side, e, m, cur))
        report.append((ch, label, cur, m, None))
    return out


def merge_side_add(lib, sacc, checkers, today):
    """Append the rechecked side plans after the key's plans (the main plan does not change). They are not used in formations
    with equal health or during a fever. Returns a list of the same form as new_entries in cmd_merge"""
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
        e["note"] = f"side plan ({today}, character {','.join(map(str, chars))}, {'/'.join(sides)}, {h8}): " + e.get("note", "")
        e["source"] = e.get("source") or "side"
        e["for_chars"] = chars
        e["chars"] = {str(CHAR_ALIAS.get(ch, ch)): m["ok"] for ch, _, _, m, _ in lst}
        e["chars_even"] = {str(c): 0 for c in chars}
        e["chars_fever"] = {str(c): 0 for c in chars}
        e["chars_side"] = {str(CHAR_ALIAS.get(ch, ch)): m["side"] for ch, _, _, m, _ in lst}
        for ch, _, _, m, _ in lst:          # the same plan taken for both sides: combine the measured sides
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
        print(f"{key}: appended the side plan ({'/'.join(sides)}) for characters {chars}")
    bs = lib["speed"]
    for key, ch, side, e, m, cur in sacc:       # does the agent choose this plan on that side?
        chk = checkers[ch]
        sc, d, sp = parse_key(key, bs)
        _, main = chk.current(sc, d, sp)
        pick = chk.side_plan(key, d, main, side)
        if content_sig(pick) != content_sig(e):
            print(f"warning: character {ch} {key} [{side}]: the agent does not choose the appended plan on that side "
                  f"({pick.get('note', '')[:40]})")
    return out


def cmd_merge(a):
    doc = json.load(open(a.file, encoding="utf-8"))
    if doc.get("format") != FORMAT:
        raise SystemExit("not a result file of this tool")
    rs = rom_sha1(a.rom)
    if doc.get("rom_sha1") and rs and doc["rom_sha1"] != rs and not a.force:
        raise SystemExit("the ROM (224-p1.p1) differs from the one used for the search (--force to continue)")
    lib = load_lib(a.lib)
    bs = lib["speed"]
    found = doc["found"]
    if a.chars:
        cs = {int(c) for c in a.chars.split(",")}
        found = [r for r in found if r["char"] in cs]
    side_found = [r for r in found if r.get("side")]
    found = [r for r in found if not r.get("side")]
    print(f"{a.file}: checking {len(found)} faster plans and {len(side_found)} side plans again (created {doc.get('created')})", flush=True)
    checkers = {}
    acc = []                         # (key, char, plan, new measurements, current measurements)
    keep = {}                        # (key, char) -> (current plan, K values that use it with an orb, current measurements) (--orb-keep)
    report = []
    for i, r in enumerate(found):
        ch, key = r["char"], r["key"]
        if ch not in checkers:
            checkers[ch] = Checker(a.rom, a.bios, ch, lib)
        chk = checkers[ch]
        sc, d, sp = parse_key(key, bs)
        k_used, cur_e = chk.current(sc, d, sp)
        head = f"[{i + 1}/{len(found)}] character {ch} {key}"
        if cur_e is None or k_used != key:
            print(f"{head}: the current library has no plan of this formation for this character (skipped)")
            report.append((ch, key, None, None, "no current plan"))
            continue
        fever_too = any("chars_fever" in e for e in lib["plans"].get(key, []))
        orb_ks = chk.orb_keys(key, sc)
        cur = chk.measure(key, sc, d, sp, cur_e, fever_too, orb_ks, early=False)
        e = copy.deepcopy(r["new"]["entry"])
        e["shot_targets"] = chk.shot_targets(sc, d, sp, e)
        if e["shot_targets"] != r["new"]["entry"].get("shot_targets"):
            print(f"{head}: note: the shot targets differ from the search (the ones computed here are used)")
        m = chk.measure(key, sc, d, sp, e, fever_too, orb_ks)
        if cur["t"] is None:
            why = None if m.get("t") is not None and m["ok"] >= MIN_OK else "the new plan fails too"
        else:
            why = better(m, cur, a.min_gain, a.dmg_tol, a.orb_keep)
        same = (m.get("t") == r["new"].get("t") and m.get("ok") == r["new"].get("ok"))
        if why:
            print(f"{head}: not taken ({why})")
            report.append((ch, key, cur, m, why))
            continue
        print(f"{head}: {cur['t']} F -> {m['t']} F (of 3: {cur['ok']} -> {m['ok']}, of 6: {cur['n6']} -> {m['n6']}, "
              f"right after contact: {dmg_txt(cur)} -> {dmg_txt(m)})"
              + ("" if same else "  * differs from the search result"), flush=True)
        ks = orb_lost(m, cur) if a.orb_keep and cur["t"] is not None else []
        if ks:
            print(f"{head}: with an orb (K = {', '.join(ks)}) the current plan is used (put in orb_plans)")
            keep[(key, ch)] = (cur_e, ks, cur)
        m["side"] = {sd: chk.side_n(sc, d, sp, e, sd) for sd in ("same", "opp")}
        cur["side"] = {sd: chk.side_n(sc, d, sp, cur_e, sd) for sd in ("same", "opp")}
        m["side_slow"] = {sd: chk.side_slow_n(sc, d, sp, e, sd) for sd in ("same", "opp")}
        cur["side_slow"] = {sd: chk.side_slow_n(sc, d, sp, cur_e, sd) for sd in ("same", "opp")}
        print(f"{head}: successes when started from each side: {side_txt(cur)} -> {side_txt(m)}", flush=True)
        cur_e.setdefault("chars_side", {}).setdefault(str(CHAR_ALIAS.get(ch, ch)), cur["side"])
        cur_e.setdefault("chars_side_slow", {}).setdefault(str(CHAR_ALIAS.get(ch, ch)), cur["side_slow"])
        acc.append((key, ch, e, m, cur))
        report.append((ch, key, cur, m, None))
    sacc = merge_side_check(side_found, checkers, a, lib, report, {(k, c) for k, c, _, _, _ in acc})
    if not acc and not sacc:
        print("No plans to merge")
        return
    if a.dry_run:
        print(f"--dry-run: {len(acc)} faster plans and {len(sacc)} side plans can be merged (the library was not changed)")
        return
    os.makedirs(BACKUP_DIR, exist_ok=True)
    stamp = datetime.datetime.now().strftime("%Y%m%d_%H%M%S")
    bak = os.path.join(BACKUP_DIR, f"tss_perfect_lib_{stamp}.json")
    shutil.copyfile(a.lib, bak)
    print(f"backup: {bak}")
    # plans with the same content become one entry listing the characters that use it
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
        e["note"] = f"faster plan ({today}, character {','.join(map(str, chars))}, {h8}): " + e.get("note", "")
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
        # orb formations: update the list of characters whose normal plan fails (orb_fail) to the new plan's results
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
        print(f"{key}: put the plan for characters {chars} at the head")
    new_entries += merge_side_add(lib, sacc, checkers, today)
    with open(a.lib, "w", encoding="utf-8") as f:
        json.dump(lib, f, ensure_ascii=False)
    keys = sorted({k for k, _, _ in new_entries})
    print(f"-> {a.lib} ({len(new_entries)} plans, {len(keys)} keys)")
    if not a.no_paths:
        cmd = [sys.executable, os.path.join(HERE, "tss_plan_paths.py"), "build", "--rom", a.rom, "--keys", ",".join(keys),
               "--redo", "--lib", a.lib] + (["--bios", a.bios] if a.bios else [])
        print("Rebuilding the player paths (tss_plan_paths.json)...", flush=True)
        subprocess.run(cmd, check=False)
    if not a.no_dodge:
        import tss_dodge as DG
        prof = json.load(open(a.dodge, encoding="utf-8")) if os.path.exists(a.dodge) else {}
        todo = [(key, e, lst[0][0]) for key, e, lst in new_entries] + merge_side_dodge(lib, acc, checkers, prof)
        print(f"Building the tables of times when dodging during a plan is allowed, for the {len(new_entries)} new plans and "
              f"{len(todo) - len(new_entries)} former plans chosen by side...", flush=True)
        for j, (key, e, ch) in enumerate(todo):
            chk = checkers[ch]
            t1 = time.time()
            res = DG.build_one(chk.h, key, e, bs, log=lambda *x: None)
            if res is None:
                res = {"step": DG.STEP, "t_end": None, "ok": {}, "base_fail": True}
            res["entry_note"] = e.get("note", "")[:60]
            prof[DG.alt_key(key, e)] = res
            free = sum(1 for v in res["ok"].values() if v)
            print(f"  [{j + 1}/{len(todo)}] {key}: dodging allowed at {free} of {len(res['ok'])} times"
                  f" ({time.time() - t1:.0f} s)", flush=True)
            tmp = a.dodge + ".tmp"
            json.dump(prof, open(tmp, "w"))
            os.replace(tmp, a.dodge)
    rep = os.path.join(BACKUP_DIR, f"faster_merge_{stamp}.md")
    with open(rep, "w", encoding="utf-8") as f:
        f.write(f"# Merging faster plans ({jp_now()}, {os.path.basename(a.file)})\n\n")
        f.write("| Character | Key | Current plan | New plan | Result |\n|---|---|---|---|---|\n")
        for ch, key, cur, m, why in report:
            ct = f"{cur['t']} F ({cur['ok']}/3, {cur['n6']}/6, right after contact {dmg_txt(cur)})" \
                if cur and cur.get("t") is not None else "-"
            ct += f" {side_txt(cur)}" if cur and cur.get("side") else ""
            nt = f"{m['t']} F ({m['ok']}/3, {m.get('n6')}/6, right after contact {dmg_txt(m)})" if m and m.get("t") is not None else "-"
            nt += f" {side_txt(m)}" if m and m.get("side") else ""
            f.write(f"| {ch} | {key} | {ct} | {nt} | {why or 'merged'} |\n")
    print(f"report: {rep}")
    print(f"To undo, copy {bak} over {a.lib} (the paths and dodge tables do no harm if left as they are)")


# ---------------------------------------------------------------------------------------------
# nominal (do not use plans that fail from the unshifted start for that character)

def nominal_task(args):
    """One (character, keys) set. Checks the plans the agent picks (normal, even health, fever) with the unshifted start; if one
    fails, its result ("chars" etc.) is set to 0 and the plan picked next is checked. Returns (ch, [(key, plan index, field,
    old value, plan note), ...])"""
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
                if field not in e:                # no fever result: copy the normal result and stop using it during fever only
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
                print(f"character {ch} {key}: plan {ei} ({note[:40]}) fails from the unshifted start -> {f} {old} to 0", flush=True)
    print(f"plans failing from the unshifted start: {len(changes)} ({time.time() - t0:.0f} s)")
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
    print(f"-> {a.lib} (backup: {bak})")


def sides_task(args):
    """One character and a set of keys. For the plans usable by that character (as normal formations), measures the successes
    when the player starts on each side (the 3 PerfectPlayer.SIDE_STARTS). what: "normal" (normal player), "slow" (player right
    after contact, SLOW_TIMER) or "both". Returns (ch, [(key, plan index, first 60 chars of the note, {"same": n, "opp": n}
    or None, right after contact {"same": n, "opp": n} or None), ...], number of runs)"""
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
    """Summary of the successes right after contact (chars_side_slow) with the player started on each side. For each character
    and side, the total successes (out of 3 x pairs) of the main plan, the plan the agent chooses by side (chosen by
    chars_side) and the plan that succeeds most right after contact"""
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
                t = tot.setdefault((c, side), [0, 0, 0, 0, 0])     # [pairs, main plan, plan chosen by side, best plan, pairs with a better plan]
                t[0] += 1
                t[1] += m0
                t[2] += m1
                t[3] += best
                t[4] += best > m1
    pct = lambda a, n: f"{a}/{n} ({100 * a / max(1, n):.0f}%)"
    print(f"Successes right after contact with the player started on each side ({SLOW_TIMER} left on the timer, "
          f"{nmax} spots on that side)")
    for side in ("same", "opp"):
        all_ = [0, 0, 0, 0, 0]
        for c in chars:
            t = tot.get((c, side))
            if not t:
                continue
            n = t[0] * nmax
            print(f"  character {c:2d} {side:4s}: {t[0]} pairs  main plan {pct(t[1], n)}  chosen by side {pct(t[2], n)}  "
                  f"best plan {pct(t[3], n)}  pairs with a better plan {t[4]}")
            all_ = [x + y for x, y in zip(all_, t)]
        n = all_[0] * nmax
        print(f"  total {side:4s}: {all_[0]} pairs  main plan {pct(all_[1], n)}  chosen by side {pct(all_[2], n)}  "
              f"best plan {pct(all_[3], n)}  pairs with a better plan {all_[4]}")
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
    """Measure the successes by the player's side ("chars_side"), write them to the library, and build the dodge table and
    the player path for plans the agent may choose by side, if missing"""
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
                print(f"character {ch}: measured {sum(1 for r in res if r[0] == CHAR_ALIAS.get(ch, ch))} plans ({time.time() - t0:.0f} s)", flush=True)
    print(f"{len(res)} pairs, {runs} runs ({time.time() - t0:.0f} s)")
    for c, key, i, note, r, rs in res:
        e = lib["plans"][key][i]
        assert e.get("note", "")[:60] == note
        if r is not None:
            e.setdefault("chars_side", {})[str(c)] = r
        if rs is not None:
            e.setdefault("chars_side_slow", {})[str(c)] = rs
    lib["side_starts"] = [list(x) for x in PP.PerfectPlayer.SIDE_STARTS]
    lib["side_slow_timer"] = SLOW_TIMER
    # plans the agent chooses by side (per character and side)
    pp = PP.PerfectPlayer(lib, log=lambda *x: None)
    picks = {}
    gain = {"same": [0, 0, 0], "opp": [0, 0, 0]}      # [formations chosen again, successes of main plans, of chosen plans]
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
        print(f"{side}: {n} (character, formation) pairs chosen again; successes from that side {s0} -> {s1} (of {3 * n})")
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
    print(f"-> {a.lib}（backup: {bak}）")
    # dodge tables (built if missing) and player paths (built if missing) of the plans chosen by side
    import tss_dodge as DG
    from tss_plan_paths import PlanPaths, OUT_PATH as PATHS_PATH
    prof = json.load(open(a.dodge, encoding="utf-8")) if os.path.exists(a.dodge) else {}
    paths = PlanPaths(PATHS_PATH)
    need_path = sorted({key for key, e, c in picks.values() if paths.get(key, e, lib["plans"][key]) is None})
    todo = [(key, e, c) for key, e, c in picks.values() if not _has_dodge(prof, key, e)]
    print(f"building {len(todo)} dodge tables (of the {len(picks)} plans chosen by side, those without one)", flush=True)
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
        print(f"rebuilding player paths for {len(need_path)} keys...", flush=True)
        cmd = [sys.executable, os.path.join(HERE, "tss_plan_paths.py"), "build", "--rom", a.rom, "--keys", ",".join(need_path),
               "--redo", "--lib", a.lib, "--bios", bios]
        subprocess.run(cmd, check=False)


def waits_task(args):
    """One pair of a character and keys. In WAIT_FORMS formations, look for a position to wait at instead for the plan the agent
    uses (as a normal formation) (Checker.wait_search). Returns (ch, [(key, plan index, first 60 characters of the note,
    result of wait_search), ...], number of runs)"""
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
    """In WAIT_FORMS formations, look for positions to wait at instead ("waits") for the plans the agent uses and write them to
    the library. The agent (PerfectPlayer.wait_pos) waits there before a normal formation (not with even health, not in fever,
    no orb). For pairs where control by hit frames was taken ("path"), it waits at the plan's waiting position and moves with
    that control (tss_perfect.PathController)"""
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
                print(f"character {ch}: checked {sum(1 for r in res if r[0] == c_)} plans ({time.time() - t0:.0f} s)", flush=True)
    print(f"{len(res)} pairs, {runs} runs ({time.time() - t0:.0f} s)")
    tot = [0, 0, 0, 0]       # normal and right after contact at the waiting position, then at the chosen position (or the waiting position)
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
    print(f"pairs with another waiting position or control {found}/{len(res)} (control by hit frames: {paths}). "
          f"Successes from 6 shifted starts (out of {n6}): "
          f"normal {tot[0]} -> {tot[2]}, right after contact {tot[1]} -> {tot[3]}")
    lib["wait_forms"] = list(WAIT_FORMS)
    if a.dry_run:
        return
    os.makedirs(BACKUP_DIR, exist_ok=True)
    stamp = datetime.datetime.now().strftime("%Y%m%d_%H%M%S")
    bak = os.path.join(BACKUP_DIR, f"tss_perfect_lib_{stamp}.json")
    shutil.copyfile(a.lib, bak)
    with open(a.lib, "w", encoding="utf-8") as f:
        json.dump(lib, f, ensure_ascii=False)
    print(f"-> {a.lib} (backup: {bak})")


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--lib", default=LIB_PATH, help="plan library (default perfect/tss_perfect_lib.json)")
    sub = ap.add_subparsers(dest="cmd", required=True)
    s = sub.add_parser("search", help="search for plans faster than the current ones")
    s.add_argument("--rom", required=True, help="twinspri.zip")
    s.add_argument("--bios", default=None, help="neogeo.zip")
    s.add_argument("--chars", default="3", help="character numbers (comma separated; default 3)")
    s.add_argument("--keys", default=None, help="keys of the formations to check (comma separated; all in the library if omitted)")
    s.add_argument("--from", dest="from_file", default=None, help="file listing \"character key\" lines")
    s.add_argument("--speeds", default=None, help="range of speeds to check (e.g. 9-14)")
    s.add_argument("--method", default="all",
                   help="all (default: other plans, mirrored plans, human records, simulator), quick (no simulator), "
                        "or a combination of lib,human,sim")
    s.add_argument("--records", nargs="*", default=None, help="human play records (*.tssrec; 1P or 2P side)")
    s.add_argument("--max-refs", type=int, default=4, help="maximum number of human records used per formation")
    s.add_argument("--windows", type=int, default=SIM_WINDOWS, help="detonation candidates tried per waiting position in the simulator search")
    s.add_argument("--wide", action="store_true", help="use 7 waiting positions instead of 3 in the simulator search (slower)")
    s.add_argument("--min-gain", type=int, default=MIN_GAIN, help=f"take only plans at least this much earlier (frames; default {MIN_GAIN})")
    s.add_argument("--dmg-tol", type=int, default=DMG_TOL,
                   help=f"do not take plans whose successes started right after contact (6 starts) are more than this below the current plan's (default {DMG_TOL})")
    s.add_argument("--refine", type=int, default=REFINE_CANDS,
                   help=f"fast candidates slightly short on robustness to try fixing by shifting shots (per formation; 0: none; default {REFINE_CANDS})")
    s.add_argument("--order", choices=("slow", "lib"), default="slow", help="slow: formations whose current plan is slow first (default)")
    s.add_argument("--limit", type=int, default=0, help="maximum number of pairs to check")
    s.add_argument("--hours", type=float, default=0, help="stop starting new pairs after this many hours")
    s.add_argument("--jobs", type=int, default=1, help="parallel jobs (about the number of CPU cores - 1)")
    s.add_argument("--side", choices=("same", "opp", "both"), default=None,
                   help="instead of faster plans, search for plans that succeed more often than the current one when the player starts on that side (same: the same side as the formation's direction, opp: the opposite side, both). Merged plans are added as plans chosen by side (the main plans do not change)")
    s.add_argument("--side-slack", type=int, default=30,
                   help="--side: accept plans up to this many frames slower than the main plan (default 30)")
    s.add_argument("-o", "--out", default=None, help="result file (default faster_<date>_<time>.json; continued if it exists)")
    w = sub.add_parser("show", help="list the results")
    w.add_argument("file")
    m = sub.add_parser("merge", help="check the results again and merge them into the library")
    m.add_argument("file")
    m.add_argument("--rom", required=True)
    m.add_argument("--bios", default=None)
    m.add_argument("--chars", default=None, help="merge only the plans for these characters")
    m.add_argument("--min-gain", type=int, default=MIN_GAIN)
    m.add_argument("--dmg-tol", type=int, default=DMG_TOL, help="do not take plans whose successes started right after contact are more than this below the current plan's")
    m.add_argument("--dry-run", action="store_true", help="only check; do not change the library")
    m.add_argument("--orb-keep", action="store_true",
                   help="also take plans that fall short of the current plan only in orb formations (K); the current plan is used for that K (put in orb_plans)")
    m.add_argument("--no-paths", action="store_true", help="do not rebuild the player paths")
    m.add_argument("--no-dodge", action="store_true", help="do not build the dodge tables")
    m.add_argument("--dodge", default=DODGE_PATH)
    m.add_argument("--force", action="store_true", help="continue even if the ROM differs")
    n = sub.add_parser("nominal", help="do not use plans that fail from the unshifted start for that character")
    n.add_argument("--rom", required=True)
    n.add_argument("--bios", default=None)
    n.add_argument("--chars", default=None, help="character numbers (comma separated; default 1-12; 0 uses 10's results)")
    n.add_argument("--keys", default=None, help="formation keys to check (comma separated; all if omitted)")
    n.add_argument("--jobs", type=int, default=1)
    n.add_argument("--dry-run", action="store_true", help="only check; do not change the library")
    sd = sub.add_parser("sides", help="measure the successes by the player's side (chars_side) and write them to the library")
    sd.add_argument("--rom", required=True)
    sd.add_argument("--bios", default=None)
    sd.add_argument("--chars", default=None, help="character numbers (comma-separated; default 1-12; 0 uses the results of 10)")
    sd.add_argument("--keys", default=None, help="keys of the formations (comma-separated; all if omitted)")
    sd.add_argument("--jobs", type=int, default=1)
    sd.add_argument("--what", choices=("both", "normal", "slow"), default="both", help='"normal": normal player (chars_side), "slow": player right after contact (chars_side_slow), "both": both')
    sd.add_argument("--dodge", default=DODGE_PATH)
    sd.add_argument("--dry-run", action="store_true", help="measure only; do not change the library")
    wt = sub.add_parser("waits", help="in formations whose zako do not change with the player's position, look for waiting positions that succeed more often right after contact (waits) and write them")
    wt.add_argument("--rom", required=True)
    wt.add_argument("--bios", default=None)
    wt.add_argument("--chars", default=None, help="character numbers (comma-separated; default 1-12; 0 uses the results of 10)")
    wt.add_argument("--keys", default=None, help="keys of the formations (comma-separated; all WAIT_FORMS if omitted)")
    wt.add_argument("--jobs", type=int, default=1)
    wt.add_argument("--min-gain", type=int, default=2, help="take only positions whose successes right after contact (6 starts) are at least this much more than the waiting position's (default 2)")
    wt.add_argument("--no-path", action="store_true",
                    help="do not compare control by hit frames (PathController); choose waiting positions only (as in the first version of 2026-12-16)")
    wt.add_argument("--dry-run", action="store_true", help="check only; do not change the library")
    a = ap.parse_args()
    {"search": cmd_search, "show": cmd_show, "merge": cmd_merge, "nominal": cmd_nominal, "sides": cmd_sides,
     "waits": cmd_waits}[a.cmd](a)


if __name__ == "__main__":
    main()
