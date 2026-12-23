/*
 * tss_fastsim: fast-forwards in C only the "uneventful iterations" of the small loops that make up much of the lookahead's instructions (2026-12-23).
 *
 * An ILLEGAL instruction ($4AFC) is placed at the loop entry; on reaching it (fs_illg in _tss_fastsim.c calls fs_hle_run),
 *   1. the uneventful iterations (empty slots, opponents that do not hit, etc.; no RAM writes) are advanced together in C, and
 *   2. at an iteration where something happens, only the effect of the single entry instruction is done here, and the 68000 code continues from the next one.
 * Registers, the X flag and clock counts get the same values as when run on the 68000 (N Z V C too, except where they are overwritten before being read).
 * If an address is outside work RAM or the mapped area, it does not advance and leaves it to the 68000 code (so behavior in broken states is unchanged).
 * If that part of the P ROM differs from the original (224-p1 of TSS), it is not replaced (fs_hle_patch checks the contents).
 */
#include "m68kcpu.h"
#include "fs_hle.h"

#define N_SITE 8
static const struct { unsigned at, end, sum; unsigned op; } site[N_SITE] = {
    {0x002244, 0x002262, 0x88BF40B5, 0x4A28},   /* call the objects in order: skip empty slots */
    {0x007EFE, 0x007F98, 0x2B537035, 0x4A28},   /* hit check (opponents with +$96) */
    {0x007FEC, 0x00806E, 0x18C59B52, 0x3019},   /* list of 32 ($4900(A4)): skip empty entries */
    {0x00741C, 0x0074AE, 0xD8550C56, 0x4A28},   /* hit check */
    {0x007A16, 0x007AC4, 0x4A48B2CB, 0x4A28},   /* hit check (opponents with +$95; excludes pairs that already hit) */
    {0x02A5EC, 0x02A5F6, 0x710A5A61, 0x32D8},   /* copy of a list of 32 */
    {0x00D9A6, 0x00D9B6, 0xCECC48DC, 0x3400},   /* search the direction table ($01139C) */
    {0x0297A6, 0x0297B6, 0xEEDCC738, 0x3401},   /* same */
};

static unsigned sum_of(const uint8_t *m, unsigned a, unsigned e) {
    unsigned h = 0x811C9DC5u;
    for (; a < e; a++) h = (h ^ m[a]) * 0x01000193u;
    return h;
}

/* Place ILLEGAL at the loop entries in m (P ROM). Places whose contents differ from the original are left alone. Returns the number placed
   mask: place only where bit i is 1 (for checking; normally all) */
int fs_hle_patch(uint8_t *m, unsigned mask) {
    int n = 0;
    for (int i = 0; i < N_SITE; i++)
        if ((mask >> i & 1) && sum_of(m, site[i].at, site[i].end) == site[i].sum) { m[site[i].at] = 0x4A; m[site[i].at + 1] = 0xFC; n++; }
    return n;
}
/* Restore the original instructions (call only after fs_hle_patch) */
void fs_hle_unpatch(uint8_t *m) {
    for (int i = 0; i < N_SITE; i++)
        if (m[site[i].at] == 0x4A && m[site[i].at + 1] == 0xFC) {
            m[site[i].at] = (uint8_t)(site[i].op >> 8); m[site[i].at + 1] = (uint8_t)site[i].op;
        }
}

static inline int in_ram(unsigned a, unsigned n) { a &= 0xFFFFFF; return a >= 0x100000u && a + n <= 0x110000u; }
static inline int sx16(unsigned v) { return (int16_t)v; }
#define CY(op) CYC_INSTRUCTION[op]

static inline void flags_b(unsigned v) { FLAG_N = NFLAG_8(v); FLAG_Z = v; FLAG_V = VFLAG_CLEAR; FLAG_C = CFLAG_CLEAR; }
static inline void flags_w(unsigned v) { FLAG_N = NFLAG_16(v); FLAG_Z = v; FLAG_V = VFLAG_CLEAR; FLAG_C = CFLAG_CLEAR; }
/* X (carry / borrow) of a 32-bit addition / subtraction. The value is 0 or 0x100 */
#define X_SUB(d, s) (((unsigned)(d) < (unsigned)(s)) ? 0x100u : 0u)
#define X_ADD(d, s) (((unsigned)((unsigned)(d) + (unsigned)(s)) < (unsigned)(s)) ? 0x100u : 0u)

/* Clock counts (computed once from the table values) */
static int cy_ready = 0;
static int c_tst, c_beqw_t, c_beqw_n, c_b_t, c_b_n, c_cmpa, c_ptr, c_tstl, c_xy2, c_xy1, c_sub, c_sub2, c_cmp, c_side, c_subw,
           c_next, c_next4, c_loop, c_loop_end, c_btst;
