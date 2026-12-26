/*
 * tss_fastsim: 68000 memory reads and writes (the same work as m68k_read_memory_* etc. in _tss_fastsim.c),
 * used directly from Musashi's CPU code (m68kops.c / m68kcpu.c, which include m68kcpu.h) (2026-12-08).
 * The mapping table is a fixed array (no pointer load), and 2 / 4 bytes are read and written at once.
 * The results are the same (fault outside mapped areas; writes to ROM areas are discarded).
 */
#ifndef FS_MEM_H
#define FS_MEM_H
#include <stdint.h>
#include <string.h>

#define FS_PAGE_SHIFT 12
extern uint8_t *g_mem;
extern uint8_t g_mapped_tab[1u << (24 - FS_PAGE_SHIFT)];   /* mapping of the current Core (copied by activate / map in _tss_fastsim.c) */
extern const uint8_t *g_readonly;
extern long long *g_rom_writes;
void fs_fault(void);
/* number of 1 bits (for the clock cycles of mulu / muls) */
static inline unsigned fs_popcount(unsigned x) {
    x -= x >> 1 & 0x55555555u; x = (x & 0x33333333u) + (x >> 2 & 0x33333333u);
    return ((x + (x >> 4)) & 0x0F0F0F0Fu) * 0x01010101u >> 24;
}

#if defined(_MSC_VER)
#include <stdlib.h>
#define FS_UNLIKELY(x) (x)
#define FS_INLINE __forceinline
#define FS_SLOW __declspec(noinline)
#define FS_BSWAP16(x) _byteswap_ushort(x)
#define FS_BSWAP32(x) _byteswap_ulong(x)
#else
#define FS_UNLIKELY(x) __builtin_expect(!!(x), 0)
#define FS_INLINE inline __attribute__((always_inline))
#define FS_SLOW __attribute__((noinline, unused))
#define FS_BSWAP16(x) __builtin_bswap16(x)
#define FS_BSWAP32(x) __builtin_bswap32(x)
#endif

/* 2 / 4 bytes in big-endian order (68000) */
static inline unsigned fs_ld16(const uint8_t *p) { uint16_t w; memcpy(&w, p, 2); return FS_BSWAP16(w); }
static inline unsigned fs_ld32(const uint8_t *p) { uint32_t w; memcpy(&w, p, 4); return FS_BSWAP32(w); }
static inline void fs_st16(uint8_t *p, unsigned v) { uint16_t w = FS_BSWAP16((uint16_t)v); memcpy(p, &w, 2); }
static inline void fs_st32(uint8_t *p, unsigned v) { uint32_t w = FS_BSWAP32((uint32_t)v); memcpy(p, &w, 4); }

static inline int fs_mapped(unsigned a) { return g_mapped_tab[(a & 0xFFFFFF) >> FS_PAGE_SHIFT]; }
static inline int fs_rom_write(unsigned a) {
    if (!FS_UNLIKELY(g_readonly[(a & 0xFFFFFF) >> FS_PAGE_SHIFT])) return 0;
    (*g_rom_writes)++;
    return 1;
}
/* Reads and writes that look up the mapping table (for addresses that do not fit the fast path below) */
static FS_SLOW unsigned fs_read_8_slow(unsigned a) {
    a &= 0xFFFFFF;
    if (FS_UNLIKELY(!fs_mapped(a))) { fs_fault(); return 0; }
    return g_mem[a];
}
static FS_SLOW unsigned fs_read_16_slow(unsigned a) {
    a &= 0xFFFFFF;
    if (FS_UNLIKELY(!fs_mapped(a) || ((a & 0xFFF) == 0xFFF && !fs_mapped(a + 1)))) { fs_fault(); return 0; }
    return fs_ld16(g_mem + a);
}
static FS_SLOW unsigned fs_read_32_slow(unsigned a) {
    a &= 0xFFFFFF;
    if (FS_UNLIKELY(!fs_mapped(a) || ((a & 0xFFF) > 0xFFC && !fs_mapped(a + 3)))) { fs_fault(); return 0; }
    return fs_ld32(g_mem + a);
}
static FS_SLOW void fs_write_8_slow(unsigned a, unsigned v) {
    a &= 0xFFFFFF;
    if (FS_UNLIKELY(!fs_mapped(a))) { fs_fault(); return; }
    if (fs_rom_write(a)) return;
    g_mem[a] = (uint8_t)v;
}
static FS_SLOW void fs_write_16_slow(unsigned a, unsigned v) {
    a &= 0xFFFFFF;
    if (FS_UNLIKELY(!fs_mapped(a) || ((a & 0xFFF) == 0xFFF && !fs_mapped(a + 1)))) { fs_fault(); return; }
    if (fs_rom_write(a)) return;
    fs_st16(g_mem + a, v);
}
static FS_SLOW void fs_write_32_slow(unsigned a, unsigned v) {
    a &= 0xFFFFFF;
    if (FS_UNLIKELY(!fs_mapped(a) || ((a & 0xFFF) > 0xFFC && !fs_mapped(a + 3)))) { fs_fault(); return; }
    if (fs_rom_write(a)) return;
    fs_st32(g_mem + a, v);
}

