#!/usr/bin/env python3
"""
Rewrite fs_dec_list.h (the list of handlers made by fs_dec.c). Use it after changing the instruction handlers in m68kops.c.

    python3 gen_dec_list.py

The opcodes and the pairs of instructions that get a handler of their own stay the same as in the current fs_dec_list.h (chosen by
how often they run in lookaheads; see "Decoding the instructions beforehand" in README_fastsim.md). Everything else (kind, flag
class, length, clock cycles) is worked out again from m68kops.c.

  H(handler name, kind, class, length)                             a handler per instruction type
  S(opcode, handler name, kind, class, clock cycles)               a handler per opcode
  P(opcode, name, class, length, clock cycles, opcode, name, kind, q, clock cycles)   a handler per pair of instructions
kind: S goes on to the following instruction, F an 8-bit branch a short way forward, C other branches.
class: W writes all of N Z V C without reading them, T touches neither N Z V C nor memory, M touches only memory, N others (as the
first of a pair, M also counts as T).
length: the number of words. q: 1 if there is also a version for when N Z V C are not needed after the pair.
"""
import os
import re

HERE = os.path.dirname(os.path.abspath(__file__))
# What the macros of fs_dec.c can and cannot handle
ALLOW = set("""m68ki_read_8 m68ki_read_16 m68ki_read_32 m68ki_write_8 m68ki_write_16 m68ki_write_32 m68ki_push_16 m68ki_push_32
 m68ki_pull_32 m68ki_branch_8 m68ki_branch_16 m68ki_jump m68ki_trace_t0 m68ki_cmpild_callback
 m68ki_shift_8_table m68ki_shift_16_table m68ki_shift_32_table""".split())
BAD = re.compile(r"\b(REG_SP_BASE|FLAG_[STM]|FLAG_INT_MASK|CPU_STOPPED|REG_VBR|REG_USP|REG_ISP|REG_MSP|REG_SFC|REG_DFC|REG_FP\w*"
                 r"|fs_illg|M68K_\w+|m68ki_set_\w+|m68ki_get_sr|m68ki_get_ccr|m68ki_exception_\w+)\b")
ACC = re.compile(r"m68ki_(?:read|write|push|pull)_(?:8|16|32)\b|\bOPER_(?!I_)\w+|\bFS_WRITE_32_PD\b")


def words(b):
    n = 1 + len(re.findall(r"\bOPER_I_(?:8|16)\(\)", b)) + 2 * len(re.findall(r"\bOPER_I_32\(\)", b))
    n += len(re.findall(r"\b(?:EA|OPER)_(?:AY_DI|AX_DI|AY_IX|AX_IX|AW|PCDI|PCIX)_(?:8|16|32)\(\)", b))
    return n + 2 * len(re.findall(r"\b(?:EA|OPER)_AL_(?:8|16|32)\(\)", b))


def writes_all(n, b):
    """Does the handler write all of N Z V C without reading their previous values?"""
    if re.match(r"(asl|asr|lsl|lsr|rol|ror)_(8|16|32)_r$", n):
        return True
    if re.search(r"COND_|XFLAG_AS_1|FLAG_[NZVC]\s*(\||&|\^)=|\bif\s*\(", b):
        return False
    return all((m := re.search(r"\bFLAG_%s\b" % f, b)) and re.match(r"FLAG_%s\s*=[^=]" % f, b[m.start():]) for f in "NZVC")


def safe(n, b):
    """If it gives up and only An is put back, can the original handler start again from the beginning? (It gives up before accessing
    anything outside the work RAM etc.)"""
    a = [re.sub(r"OPER_\w+", "OPER", x) for x in ACC.findall(b)]
    k = " ".join(re.sub(r"m68ki_(\w+)_\d+", r"\1", x) for x in a)
    if k in ("", "OPER", "write", "push", "read write"):          # read write: the same address (the read also checks that it can be written)
        return True
    if k == "pull":
        return n == "rts_32"
    if k in ("OPER write", "OPER FS_WRITE_32_PD", "FS_WRITE_32_PD"):
        return n.startswith("move_")                                # changes the flags after writing
    if k == "OPER OPER":
        return n.startswith("cmpm_")
    if k == "OPER read write":
        return bool(re.match(r"(addx|subx|abcd|sbcd)_", n))
    return n in ("movem_32_re_pd", "movem_32_er_pi")               # fs_dec.c has its own versions


