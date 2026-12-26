/*
 * tss_fastsim: CPU code that runs the instructions from a table decoded beforehand (2026-12-26).
 *
 * For every instruction, m68k_execute (m68kcpu.c) reads the opcode, looks up its handler, calls it and returns, and the handler
 * extracts the register numbers and the extension words every time. Here, every even address of the fixed P ROM area ($000000 to
 * $0FFFFF) has one entry (struct dop). When the instruction at that address runs for the first time, the handler to use is chosen
 * and stored in the entry. At its end, a handler does not return but goes directly to the handler of the next entry.
 *
 * The handlers are those of m68kops.c (included a second time with FS_OP and other macros changed). Three kinds are made
 * (fs_dec_list.h, written by gen_dec_list.py, says for which instructions):
 *   H: one handler per instruction type (register numbers etc. are extracted from the opcode every time)
 *   S: one handler per frequent opcode (faster, because the register numbers etc. are fixed)
 *   P: one handler per frequent pair of consecutive instructions
 * Handlers that write N Z V C also have a version that does not write them, used when later instructions always overwrite them
 * before they are read (dead_after).
 *
 * The results (registers, flags, memory, clock cycles, where it stops) are the same as with m68k_execute. The rules for this:
 *   - An instruction that accesses anything outside the work RAM and the fixed P ROM area, or that has no handler here, is run by
 *     the original handler of m68kops.c (d_fallback). Every handler gives up as soon as it finds that an access is outside, before
 *     making it, and puts back the An registers it changed, so the instruction can be started again.
 *   - Whether the clock cycles have run out is checked only at branches (except 8-bit branches a short way forward) and where the
 *     code crosses a BLOCK boundary. Fewer than GUARD cycles can pass without a check. When GUARD cycles are left, the rest is run
 *     one instruction at a time like m68k_execute, so the place where it stops does not change.
 *   - Instructions outside the fixed P ROM area (BIOS calls etc.) are also run one at a time.
 *
 * It works only with compilers that can turn the call at the end of a handler into a jump (gcc / clang with optimization). In other
 * builds (MSVC, FS_PROFILE, FS_NO_DEC, or when the calls did not become jumps = tail_ok), fs_dec_new returns NULL and
 * _tss_fastsim.c uses m68k_execute.
 */
#include "fs_dec.h"
#include <stddef.h>
#if defined(__GNUC__) && defined(__OPTIMIZE__) && !defined(FS_PROFILE) && !defined(FS_NO_DEC)
#if defined(__has_attribute)
#if __has_attribute(musttail)
#define TAILCALL __attribute__((musttail)) return
#endif
#endif
#ifndef TAILCALL
#pragma GCC optimize ("optimize-sibling-calls")     /* turn the calls at the end into jumps even with -O1 */
#define TAILCALL return
#endif
#pragma GCC diagnostic ignored "-Wunused-variable"
#pragma GCC diagnostic ignored "-Wunused-function"
#ifndef __clang__
#pragma GCC diagnostic ignored "-Wmaybe-uninitialized"
#endif
#include "m68kcpu.h"
#include "m68kops.h"
#include <stdlib.h>

#define ROM_END 0x100000u
#define TAIL 16u                        /* instructions in the last 16 bytes are not run from the table (their extension words may be outside) */
#ifndef BLOCK
#define BLOCK 2048u
#define GUARD 180000                    /* larger than BLOCK / 2 words x the maximum clock cycles per word (164, divs) */
#endif

typedef struct dop dop;
/* A handler. cyc: clock cycles left - GUARD */
#define ARGS const dop *d, int cyc, uint8_t *mem, m68ki_cpu_core *cpu
typedef void dfn(ARGS);
struct dop { dfn *fn; uint16_t ir, cyc; uint32_t pc; };          /* handler, opcode, clock cycles, address */
#define N_OP ((ROM_END >> 1) + 8)
struct fs_dec { dop op[N_OP]; int dirty; };                      /* dirty: the P ROM changed, so rebuild it */
static dop *tbl;                                                 /* the table in use */

extern int m68ki_initial_cycles;
extern void (*const fs_op_list[])(void);                         /* m68kops.c: the original handlers in the order of H */
int fs_illg(int opcode);                                         /* _tss_fastsim.c: the ILLEGAL instruction */

static dfn d_fallback;
/* Leave the table (back to running one instruction at a time) */
static void d_leave(ARGS) { (void)mem; cpu->pc = d->pc; m68ki_remaining_cycles = cyc + GUARD; }
static __attribute__((noinline)) void leave_to(uint pc, int cyc, m68ki_cpu_core *cpu) { cpu->pc = pc; m68ki_remaining_cycles = cyc + GUARD; }