static void cy_init(void) {
    c_tst = CY(0x4A28); c_beqw_t = CY(0x6700); c_beqw_n = CY(0x6700) + CYC_BCC_NOTAKE_W;
    c_b_t = CY(0x6706); c_b_n = CY(0x6706) + CYC_BCC_NOTAKE_B;
    c_cmpa = CY(0xB1CD);
    c_ptr = CY(0x7200) + CY(0x3228) + CY(0x45F9) + CY(0x2472);
    c_tstl = CY(0x4AAA);
    c_xy1 = CY(0x7400) + CY(0x3410);                    /* moveq / move.w (A0),D2 */
    c_xy2 = CY(0x7400) + CY(0x3428);                    /* moveq / move.w 2(A0),D2 */
    c_cmp = CY(0xB485);
    c_sub = CY(0x322A) + CY(0x48C1) + CY(0x9481);       /* move.w d(A2),D1 / ext.l / sub.l (same for add.l) */
    c_subw = CY(0x926A) + CY(0x48C1) + CY(0x9681);
    c_sub2 = CY(0x2602);                                /* move.l D2,D3 */
    c_side = CY(0x4A28);
    c_next = CY(0x41E8); c_next4 = CY(0x528C);
    c_loop = CY(0x51C8) + CYC_DBCC_F_NOEXP; c_loop_end = CY(0x51C8) + CYC_DBCC_F_EXP;
    c_btst = CY(0x0714);
    cy_ready = 1;
}

/* The 3 hit-check loops. v: 0 = $741C, 1 = $7EFE (looks at +$96), 2 = $7A16 (looks at +$95 and bit D3 of (A4)) */
static void collide(int v, unsigned exit_pc) {
    const uint8_t *m = g_mem;
    unsigned a0 = REG_A[0], a2 = REG_A[2], a4 = REG_A[4], a5 = REG_A[5];
    unsigned d0 = REG_D[0], d1 = REG_D[1], d2 = REG_D[2], d3 = REG_D[3], x = FLAG_X;
    const int d4 = (int)REG_D[4], d5 = (int)REG_D[5], d6 = (int)REG_D[6], d7 = (int)REG_D[7];
    int cyc = 0;
    for (;;) {
        unsigned n1 = d1, n2 = d2, n3 = d3, na2 = a2, nx = x;
        int c;
        if (!in_ram(a0, 0x100) || (v == 2 && !in_ram(a4, 1))) break;
        const uint8_t *o = m + (a0 & 0xFFFFFF);
        do {
            c = c_tst;
            if (!o[0x28]) { c += c_beqw_t; break; }
            c += c_beqw_n;
            if (v) {
                c += c_tst;
                if (!o[v == 1 ? 0x96 : 0x95]) { c += c_beqw_t; break; }
                c += c_beqw_n;
            }
            if (v == 2) {
                c += c_btst;
                if (m[a4 & 0xFFFFFF] & (1u << (d3 & 7))) { c += c_beqw_t; break; }
                c += c_beqw_n;
            }
            c += c_cmpa;
            if (a0 == a5) { c += c_beqw_t; break; }
            c += c_beqw_n + c_ptr;
            n1 = fs_ld16(o + 8);
            na2 = fs_ld32(m + 0x40000 + n1);
            unsigned p = (na2 - 8) & 0xFFFFFF;
            if (p >= 0x300000u || !fs_mapped(p) || !fs_mapped(p + 7)) goto native;
            const uint8_t *q = m + p;                    /* from -8(A2) */
            c += c_tstl;
            if (fs_ld32(q + 4)) c += c_b_t;
            else {
                c += c_b_n + c_tstl;
                if (!fs_ld32(q)) { c += c_b_t; break; }
                c += c_b_n;
            }
            unsigned t = fs_ld16(o);
            c += c_xy1 + c_sub + c_cmp;
            if (v != 2) { c += c_sub2; n3 = t; }
            n1 = (unsigned)sx16(fs_ld16(q + 6)); nx = X_SUB(t, n1); n2 = t - n1;
            if ((int)n2 < d5) { c += c_b_t; break; }
            c += c_b_n + c_sub + c_cmp;
            if (v == 2) c += c_xy1;
            n1 = (unsigned)sx16(fs_ld16(q + 2)); nx = X_SUB(t, n1);
            if (v == 2) n2 = t - n1; else n3 = t - n1;
            if ((int)(t - n1) > d4) { c += c_b_t; break; }
            t = fs_ld16(o + 2);
            c += c_b_n + c_xy2 + c_side;
            n2 = t;
            if (v != 2) { c += c_sub2; n3 = t; }
            if (o[0x21] & 0x80) {
                c += c_b_t + c_sub + c_cmp;
                n1 = (unsigned)sx16(fs_ld16(q)); nx = X_SUB(t, n1); n2 = t - n1;
                if ((int)n2 > d7) { c += c_b_t; break; }
                c += c_b_n + c_subw + c_cmp;
                if (v == 2) c += c_xy2;
                n1 = (unsigned)sx16((n1 - fs_ld16(q + 4)) & 0xFFFF); nx = X_SUB(t, n1);
                if (v == 2) n2 = t - n1; else n3 = t - n1;
                if ((int)(t - n1) < d6) { c += c_b_t; break; }
            } else {
                c += c_b_n + c_sub + c_cmp;
                n1 = (unsigned)sx16(fs_ld16(q + 4)); nx = X_ADD(t, n1); n2 = t + n1;
                if ((int)n2 > d7) { c += c_b_t; break; }
                c += c_b_n + c_sub + c_cmp;
                if (v == 2) c += c_xy2;
                n1 = (unsigned)sx16(fs_ld16(q)); nx = X_ADD(t, n1);
                if (v == 2) n2 = t + n1; else n3 = t + n1;
                if ((int)(t + n1) < d6) { c += c_b_t; break; }
            }
            goto native;                                 /* hit: this iteration runs in the 68000 code */
        } while (0);
        /* no hit: to the next slot */
        d1 = n1; d2 = n2; d3 = n3; a2 = na2; x = nx;
        a0 += 0x100; cyc += c + c_next;
        if (v == 2) { a4 += 1; cyc += c_next4; }
        unsigned r = (d0 - 1) & 0xFFFF;
        d0 = (d0 & 0xFFFF0000u) | r;
        if (r == 0xFFFF) {
            REG_D[0] = d0; REG_D[1] = d1; REG_D[2] = d2; REG_D[3] = d3; REG_A[0] = a0; REG_A[2] = a2; REG_A[4] = a4; FLAG_X = x;
            USE_CYCLES(cyc + c_loop_end - CY(0x4AFC) + (v ? CY(0x6000) : 0));   /* $7EFE and $7A16 have one bra after the loop */
            REG_PC = exit_pc;                            /* next is clr.w (overwrites N Z V C) */
            return;
        }
        cyc += c_loop;
    }
native:
    REG_D[0] = d0; REG_D[1] = d1; REG_D[2] = d2; REG_D[3] = d3; REG_A[0] = a0; REG_A[2] = a2; REG_A[4] = a4; FLAG_X = x;
    USE_CYCLES(cyc + c_tst - CY(0x4AFC));
    flags_b(fs_read_8(a0 + 0x28));                       /* entry instruction: tst.b $28(A0) */
    REG_PC += 2;
}

