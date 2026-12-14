#!/usr/bin/env python3
"""
Twinkle Star Sprites  send extra attacks with a level-2 charged shot, timed to the opponent's formation (2026-12-14)

When the opponent (1P) is about to get a formation whose perfect takes long or has a high contact risk ("targets" in
perfect/charge_ex.json; now formation 12 and the bubble formations 32-39), keep A pressed to charge, release it at level 2,
and send extra attacks.

Aim (formation 12):
  The first 4 zako stop once at the bottom of the screen, then start moving again toward the opponent's player. At the frame
  the 4th of them starts moving again ("aim"; per speed; the frame the zako appear = 0), the extra attack should reach the
  position where the opponent's player is at that frame in the perfect plan ("where"; per speed, direction and opponent's
  character). If that is not possible, reaching it before the 4th zako, moving again, disappears (the 2nd value in "where") is
  enough (as early as possible in between).
  The plan positions are taken from the player path (tss_plan_paths.json) of the first plan the library (tss_perfect_lib.json)
  uses for the opponent's character. The frame the 4th zako disappears was measured in the simulator with the opponent's
  player at that position.

Aim (bubble formations 32-35; 36-39 are the same scripts):
  The plans assume taking the star coin that comes with the formation. With the frame the formation appears = 0, the coin
  turns to the star face at 40 and is released at 49 (it cannot be taken while carried; the same for every speed, script and
  direction). So the extra attack should reach the position where the opponent's player is in the perfect plan at frame 49,
  the first frame the opponent can take it. If that is not possible, reaching it by 79 (the star face ends) is enough.
  These formations come after a warning, so decide at the warning start (the frame $C50A becomes 3; $C509, $C50B and $C50C
  already hold the next formation) ("cue": "warning"). The start is expected "predict" (121) frames of "warning_to_start"
  after the warning start (121-154 in the records; unchanged with own extra attack on the opponent's field), and the release
  and charge start times are set from it. Characters whose attack takes longer than 49 frames to reach release before the
  start. When releasing after the expected start, wait to see the real start and redo the time. If charging cannot start in
  time (characters/positions with long charge + reach), do not send.
  There is also a way to start charging before the warning ("enabled" of "pre_warning"; false by default, not used): when
  the warning counter is 0 (a warning usually comes once the field is cleared), characters that cannot be in time from the
  warning start begin charging with the warning start estimated from the zako left. Only about 1/3 of the warnings bring a
  bubble formation, which cannot be told beforehand, so otherwise the shot is released at level 2 right away.

No simulator look-ahead (one takes several to over ten ms, too long together with the other processing). Instead, decide
by reading a little RAM every frame:
  1. The opponent's next formation: the game keeps the group order ($C530-; the next position $C508), the script order per
     group ($C560-, 4 each) and the number used per group ($C550-) in RAM. Read during the opponent's formation ($C50A 0 or
     1), they give the next normal formation (in the records, script and direction were always right when no warning came).
     The direction alternates per formation; the speed is $C212 + $C228 (+3 in a fever, up to 20). When the warning counter
     ($C250) is 0, a warning may come, so decide at the warning start (if no warning comes, decide when it starts).
  2. When the next formation starts: after the opponent's formation has finished spawning ($C50A = 1), estimate from the
     number n of zako left on the opponent's field ("start_after_n"; 10%, 50%, 90% in the records).
  3. When to start charging: so that the aimed frame falls in the time the shot can be released at level 2 (with a full gauge
     max $3000, HOLD_FULL frames of the 64 frames from level 2 to level 3; otherwise level 2 can be held up to HOLD_EXTRA
     frames). With n left, start charging when the 90% value of the time to the start is at most "frames to level 2 + frames
     level 2 can be held + frames to reach - aim" (starting earlier tends to release before the formation starts).
  4. When the opponent's formation really starts (the frame the direction $C50C has changed and $C50A is neither 2 nor 3;
     with a warning, the direction changes at the warning start), redo
     the release time: release = start + aim - frames to reach + adjust. If that has passed, release as soon as level 2 is
     reached. If not charging (e.g. after a warning), start charging now if the attack can still reach before the 4th zako
     disappears.
  5. Frames to reach: "land" in "chars" (per own character and the opponent's player position; values at base speed
     L = 8, 14, 20, linearly interpolated between). Frames to charge to level 2 come from "rate" (the P ROM table value).
     For Yan, Griffon and de Kesbey ("reach": "y"), whether the attack reached the aimed position is judged by Y (the
     height in the field) only (their extra attacks move far sideways by random numbers; land was measured that way too).

While charging:
  - Perfect plans are not used (a running plan is stopped, and no plan starts for own formations that start meanwhile; no
    new plan starts when charging is likely to start within PLAN_GUARD frames).
  - Movement comes from the normal movement (Agent.decide, which dodges danger); only A is kept pressed.
  - At the release time, A is released for RELEASE_FRAMES frames. If level 3 is near, release before the time.
  - If the charge is lost (the gauge drops, e.g. stun), stop. If the formation that started is not the aimed one, release as
    soon as level 2 is reached (if a warning starts while charging for formation 12 and a bubble formation comes, release
    for the bubble formation).

After a release, the time the extra attack reaches the aimed position (the player position in the plan; its height for
characters with "reach": "y") is watched, and the difference from the aimed frame is logged ("[charge] ... reached the plan position"; the time it comes near the opponent's
player is logged too, for reference. The list of differences is also in "[agent] charge attacks:" at the end of the match).

Usage: tss_p2_agent.py uses it by default (off with --no-charge-ex; another settings file with --charge-config).
"""
import json
import math
import os
import struct
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
CONFIG_PATH = os.path.join(HERE, "perfect", "charge_ex.json")