/* ---- Macros for compiling the handlers of m68kops.c a second time in the form used from the table ----
   A handler becomes an inlined function with these arguments: d the entry, mem the memory, cpu, ir the opcode, pc0 the address of
   the instruction, ppc the next address to read, pcyc the clock cycles left, pab (1: a branch that sets the address directly, 2: gave
   up), u and pnu the original values of the changed An registers, fn_ fz_ fv_ fc_ where the flags are stored */
#undef m68ki_read_8
#undef m68ki_read_16
#undef m68ki_read_32
#undef m68ki_write_8
#undef m68ki_write_16
#undef m68ki_write_32
#undef REG_IR
#undef REG_PC
#undef REG_PPC
#undef CPU_TYPE
#undef USE_CYCLES
#undef USE_ALL_CYCLES
#undef FLAG_N
#undef FLAG_Z
#undef FLAG_V
#undef FLAG_C
#undef CYC_BCC_NOTAKE_B
#undef CYC_BCC_NOTAKE_W
#undef CYC_DBCC_F_NOEXP
#undef CYC_DBCC_F_EXP
#undef CYC_SCC_R_TRUE
#undef CYC_SHIFT
/* The values of the 68000 (the same as m68k_set_cpu_type; checked in fs_dec_new) */
#define CYC_BCC_NOTAKE_B (-2)
#define CYC_BCC_NOTAKE_W 2
#define CYC_DBCC_F_NOEXP (-2)
#define CYC_DBCC_F_EXP 2
#define CYC_SCC_R_TRUE 2
#define CYC_SHIFT 1
#define CPU_TYPE CPU_TYPE_000
#define m68ki_cpu (*cpu)
#define REG_IR ir
#define REG_PC (*ppc)
#define REG_PPC pc0
#define USE_CYCLES(n) (*pcyc -= (int)(n))
#define USE_ALL_CYCLES() (*pcyc = (*pcyc + GUARD) % (int)CYC_INSTRUCTION[ir] - GUARD)
#define FLAG_N (*fn_)
#define FLAG_Z (*fz_)
#define FLAG_V (*fv_)
#define FLAG_C (*fc_)

/* The extension words (copied into the entries) */
#define W_(o) ((uint)d[(REG_PC - pc0 + (o)) >> 1].ir)
#define m68ki_read_imm_16() ({ const uint w_ = W_(0); REG_PC += 2; w_; })
#define m68ki_read_imm_8() (m68ki_read_imm_16() & 0xFF)
#define m68ki_read_imm_32() ({ const uint w_ = W_(0) << 16 | W_(2); REG_PC += 4; w_; })
#define m68ki_get_ea_ix(AN) ({ const uint b_ = (AN), e_ = m68ki_read_imm_16(), x_ = REG_DA[e_ >> 12]; \
                               b_ + ((e_ & 0x800) ? x_ : (uint)MAKE_INT_16(x_)) + (uint)MAKE_INT_8(e_); })
#define m68ki_get_ea_pcdi() ({ const uint o_ = REG_PC; o_ + (uint)MAKE_INT_16(m68ki_read_imm_16()); })
#define m68ki_get_ea_pcix() m68ki_get_ea_ix(REG_PC)

