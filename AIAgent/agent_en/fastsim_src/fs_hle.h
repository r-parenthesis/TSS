/* fs_hle.c: fast-forward in C the uneventful iterations of small loops that run often in the lookahead */
#ifndef FS_HLE_H
#define FS_HLE_H
#include <stdint.h>
int fs_hle_patch(uint8_t *m, unsigned mask);
void fs_hle_unpatch(uint8_t *m);
int fs_hle_run(unsigned pc);
#endif
