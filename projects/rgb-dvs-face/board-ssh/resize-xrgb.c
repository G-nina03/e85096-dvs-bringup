#include <stdint.h>
#include <stddef.h>
#include <string.h>
/* Exact floor nearest-neighbour; row strides are bytes. No framebuffer reads. */
void resize_xrgb(const uint32_t *src, int sw, int sh, ptrdiff_t ss,
                 uint32_t *dst, int dw, int dh, size_t ds, uint32_t alpha) {
    if(sw<=0||sh<=0||dw<=0||dh<=0||dw>8192)return;
    int map[8192];
    for(int x=0;x<dw;x++)map[x]=(int)((int64_t)x*sw/dw);
    for(int y=0;y<dh;y++) {
        int sy=(int)((int64_t)y*sh/dh);
        uint32_t *out=(uint32_t*)((char*)dst+y*ds);
        const uint32_t *in=(const uint32_t*)((const char*)src+sy*ss);
        for(int x=0;x<dw;x++)out[x]=in[map[x]]|alpha;
    }
}
void copy_xrgb(const void *src, void *dst, int width, int height, size_t ss, size_t ds) {
    if(ss==ds && ss==(size_t)width*4) {memcpy(dst,src,ss*height);return;}
    for(int y=0;y<height;y++)memcpy((char*)dst+y*ds,(const char*)src+y*ss,(size_t)width*4);
}