/* Memory: only accesses inside the work RAM (and, when only reading, the fixed P ROM area); give up if outside */
#define STOP_HERE do { *pab = 2; return; } while (0)
#define IN_RAM(a, n) FS_LIKELY((a) - 0x100000u <= 0x10000u - (n))
#define IN_ROM(a, n) FS_LIKELY((a) <= 0x100000u - (n))
#define LD_8(a) ((uint)mem[a])
#define LD_16(a) fs_ld16(mem + (a))
#define LD_32(a) fs_ld32(mem + (a))
#define RD_(bits, ea) ({ const uint a_ = (ea) & 0xFFFFFF; if (!IN_RAM(a_, bits / 8u) && !IN_ROM(a_, bits / 8u)) STOP_HERE; LD_##bits(a_); })
/* The m68ki_read_* calls in m68kops.c are used by instructions that write back to the address they read */
#define RDW_(bits, ea) ({ const uint a_ = (ea) & 0xFFFFFF; if (!IN_RAM(a_, bits / 8u)) STOP_HERE; LD_##bits(a_); })
#define m68ki_read_8(A) RDW_(8, A)
#define m68ki_read_16(A) RDW_(16, A)
#define m68ki_read_32(A) RDW_(32, A)
#define m68ki_write_8(A, V) do { const uint a_ = (A) & 0xFFFFFF, v_ = (V); if (!IN_RAM(a_, 1u)) STOP_HERE; mem[a_] = (uint8_t)v_; } while (0)
#define m68ki_write_16(A, V) do { const uint a_ = (A) & 0xFFFFFF, v_ = (V); if (!IN_RAM(a_, 2u)) STOP_HERE; fs_st16(mem + a_, v_); } while (0)
#define m68ki_write_32(A, V) do { const uint a_ = (A) & 0xFFFFFF, v_ = (V); if (!IN_RAM(a_, 4u)) STOP_HERE; fs_st32(mem + a_, v_); } while (0)
#define FS_WRITE_32_PD(A, V) m68ki_write_32(A, V)
#define m68ki_push_16(V) do { const uint p_ = (V), s_ = REG_SP - 2; m68ki_write_16(s_, p_); REG_SP = s_; } while (0)
#define m68ki_push_32(V) do { const uint p_ = (V), s_ = REG_SP - 4; m68ki_write_32(s_, p_); REG_SP = s_; } while (0)
#define m68ki_pull_32() ({ const uint s_ = REG_SP, p_ = RDW_(32, s_); REG_SP = s_ + 4; p_; })

/* Modes that step An: keep the original value in case the handler gives up */
#undef EA_AY_PI_8
#undef EA_AY_PI_16
#undef EA_AY_PI_32
#undef EA_AY_PD_8
#undef EA_AY_PD_16
#undef EA_AY_PD_32
#undef EA_AX_PI_8
#undef EA_AX_PI_16
#undef EA_AX_PI_32
#undef EA_AX_PD_8
#undef EA_AX_PD_16
#undef EA_AX_PD_32
#undef EA_A7_PI_8
#undef EA_A7_PD_8
typedef struct { uint *reg, old; } undo;
#define STEP_AN(R, by) ({ uint *const q_ = &(R); const uint o_ = *q_; if (*pnu) { u[1].reg = q_; u[1].old = o_; *pnu = 2; } \
                          else { u[0].reg = q_; u[0].old = o_; *pnu = 1; } *q_ = o_ + (uint)(by); o_; })
#define EA_AY_PI_8() STEP_AN(AY, 1)
#define EA_AY_PI_16() STEP_AN(AY, 2)
#define EA_AY_PI_32() STEP_AN(AY, 4)
#define EA_AY_PD_8() (STEP_AN(AY, -1) - 1)
#define EA_AY_PD_16() (STEP_AN(AY, -2) - 2)
#define EA_AY_PD_32() (STEP_AN(AY, -4) - 4)
#define EA_AX_PI_8() STEP_AN(AX, 1)
#define EA_AX_PI_16() STEP_AN(AX, 2)
#define EA_AX_PI_32() STEP_AN(AX, 4)
#define EA_AX_PD_8() (STEP_AN(AX, -1) - 1)
#define EA_AX_PD_16() (STEP_AN(AX, -2) - 2)
#define EA_AX_PD_32() (STEP_AN(AX, -4) - 4)
#define EA_A7_PI_8() STEP_AN(REG_A[7], 2)
#define EA_A7_PD_8() (STEP_AN(REG_A[7], -2) - 2)

