/* fs_hle.c: 先読みで多く回る小さいループの、何も起きない回を C でまとめて進める */
#ifndef FS_HLE_H
#define FS_HLE_H
#include <stdint.h>
int fs_hle_patch(uint8_t *m, unsigned mask);
void fs_hle_unpatch(uint8_t *m);
int fs_hle_run(unsigned pc);
#endif