/* The loop searching the direction table. cnt: the counting register (D0 or D1). Until the quotient D3 is at least the table value */
static void dir_table(unsigned *cnt, unsigned exit_pc) {
    unsigned a = REG_A[0], d2 = REG_D[2], d3 = REG_D[3], k = *cnt;
    int cyc = -CY(0x4AFC);
    const int c1 = CY(0x3400) + 2 * CY(0xD442) + CY(0x2430) + CY(0xB682);
    if (a != 0x01139Cu || (k & 0xFFFF) > 7) {            /* not the expected use: only the entry instruction (move.w Dn,D2) */
        REG_D[2] = (d2 & 0xFFFF0000u) | (k & 0xFFFF);
        flags_w(k & 0xFFFF);
        USE_CYCLES(cyc + CY(0x3400));
        return;
    }
    for (;;) {
        d2 = fs_ld32(g_mem + a + (k & 0xFFFF) * 4);
        cyc += c1;
        if (d3 >= d2) { cyc += CY(0x54C8); break; }
        unsigned r = (k - 1) & 0xFFFF;
        k = (k & 0xFFFF0000u) | r;
        if (r == 0xFFFF) { cyc += CY(0x54C8) + CYC_DBCC_F_EXP; break; }
        cyc += CY(0x54C8) + CYC_DBCC_F_NOEXP;
    }
    REG_D[2] = d2; *cnt = k;
    FLAG_X = 0;
    USE_CYCLES(cyc);
    REG_PC = exit_pc;                                    /* next is addq.w (overwrites all of X N Z V C) */
}

