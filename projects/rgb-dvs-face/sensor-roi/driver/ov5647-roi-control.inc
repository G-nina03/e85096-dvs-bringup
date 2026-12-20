/* SPDX-License-Identifier: GPL-2.0 */
/* Included after ov5647_read/write. No direct access to any other device. */
#include <linux/mutex.h>
#include "ov5647-roi-contract.h"

static DEFINE_MUTEX(ov5647_roi_lock);
static struct ov5647_roi_config ov5647_roi = { 0, 0, 0, 1920, 1080 };
static struct ov5647_roi_config ov5647_roi_applied;
static struct is_device_sensor *ov5647_roi_device;
static struct is_module_enum *ov5647_roi_module;
static struct is_sensor_cfg ov5647_roi_original_cfg;
static unsigned int ov5647_roi_cfg_index;
static unsigned int ov5647_roi_generation;
static bool ov5647_roi_applied_valid;
static bool ov5647_roi_bound;

static void ov5647_roi_update_cfg(void)
{
	struct is_sensor_cfg *cfg;
	unsigned int width, height;
	struct is_device_sensor_peri *peri;

	if (!ov5647_roi_module)
		return;
	cfg = &ov5647_roi_module->cfg[ov5647_roi_cfg_index];
	width = ov5647_roi.enabled ? ov5647_roi.width : 1920;
	height = ov5647_roi.enabled ? ov5647_roi.height : 1080;
	/* Lane format, timing and the original mode ID are retained. */
	*cfg = ov5647_roi_original_cfg;
	cfg->width = width;
	cfg->height = height;
	cfg->input[0].width = width;
	cfg->input[0].height = height;
	cfg->output[0].width = width;
	cfg->output[0].height = height;
	ov5647_roi_device->cfg = NULL;
	clear_bit(IS_SENSOR_S_CONFIG, &ov5647_roi_device->state);
	/* The framework otherwise caches a mode by ID/ex_mode only. Geometry can
	 * change while our mode ID stays2, so force the normal reinitialization. */
	peri = ov5647_roi_module->private_data;
	if (peri) {
		peri->mode_change_first = true;
		peri->cis_global_complete = false;
		peri->cis.need_mode_change = true;
	}
}

static int ov5647_roi_set(const char *value, const struct kernel_param *kp)
{
	struct ov5647_roi_config next = { 1, 0, 0, 0, 0 };
	struct is_device_sensor *device = READ_ONCE(ov5647_roi_device);
	char extra;
	int ret;

	if (sysfs_streq(value, "off")) {
		next.enabled = 0;
		next.width = 1920;
		next.height = 1080;
	} else {
		if (sscanf(value, "%u,%u,%u,%u %c", &next.x, &next.y,
			   &next.width, &next.height, &extra) != 4)
			return -EINVAL;
		ret = ov5647_roi_validate(next.x, next.y, next.width, next.height);
		if (ret)
			return ret;
	}
	/* Same lock order as sensor open: state lock before our private lock. */
	if (device)
		mutex_lock(&device->mlock_state);
	mutex_lock(&ov5647_roi_lock);
	ret = 0;
	if (device && test_bit(IS_SENSOR_OPEN, &device->state)) {
		ret = -EBUSY;
		goto out;
	}
	ov5647_roi = next;
	ov5647_roi_applied_valid = false;
	ov5647_roi_generation++;
	ov5647_roi_update_cfg();
out:
	mutex_unlock(&ov5647_roi_lock);
	if (device)
		mutex_unlock(&device->mlock_state);
	return ret;
}

static int ov5647_roi_get(char *buffer, const struct kernel_param *kp)
{
	int count;

	mutex_lock(&ov5647_roi_lock);
	if (ov5647_roi.enabled)
		count = scnprintf(buffer, PAGE_SIZE, "%u,%u,%u,%u\n", ov5647_roi.x,
			ov5647_roi.y, ov5647_roi.width, ov5647_roi.height);
	else
		count = scnprintf(buffer, PAGE_SIZE, "off\n");
	mutex_unlock(&ov5647_roi_lock);
	return count;
}

static const struct kernel_param_ops ov5647_roi_ops = {
	.set = ov5647_roi_set,
	.get = ov5647_roi_get,
};
module_param_cb(roi, &ov5647_roi_ops, NULL, 0644);
MODULE_PARM_DESC(roi, "Atomic ROI x,y,width,height inside 1920x1080 @30; off restores mode2; change only with sensor closed");
module_param_named(roi_generation, ov5647_roi_generation, uint, 0444);
module_param_named(roi_bound, ov5647_roi_bound, bool, 0444);

static int ov5647_roi_applied_get(char *buffer, const struct kernel_param *kp)
{
	int count;

	mutex_lock(&ov5647_roi_lock);
	if (ov5647_roi_applied_valid)
		count = scnprintf(buffer, PAGE_SIZE, "%u,%u,%u,%u\n",
			ov5647_roi_applied.x, ov5647_roi_applied.y,
			ov5647_roi_applied.width, ov5647_roi_applied.height);
	else
		count = scnprintf(buffer, PAGE_SIZE, "none\n");
	mutex_unlock(&ov5647_roi_lock);
	return count;
}

static const struct kernel_param_ops ov5647_roi_applied_ops = {
	.get = ov5647_roi_applied_get,
};
module_param_cb(roi_applied, &ov5647_roi_applied_ops, NULL, 0444);

static int ov5647_roi_bind(struct is_device_sensor *device,
		struct is_module_enum *module)
{
	int ret = 0;
	unsigned int i;
	bool found = false;

