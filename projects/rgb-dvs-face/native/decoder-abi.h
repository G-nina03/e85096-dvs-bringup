/* Recorded application ABI, not an implementation of the native decoder. */
#ifndef E850_RECORDED_DECODER_ABI_H
#define E850_RECORDED_DECODER_ABI_H
#include <stdint.h>
struct e850_event_bin {
    uint64_t cur;
    int64_t t0, tu, out;
    uint32_t start, last, flags, step, gap, pad;
}; /* Python ctypes.sizeof(EventBin) == 56 */
/* counts: uint32_t[2][120][160], native 6x6-pixel cells; step typically 20000us */
int dvs_act_bin(struct e850_event_bin *state, void *counts);
int dvs_surface(uint32_t timestamp, int duration_us, void *surface, void *info);
void *dvs_frame(int *width, int *height, int *stride_bytes);
#endif