/* Read-only operands (functions in m68kcpu.h) */
#define OPER_AY_AI_8() RD_(8, EA_AY_AI_8())
#define OPER_AY_AI_16() RD_(16, EA_AY_AI_16())
#define OPER_AY_AI_32() RD_(32, EA_AY_AI_32())
#define OPER_AY_PI_8() RD_(8, EA_AY_PI_8())
#define OPER_AY_PI_16() RD_(16, EA_AY_PI_16())
#define OPER_AY_PI_32() RD_(32, EA_AY_PI_32())
#define OPER_AY_PD_8() RD_(8, EA_AY_PD_8())
#define OPER_AY_PD_16() RD_(16, EA_AY_PD_16())
#define OPER_AY_PD_32() RD_(32, EA_AY_PD_32())
#define OPER_AY_DI_8() RD_(8, EA_AY_DI_8())
#define OPER_AY_DI_16() RD_(16, EA_AY_DI_16())
#define OPER_AY_DI_32() RD_(32, EA_AY_DI_32())
#define OPER_AY_IX_8() RD_(8, EA_AY_IX_8())
#define OPER_AY_IX_16() RD_(16, EA_AY_IX_16())
#define OPER_AY_IX_32() RD_(32, EA_AY_IX_32())
#define OPER_AX_AI_8() RD_(8, EA_AX_AI_8())
#define OPER_AX_AI_16() RD_(16, EA_AX_AI_16())
#define OPER_AX_AI_32() RD_(32, EA_AX_AI_32())
#define OPER_AX_PI_8() RD_(8, EA_AX_PI_8())
#define OPER_AX_PI_16() RD_(16, EA_AX_PI_16())
#define OPER_AX_PI_32() RD_(32, EA_AX_PI_32())
#define OPER_AX_PD_8() RD_(8, EA_AX_PD_8())
#define OPER_AX_PD_16() RD_(16, EA_AX_PD_16())
#define OPER_AX_PD_32() RD_(32, EA_AX_PD_32())
#define OPER_AX_DI_8() RD_(8, EA_AX_DI_8())
#define OPER_AX_DI_16() RD_(16, EA_AX_DI_16())
#define OPER_AX_DI_32() RD_(32, EA_AX_DI_32())
#define OPER_AX_IX_8() RD_(8, EA_AX_IX_8())
#define OPER_AX_IX_16() RD_(16, EA_AX_IX_16())
#define OPER_AX_IX_32() RD_(32, EA_AX_IX_32())
#define OPER_A7_PI_8() RD_(8, EA_A7_PI_8())
#define OPER_A7_PD_8() RD_(8, EA_A7_PD_8())
#define OPER_AW_8() RD_(8, EA_AW_8())
#define OPER_AW_16() RD_(16, EA_AW_16())
#define OPER_AW_32() RD_(32, EA_AW_32())
#define OPER_AL_8() RD_(8, EA_AL_8())
#define OPER_AL_16() RD_(16, EA_AL_16())
#define OPER_AL_32() RD_(32, EA_AL_32())
#define OPER_PCDI_8() RD_(8, EA_PCDI_8())
#define OPER_PCDI_16() RD_(16, EA_PCDI_16())
#define OPER_PCDI_32() RD_(32, EA_PCDI_32())
#define OPER_PCIX_8() RD_(8, EA_PCIX_8())
#define OPER_PCIX_16() RD_(16, EA_PCIX_16())
#define OPER_PCIX_32() RD_(32, EA_PCIX_32())

#define m68ki_branch_8(o) (REG_PC += (uint)MAKE_INT_8(o))
#define m68ki_branch_16(o) (REG_PC += (uint)MAKE_INT_16(o))
#define m68ki_jump(a) (REG_PC = (a), *pab = 1)
#define m68ki_exception_trap(v) (*pab = 2)                       /* division by 0 */

#define FS_DEC_BODY
#define FS_OP(name) static FS_INLINE void name(const dop *const d, uint8_t *const mem, m68ki_cpu_core *const cpu, const uint ir, const uint pc0, \
    uint *const ppc, int *const pcyc, int *const pab, undo *const u, int *const pnu, uint *const fn_, uint *const fz_, uint *const fv_, uint *const fc_)
#define m68k_op_movem_32_re_pd plain_movem_32_re_pd
#define m68k_op_movem_32_er_pi plain_movem_32_er_pi
#include "m68kops.c"
#undef m68k_op_movem_32_re_pd
#undef m68k_op_movem_32_er_pi
/* Saving and restoring registers (movem.l ...,-(An) and movem.l (An)+,...): go through only the 1 bits of the list */
FS_OP(m68k_op_movem_32_re_pd) {
    uint list = OPER_I_16(); const uint ea = AY, a = (ea - 64) & 0xFFFFFF;
    if (!IN_RAM(a, 64u)) STOP_HERE;
    uint8_t *const e = mem + a + 64, *p = e;
    while (list) { p -= 4; fs_st32(p, REG_DA[15 - __builtin_ctz(list)]); list &= list - 1; }
    AY = ea - (uint)(e - p); USE_CYCLES((e - p) * 2);
}
FS_OP(m68k_op_movem_32_er_pi) {
    uint list = OPER_I_16(); const uint ea = AY, a = ea & 0xFFFFFF;
    if (!IN_RAM(a, 64u)) STOP_HERE;
    const uint8_t *const b = mem + a, *p = b;
    while (list) { REG_DA[__builtin_ctz(list)] = fs_ld32(p); p += 4; list &= list - 1; }
    AY = ea + (uint)(p - b); USE_CYCLES((p - b) * 2);
}
#undef m68ki_cpu