	mutex_lock(&device->mlock_state);
	mutex_lock(&ov5647_roi_lock);
	if (ov5647_roi_device || test_bit(IS_SENSOR_OPEN, &device->state)) {
		ret = -EBUSY;
		goto out;
	}
	if (!module->cfg || !module->cfgs || module->cfgs > 64) {
		pr_err("[OV5647 ROI] invalid cfg count %u\n", module->cfgs);
		ret = -EINVAL;
		goto out;
	}
	for (i = 0; i < module->cfgs; i++) {
		pr_info("[OV5647 ROI] cfg[%u] mode=%u %ux%u @%u\n", i,
			module->cfg[i].mode, module->cfg[i].width,
			module->cfg[i].height, module->cfg[i].framerate);
		if (module->cfg[i].mode == OV5647_ROI_MODE &&
		    module->cfg[i].width == 1920 && module->cfg[i].height == 1080) {
			ov5647_roi_cfg_index = i;
			found = true;
		}
	}
	if (!found) {
		ret = -EINVAL;
		goto out;
	}
	ov5647_roi_original_cfg = module->cfg[ov5647_roi_cfg_index];
	ov5647_roi_device = device;
	ov5647_roi_module = module;
	ov5647_roi_update_cfg();
	ov5647_roi_bound = true;
out:
	mutex_unlock(&ov5647_roi_lock);
	mutex_unlock(&device->mlock_state);
	return ret;
}

static void ov5647_roi_unbind(void)
{
	struct is_device_sensor *device = ov5647_roi_device;

	if (!device)
		return;
	mutex_lock(&device->mlock_state);
	mutex_lock(&ov5647_roi_lock);
	ov5647_roi_module->cfg[ov5647_roi_cfg_index] = ov5647_roi_original_cfg;
	device->cfg = NULL;
	clear_bit(IS_SENSOR_S_CONFIG, &device->state);
	ov5647_roi_module = NULL;
	ov5647_roi_device = NULL;
	ov5647_roi_bound = false;
	ov5647_roi_applied_valid = false;
	mutex_unlock(&ov5647_roi_lock);
	mutex_unlock(&device->mlock_state);
}

static int ov5647_roi_program(struct is_cis *cis)
{
	/* Original 1080p array window includes an 8-pixel sensor margin. */
	const u16 addresses[] = { 0x3800, 0x3802, 0x3804, 0x3806, 0x3808, 0x380a };
	u16 values[ARRAY_SIZE(addresses)];
	u8 actual;
	unsigned int i;
	int ret;

	ov5647_roi_applied_valid = false;
	values[0] = 348 + ov5647_roi.x;
	values[1] = 434 + ov5647_roi.y;
	values[2] = values[0] + ov5647_roi.width + 7;
	values[3] = values[1] + ov5647_roi.height + 7;
	values[4] = ov5647_roi.width;
	values[5] = ov5647_roi.height;
	/* Stop the sensor and park MIPI before changing the frame geometry. */
	ret = ov5647_write(cis, OV5647_REG_SW_STANDBY, 0x00);
	if (ret)
		return ret;
	ret = ov5647_write(cis, OV5647_REG_MIPI_CTRL00, OV5647_MIPI_CTRL00_STREAM_OFF);
	if (ret)
		return ret;
	usleep_range(2000, 3000);
	for (i = 0; i < ARRAY_SIZE(addresses); i++) {
		ret = ov5647_write(cis, addresses[i], values[i] >> 8);
		if (!ret)
			ret = ov5647_write(cis, addresses[i] + 1, values[i] & 0xff);
		if (ret)
			return ret;
	}
	/* A requested setting is not reported as applied until all bytes read back. */
	for (i = 0; i < ARRAY_SIZE(addresses); i++) {
		ret = ov5647_read(cis, addresses[i], &actual);
		if (ret || actual != (values[i] >> 8))
			return ret ? ret : -EIO;
		ret = ov5647_read(cis, addresses[i] + 1, &actual);
		if (ret || actual != (values[i] & 0xff))
			return ret ? ret : -EIO;
	}
	ret = ov5647_write(cis, OV5647_REG_SW_STANDBY, 0x01);
	if (ret)
		return ret;
	ov5647_roi_applied = ov5647_roi;
	ov5647_roi_applied_valid = true;
	pr_info("[OV5647 ROI] verified %u,%u,%u,%u; unchanged 1080p HTS/VTS\n",
		ov5647_roi.x, ov5647_roi.y, ov5647_roi.width, ov5647_roi.height);
	return 0;
}

static int ov5647_roi_stream_check(struct is_cis *cis)
{
	u8 hi, lo;
	unsigned int width, height;
	int ret = 0;

	mutex_lock(&ov5647_roi_lock);
	if (!ov5647_roi.enabled)
		goto out;
	if (!ov5647_roi_applied_valid ||
	    memcmp(&ov5647_roi_applied, &ov5647_roi, sizeof(ov5647_roi)) ||
	    cis->cis_data->cur_width != ov5647_roi.width ||
	    cis->cis_data->cur_height != ov5647_roi.height) {
		ret = -EPIPE;
		goto out;
	}
	ret = ov5647_read(cis, 0x3808, &hi);
	if (!ret)
		ret = ov5647_read(cis, 0x3809, &lo);
	if (ret)
		goto out;
	width = ((unsigned int)hi << 8) | lo;
	ret = ov5647_read(cis, 0x380a, &hi);
	if (!ret)
		ret = ov5647_read(cis, 0x380b, &lo);
	if (ret)
		goto out;
	height = ((unsigned int)hi << 8) | lo;
	if (width != ov5647_roi.width || height != ov5647_roi.height)
		ret = -EPIPE;
out:
	if (ret)
		pr_err("[OV5647 ROI] stream refused: geometry not applied/verified (%d)\n", ret);
	mutex_unlock(&ov5647_roi_lock);
	return ret;
}
