#!/usr/bin/env python3
"""
Builds a table of the movements (paths) of each zako group of the formations, and during a match looks up where the zako will be

A formation is made of a few groups (sets of zako that move the same way). For example formation 5 (direction 0) is a group of
4 red zako that move in a reversed N (path $02F6D4) and a group of 4 green zako that come in from the right edge and fly
straight at the player (path $02F70C). The group movements (paths) are reused across formations (the "path numbers" in the
appendix of docs/zako_and_blasts.md; in the ROM they are the addresses of path programs, stored at +$44 of the zako object).

Values of a zako object (2P: 30 slots from $103400) that decide its movement:
  +$44 (long): address of the path program ($02F6C4 etc.; 32 kinds)
  +$60: group direction (0 / 1)    +$63: which member of the group (from 0)
  The movement per frame is "path velocity x formation speed ($10D50B) / 8", and segments end at fixed coordinates,
  so the shape of the path differs a little with the speed. The table is therefore built for each speed (8-20).

How the table is built (build): in the simulator, for every script (0-35; 36-39 are the same as 32-35) x direction x speed,
the player is held still at a few places (BUILD_PXS x BUILD_PYS), the formation is spawned, and the position of each zako
is recorded every frame from the frame it appears.
  - The paths relative to the spawn position (movement per frame) are grouped by (speed, path, direction, member)
    (identical paths are stored once).
  - For paths whose movement depends on the player's position (flying at the player, turning toward the player's side, ...),
    the part up to the frame where the records with different player positions split is the "certain part" (valid).
    The table is not used beyond it.
  - If the zako leaves the screen and disappears at the end of the certain part, exit = True (the frame it disappears is known).
  - If after the split the movement is a straight line (the same movement every frame) to the end in every record,
    the frame where that line starts (lin) is stored. During a match, past that frame, the zako's last movement
    (the position difference from the previous frame seen) is extended in a straight line.

Use during a match (ZakoPaths): call observe(ram, now) every frame (now: time counted in game logic runs). The zako's path
relative to where it appeared is checked against the candidates of the table, and only matching candidates are kept.
predict(slot, k) returns the position k frames ahead (None if unknown).
A zako that no longer matches the table is extended in a straight line with its last movement (up to LIN_MAX frames).

  python3 tss_zako_paths.py build --rom twinspri.zip --bios neogeo.zip [--jobs N] [-o perfect/tss_zako_paths.json.gz]
  python3 tss_zako_paths.py info [perfect/tss_zako_paths.json.gz]
"""
import argparse
import gzip
import json
import os
import struct
import sys
import time

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
PATHS_FILE = os.path.join(HERE, "perfect", "tss_zako_paths.json.gz")
FORMAT = "tss-zako-paths-1"

P2F = 0x3400                     # objects of 2P's field (30 slots from $103400, $100 apart)
ZAKO_KINDS = (1, 2, 3)           # formation zako, bubble zako, orb (they use the same movement code)
SPEED = 0xD50B                   # 2P's formation speed
SPEEDS = tuple(range(8, 21))     # formation speeds (from the base speed 8 to the cap 20)
SCRIPTS = tuple(range(36))       # scripts (36-39 are the same scripts as 32-35)
BUILD_PXS = (0x9C00, 0xAC00, 0xBC00, 0xCC00)   # X positions of the player when building the table
BUILD_PYS = (0x5000, 0x7000)                   # Y positions likewise
MAX_FRAMES = 1500                # longest number of frames one formation is followed
LIN_MAX = 90                     # longest number of frames a zako that does not match the table is extended in a straight line


def jp_now():
    import datetime
    return datetime.datetime.now().strftime("%Y-%m-%d %H:%M:%S")


def obj_key(ram, i):
    """(path address, direction, member) of the zako in slot i of 2P's field, or None"""
    o = P2F + i * 0x100
    if not ram[o + 0x28] or ram[o + 0x7B] not in ZAKO_KINDS:
        return None
    return (struct.unpack(">I", bytes(ram[o + 0x44:o + 0x48]))[0], ram[o + 0x60], ram[o + 0x63])


def obj_pos(ram, i):
    o = P2F + i * 0x100
    y, x = struct.unpack(">HH", bytes(ram[o:o + 4]))
    return x, y


# ---------------------------------------------------------------------------------------------
# Building the table

def runs_of(pts):
    """list of positions [(x, y), ...] -> run lengths of the movement per frame [[dx, dy, n], ...]"""
    out = []
    for i in range(1, len(pts)):
        dx, dy = pts[i][0] - pts[i - 1][0], pts[i][1] - pts[i - 1][1]
        if out and out[-1][0] == dx and out[-1][1] == dy:
            out[-1][2] += 1
        else:
            out.append([dx, dy, 1])
    return out


def rel_of(runs, n=None):
    """run lengths -> positions relative to the spawn position (frame 0 = (0, 0)). n: maximum length"""
    xs, ys = [0], [0]
    x = y = 0
    for dx, dy, k in runs:
        for _ in range(k):
            x += dx
            y += dy
            xs.append(x)
            ys.append(y)
            if n is not None and len(xs) >= n:
                return xs, ys
    return xs, ys