/* ---- The handlers used from the table ---- */
#define GO(d) TAILCALL (d)->fn((d), cyc, mem, cpu)
/* To the next instruction (p0: address of this one). S: the following instruction, F: an 8-bit branch a short way forward, C: other branches (checks the clock cycles) */
#define NEXT_S(p0) do { d += (int)(pc - (p0)) >> 1; GO(d); } while (0)
#define NEXT_F(p0) NEXT_S(p0)
#define NEXT_C(p0) do { if (ab) { if (FS_UNLIKELY(cyc <= 0 || pc >= ROM_END || (pc & 1))) { leave_to(pc, cyc, cpu); return; } d = tbl + (pc >> 1); } \
    else { d += (int)(pc - (p0)) >> 1; if (FS_UNLIKELY(cyc <= 0)) TAILCALL d_leave(d, cyc, mem, cpu); } GO(d); } while (0)
/* Where the flags are stored. CP: in cpu, LO: f1 to f4 inside the handler (SYNC copies them to cpu) */
#define FL_CP &cpu->n_flag, &cpu->not_z_flag, &cpu->v_flag, &cpu->c_flag
#define FL_LO &f1, &f2, &f3, &f4
#define SYNC (cpu->n_flag = f1, cpu->not_z_flag = f2, cpu->v_flag = f3, cpu->c_flag = f4)
#define NONE (void)0
/* The instruction of d (address p0). If it gave up, put An back (and copy the flags to cpu with sync) and leave it to the original handler */
#define DO_OP(n, IR, p0, FL, sync) uint pc = (p0) + 2; int ab = 0, nu = 0; undo u[2]; { const int cyc0 = cyc; \
    m68k_op_##n(d, mem, cpu, IR, p0, &pc, &cyc, &ab, u, &nu, FL_##FL); \
    if (FS_UNLIKELY(ab == 2)) { if (nu > 1) *u[1].reg = u[1].old; if (nu) *u[0].reg = u[0].old; sync; TAILCALL d_fallback(d, cyc0, mem, cpu); } }
/* Handlers of one instruction: the version that writes N Z V C and the one that does not (only for instructions that write all of N Z V C without reading them = class W) */
#define ONE(fname, n, IR, k, cy) static void fname(ARGS) { const uint pc0 = d->pc; DO_OP(n, IR, pc0, CP, NONE) cyc -= (int)(cy); NEXT_##k(pc0); }
#define NF_W(fname, n, IR, k, cy) static void fname(ARGS) { const uint pc0 = d->pc; uint f1, f2, f3, f4; DO_OP(n, IR, pc0, LO, NONE) cyc -= (int)(cy); NEXT_##k(pc0); }
#define NF_N(fname, n, IR, k, cy)
#define NF_T(fname, n, IR, k, cy)
#define NF_M(fname, n, IR, k, cy)
#define H(n, k, cls, len) ONE(h_##n, n, (uint)d->ir, k, d->cyc) NF_##cls(hn_##n, n, (uint)d->ir, k, d->cyc)
#define S(op, n, k, cls, cy) ONE(s_##op, n, op##u, k, cy) NF_##cls(sn_##op, n, op##u, k, cy)
#include "fs_dec_list.h"
#undef H
#undef S
/* Handlers of a pair of instructions. The class of the first one (W / N / T) decides where it writes the flags. If q = 1, also make the version for when the flags are not needed after the pair */
#define TWO(fname, a, n1, len, c1, b, n2, k2, c2, F1, F2, sync1, sync2) static void fname(ARGS) { const uint pc0 = d->pc; uint f1, f2, f3, f4; \
    { DO_OP(n1, a, pc0, F1, NONE) } cyc -= (c1); d += (len); \
    { const uint pc1 = pc0 + 2 * (len); DO_OP(n2, b, pc1, F2, sync1) sync2; cyc -= (c2); NEXT_##k2(pc1); } }
#define TWO_W(...) TWO_W_(__VA_ARGS__)
#define TWO_W_(a, n1, len, c1, b, n2, k2, c2) TWO(p_##a##b, a##u, n1, len, c1, b##u, n2, k2, c2, LO, LO, SYNC, SYNC)
#define TWO_N(a, n1, len, c1, b, n2, k2, c2) TWO(p_##a##b, a##u, n1, len, c1, b##u, n2, k2, c2, CP, CP, NONE, NONE)
#define TWO_T TWO_N
#define TWON_0(...)
#define TWON_1(cls, ...) TWON_1_##cls(__VA_ARGS__)
#define TWON_1_W(a, n1, len, c1, b, n2, k2, c2) TWO(pn_##a##b, a##u, n1, len, c1, b##u, n2, k2, c2, LO, LO, SYNC, NONE)
#define TWON_1_N(a, n1, len, c1, b, n2, k2, c2) TWO(pn_##a##b, a##u, n1, len, c1, b##u, n2, k2, c2, CP, LO, NONE, NONE)
#define TWON_1_T TWON_1_N
#define P(a, n1, cls, len, c1, b, n2, k2, q, c2) TWO_##cls(a, n1, len, c1, b, n2, k2, c2) TWON_##q(cls, a, n1, len, c1, b, n2, k2, c2)
#include "fs_dec_list.h"
#undef P

/* The lists of handlers. kind: the kind of NEXT_ above; cls: W = writes all of N Z V C without reading them, T = touches neither N Z V C nor memory, M = memory only, N = others */
enum { K_S, K_F, K_C, C_W, C_T, C_M, C_N };
#define ONLY_W(x) x
#define ONLY_N(x) NULL
#define ONLY_T(x) NULL
#define ONLY_M(x) NULL
#define ONLY_1(x) x
#define ONLY_0(x) NULL
static const struct { dfn *fn, *nf; uint8_t kind, cls, len; } h_list[] = {
#define H(n, k, cls, len) {h_##n, ONLY_##cls(hn_##n), K_##k, C_##cls, len},
#include "fs_dec_list.h"
#undef H
};
static const struct { dfn *fn, *nf; uint16_t ir; uint8_t kind, cyc; } s_list[] = {
#define S(op, n, k, cls, cy) {s_##op, ONLY_##cls(sn_##op), op, K_##k, cy},
#include "fs_dec_list.h"
#undef S
};
static const struct { dfn *fn, *nf; uint16_t a, b; uint8_t kind, c1, c2; } p_list[] = {      /* sorted by (a, b) */
#define P(a, n1, cls, len, c1, b, n2, k2, q, c2) {p_##a##b, ONLY_##q(pn_##a##b), a, b, K_##k2, c1, c2},
#include "fs_dec_list.h"
#undef P
};
#define COUNT(x) ((int)(sizeof(x) / sizeof((x)[0])))
static uint16_t h_of[0x10000], s_of[0x10000];                    /* opcode -> index in h_list / s_list + 1 */

/* After running the original handler of m68kops.c: continue from the table */
#define RESUME do { cyc = m68ki_remaining_cycles - GUARD; const uint pc = cpu->pc; if (FS_UNLIKELY(cyc <= 0 || pc >= ROM_END || (pc & 1))) return; \
    d = tbl + (pc >> 1); GO(d); } while (0)
