/* Boundary tests compile the exact validation used by the kernel driver. */
#include <assert.h>
#include <limits.h>
#include <stdio.h>
#include "driver/ov5647-roi-contract.h"

int main(void)
{
	assert(!ov5647_roi_validate(320,120,1280,960));
	assert(!ov5647_roi_validate(0,0,1920,1080));
	assert(!ov5647_roi_validate(640,360,640,480));
	assert(!ov5647_roi_validate(2,2,320,240));
	assert(ov5647_roi_validate(1,0,640,480));
	assert(ov5647_roi_validate(0,1,640,480));
	assert(ov5647_roi_validate(0,0,641,480));
	assert(ov5647_roi_validate(0,0,640,481));
	assert(ov5647_roi_validate(0,0,288,480));
	assert(ov5647_roi_validate(0,0,640,238));
	assert(ov5647_roi_validate(642,0,1280,960));
	assert(ov5647_roi_validate(0,122,1280,960));
	assert(ov5647_roi_validate(UINT_MAX,0,640,480));
	assert(ov5647_roi_validate(0,UINT_MAX,640,480));
	assert(ov5647_roi_validate(0,0,UINT_MAX,480));
	puts("PASS: valid rectangles; Bayer/line alignment; dimensions; edge/overflow rejection");
	return 0;
}