FIRE = 16
# RAM (offset from $100000). Self = 2P (when playing the 1P side, the RAM after tss_side swaps it)
GAUGE, GAUGE_MAX = 0xD088, 0xD08A      # charge gauge / its max ($1000 per level)
MY_CHAR, MY_L = 0xD007, 0xD212         # own character / base speed L
MY_STATE = 0x5940                      # player state (5 knocked back, 6 stunned)
OPP_CHAR = 0xC007                      # opponent's character
# opponent's script state (0 = spawning, 1 = finished spawning, 2 = next chosen, 3 = warning), number, speed, direction
OPP_STATE, OPP_SCRIPT, OPP_SPEED, OPP_DIR = 0xC50A, 0xC509, 0xC50B, 0xC50C
# next position in the group order, the group order, number used per group, script order per group
OPP_GRP_POS, OPP_GRP_LIST, OPP_GRP_USED, OPP_GRP_PERM = 0xC508, 0xC530, 0xC550, 0xC560
OPP_WARN = 0xC250                      # counter to the warning (a warning when it would go below 0)
OPP_L, OPP_LADD, OPP_FEVER = 0xC212, 0xC228, 0xC251   # next formation speed = $C212 + $C228 (+3 in a fever, up to 20)
OPP_P1 = 0x2500                        # opponent's player (Y, X; $1025xx)
WARN_STATE = 3                         # $C50A = 3: warning ($C509, $C50B and $C50C already hold the next formation)
STEP_RATE = 0x40                       # gauge increase per frame above level 1 (same for all characters)
LEVEL = 0x1000
CHAR_ALIAS = {0: 10}                   # for the opponent's character 0, use the plan positions of 10


def _u16(m, a):
    return struct.unpack(">H", bytes(m[a:a + 2]))[0]


def opp_next(ram):
    """The opponent's next normal formation (script, direction, speed, warning counter). Read during the opponent's formation ($C50A 0 or 1). None if unreadable"""
    i = ram[OPP_GRP_POS]
    if i >= 8:
        return None
    g = ram[OPP_GRP_LIST + i]
    if g >= 8:
        return None
    k = ram[OPP_GRP_USED + g]
    if k >= 4:
        return None
    sp = min(ram[OPP_L] + ram[OPP_LADD] + (3 if ram[OPP_FEVER] else 0), 20)
    return ram[OPP_GRP_PERM + 4 * g + k], 1 - ram[OPP_DIR], sp, ram[OPP_WARN]


def opp_zako(ram):
    """Number of zako on the opponent's field"""
    return sum(1 for i in range(30) if ram[i * 0x100 + 0x28] and ram[i * 0x100 + 0x7B] in (1, 2, 3))