static void d_fallback(ARGS) {
    const uint op = d->ir;
    cpu->ppc = d->pc; cpu->pc = d->pc + 2; cpu->ir = op; m68ki_remaining_cycles = cyc + GUARD;
    m68ki_instruction_jump_table[op]();
    m68ki_remaining_cycles -= CYC_INSTRUCTION[op];
    RESUME;
}
/* The ILLEGAL instruction (stop addresses, marks for the loop fast-forward): call fs_illg directly */
static void d_illegal(ARGS) {
    cpu->ppc = d->pc; cpu->pc = d->pc + 2; cpu->ir = 0x4AFC; m68ki_remaining_cycles = cyc + GUARD;
    if (FS_UNLIKELY(!fs_illg(0x4AFC))) TAILCALL d_fallback(d, cyc, mem, cpu);
    m68ki_remaining_cycles -= CYC_INSTRUCTION[0x4AFC];
    if (FS_UNLIKELY(((const fs_dec *)tbl)->dirty)) return;       /* the input function (Python) changed the P ROM */
    RESUME;
}

/* ---- Decoding (choosing the handler) ---- */
static int in_table(uint a) { return a < ROM_END - TAIL && !(a & 1); }
static int same_block(uint a, uint b) { return !((a ^ b) & ~(BLOCK - 1)); }
/* 1 for a branch whose destination is fixed by the instruction alone (bra bsr bcc dbcc, and jmp jsr to an absolute address); *t receives the destination */
static int target(const dop *d, uint *t) {
    const uint op = d->ir;
    if ((op & 0xF000) == 0x6000) { *t = d->pc + 2 + ((op & 0xFF) ? (uint)(int)(int8_t)op : (uint)(int)(int16_t)d[1].ir); return 1; }
    if ((op & 0xF0F8) == 0x50C8) { *t = d->pc + 2 + (uint)(int)(int16_t)d[1].ir; return 1; }
    if (op == 0x4EF9 || op == 0x4EB9) { *t = (uint)d[1].ir << 16 | d[2].ir; return 1; }
    return 0;
}
/* The destination of a relative branch must be an even address inside the table, because the handler goes to its entry without checking */
static int branch_ok(const dop *d) { uint t; return !target(d, &t) || in_table(t) || d->ir == 0x4EF9 || d->ir == 0x4EB9; }
/* Do the instructions from d on overwrite all of N Z V C before reading them? Instructions that only touch memory also need the flags
   from before them, because an access to unmapped memory stops there without changing the flags */