def collect_one(env, base, sc, d, sp, px, py):
    """Runs one formation to the end and returns, for each zako, [(path, direction, member), spawn frame, [(x, y), ...]]"""
    ram = env.start_script(base.ram, sc, d, px=px, py=py, speed=sp)
    regs = base.regs
    live, done = {}, []
    for t in range(1, MAX_FRAMES):
        ram, regs = env.step(ram, regs, 1)
        seen = set()
        for i in range(30):
            k = obj_key(ram, i)
            if k is None:
                continue
            if i in live and live[i][0] != k:
                done.append(live.pop(i))
            if i not in live:
                live[i] = [k, t, []]
            live[i][2].append(obj_pos(ram, i))
            seen.add(i)
        for i in list(live):
            if i not in seen:
                done.append(live.pop(i))
        if ram[0xD50A] != 0 and not live and t > 30:
            break
    return done + list(live.values())


def _diverge(a, b):
    """first frame where the relative paths a, b ([(x, y), ...]) differ (None if equal to the end of the shorter one)"""
    for i in range(min(len(a), len(b))):
        if a[i] != b[i]:
            return i
    return None


def build_task(args):
    """One script (all directions, speeds and player positions). Returns {(speed, path, direction, member): [variant...]}"""
    sc, rom, bios, speeds, pxs, pys = args
    from tss_human_ref import Sim
    import tss_plan_faster as F
    h = Sim(rom, bios, [F.base_for(3)])
    out = {}
    for d in (0, 1):
        for sp in speeds:
            # compare the records of the same zako (same path, direction, member and spawn frame) with different player positions
            # (some paths spawn at a position that depends on the player, so the paths relative to the spawn position are compared)
            by_member = {}
            for px in pxs:
                for py in pys:
                    for k, t0, pts in collect_one(h.env, h.base, sc, d, sp, px, py):
                        rel = [(x - pts[0][0], y - pts[0][1]) for x, y in pts]
                        by_member.setdefault((k, t0), []).append(rel)
            for (k, t0), rels in by_member.items():
                ref = rels[0]
                valid = len(ref)
                for r in rels[1:]:
                    dv = _diverge(ref, r)
                    if dv is None and len(r) != len(ref):
                        dv = min(len(r), len(ref))
                    if dv is not None:
                        valid = min(valid, dv)
                exit_ = all(len(r) == len(ref) for r in rels) and valid == len(ref)
                # if after the split the movement is a straight line to the end in every record, the frame where the line starts
                lin = None
                if not exit_:
                    lin = 0
                    for r in rels:
                        j = len(r) - 1
                        while j >= 2 and (r[j][0] - r[j - 1][0], r[j][1] - r[j - 1][1]) == (r[j - 1][0] - r[j - 2][0], r[j - 1][1] - r[j - 2][1]):
                            j -= 1
                        lin = max(lin, j)
                v = {"runs": runs_of(ref[:valid]), "valid": valid, "exit": exit_, "lin": lin, "scripts": [sc]}
                out.setdefault((sp,) + k, []).append(v)
    return sc, out


def merge_variants(vs):
    """Merges the candidates of the same (speed, path, direction, member): identical certain parts become one (the shorter wins)"""
    out = []
    for v in vs:
        for w in out:
            if w["runs"] == v["runs"] and w["valid"] == v["valid"]:
                w["exit"] = w["exit"] and v["exit"]
                w["lin"] = None if (w["lin"] is None or v["lin"] is None) else max(w["lin"], v["lin"])
                w["scripts"] = sorted(set(w["scripts"]) | set(v["scripts"]))
                break
        else:
            out.append(dict(v))
    return out


def cmd_build(a):
    speeds = tuple(int(x) for x in a.speeds.split(",")) if a.speeds else SPEEDS
    scripts = tuple(int(x) for x in a.scripts.split(",")) if a.scripts else SCRIPTS
    tasks = [(sc, a.rom, a.bios, speeds, BUILD_PXS, BUILD_PYS) for sc in scripts]
    t0 = time.time()
    table = {}
    print(f"[{jp_now()}] building the path table: {len(scripts)} scripts x 2 directions x {len(speeds)} speeds x "
          f"{len(BUILD_PXS) * len(BUILD_PYS)} player positions ({a.jobs} jobs)", flush=True)

    def take(res):
        sc, out = res
        for k, vs in out.items():
            table.setdefault(k, []).extend(vs)
        print(f"[{jp_now()}] script {sc} done ({time.time() - t0:.0f} s)", flush=True)

    if a.jobs > 1:
        import multiprocessing as mp
        with mp.Pool(a.jobs) as pool:
            for res in pool.imap_unordered(build_task, tasks):
                take(res)
    else:
        for t in tasks:
            take(build_task(t))
    data = {"format": FORMAT, "made": jp_now(), "speeds": list(speeds), "pxs": list(BUILD_PXS), "pys": list(BUILD_PYS),
            "paths": {}}
    for (sp, ptr, d, m), vs in sorted(table.items()):
        data["paths"].setdefault(str(sp), {})[f"{ptr:06x}/{d}/{m}"] = merge_variants(vs)
    os.makedirs(os.path.dirname(os.path.abspath(a.out)), exist_ok=True)
    with gzip.open(a.out, "wt", encoding="utf-8") as f:
        json.dump(data, f, separators=(",", ":"))
    n = sum(len(v) for s in data["paths"].values() for v in s.values())
    print(f"[{jp_now()}] wrote {a.out}: {n} candidates ({os.path.getsize(a.out) // 1024} KB, {time.time() - t0:.0f} s)")