class ChargeEX:
    START_PAD = 2         # reach level 2 this many frames before the release time
    HOLD_FULL = 60        # with a full gauge max, frames the shot can be released after reaching level 2 (level 3 after 64 frames)
    HOLD_EXTRA = 120      # with the max not full, the most frames to wait at level 2 (no normal shots while charging)
    END_MARGIN = 4        # reach at least this many frames before the 4th zako disappears
    WAIT_OVER = 90        # release if the opponent's formation has not started this many frames after the level-2 wait
    RELEASE_FRAMES = 2    # frames A is kept released when releasing
    NEAR_LEVEL3 = 3 * STEP_RATE   # with a full max, release before the time when the gauge gets this close to $3000
    COOLDOWN = 30         # after a release, wait this long before planning again
    PLAN_GUARD = 120      # do not start a perfect plan for own formations when charging is likely to start within this (it would be stopped midway)

    def __init__(self, path=CONFIG_PATH, log=None):
        self.path = path
        self.log = log or (lambda m: print(m, file=sys.stderr, flush=True))
        self.cfg = json.load(open(path, encoding="utf-8"))
        self.targets = {int(k): v for k, v in self.cfg.get("targets", {}).items()}
        self.chars = {int(k): v for k, v in self.cfg.get("chars", {}).items()}
        self.level = int(self.cfg.get("level", 2))
        self.start_n = {int(k): v for k, v in self.cfg.get("start_after_n", {}).items() if not k.startswith("_")}
        self.warn_start = int(self.cfg.get("warning_to_start", {}).get("predict", 121))
        # start charging before the warning ("pre_warning"; not used by default)
        self.pre_warn = bool(self.cfg.get("pre_warning", {}).get("enabled", False))
        self.warn_scripts = sorted(k for k, v in self.targets.items()
                                   if self.targets.get(int(v.get("same_as", k)), {}).get("cue") == "warning"
                                   and "same_as" not in v)
        self.state = "idle"       # idle / planned (waiting to start charging) / hold / release
        self.plan = None          # dict: script, speed, dir, pos, aim, end, land, adjust, cf, f0 (start; None until seen), release, start
        self.cool_until = 0
        self.prev_gauge = 0
        self.rel_left = 0
        self.stats = {"planned": 0, "fired": 0, "late": 0, "skipped_late": 0, "broken": 0, "early_l3": 0, "timeout": 0,
                      "not_target": 0, "pre_warning": 0}
        self.errors = 0
        self.now = 0
        self.prev_dir = None      # opponent's direction (a change means the next formation was chosen)
        self.pending = False      # waiting for $C50A to leave 2 and 3 after the opponent's direction changed
        self.prev_ost = None      # the opponent's $C50A (to see the warning start)
        self.warn_skip = None     # the script decided at the warning start not to send to (too late; not reconsidered when it starts)
        self.cur = None           # opponent's current formation: (start frame, script, speed, direction)
        self.watch = None         # after a release, watch the landing
        self.land_log = []        # time the attack reached the aimed position minus the aimed frame (frames; positive = late; None if it did not reach)
        self.in_window = 0        # of those, how many were between the aimed frame and the 4th zako's disappearance
        self.near_log = []        # time the attack came near the opponent's player minus the aimed frame (for reference)
        self.note_key = None      # do not log the same thing again and again

    # ---- values per character -------------------------------------------------------------
    def _char(self, ch):
        c = self.chars.get(ch)
        if c is not None and "same_as" in c:
            base = self.chars.get(int(c["same_as"]), {})
            c = dict(base, **{k: v for k, v in c.items() if k != "same_as"})
            c["land"] = base.get("land")
        return c

    def charge_frames(self, ch: int) -> int:
        """Frames from the press (the frame the shot comes out and the gauge becomes 0) until level self.level"""
        rate = int((self._char(ch) or {}).get("rate", STEP_RATE)) or STEP_RATE
        return 1 + math.ceil(LEVEL / rate) + (LEVEL // STEP_RATE) * (self.level - 1)

    def land(self, ch: int, L: int, pos: str):
        """Frames from release until the attack reaches the opponent's player position pos ("X,Y") (interpolated by L), and the adjustment (adjust). (None, 0) if unknown"""
        c = self._char(ch)
        if c is None or not c.get("land") or c["land"].get(pos) is None:
            return None, 0
        pts = [(l, v) for l, v in zip(self.cfg.get("land_L", [8, 14, 20]), c["land"][pos]) if v is not None]
        if not pts:
            return None, 0
        if L <= pts[0][0]:
            v = pts[0][1]
        elif L >= pts[-1][0]:
            v = pts[-1][1]
        else:
            v = pts[-1][1]
            for (l0, v0), (l1, v1) in zip(pts, pts[1:]):
                if l0 <= L <= l1:
                    v = v0 + (v1 - v0) * (L - l0) / (l1 - l0)
                    break
        return int(round(v)), int(c.get("adjust", 0))

    def y_only(self, ch: int) -> bool:
        """Characters whose arrival at the aimed position is judged by Y (the height in the field) only ("reach": "y")"""
        return (self._char(ch) or {}).get("reach") == "y"

    def target(self, sc, sp, d, opp_ch, ch, L):
        """The aim: dict(aim, end, pos, land, adjust). None if not configured"""
        t = self.targets.get(sc)
        if t is None:
            return None
        base = self.targets.get(int(t["same_as"]), {}) if "same_as" in t else t
        aim = base.get("aim", {}).get(str(sp))
        oc, key = str(CHAR_ALIAS.get(opp_ch, opp_ch)), f"{sp}/{d}"
        w = t.get("where", {}).get(key, {}).get(oc) or base.get("where", {}).get(key, {}).get(oc)
        if aim is None or w is None:
            return None
        land, adj = self.land(ch, L, w[2] if len(w) > 2 else w[0])    # 3rd: the position the reach was measured at (a nearby one)
        if land is None:
            return None
        return {"aim": int(aim), "end": int(w[1]), "pos": w[0], "land": land, "adjust": adj,
                "cue": base.get("cue", "zako")}

    def hold_max(self, gmax):
        """Frames the shot can be released after reaching level 2"""
        return self.HOLD_FULL if gmax >= (self.level + 1) * LEVEL else self.HOLD_EXTRA

    def start_after(self, n):
        """Frames from n zako left until the next formation starts [10%, 50%, 90%]. None if more than the table has"""
        return self.start_n.get(n)

    # ---- every frame ---------------------------------------------------------------------------
    def busy(self) -> bool:
        """Charging, releasing, or about to start charging (do not start perfect plans for own formations)"""
        if self.state in ("hold", "release"):
            return True
        p = self.plan
        if self.state != "planned" or p is None:
            return False
        if p.get("start") is not None:
            return p["start"] - self.now <= self.PLAN_GUARD
        q = p.get("eta")
        return q is not None and q[1] - p["lead_hi"] <= self.PLAN_GUARD

    def update(self, st, agent, perfect=None):
        """Call on every decided frame, before the perfect plan and the normal movement. Sets agent.charge_fire
        (None: as usual / "hold": keep A pressed / "release": release A)"""
        ram = st.ram
        agent.charge_fire = None
        if ram is None:
            return
        now = st.ticks if getattr(st, "ticks", None) is not None else st.frame
        self.now = now
        in_round = ram[0x5928] != 0 and ram[0x2528] != 0 and ram[0x597A] == 1
        gauge, gmax = _u16(ram, GAUGE), _u16(ram, GAUGE_MAX)
        ch = ram[MY_CHAR]
        if not in_round:
            if self.state != "idle":
                self.log(f"[charge] round over: stop ({self.state})")
            self.state, self.plan, self.prev_dir, self.pending, self.cur, self.watch = "idle", None, None, False, None, None
            self.prev_ost = self.warn_skip = None
            return
        # the opponent's formation start: the frame the direction has changed (next chosen; with a warning, it changes at the warning start) and $C50A is neither 2 nor 3
        ost, odir = ram[OPP_STATE], ram[OPP_DIR]
        warned = ost == WARN_STATE and self.prev_ost is not None and self.prev_ost != WARN_STATE
        self.prev_ost = ost
        if self.prev_dir is not None and odir != self.prev_dir:
            self.pending = True
        self.prev_dir = odir
        started = False
        if self.pending and ost not in (2, WARN_STATE):
            self.pending = False
            started = True
            self.cur = (now, ram[OPP_SCRIPT], ram[OPP_SPEED], odir)
        if self.watch is not None:
            self._watch_landing(st, now)

        if self.state == "release":
            agent.charge_fire = "release"
            self.rel_left -= 1
            if self.rel_left <= 0:
                self.state, self.plan = "idle", None
                self.cool_until = now + self.COOLDOWN
            return

        if warned:
            self._on_warning(st, now, ch, gmax)
        if started:
            if self.plan is not None:
                self._on_start(st, now, ch, gmax)
            elif self.state == "idle" and now >= self.cool_until and (self.watch is None or self.watch["f0"] is not None):
                self._react(st, now, ch, gmax)          # do not charge again if a shot was released before the start (watch f0 is None)

        if self.state == "hold":
            self._hold(st, agent, now, gauge, gmax)
            return

        if now < self.cool_until or self._char(ch) is None or gmax < self.level * LEVEL or ram[MY_STATE] in (5, 6):
            if self.state == "planned" and gmax < self.level * LEVEL:
                self.state, self.plan = "idle", None
            return
        if self.state == "idle" and ost in (0, 1) and not started:
            self._arm(st, ch, gmax)
        p = self.plan
        if self.state != "planned" or p is None:
            return
        if p.get("start") is None:
            # the start is not seen yet: decide whether to start charging from the zako left on the opponent's field
            if ost != 1:
                p["eta"] = None
                return
            n = opp_zako(ram)
            q = self.start_after(n)
            if q is not None and p.get("pre_warning"):
                # a warning comes next: subtract the time since 0 zako were left, add the time from the warning to the start
                if n == 0:
                    el = now - p.setdefault("clear_at", now)
                else:
                    p.pop("clear_at", None)
                    el = 0
                q = [max(0, v - el) + self.warn_start for v in q]
            p["eta"] = q
            if q is None or q[2] > p["lead_hi"]:
                return
            p["n"] = n
        else:
            if now < p["start"]:
                return
            if now + p["cf"] + p["land"] > (p["f0"] if p.get("f0") is not None else p["f0_pred"]) + p["end"] - self.END_MARGIN:
                self.stats["skipped_late"] += 1
                self.log(f"[charge] f{st.frame}: could not start charging in time for the opponent's formation "
                         f"{p['script']}: skip")
                self.state, self.plan = "idle", None
                return
        if getattr(agent, "boss_mode", False):
            return                               # do not charge while shooting own boss (wait)
        self._begin(st, agent, perfect, now, gauge, gmax)

    # ---- deciding ----------------------------------------------------------------------------
    def _arm(self, st, ch, gmax):
        """During the opponent's formation: if its next formation is a target, set the condition to start charging (the start is not known yet)"""
        ram = st.ram
        nx = opp_next(ram)
        if nx is None:
            return
        sc, d, sp, warn = nx
        if warn == 0 and self.pre_warn:
            self._arm_pre_warning(st, ch, gmax, d, sp)
            if self.plan is not None:
                return
        if sc not in self.targets:
            return
        if warn == 0:
            key = ("warn", self.cur[0] if self.cur else None)
            if self.note_key != key:
                self.note_key = key
                self.log(f"[charge] f{st.frame}: the opponent's next formation is {sc} unless a warning comes "
                         f"(counter 0): decide when it starts")
            return
        tg = self.target(sc, sp, d, ram[OPP_CHAR], ch, ram[MY_L])
        if tg is None:
            return
        cf = self.charge_frames(ch)
        # range of frames from the charge start to the opponent's formation start: too short and the attack cannot reach before the 4th zako disappears, too long and the shot is released before the start
        lead_lo = cf + 1 + tg["land"] - (tg["end"] - self.END_MARGIN)
        lead_hi = cf + self.hold_max(gmax) + tg["land"] - tg["aim"] - tg["adjust"]
        self.plan = dict(tg, script=sc, speed=sp, dir=d, f0=None, start=None, release=None, lead_lo=lead_lo,
                         lead_hi=lead_hi, eta=None, cf=cf)
        self.state = "planned"
        self.stats["planned"] += 1
        self.log(f"[charge] f{st.frame}: the opponent's next formation is {sc}/{d} (speed {sp}): aim to reach "
                 f"({tg['pos']}) at +{tg['aim']} into it (by +{tg['end'] - self.END_MARGIN} at the latest; "
                 f"land {tg['land']}, adjust {tg['adjust']:+d}, charge {cf}); start charging "
                 f"{lead_lo}..{lead_hi} frames before it starts")

    def _arm_pre_warning(self, st, ch, gmax, d, sp):
        """The warning counter is 0 (a warning usually comes once the field is cleared): if charging from the warning start
        cannot be in time for a bubble formation, set the condition to start charging before the warning (only when
        "enabled" of "pre_warning" is true). The script is not known yet (only about 1/3 of the warnings bring a bubble
        formation), so the median frames to reach over the bubble formations 32-35 is used. When the warning starts, the
        release time is redone for its script (if it is not a bubble formation, release as soon as level 2 is reached)"""
        ram = st.ram
        tgs = [t for t in (self.target(s, sp, d, ram[OPP_CHAR], ch, ram[MY_L]) for s in self.warn_scripts) if t is not None]
        if not tgs:
            return
        tg = sorted(tgs, key=lambda t: t["land"])[len(tgs) // 2]
        cf = self.charge_frames(ch)
        if cf + self.START_PAD + tg["land"] - tg["aim"] - tg["adjust"] <= self.warn_start:
            return                               # charging from the warning start is in time
        lead_lo = cf + 1 + tg["land"] - (tg["end"] - self.END_MARGIN)
        lead_hi = cf + self.hold_max(gmax) + tg["land"] - tg["aim"] - tg["adjust"]
        self.plan = dict(tg, script="bubble", speed=sp, dir=d, f0=None, start=None, release=None, lead_lo=lead_lo,
                         lead_hi=lead_hi, eta=None, cf=cf, pre_warning=True)
        self.state = "planned"
        self.stats["planned"] += 1
        self.log(f"[charge] f{st.frame}: the opponent's warning counter is 0: if a warning brings a bubble formation "
                 f"(direction {d}, speed {sp}), aim to reach about ({tg['pos']}) at +{tg['aim']} into it (land {tg['land']}, "
                 f"charge {cf}); start charging {lead_lo}..{lead_hi} frames before it starts (it starts about "
                 f"{self.warn_start} frames after the warning)")

    def _on_warning(self, st, now, ch, gmax):
        """The opponent's warning started: if the next formation ($C509) is a target decided at a warning ("cue": "warning";
        the bubble formations), set the release and charge start times expecting the start at the warning start + predict of
        warning_to_start"""
        ram = st.ram
        sc, sp, d = ram[OPP_SCRIPT], ram[OPP_SPEED], ram[OPP_DIR]
        if self.state not in ("idle", "planned", "hold") or self._char(ch) is None or gmax < self.level * LEVEL:
            return
        tg = self.target(sc, sp, d, ram[OPP_CHAR], ch, ram[MY_L])
        if tg is None or tg["cue"] != "warning":
            p = self.plan
            if self.state == "hold" and p.get("pre_warning") and p.get("release") is None:
                # charged before the warning, but it is not a bubble formation: release as soon as level 2 is reached
                self.stats["not_target"] += 1
                self.log(f"[charge] f{st.frame}: the opponent's warning brings formation {sc}, not a bubble formation: "
                         f"release at level {self.level}")
                p.update(release=now, script=sc, aim=None)
            return
        f0p = now + self.warn_start
        release = f0p + tg["aim"] - tg["land"] + tg["adjust"]
        cf = self.charge_frames(ch)
        if self.state == "hold":
            # was charging for another formation: release level 2 for this formation
            p = self.plan
            p.update(tg, script=sc, speed=sp, dir=d, f0=None, f0_pred=f0p, release=release)
            self.log(f"[charge] f{st.frame}: the opponent's warning started: its next formation is {sc}/{d} (speed {sp}), "
                     f"likely starting at +{self.warn_start}: release the charge at +{max(release, p['began'] + cf) - now} "
                     f"(aim +{tg['aim']}, ({tg['pos']}), land {tg['land']})")
            return
        start = release - cf - self.START_PAD
        if max(now, start) + cf + tg["land"] > f0p + tg["end"] - self.END_MARGIN:
            self.stats["skipped_late"] += 1
            self.log(f"[charge] f{st.frame}: the opponent's warning started: its next formation is {sc}/{d} (speed {sp}): "
                     f"too late to charge (the attack would reach at +{now + cf + tg['land'] - f0p} if it starts at "
                     f"+{self.warn_start}, the window ends at +{tg['end'] - self.END_MARGIN}): skip")
            self.state, self.plan = "idle", None
            self.warn_skip = sc
            return
        self.plan = dict(tg, script=sc, speed=sp, dir=d, f0=None, f0_pred=f0p, start=max(now, start), release=release,
                         lead_lo=None, lead_hi=None, eta=None, cf=cf)
        self.state = "planned"
        self.stats["planned"] += 1
        self.log(f"[charge] f{st.frame}: the opponent's warning started: its next formation is {sc}/{d} (speed {sp}), "
                 f"likely starting at +{self.warn_start}: aim to reach ({tg['pos']}) at +{tg['aim']} into it (by "
                 f"+{tg['end'] - self.END_MARGIN} at the latest; land {tg['land']}, adjust {tg['adjust']:+d}, charge {cf}); "
                 f"start charging at +{max(now, start) - now}, release at +{max(release, max(now, start) + cf) - now}")

    def _react(self, st, now, ch, gmax):
        """A target formation started without preparation (e.g. after a warning): charge now if it can still be in time"""
        ram = st.ram
        f0, sc, sp, d = self.cur
        skip, self.warn_skip = self.warn_skip, None
        if sc == skip:
            return
        if sc not in self.targets or self._char(ch) is None or gmax < self.level * LEVEL or ram[MY_STATE] in (5, 6):
            return
        tg = self.target(sc, sp, d, ram[OPP_CHAR], ch, ram[MY_L])
        if tg is None:
            return
        self.plan = dict(tg, script=sc, speed=sp, dir=d, f0=None, start=None, release=None, lead_lo=None,
                         lead_hi=None, eta=None, cf=self.charge_frames(ch))
        self.state = "planned"
        self.stats["planned"] += 1
        self._on_start(st, now, ch, gmax)

    def _on_start(self, st, now, ch, gmax):
        """The opponent's formation started: decide the release time"""
        p = self.plan
        f0, sc, sp, d = self.cur
        if sc != p["script"]:
            if self.state == "hold":
                self.stats["not_target"] += 1
                self.log(f"[charge] f{st.frame}: the opponent's formation is {sc}, not {p['script']}: "
                         f"release at level {self.level}")
                p.update(f0=f0, release=now, script=sc, aim=None)
            else:
                self.state, self.plan = "idle", None
                self._react(st, now, ch, gmax)
            return
        if sp != p["speed"] or d != p["dir"]:
            tg = self.target(sc, sp, d, st.ram[OPP_CHAR], ch, st.ram[MY_L])
            if tg is not None:
                p.update(tg, speed=sp, dir=d)
        release = f0 + p["aim"] - p["land"] + p["adjust"]
        p.update(f0=f0, release=release)
        if self.state == "hold":
            lv2 = p["began"] + p["cf"]
            self.log(f"[charge] f{st.frame}: the opponent's formation {sc}/{d} (speed {sp}) started "
                     f"{now - p['began']} frames after charging began: release at +{max(release, lv2) - now}"
                     + (f" ({lv2 - release} frames late)" if lv2 > release else ""))
            return
        if now + p["cf"] + p["land"] > f0 + p["end"] - self.END_MARGIN:
            self.stats["skipped_late"] += 1
            self.log(f"[charge] f{st.frame}: the opponent's formation {sc}/{d} (speed {sp}) started: too late to charge "
                     f"(the attack would reach at +{now + p['cf'] + p['land'] - f0}, the window ends at "
                     f"+{p['end'] - self.END_MARGIN}): skip")
            self.state, self.plan = "idle", None
            return
        p["start"] = max(now, release - p["cf"] - self.START_PAD)
        self.log(f"[charge] f{st.frame}: the opponent's formation {sc}/{d} (speed {sp}) started: start charging at "
                 f"+{p['start'] - now}, release at +{max(release, now + p['cf']) - now} (aim +{p['aim']}, "
                 f"({p['pos']}), land {p['land']})")

    def _begin(self, st, agent, perfect, now, gauge, gmax):
        """Start charging"""
        p = self.plan
        self.state = "hold"
        p["began"] = now
        self.prev_gauge = gauge
        if perfect is not None and getattr(perfect, "active", None) is not None:
            try:
                perfect._finish(False, "charge attack: stop the plan to charge a level-2 shot")
            except Exception:
                perfect.active = None
        if p.get("f0") is None and p.get("f0_pred") is not None:
            self.log(f"[charge] f{st.frame}: start charging (character {st.ram[MY_CHAR]}, gauge max {gmax:#06x}): "
                     f"release at +{max(p['release'], now + p['cf']) - now} (the opponent's formation {p['script']} likely "
                     f"starts at +{p['f0_pred'] - now})")
        elif p.get("pre_warning"):
            q = p["eta"]
            self.stats["pre_warning"] += 1
            self.log(f"[charge] f{st.frame}: start charging (character {st.ram[MY_CHAR]}, gauge max {gmax:#06x}) before "
                     f"the opponent's warning: {p['n']} zako left on the opponent's field; if a bubble formation comes, "
                     f"it likely starts in {q[0]}..{q[2]} frames (ok {p['lead_lo']}..{p['lead_hi']})")
        elif p.get("f0") is None:
            q = p["eta"]
            self.log(f"[charge] f{st.frame}: start charging (character {st.ram[MY_CHAR]}, gauge max {gmax:#06x}): "
                     f"{p['n']} zako left on the opponent's field, its next formation {p['script']} likely starts in "
                     f"{q[0]}..{q[2]} frames (ok {p['lead_lo']}..{p['lead_hi']})")
        else:
            self.log(f"[charge] f{st.frame}: start charging (character {st.ram[MY_CHAR]}, gauge max {gmax:#06x}): "
                     f"release at +{max(p['release'], now + p['cf']) - now}")
        agent.charge_fire = "hold"

    def _hold(self, st, agent, now, gauge, gmax):
        """While charging: whether to release"""
        ram, p = st.ram, self.plan
        if gauge < self.prev_gauge and now - p["began"] > 2:
            self.stats["broken"] += 1
            self.log(f"[charge] f{st.frame}: the charge was lost (gauge {self.prev_gauge:#06x} -> {gauge:#06x}, "
                     f"state {ram[MY_STATE]}): stop")
            self.state, self.plan = "idle", None
            self.cool_until = now + self.COOLDOWN
            return
        self.prev_gauge = gauge
        lv = gauge // LEVEL
        why = None
        # when releasing after the start expected from the warning, wait for the real start (_on_start redoes the release time)
        wait_f0 = p.get("f0") is None and p.get("f0_pred") is not None and p["release"] >= p["f0_pred"]
        if lv >= self.level and p.get("release") is not None and now >= p["release"] and not wait_f0:
            late = now - p["release"]
            why = "on time" if late <= 2 else f"{late} frames late"
            if late > 2 and p["aim"] is not None:
                self.stats["late"] += 1
        elif lv >= self.level and gmax >= (self.level + 1) * LEVEL and gauge >= (self.level + 1) * LEVEL - self.NEAR_LEVEL3:
            why = ("before the opponent's formation started" if p.get("f0") is None else
                   f"{p['release'] - now} frames early") + f" (the gauge was about to reach level {self.level + 1})"
            self.stats["early_l3"] += 1
        elif lv >= self.level and p.get("f0") is None and now >= p["began"] + p["cf"] + self.hold_max(gmax) + self.WAIT_OVER:
            why = "time out (the opponent's formation did not start)"
            self.stats["timeout"] += 1
        if why:
            self.stats["fired"] += 1
            self.log(f"[charge] f{st.frame}: release at level {lv} (gauge {gauge:#06x}), {why}"
                     + (f"; +{now - p['f0']} into the opponent's formation {p['script']}" if p.get("f0") is not None else
                        f"; the opponent's formation {p['script']} likely starts at +{p['f0_pred'] - now}"
                        if p.get("f0_pred") is not None else ""))
            self.state = "release"
            self.rel_left = self.RELEASE_FRAMES
            if self.watch is not None:
                self._watch_done(st)
            xy = [int(v, 16) for v in p["pos"].split(",")]
            self.watch = {"rel": now, "f0": p.get("f0"), "aim": p["aim"], "end": p["end"], "script": p["script"],
                          "target": p["script"], "until": now + 400, "pos": xy, "t_pos": None, "t_pl": None,
                          "y_only": self.y_only(ram[MY_CHAR])}
            agent.charge_fire = "release"
            self.rel_left -= 1
            return
        agent.charge_fire = "hold"

    def _watch_landing(self, st, now):
        """After a release: watch when the extra attack reaches the aimed position (the player position in the plan) and when it
        comes near the opponent's player (lands), and record the difference from the aimed frame"""
        w, ram = self.watch, st.ram
        if w["f0"] is None and self.cur is not None and self.cur[0] > w["rel"]:
            w["f0"], w["script"] = self.cur[0], self.cur[1]     # the opponent's formation started after the release
            if self.cur[1] != w["target"]:
                w["aim"] = None
        py, px = struct.unpack(">HH", bytes(ram[OPP_P1:OPP_P1 + 4]))
        for i in range(30):
            o = i * 0x100
            if ram[o + 0x28] and ram[o + 0x7B] == 12 and ram[o + 0x96]:
                y, x = struct.unpack(">HH", bytes(ram[o:o + 4]))
                if (w["t_pos"] is None and w["pos"] is not None and abs(y - w["pos"][1]) <= 0x1000
                        and (w["y_only"] or abs(x - w["pos"][0]) <= 0x1000)):
                    w["t_pos"] = now
                if w["t_pl"] is None and abs(y - py) <= 0x1000 and abs(x - px) <= 0x1000:
                    w["t_pl"], w["pl"] = now, (px, py)
        if (w["t_pos"] is not None and w["t_pl"] is not None) or now >= w["until"]:
            self._watch_done(st)

    def _watch_done(self, st):
        """Done watching the landing: log and tally"""
        w = self.watch
        self.watch = None
        f0 = w["f0"]

        def at(t):
            return "-" if t is None else (f"{t - w['rel']} frames after the release" + ("" if f0 is None else f", +{t - f0}"))
        pl = "" if w["t_pl"] is None else f" (X {w['pl'][0]:#06x}, Y {w['pl'][1]:#06x})"
        if f0 is None or w["aim"] is None:
            self.log(f"[charge] f{st.frame}: the extra attack reached the plan position: {at(w['t_pos'])}; "
                     f"came near the opponent's player: {at(w['t_pl'])}{pl} "
                     + ("(the opponent's formation had not started)" if f0 is None else
                        f"(the opponent's formation {w['script']} is not a target)"))
            if w["aim"] is not None:
                self.land_log.append(None)
            return
        if w["t_pos"] is None:
            self.land_log.append(None)
            res = "did not reach the plan position"
        else:
            t = w["t_pos"] - f0
            d = t - w["aim"]
            ok = w["aim"] <= t <= w["end"]
            self.land_log.append(d)
            self.in_window += ok
            res = (f"reached the plan position ({w['pos'][0]:04x},{w['pos'][1]:04x})" + (" (Y only)" if w["y_only"] else "")
                   + f" {at(w['t_pos'])} into the opponent's "
                   f"formation {w['script']} (aim +{w['aim']}, {d:+d}; {'in' if ok else 'out of'} the window up to +{w['end']})")
        if w["t_pl"] is not None:
            self.near_log.append(w["t_pl"] - f0 - w["aim"])
        self.log(f"[charge] f{st.frame}: the extra attack {res}; came near the opponent's player: {at(w['t_pl'])}{pl}")

    def summary(self) -> str:
        d = sorted(x for x in self.land_log if x is not None)
        n = sorted(self.near_log)
        return (f"{self.stats}, reaching the plan position vs aim (frames): " + (" ".join(f"{x:+d}" for x in d) if d else "-")
                + f", in the window {self.in_window}/{len(d)}, not reached {self.land_log.count(None)}; "
                  f"near the opponent's player vs aim: " + (" ".join(f"{x:+d}" for x in n) if n else "-"))