static int flags_dead(const dop *d) {
    for (int k = 0; k < 12; k++) {
        const uint op = d->ir, h = h_of[op]; uint t;
        if (!h || !in_table(d->pc + 2 * TAIL)) return 0;
        const int cls = h_list[h - 1].cls;
        if (cls == C_W) return 1;
        if (cls == C_T) { d += h_list[h - 1].len; continue; }
        if (((op & 0xFF00) != 0x6000 && op != 0x4EF9) || !target(d, &t) || !in_table(t)) return 0;      /* follow bra and jmp */
        d = tbl + (t >> 1);
    }
    return 0;
}
/* Are N Z V C not needed after the instruction of d? */
static int dead_after(const dop *d) {
    const uint op = d->ir, h = h_of[op]; uint t;
    if (h_list[h - 1].kind == K_S) return flags_dead(d + h_list[h - 1].len);
    if (!target(d, &t) || !in_table(t) || !flags_dead(tbl + (t >> 1))) return 0;
    if ((op & 0xFE00) == 0x6000 || op == 0x4EF9 || op == 0x4EB9) return 1;                                /* bra bsr jmp jsr */
    return flags_dead(d + h_list[h - 1].len);
}
static dfn *choose(const dop *d) {
    const uint op = d->ir, h = h_of[op], s = s_of[op]; uint t;
    if (op == 0x4AFC) return d_illegal;
    if (!h || !branch_ok(d)) return d_fallback;
    const int len = h_list[h - 1].len; const dop *const e = d + len; const uint h2 = h_of[e->ir];
    if (h_list[h - 1].kind == K_S) {
        if (!same_block(d->pc, e->pc)) return d_fallback;        /* crosses a boundary: d_fallback checks the clock cycles */
        if (h2 && branch_ok(e) && in_table(e->pc)) {             /* a pair of instructions? */
            const uint key = op << 16 | e->ir; int lo = 0, hi = COUNT(p_list) - 1;
            while (lo < hi) { const int m = (lo + hi) >> 1; if (((uint)p_list[m].a << 16 | p_list[m].b) < key) lo = m + 1; else hi = m; }
            if (p_list[lo].a == op && p_list[lo].b == e->ir && p_list[lo].c1 == CYC_INSTRUCTION[op] && p_list[lo].c2 == CYC_INSTRUCTION[e->ir]) {
                const int k = p_list[lo].kind;
                if (k == K_C || (same_block(d->pc, e->pc + 2 * h_list[h2 - 1].len) && (k == K_S || (target(e, &t) && same_block(d->pc, t)))))
                    return p_list[lo].nf && dead_after(e) ? p_list[lo].nf : p_list[lo].fn;
            }
        }
    }
    const int nf = h_list[h - 1].nf && dead_after(d);
    if (s && (s_list[s - 1].kind != K_F || (target(d, &t) && same_block(d->pc, t) && same_block(d->pc, e->pc))))
        return nf ? s_list[s - 1].nf : s_list[s - 1].fn;
    return nf ? h_list[h - 1].nf : h_list[h - 1].fn;
}
/* An entry that has not been decoded yet */
static void d_decode(ARGS) {
    dop *const w = (dop *)d;
    w->cyc = CYC_INSTRUCTION[w->ir]; w->fn = choose(d);
    GO(d);
}

/* Did the calls at the end of the handlers really become jumps? If not, every instruction would use up some stack (e.g. in the build
   that records the execution, FS_PGO=gen). Runs 1,000 moveq #0,d0 in a row and compares the stack depth with that of a single one */
static char *depth;
static __attribute__((noinline)) void d_depth(ARGS) { (void)d; (void)cyc; (void)mem; (void)cpu; depth = __builtin_frame_address(0); }
static int tail_ok(void) {
    enum { N = 1000 };
    dop *const t = calloc(N + 1, sizeof(dop)); m68ki_cpu_core c = m68ki_cpu; ptrdiff_t diff;
    if (!t || !h_of[0x7000]) { free(t); return 0; }
    for (int i = 0; i < N; i++) { t[i].fn = h_list[h_of[0x7000] - 1].fn; t[i].ir = 0x7000; }
    t[N].fn = d_depth;
    t[0].fn(t, 0, NULL, &c); diff = (ptrdiff_t)(intptr_t)depth;
    t[N - 1].fn(t + N - 1, 0, NULL, &c); diff -= (ptrdiff_t)(intptr_t)depth;
    free(t);
    return diff > -N && diff < N;
}

