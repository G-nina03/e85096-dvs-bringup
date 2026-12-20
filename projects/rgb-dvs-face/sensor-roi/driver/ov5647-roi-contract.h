/* SPDX-License-Identifier: GPL-2.0 */
#ifndef OV5647_ROI_CONTRACT_H
#define OV5647_ROI_CONTRACT_H

#ifdef __KERNEL__
#include <linux/errno.h>
#else
#include <errno.h>
#endif

#define OV5647_ROI_BASE_WIDTH 1920U
#define OV5647_ROI_BASE_HEIGHT 1080U
#define OV5647_ROI_MIN_WIDTH 320U
#define OV5647_ROI_MIN_HEIGHT 240U
#define OV5647_ROI_WIDTH_ALIGN 32U
#define OV5647_ROI_MODE 2U

struct ov5647_roi_config {
	unsigned int enabled;
	unsigned int x, y, width, height;
};

static inline int ov5647_roi_validate(unsigned int x, unsigned int y,
		unsigned int width, unsigned int height)
{
	if (width < OV5647_ROI_MIN_WIDTH || height < OV5647_ROI_MIN_HEIGHT ||
	    width > OV5647_ROI_BASE_WIDTH || height > OV5647_ROI_BASE_HEIGHT)
		return -EINVAL;
	/* BGGR phase is preserved; require conservative Pablo line alignment. */
	if ((x & 1U) || (y & 1U) || (height & 1U) ||
	    width % OV5647_ROI_WIDTH_ALIGN)
		return -EINVAL;
	/* Subtraction after size validation avoids unsigned overflow. */
	if (x > OV5647_ROI_BASE_WIDTH - width ||
	    y > OV5647_ROI_BASE_HEIGHT - height)
		return -EINVAL;
	return 0;
}
#endif