def cmd_info(a):
    data = load(a.file)
    ptrs = {}
    for sp, s in data["paths"].items():
        for key, vs in s.items():
            ptr = key.split("/")[0]
            e = ptrs.setdefault(ptr, {"scripts": set(), "variants": 0, "player": 0, "members": set()})
            e["members"].add(tuple(key.split("/")[1:]))
            e["variants"] += len(vs)
            e["player"] += sum(not v["exit"] for v in vs)
            for v in vs:
                e["scripts"] |= set(v["scripts"])
    print(f"{data['made']} speeds {data['speeds']} {len(ptrs)} paths")
    for ptr, e in sorted(ptrs.items()):
        print(f"  ${ptr.upper()}: scripts {sorted(e['scripts'])}, {len(e['members'])} directions/members, {e['variants']} candidates"
              f" ({e['player']} of them depend on the player's position)")


# ---------------------------------------------------------------------------------------------
# Lookup during a match

def load(path=PATHS_FILE):
    with gzip.open(path, "rt", encoding="utf-8") as f:
        data = json.load(f)
    if data.get("format") != FORMAT:
        raise ValueError(f"wrong format: {data.get('format')}")
    return data


class ZakoPaths:
    """Looks up in the table where the zako of the own (2P) field will be"""

    def __init__(self, data):
        self.data = data["paths"]
        self.cache = {}           # (speed, key) -> [(relative X list, relative Y list, valid, exit, lin)]
        self.track = {}           # slot -> information on the zako being followed (Z)
        self.blasts = {}          # slot -> time a blast (object of kind 0) was first seen (frame 1 of the blast)
        self.now = 0
        self.stats = {"seen": 0, "matched": 0, "lost": 0}

    def reset(self):
        """Forgets the zako and blasts being followed (for each connection with MAME)"""
        self.track.clear()
        self.blasts.clear()

    def variants(self, sp, key):
        ck = (sp, key)
        if ck not in self.cache:
            vs = self.data.get(str(sp), {}).get(key, [])
            self.cache[ck] = [rel_of(v["runs"]) + (v["valid"], v["exit"], v["lin"]) for v in vs]
        return self.cache[ck]

    OFFSETS = 3                  # match the table if the zako was first seen up to this many frames after it appeared (states missed in MAME)

    def observe(self, ram, now):
        """Call every frame. ram: RAM from $100000 (64KB), now: time counted in game logic runs.
        Do not call it for states captured in the middle of the game logic (RAM where only some objects have moved)"""
        sp = ram[SPEED]
        self.now = now
        seen = set()
        for i in range(30):
            o = P2F + i * 0x100
            if ram[o + 0x28] and ram[o + 0x7B] == 0:
                self.blasts.setdefault(i, now)
            else:
                self.blasts.pop(i, None)
            k = obj_key(ram, i)
            if k is None:
                continue
            seen.add(i)
            x, y = obj_pos(ram, i)
            z = self.track.get(i)
            if z is None or z["key"] != k:
                key = f"{k[0]:06x}/{k[1]}/{k[2]}"
                vs = self.variants(sp, key)
                # candidate = (index in the table, how many frames after appearing it was first seen, X and Y when it appeared)
                cands = [(c, off, x - vs[c][0][off], y - vs[c][1][off])
                         for c in range(len(vs)) for off in range(self.OFFSETS)
                         if off < vs[c][2] and off < len(vs[c][0])]
                z = self.track[i] = {"key": k, "skey": key, "sp": sp, "t0": now, "cands": cands,
                                     "lost": False, "last": (x, y), "v": (0, 0), "seen_t": now}
                self.stats["seen"] += 1
                if cands:
                    self.stats["matched"] += 1
            age = now - z["t0"]
            if z["cands"] and not z["lost"]:
                vs = self.variants(z["sp"], z["skey"])
                keep = []
                for cd in z["cands"]:
                    c, off, bx, by = cd
                    xs, ys, valid, _, _ = vs[c]
                    a = age + off
                    if a < valid and a < len(xs):
                        if bx + xs[a] == x and by + ys[a] == y:
                            keep.append(cd)
                    else:
                        keep.append(cd)         # a candidate past its certain part cannot be checked by position
                if not keep:
                    z["lost"] = True
                    self.stats["lost"] += 1
                z["cands"] = keep
            dt = max(1, now - z["seen_t"])
            if now != z["seen_t"]:
                z["v"] = ((x - z["last"][0]) // dt, (y - z["last"][1]) // dt)
                z["last"], z["seen_t"] = (x, y), now
            z["age"] = age
        for i in list(self.track):
            if i not in seen:
                del self.track[i]

    @staticmethod
    def _best(z):
        """The matching candidates with the smallest delay (how many frames after appearing the zako was first seen).
        With movements that start in a straight line, candidates with other delays keep matching too, so the usual case (delay 0) is trusted first"""
        m = min(cd[1] for cd in z["cands"])
        return [cd for cd in z["cands"] if cd[1] == m]

    def predict(self, slot, k):
        """Position (x, y) of the zako in slot `slot` k frames ahead. "gone" if it leaves the screen. None if unknown"""
        z = self.track.get(slot)
        if z is None:
            return None
        if z["cands"] and not z["lost"]:
            vs = self.variants(z["sp"], z["skey"])
            pos = None
            for c, off, bx, by in self._best(z):
                xs, ys, valid, exit_, lin = vs[c]
                a = z["age"] + off + k
                if a < valid and a < len(xs):
                    p = (bx + xs[a], by + ys[a])
                elif exit_ and a >= len(xs):
                    p = "gone"
                elif lin is not None and z["age"] + off >= lin and k <= LIN_MAX:
                    p = (z["last"][0] + z["v"][0] * k, z["last"][1] + z["v"][1] * k)
                else:
                    return None
                if pos is None:
                    pos = p
                elif pos != p:
                    return None                 # the candidates disagree
            return pos
        if k <= LIN_MAX and z["lost"]:
            return (z["last"][0] + z["v"][0] * k, z["last"][1] + z["v"][1] * k)
        return None

    def predict_seq(self, slot, n):
        """[predict(slot, 1), predict(slot, 2), ...], up to n items, stopping before the first unknown; if one is "gone", it is the last.
        Same result as calling predict one by one, but looks up the candidate table only once (2026-12-23)"""
        z = self.track.get(slot)
        if z is None:
            return []
        lx, ly = z["last"]
        dx, dy = z["v"]
        if not z["cands"] or z["lost"]:
            return [(lx + dx * k, ly + dy * k) for k in range(1, min(n, LIN_MAX) + 1)] if z["lost"] else []
        vs = self.variants(z["sp"], z["skey"])
        out = None
        for c, off, bx, by in self._best(z):
            xs, ys, valid, exit_, lin = vs[c]
            a0 = z["age"] + off
            m = n if out is None else len(out)
            seq = [(bx + X, by + Y) for X, Y in zip(xs[a0 + 1:min(valid, a0 + m + 1)], ys[a0 + 1:min(valid, a0 + m + 1)])]
            while len(seq) < m:
                k = len(seq) + 1
                if exit_ and a0 + k >= len(xs):
                    seq.append("gone")
                    break
                if lin is None or a0 < lin or k > LIN_MAX:
                    break
                seq.append((lx + dx * k, ly + dy * k))
            if out is None:
                out = seq
            else:                               # up to just before the candidates differ
                j = 0
                while j < len(seq) and j < len(out) and seq[j] == out[j]:
                    j += 1
                out = out[:j]
        return out or []

    def exit_in(self, slot):
        """Frames until the zako in slot `slot` leaves the screen (None if unknown)"""
        z = self.track.get(slot)
        if z is None or not z["cands"] or z["lost"]:
            return None
        vs = self.variants(z["sp"], z["skey"])
        ends = set()
        for c, off, _, _ in self._best(z):
            xs, ys, valid, exit_, lin = vs[c]
            if not exit_:
                return None
            ends.add(len(xs) - z["age"] - off)
        return ends.pop() if len(ends) == 1 else None


# ---------------------------------------------------------------------------------------------
# Shooting down the remaining zako (after missing a perfect, or when a formation is broken)

SHOT_OBJS = (0x5B00, 0x5C00)     # 2P's normal shot objects (up to 2 at a time)
SHOT_Y0 = 0x2C0                  # a shot appears at the player's Y + $2C0 on the frame A is pressed (then rises by the shot speed every frame)
SHOT_TOP = 0xB000                # a shot vanishes once its Y passes about here (the simulator showed $A280-$B080; estimated late)
FIELD_X = (0x9800, 0xD000)       # X range 2P's player can move in (same as tss_p2_agent.FIELD_X)
FIELD_Y = (0x5000, 0xA000)       # Y likewise


def zako_half(level):
    """Half width of a formation zako's hit box ($300-$500 for levels 0-4; chapter 2 of docs/zako_and_blasts.md)"""
    return 0x300 + 0x80 * min(max(level, 0), 4)


class ZakoClear:
    """From the future zako positions looked up in the table (ZakoPaths), chooses which zako to shoot, where to shoot from and when.

    The target is the one whose destruction gives the earliest expected end of the formation (the time the last zako is gone):
      - For each target, the first time it can be hit, th (the first time the player can reach the zako's X at that time at
        its movement speed and the shot can get there), and the time it is destroyed (th + (hits needed - 1) x SHOT_GAP).
      - Zako reached by the blast of a destroyed zako are also counted as destroyed, following the chain (a blast has a big box
        on frames 9-11 and a small box on frames 12-29, moves at half the zako's speed, and destroys a zako if its power =
        the original level + 1 is at least the zako's HP; chapter 4 of docs/zako_and_blasts.md).
      - The remaining zako are assumed to stay until the time the table says they leave the screen (LATE_END if unknown),
        which gives the expected end of the formation.
      - A target whose chain also destroys the orb is picked before any other target (the fever starts; ORB_FIRST. Shots do
        not destroy the orb, and if it escapes during normal play the fever is lost). Among the reachable targets, if no such
        target exists, pick by the expected end of the formation.
    The shooting position is the zako's X at the first time it can be hit, and the shooting height (the current height, or
    SHOOT_DY below the zako, up to SHOOT_Y_MAX; for the same time, the one with less vertical movement). The height to head for
    is, unless lower than that, STAND_DY below the zako at that time (up to SHOOT_Y_MAX; shooting from closer hits sooner,
    and the next target can be hit sooner too).
    A shot is fired only when the table shows that a shot fired now hits a zako that can be shot (fire_now).

    Beyond the point where the table no longer knows (after the split of a path that depends on the player's position, etc.),
    the path is extended in a straight line for LIN_EXTEND frames with the movement of the last 2 known frames"""

    H = 100                      # how many frames ahead to search
    SHOT_LOOK = 60               # how many frames ahead a shot is followed when deciding to fire now
    HIT_X = 0x100                # half width of the shot's hit box (added to the zako box's half width; a little narrow)
    HIT_Y = 0x300                # likewise vertically (a shot moves $2C0 or more per frame, so this is wide enough not to pass through)
    MIN_UP = 0x800               # only zako at least this much above the player are shot (lower zako are only avoided)
    SHOOT_DY = (0x1800, 0x2800)  # besides the current height, also shoot from this much below the zako (closer shots hit sooner and the zako cannot escape below)
    SHOOT_Y_MAX = 0x7800         # highest shooting height (do not go too high: the next formation comes from above, and waiting positions are low)
    STAND_DY = 0x1C00            # height to head for: this much below the target (same as CHASE_BELOW of tss_p2_agent)
    SAFE = 0x800                 # safety of the shooting position: keep this far from the zako boxes from a little before firing to a little after the hit
    SAFE_PRE, SAFE_POST = 4, 6   # that period (frames before firing, frames after the hit)
    SAFE_TRIES = 12              # maximum number of shooting positions checked for safety per target (beyond that, the target is given up)
    LATE_END = 600               # a zako whose exit time is unknown is assumed to stay this long
    LIN_EXTEND = 20              # frames the path is extended in a straight line beyond what the table knows
    SHOT_GAP = 4                 # interval between hits on the same zako (frames; for pressing and releasing, and up to 2 shots at a time)
    # Orb first (ORB_FIRST; off with --no-orb-first; 2026-12-20): in 7 records (12/18, 12/19), 7 of the 40 orbs on 2P's side
    # escaped (the human on 1P: 2 of 47). All 7 escaped during normal play, after a plan was stopped, not started, or failed.
    # Before, only ORB_BONUS (seeing the formation end 60 frames sooner) applied, and the target that ends the formation sooner
    # was picked. The first item of the compared tuple is now 0 for a target whose chain also destroys the orb, 1 for other
    # reachable targets and 2 for unreachable ones, so the orb target comes first (the rules for keeping the current target
    # and confirming a switch also work only within the same group)
    ORB_FIRST = True
    ORB_BONUS = 60               # with ORB_FIRST = False: when the chain also destroys the orb, subtract this from the
                                 # expected end of the formation
    # Keep the target (2026-12-17): choosing the target anew every frame made targets with the same expected end, and targets
    # reachable with 0 frames to spare, swap every frame, and the goal X went back and forth (in the simulator, in 8700 frames of
    # clearing, the X jumped by 16 dots or more 175 times and went back within 3 frames 29 times). A new target must leave
    # KEEP_SLACK frames to spare; the current target counts as reachable even KEEP_LATE frames late, and is kept while its
    # expected end is within KEEP_MARGIN frames of the best. The current target is also scored at the hit time chosen before
    # (choosing the hit time anew every frame changed it with the player's movement, the chain's expected end moved by 20 frames
    # or more, and targets kept swapping; the same when heading for a target that cannot be reached in time)
    KEEP_SLACK = 2               # frames to spare required of a new target (frames needed to move must be this much less than the firing time)
    KEEP_LATE = 2                # the current target counts as reachable even this many frames late
    KEEP_MARGIN = 8              # keep the current target if its expected end is at most this much later than the best target's (also when heading for an unreachable target)
    # Confirm before switching targets (2026-12-17): even with the rules above, the current target crossing the reachable /
    # unreachable border back and forth, or the chain's expected end jumping with changes in the prediction, still made the target
    # go back within 3 frames (13 times in 6 tests). Switch when another target has been the best for SWITCH_CONFIRM frames in a
    # row, or when the current target cannot be hit for SWITCH_CONFIRM frames in a row. Switch at once when the current target is
    # gone (destroyed or off the screen). Whether to fire is decided every frame by fire_now, so no chance to fire is lost
    SWITCH_CONFIRM = 2
    # When no shot object is free, other targets do not use firing times before one becomes free (not used for the current
    # target: the shots on the screen were fired at it, and become free when they hit. Using it for the current target made the
    # estimate jump each time a shot hit and freed its object, and the target went back and forth)
    SHOT_WAIT = True
    BIG = (0xB00, 0xE00, 0x1000, 0x1100, 0x1280)   # half widths of the blast's big box (original level 0-4)
    SMALL = (0x400, 0x800, 0x900, 0xC00, 0x1000)    # the small box

    def __init__(self, zp: ZakoPaths):
        self.zp = zp
        self.preds = {}
        self.tg = []
        self.info = {}
        self.cur = None           # current target (slot, time tracking started, hit time). A slot reused by another zako is another target
        self.last = None          # result of plan returned on the previous frame
        self.pend = None          # target waiting to be switched to (slot, frames it has been the best)
        self.miss = 0             # frames in a row the current target could not be hit
        self.shot_ys = []         # Y of the shots on the screen (if no shot object is free, the time one becomes free is estimated from these)
        self.fire_from = 1        # earliest firing time (decided in plan)
        self.wall = None          # the area of a boss that blocks shots (left, right, bottom, top) (tss_p2_agent.Agent._boss_wall), or None

    def _walled(self, x, y, zy):
        """Does a shot fired straight up from height y (at X = x) hit the boss before it reaches a zako at height zy?"""
        w = self.wall
        return w is not None and w[0] <= x <= w[1] and y < w[3] and zy > w[2]

    def update(self, ram):
        """Looks up the future positions of each zako for this frame: preds[slot] = [1 frame ahead, 2 frames ahead, ...] (until
        unknown; "gone" once it has left). info[slot] = (kind, bubble state, level, HP, box half width)"""
        self.preds, self.info, self.tg = {}, {}, []
        self.shot_ys = [struct.unpack(">H", bytes(ram[a:a + 2]))[0] for a in SHOT_OBJS if ram[a + 0x28]]
        for i in range(30):
            o = P2F + i * 0x100
            if not ram[o + 0x28] or ram[o + 0x7B] not in ZAKO_KINDS:
                continue
            kind, bub, lv, hp = ram[o + 0x7B], ram[o + 0x7C], ram[o + 0x7A], ram[o + 0x90]
            self.info[i] = (kind, bub, lv, hp, zako_half(lv))
            seq = self.zp.predict_seq(i, self.H)
            if seq and seq[-1] != "gone" and len(seq) < self.H:
                # extend the unknown part in a straight line with the movement of the last 2 frames (or the current movement)
                z = self.zp.track.get(i)
                if len(seq) >= 2:
                    vx, vy = seq[-1][0] - seq[-2][0], seq[-1][1] - seq[-2][1]
                elif z is not None:
                    vx, vy = z["v"]
                else:
                    vx = vy = 0
                x, y = seq[-1]
                for k in range(1, min(self.LIN_EXTEND, self.H - len(seq)) + 1):
                    seq.append((x + vx * k, y + vy * k))
            elif not seq:
                z = self.zp.track.get(i)
                if z is not None:
                    x, y = z["last"]
                    vx, vy = z["v"]
                    seq = [(x + vx * k, y + vy * k) for k in range(1, self.LIN_EXTEND + 1)]
            self.preds[i] = seq
            if kind == 1 or (kind == 2 and bub == 1):
                # zako that shots can destroy (a bubble zako needs 1 more shot to pop the bubble; shots have no effect
                # on a bubble being popped or on the orb)
                self.tg.append((i, hp + (1 if kind == 2 else 0), zako_half(lv)))

    def _pos(self, i, k):
        seq = self.preds.get(i, ())
        if k < 1 or k > len(seq):
            return None
        return seq[k - 1]

    def fire_now(self, px, py, vs):
        """Whether a shot fired by pressing A now (at the player's X, the player's Y + SHOT_Y0) is known to hit a zako that can be shot"""
        for i, _, half in self.tg:
            seq = self.preds.get(i, ())
            for j in range(min(self.SHOT_LOOK, len(seq))):
                p = seq[j]
                if p == "gone":
                    break
                sy = py + SHOT_Y0 + vs * j
                if sy > p[1] + half + self.HIT_Y:
                    break
                if abs(p[0] - px) <= half + self.HIT_X and abs(p[1] - sy) <= half + self.HIT_Y:
                    if self._walled(px, py, p[1]):
                        break
                    return True
        return False

    def first_hit(self, i, half, px, py, vm, vs, slack=0, only_th=None, fire_from=1):
        """First time the zako in slot i can be hit: (hit time th, firing time tf, shooting X, lateness, Y to head for).
        If no time is in time, the time with the smallest lateness (frames needed to move - firing time; lateness > 0). None if neither.
        slack: frames to spare required to count as reachable (if negative, up to that many frames late counts as reachable;
        lateness is returned as 0). If no time leaves that much to spare, the first time reachable with less to spare.
        only_th: check only this hit time. fire_from: earliest firing time (earlier firing times are not checked)"""
        seq = self.preds.get(i, ())
        late = tight = None
        vm = max(1, vm)
        tries = 0
        for th in (range(1, len(seq) + 1) if only_th is None else (only_th,) if 1 <= only_th <= len(seq) else ()):
            p = seq[th - 1]
            if p == "gone":
                break
            zx, zy = p
            if not (FIELD_X[0] <= zx <= FIELD_X[1]):
                continue
            rx = -(-max(0, abs(zx - px) - half) // vm)       # frames of horizontal movement
            hs = [min(py, self.SHOOT_Y_MAX)] + [min(max(zy - dy, FIELD_Y[0]), self.SHOOT_Y_MAX) for dy in self.SHOOT_DY]
            hs.sort(key=lambda y: abs(y - py))
            for y in hs:
                if zy - y < self.MIN_UP:
                    continue
                if self._walled(zx, y, zy):
                    continue                    # the boss blocks the shot
                j = max(0, -(-(zy - half - self.HIT_Y - y - SHOT_Y0) // vs))   # frames until the shot gets there
                tf = th - j
                if tf < fire_from:
                    continue                    # no shot object is free (cannot fire until a shot on the screen vanishes)
                d = max(rx, -(-abs(y - py) // vm)) - tf
                if d <= max(0, -slack):
                    tries += 1
                    if tries > self.SAFE_TRIES:
                        return tight or late
                    if not self._safe_at(i, zx, y, tf, th):
                        continue                # a zako comes down onto the shooting position (cannot go there, or dangerous to)
                    hit = (th, tf, zx, 0, max(y, min(zy - self.STAND_DY, self.SHOOT_Y_MAX)))
                    if d <= -slack:
                        return hit
                    if tight is None:
                        tight = hit             # not enough to spare: use this if no later time leaves enough
                    continue
                if late is None or d < late[3]:
                    late = (th, tf, zx, d, min(y, py))   # when heading for a target that cannot be reached in time, do not move up
        return tight or late

    def _safe_at(self, i, x, y, tf, th):
        """Whether staying at the shooting position (x, y) from SAFE_PRE frames before firing until SAFE_POST frames after the hit
        (for the target, until the hit) keeps the player farther than SAFE from every zako box (as far as the table knows)"""
        lo = max(1, tf - self.SAFE_PRE) - 1
        for z, (kind, bub, lv, hp, half) in self.info.items():
            r = half + self.SAFE
            x0, x1, y0, y1 = x - r, x + r, y - r, y + r
            for p in self.preds.get(z, ())[lo:th if z == i else th + self.SAFE_POST]:
                if p == "gone":
                    break
                if x0 < p[0] < x1 and y0 < p[1] < y1:
                    return False
        return True

    def chain(self, i0, tk):
        """Zako destroyed by the chain when the zako in slot i0 is destroyed at time tk: {slot: time destroyed} (as far as the table knows)"""
        dead = {i0: tk}
        todo = [i0]
        while todo:
            a = todo.pop()
            ta = dead[a]
            pa, pb = self._pos(a, ta), self._pos(a, ta - 1)
            if pa is None or pa == "gone":
                continue
            va = (0, 0) if (pb is None or pb == "gone") else ((pa[0] - pb[0]) // 2, (pa[1] - pb[1]) // 2)
            lv = self.info[a][2]
            power = lv + 1
            for b, (kind, bub, lvb, hpb, halfb) in self.info.items():
                if b in dead or kind == 2 and bub != 0:
                    continue                    # a zako with a bubble only has its bubble popped
                if hpb > power:
                    continue
                for f in range(9, 30):
                    pz = self._pos(b, ta + f - 1)
                    if pz is None or pz == "gone":
                        break
                    box = self.BIG[min(lv, 4)] if f <= 11 else self.SMALL[min(lv, 4)]
                    bx, by = pa[0] + va[0] * (f - 1), pa[1] + va[1] * (f - 1)
                    if abs(pz[0] - bx) <= box + halfb and abs(pz[1] - by) <= box + halfb:
                        dead[b] = ta + f
                        todo.append(b)
                        break
        return dead

    def blast_chain(self, ram):
        """Zako destroyed by the chain that continues from the blasts on the field now: {slot: time destroyed (frames from now)},
        and whether every zako is expected to be destroyed.
        Expectation: True (all destroyed) / False (some zako remain) / None (unknown: a zako with an unknown position or with a bubble)"""
        dead = {}
        unknown = False
        for b, t0 in self.zp.blasts.items():
            o = P2F + b * 0x100
            if not ram[o + 0x28] or ram[o + 0x7B] != 0:
                continue
            age = self.zp.now - t0 + 1                 # which frame of the blast this is
            y, x = struct.unpack(">HH", bytes(ram[o:o + 4]))
            vx, vy = struct.unpack(">hh", bytes(ram[o + 0x68:o + 0x6C]))
            lv = min(ram[o + 0x7A], 4)
            for z, (kind, bub, lvz, hpz, halfz) in self.info.items():
                if z in dead or (kind == 2 and bub != 0) or hpz > lv + 1:
                    continue
                for f in range(max(age, 9), 30):
                    k = f - age
                    pz = obj_pos(ram, z) if k == 0 else self._pos(z, k)
                    if pz is None:
                        unknown = True
                        break
                    if pz == "gone":
                        break
                    box = self.BIG[lv] if f <= 11 else self.SMALL[lv]
                    if abs(pz[0] - (x + vx * k)) <= box + halfz and abs(pz[1] - (y + vy * k)) <= box + halfz:
                        dead[z] = k
                        break
        for z, k in list(dead.items()):
            for z2, k2 in self.chain(z, k).items():
                if z2 not in dead or k2 < dead[z2]:
                    dead[z2] = k2
        if any(kind == 2 and bub != 0 for kind, bub, _, _, _ in self.info.values()):
            unknown = True
        rest = [z for z in self.info if z not in dead]
        return dead, (None if unknown and rest else not rest)

    def plan(self, px, py, vm, vs):
        """Target and position: (slot, shooting X, firing time tf, hit time th, expected end of the formation, zako destroyed by
        the chain, shooting Y), or None. If no target can be reached in time, (slot, X, None, th, None, 0, Y) of the target with
        the smallest lateness (move there in advance).
        vm: the player's movement per frame, vs: the shot's upward speed per frame"""
        ends = {}
        for i in self.info:
            ex = self.zp.exit_in(i)
            ends[i] = ex if ex is not None else self.LATE_END
        cur = None
        if self.cur is not None:
            z = self.zp.track.get(self.cur[0])
            if z is not None and z["t0"] == self.cur[1]:
                cur = self.cur[0]
        now = self.zp.now
        # earliest firing time: if no shot object is free, the frame after the shot that vanishes first vanishes
        self.fire_from = 1
        if self.SHOT_WAIT and len(self.shot_ys) >= len(SHOT_OBJS):
            self.fire_from = 1 + min(max(0, -(-(SHOT_TOP - y) // max(1, vs))) for y in self.shot_ys) + 1

        def score(i, need, h):
            th, tf, zx, late, zy = h
            if late > 0:
                # cannot be reached in time from here: move toward the target with the smallest lateness (no firing plan)
                return (2, late, th), (i, zx, None, th, None, 0, zy)
            tk = th + (need - 1) * self.SHOT_GAP
            dead = self.chain(i, tk)
            end = max([t for t in dead.values()] + [e for j, e in ends.items() if j not in dead])
            orb = any(self.info[j][0] == 3 for j in dead)
            if orb and not self.ORB_FIRST:
                end -= self.ORB_BONUS
            return (0 if orb and self.ORB_FIRST else 1, end, tk), (i, zx, tf, th, end, len(dead), zy)

        best = keep = None
        for i, need, half in self.tg:
            if i == cur:
                # current target: the better of the hit time chosen before and a newly chosen one (scoring only at the time
                # chosen before makes it look worse than other targets once it can be hit earlier, and the targets swap)
                hs = [self.first_hit(i, half, px, py, vm, vs, slack=-self.KEEP_LATE, only_th=self.cur[2] - now),
                      self.first_hit(i, half, px, py, vm, vs, slack=-self.KEEP_LATE)]
            else:
                hs = [self.first_hit(i, half, px, py, vm, vs, slack=self.KEEP_SLACK, fire_from=self.fire_from)]
            cs = [score(i, need, h) for h in hs if h is not None]
            if not cs:
                continue
            cand = min(cs, key=lambda c: c[0])
            if i == cur and hs[0] is not None and cs[0] is not cand and cs[0][0][0] == cand[0][0] \
                    and cs[0][0][1] <= cand[0][1] + self.KEEP_MARGIN:
                # for the same target, keep heading for the position of the hit time chosen before if its expectation is close
                # (other targets are compared with the better expectation. When heading for an unreachable target, the
                # position kept swapping between two hit times)
                cand = (cand[0], cs[0][1])
            if best is None or cand[0] < best[0]:
                best = cand
            if i == cur:
                keep = cand
        if keep is not None and best is not keep and keep[0][0] == best[0][0] and keep[0][1] <= best[0][1] + self.KEEP_MARGIN:
            best = keep              # keep the current target (do not choose again while the difference is small)
        if cur is not None and best is not None and best[1][0] != cur:
            if keep is not None:
                # another target is the best: switch once this has lasted SWITCH_CONFIRM frames
                n = self.pend[1] + 1 if self.pend is not None and self.pend[0] == best[1][0] else 1
                self.pend = (best[1][0], n)
                self.miss = 0
                if n < self.SWITCH_CONFIRM:
                    best = keep
            else:
                # the current target cannot be hit: keep the previous goal until this has lasted SWITCH_CONFIRM frames
                self.miss += 1
                if self.miss < self.SWITCH_CONFIRM and self.last is not None and self.last[0] == cur:
                    return self.last
        if best is None or best[1][0] == cur:
            self.pend = None
        if best is None or best[1][0] != cur or keep is not None:
            self.miss = 0
        if best is None:
            self.cur = self.last = None
            self.orb_aim = False
            return None
        i = best[1][0]
        z = self.zp.track.get(i)
        self.cur = (i, z["t0"], now + best[1][3]) if z is not None else None
        self.last = best[1]
        self.orb_aim = best[0][0] == 0      # the chosen target's chain also destroys the orb
        return best[1]


def main():
    ap = argparse.ArgumentParser(description="Table of the movements (paths) of each formation zako group")
    sub = ap.add_subparsers(dest="cmd", required=True)
    b = sub.add_parser("build", help="build the path table with the simulator")
    b.add_argument("--rom", required=True)
    b.add_argument("--bios", default=None)
    b.add_argument("--jobs", type=int, default=1)
    b.add_argument("--speeds", default=None, help="limit the speeds (e.g. 14,20)")
    b.add_argument("--scripts", default=None, help="limit the scripts (e.g. 5,18)")
    b.add_argument("-o", "--out", default=PATHS_FILE)
    i = sub.add_parser("info", help="list the contents of the table")
    i.add_argument("file", nargs="?", default=PATHS_FILE)
    a = ap.parse_args()
    {"build": cmd_build, "info": cmd_info}[a.cmd](a)


if __name__ == "__main__":
    main()