/* Fast path (2026-12-23): work RAM ($100000-$10FFFF) and the fixed P ROM area ($000000-$0FFFFF; read only) are accessed after checking only
   the address range. g_fs_fast is 1 when both are fully mapped and RAM is writable (fast_check in _tss_fastsim.c) */
extern int g_fs_fast;
#define FS_LIKELY(x) (!FS_UNLIKELY(!(x)))
#define FS_IN_RAM(a, n) FS_LIKELY((a) - 0x100000u <= 0x10000u - (n) && g_fs_fast)
#define FS_IN_ROM(a, n) FS_LIKELY((a) <= 0x100000u - (n) && g_fs_fast)
static FS_INLINE unsigned fs_read_8(unsigned a) {
    a &= 0xFFFFFF;
    if (FS_IN_RAM(a, 1u)) return g_mem[a];
    if (FS_IN_ROM(a, 1u)) return g_mem[a];
    return fs_read_8_slow(a);
}
static FS_INLINE unsigned fs_read_16(unsigned a) {
    a &= 0xFFFFFF;
    if (FS_IN_RAM(a, 2u)) return fs_ld16(g_mem + a);
    if (FS_IN_ROM(a, 2u)) return fs_ld16(g_mem + a);
    return fs_read_16_slow(a);
}
static FS_INLINE unsigned fs_read_32(unsigned a) {
    a &= 0xFFFFFF;
    if (FS_IN_RAM(a, 4u)) return fs_ld32(g_mem + a);
    if (FS_IN_ROM(a, 4u)) return fs_ld32(g_mem + a);
    return fs_read_32_slow(a);
}
static FS_INLINE void fs_write_8(unsigned a, unsigned v) {
    a &= 0xFFFFFF;
    if (FS_IN_RAM(a, 1u)) { g_mem[a] = (uint8_t)v; return; }
    fs_write_8_slow(a, v);
}
static FS_INLINE void fs_write_16(unsigned a, unsigned v) {
    a &= 0xFFFFFF;
    if (FS_IN_RAM(a, 2u)) { fs_st16(g_mem + a, v); return; }
    fs_write_16_slow(a, v);
}
static FS_INLINE void fs_write_32(unsigned a, unsigned v) {
    a &= 0xFFFFFF;
    if (FS_IN_RAM(a, 4u)) { fs_st32(g_mem + a, v); return; }
    fs_write_32_slow(a, v);
}
/* Instruction fetch (almost always from the fixed P ROM area) */
static FS_INLINE unsigned fs_fetch_16(unsigned a) {
    a &= 0xFFFFFF;
    if (FS_IN_ROM(a, 2u)) return fs_ld16(g_mem + a);
    return fs_read_16_slow(a);
}
/* Instruction fetch (almost always from the fixed P ROM area) */
static FS_INLINE unsigned fs_fetch_32(unsigned a) {
    a &= 0xFFFFFF;
    if (FS_IN_ROM(a, 4u)) return fs_ld32(g_mem + a);
    return fs_read_32_slow(a);
}
#endif