/* pc: address of the ILLEGAL. 1 if it is an address handled here */
int fs_hle_run(unsigned pc) {
    if (!cy_ready) cy_init();
    switch (pc) {
    case 0x002244: {
        unsigned a0 = REG_A[0], d1 = REG_D[1];
        const int c1 = c_tst + c_b_t + CY(0x41E8);
        int cyc = -CY(0x4AFC);
        while (in_ram(a0, 0x100) && !g_mem[(a0 & 0xFFFFFF) + 0x28]) {
            unsigned r = (d1 - 1) & 0xFFFF;
            a0 += 0x100; d1 = (d1 & 0xFFFF0000u) | r; cyc += c1;
            if (r == 0xFFFF) {
                REG_A[0] = a0; REG_D[1] = d1; flags_b(0);
                USE_CYCLES(cyc + c_loop_end);
                REG_PC = 0x002262;
                return 1;
            }
            cyc += c_loop;
        }
        REG_A[0] = a0; REG_D[1] = d1;
        USE_CYCLES(cyc + c_tst);
        flags_b(fs_read_8(a0 + 0x28));
        REG_PC += 2;
        return 1;
    }
    case 0x007EFE: collide(1, 0x007EF4); return 1;
    case 0x00741C: collide(0, 0x0074AE); return 1;
    case 0x007A16: collide(2, 0x007A08); return 1;
    case 0x007FEC: {
        unsigned a1 = REG_A[1], d1 = REG_D[1], d2 = REG_D[2], d3 = REG_D[3], d0 = REG_D[0], x = FLAG_X;
        const int cm = CY(0x3019), cb = CY(0x0702), cn = CY(0x5243);
        int cyc = -CY(0x4AFC);
        while (in_ram(a1, 2)) {
            unsigned w = fs_ld16(g_mem + (a1 & 0xFFFFFF));
            if (w && !(d2 & (1u << (d3 & 31)))) break;   /* an opponent to check: done in the 68000 code */
            cyc += cm + (w ? c_b_n + cb + c_b_t : c_b_t) + cn;
            d0 = (d0 & 0xFFFF0000u) | w; a1 += 2;
            x = (d3 & 0xFFFF) == 0xFFFF ? 0x100u : 0u;
            d3 = (d3 & 0xFFFF0000u) | ((d3 + 1) & 0xFFFF);
            unsigned r = (d1 - 1) & 0xFFFF;
            d1 = (d1 & 0xFFFF0000u) | r;
            if (r == 0xFFFF) {
                REG_D[0] = d0; REG_D[1] = d1; REG_D[3] = d3; REG_A[1] = a1; FLAG_X = x;
                USE_CYCLES(cyc + c_loop_end);
                REG_PC = 0x00806E;                       /* next is move.l (overwrites N Z V C) */
                return 1;
            }
            cyc += c_loop;
        }
        REG_D[1] = d1; REG_D[3] = d3; FLAG_X = x;
        USE_CYCLES(cyc + cm);
        REG_A[1] = a1 + 2;
        unsigned w = fs_read_16(a1);                     /* entry instruction: move.w (A1)+,D0 */
        REG_D[0] = (d0 & 0xFFFF0000u) | w; flags_w(w);
        return 1;
    }
    case 0x02A5EC: {
        unsigned a0 = REG_A[0], a1 = REG_A[1], d0 = REG_D[0], d1 = REG_D[1];
        const int cm = CY(0x32D8), cq = CY(0x7201);
        int cyc = -CY(0x4AFC);
        unsigned n = (d0 & 0xFFFF) + 1;
        if (n <= 64 && in_ram(a0, n * 2) && in_ram(a1, n * 2)) {
            for (unsigned i = 0; i < n; i++) {
                unsigned w = fs_ld16(g_mem + ((a0 + 2 * i) & 0xFFFFFF));
                fs_st16(g_mem + ((a1 + 2 * i) & 0xFFFFFF), w);
                cyc += cm + (w ? c_b_n + cq : c_b_t) + (i + 1 < n ? c_loop : c_loop_end);
                if (w) d1 = 1;
            }
            REG_A[0] = a0 + 2 * n; REG_A[1] = a1 + 2 * n; REG_D[0] = d0 | 0xFFFF; REG_D[1] = d1;
            USE_CYCLES(cyc);
            REG_PC = 0x02A5F6;                           /* next is tst.b (overwrites N Z V C) */
            return 1;
        }
        REG_A[0] = a0 + 2; REG_A[1] = a1 + 2;
        USE_CYCLES(cyc + cm);
        unsigned w = fs_read_16(a0);
        fs_write_16(a1, w); flags_w(w);
        return 1;
    }
    case 0x00D9A6: dir_table(&REG_D[0], 0x00D9B6); return 1;
    case 0x0297A6: dir_table(&REG_D[1], 0x0297B6); return 1;
    }
    return 0;
}