class Ops:
    """The handlers of m68kops.c (info: name -> (kind S / C, class, length)), and opcode -> (name, clock cycles)"""

    def __init__(self, src=HERE):
        t = open(os.path.join(src, "m68kops.c"), encoding="utf-8").read()
        body = {m[1]: m[2] for m in re.finditer(r"^FS_OP\(m68k_op_(\w+)\)\n\{\n(.*?)^\}\n", t, re.S | re.M)}
        self.rows = [(n, int(m, 16), int(k, 16), int(c)) for n, m, k, c in
                     re.findall(r"\{m68k_op_(\w+)\s*,\s*(0x[0-9a-f]+),\s*(0x[0-9a-f]+),\s*\{\s*(\d+)", t)]
        self.memo, self.info = {}, {}
        for n, _, _, c in self.rows:
            if c <= 0 or n in self.info or n not in body:
                continue
            b = body[n].replace("if(CPU_TYPE_IS_010_LESS(CPU_TYPE))", "")
            div = bool(re.match(r"div[us]_16_d$", n))
            if div:
                b = b.replace("m68ki_exception_trap(EXCEPTION_ZERO_DIVIDE);", "")
            if BAD.search(b) or not set(re.findall(r"\bm68ki_\w+", b)) <= ALLOW or not safe(n, b):
                continue
            ctl = "m68ki_branch" in b or "m68ki_jump" in b
            cls = "W" if not ctl and not div and writes_all(n, b) else "N"
            if cls == "N" and not re.search(r"FLAG_[NZVC]\b|COND_", b) and not ctl:
                cls = "M" if ACC.search(b) else "T"
            self.info[n] = ("C" if ctl else "S", cls, words(b))

    def of(self, op):
        if op not in self.memo:
            r = None
            for n, m, k, c in self.rows:
                if op & m == k:
                    r = (n, c)
            self.memo[op] = r
        return self.memo[op]

    def kind(self, op):
        k = self.info[self.of(op)[0]][0]
        return "F" if k == "C" and op & 0xF000 == 0x6000 and 0 < op & 0xFF < 0x80 else k

    def can_pair(self, a, b):
        (n1, _), (n2, _) = self.of(a), self.of(b)
        return n1 in self.info and n2 in self.info and self.info[n1][0] == "S" and not re.match(r"div[us]_", n1)

    def write(self, path, names, singles, pairs):
        out = ["/* made by gen_dec_list.py from m68kops.c; do not edit by hand */", "#ifdef H"]
        for n in dict.fromkeys(r[0] for r in self.rows):
            if n in names and n in self.info:
                out.append("H(%s, %s, %s, %d)" % ((n,) + self.info[n]))
        out += ["#endif", "#ifdef S"]
        for op in sorted(singles):
            n, c = self.of(op)
            if n in self.info:
                out.append(f"S(0x{op:04X}, {n}, {self.kind(op)}, {self.info[n][1]}, {c})")
        out += ["#endif", "#ifdef P"]
        for a, b in sorted(pairs):
            if not self.can_pair(a, b):
                continue
            (n1, c1), (n2, c2) = self.of(a), self.of(b)
            (_, l1, w1), (_, l2, _) = self.info[n1], self.info[n2]
            # Flags after the pair: from the second one if it is W, otherwise from the first one if that is W (after dbf and branches with an unknown destination they always count as needed)
            q = l2 == "W" or (l1 == "W" and not re.match(r"rts_|(jsr|jmp)_32_(?!al)|dbf_", n2))
            out.append(f"P(0x{a:04X}, {n1}, {l1 if l1 in 'WN' else 'T'}, {w1}, {c1}, 0x{b:04X}, {n2}, {self.kind(b)}, {int(q)}, {c2})")
        with open(path, "w", encoding="utf-8", newline="\n") as f:
            f.write("\n".join(out + ["#endif"]) + "\n")
        return len(out)


if __name__ == "__main__":
    path = os.path.join(HERE, "fs_dec_list.h")
    t = open(path, encoding="utf-8").read()
    ops = Ops()
    ops.write(path, set(re.findall(r"^H\((\w+)", t, re.M)), {int(x, 16) for x in re.findall(r"^S\((0x\w+)", t, re.M)},
              {(int(a, 16), int(b, 16)) for a, b in re.findall(r"^P\((0x\w+), \w+, \w, \d+, \d+, (0x\w+)", t, re.M)})
    n = open(path, encoding="utf-8").read()
    print("fs_dec_list.h:", *(f"{k} {len(re.findall('^' + k + chr(92) + '(', n, re.M))}" for k in "HSP"),
          "no change" if n == t else "rewritten")