/* ---- Used from _tss_fastsim.c ---- */
fs_dec *fs_dec_new(void) {
    static int ready = 0;                                        /* 1: usable, -1: not usable */
    if (!ready) {
        ready = -1;
        if (CPU_TYPE_000 != m68ki_cpu.cpu_type || m68ki_cpu.cyc_bcc_notake_b != (uint)CYC_BCC_NOTAKE_B || m68ki_cpu.cyc_bcc_notake_w != CYC_BCC_NOTAKE_W ||
            m68ki_cpu.cyc_dbcc_f_noexp != (uint)CYC_DBCC_F_NOEXP || m68ki_cpu.cyc_dbcc_f_exp != CYC_DBCC_F_EXP ||
            m68ki_cpu.cyc_scc_r_true != CYC_SCC_R_TRUE || m68ki_cpu.cyc_shift != CYC_SHIFT) return NULL;
        for (int op = 0; op < 0x10000; op++) {
            void (*const f)(void) = m68ki_instruction_jump_table[op];
            if (op && f == m68ki_instruction_jump_table[op - 1]) { h_of[op] = h_of[op - 1]; continue; }
            for (int i = 0; i < COUNT(h_list); i++) if (fs_op_list[i] == f) { h_of[op] = (uint16_t)(i + 1); break; }
        }
        for (int i = 0; i < COUNT(s_list); i++)
            if (h_of[s_list[i].ir] && s_list[i].cyc == CYC_INSTRUCTION[s_list[i].ir]) s_of[s_list[i].ir] = (uint16_t)(i + 1);
        if (tail_ok()) ready = 1;
    }
    fs_dec *t = ready > 0 ? malloc(sizeof(fs_dec)) : NULL;
    if (t) t->dirty = 1;
    return t;
}
void fs_dec_free(fs_dec *t) { free(t); }
void fs_dec_reset(fs_dec *t) { if (t) t->dirty = 1; }
void fs_dec_build(fs_dec *t, const uint8_t *rom) {
    if (!t || !t->dirty) return;
    for (uint i = 0; i < N_OP; i++) {
        dop *const w = &t->op[i];
        w->fn = in_table(2 * i) ? d_decode : d_leave;
        w->ir = (uint16_t)(2 * i < ROM_END ? fs_ld16(rom + 2 * i) : 0); w->cyc = 0; w->pc = 2 * i;
    }
    t->dirty = 0;
}
int fs_dec_execute(fs_dec *t, int num_cycles) {
    m68ki_cpu_core *const cpu = &m68ki_cpu;
    if (RESET_CYCLES) { const int rc = (int)RESET_CYCLES; RESET_CYCLES = 0; num_cycles -= rc; if (num_cycles <= 0) return rc; }
    SET_CYCLES(num_cycles); m68ki_initial_cycles = num_cycles;
    m68ki_check_interrupts();
    if (!CPU_STOPPED) {
        tbl = t->op;
        do {
            if (FS_UNLIKELY(t->dirty)) fs_dec_build(t, g_mem);
            const uint pc = cpu->pc;
            if (in_table(pc) && GET_CYCLES() > GUARD) {
                const dop *d = tbl + (pc >> 1);
                d->fn(d, GET_CYCLES() - GUARD, g_mem, cpu);
            } else {                                             /* one instruction at a time (the same as m68k_execute) */
                cpu->ppc = pc; cpu->ir = fs_fetch_16(pc); cpu->pc = pc + 2;
                m68ki_instruction_jump_table[cpu->ir]();
                m68ki_remaining_cycles -= CYC_INSTRUCTION[cpu->ir];
            }
        } while (GET_CYCLES() > 0);
        cpu->ppc = cpu->pc;
    } else SET_CYCLES(0);
    return m68ki_initial_cycles - GET_CYCLES();
}
#else
fs_dec *fs_dec_new(void) { return NULL; }
void fs_dec_free(fs_dec *t) { (void)t; }
void fs_dec_reset(fs_dec *t) { (void)t; }
void fs_dec_build(fs_dec *t, const unsigned char *rom) { (void)t; (void)rom; }
int fs_dec_execute(fs_dec *t, int num_cycles) { (void)t; (void)num_cycles; return 0; }
#endif
