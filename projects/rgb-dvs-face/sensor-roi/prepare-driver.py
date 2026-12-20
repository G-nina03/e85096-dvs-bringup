"""Generate the ROI variant while keeping the original CIS driver unchanged."""
from pathlib import Path
import difflib

base=Path(__file__).resolve().parent
directory=base/'driver'
original=(directory/'is-cis-ov5647.original.c').read_text()
text=original

def replace(old,new):
    global text
    if text.count(old)!=1:
        raise RuntimeError('Unexpected driver source near '+repr(old[:70]))
    text=text.replace(old,new)

replace('static void ov5647_set_mode_data(cis_shared_data *d, u32 mode)',
        '#include "ov5647-roi-control.inc"\n\nstatic void ov5647_set_mode_data(cis_shared_data *d, u32 mode)')
replace('d->cur_width = ov5647_modes[mode].width;',
        'd->cur_width = (mode == OV5647_ROI_MODE && ov5647_roi.enabled) ? ov5647_roi.width : ov5647_modes[mode].width;')
replace('d->cur_height = ov5647_modes[mode].height;',
        'd->cur_height = (mode == OV5647_ROI_MODE && ov5647_roi.enabled) ? ov5647_roi.height : ov5647_modes[mode].height;')
replace('static int sensor_ov5647_cis_mode_change(struct v4l2_subdev *subdev, u32 mode)',
        'static int sensor_ov5647_cis_mode_change_unlocked(struct v4l2_subdev *subdev, u32 mode)')
replace('\tov5647_set_mode_data(cis->cis_data, mode);',
        '\tov5647_roi_applied_valid = false;\n'
        '\tif (mode == OV5647_ROI_MODE && ov5647_roi.enabled) {\n'
        '\t\tret = ov5647_roi_program(cis);\n\t\tif (ret)\n\t\t\treturn ret;\n\t}\n'
        '\tov5647_set_mode_data(cis->cis_data, mode);')
replace('static struct is_cis_ops cis_ops = {', '''static int sensor_ov5647_cis_mode_change(struct v4l2_subdev *subdev, u32 mode)
{
	int ret;
	mutex_lock(&ov5647_roi_lock);
	ret = sensor_ov5647_cis_mode_change_unlocked(subdev, mode);
	mutex_unlock(&ov5647_roi_lock);
	return ret;
}

static struct is_cis_ops cis_ops = {''')
replace('\t/* Continuous MIPI clock: only BUS_IDLE, no clock-lane gating. */',
        '\tret = ov5647_roi_stream_check(cis);\n\tif (ret)\n\t\treturn ret;\n\n'
        '\t/* Continuous MIPI clock: only BUS_IDLE, no clock-lane gating. */')
replace('\tprobe_info("%s: OV5647 bound to sensor instance %u, addr 0x%02x\\n",',
        '\tret = ov5647_roi_bind(device, sensor_peri->module);\n'
        '\tif (ret) {\n\t\tsensor_peri->subdev_cis = NULL;\n'
        '\t\tcis->subdev = NULL;\n\t\tkfree(cis->cis_data);\n'
        '\t\tcis->cis_data = NULL;\n\t\ti2c_set_clientdata(client, NULL);\n'
        '\t\tkfree(subdev_cis);\n\t\treturn ret;\n\t}\n'
        '\tprobe_info("%s: OV5647 bound to sensor instance %u, addr 0x%02x\\n",')
replace('static const struct of_device_id sensor_cis_ov5647_match[] = {', '''static int cis_ov5647_remove(struct i2c_client *client)
{
	struct v4l2_subdev *subdev = i2c_get_clientdata(client);
	struct is_cis *cis;
	struct is_device_sensor_peri *peri;

	ov5647_roi_unbind();
	if (!subdev)
		return 0;
	cis = v4l2_get_subdevdata(subdev);
	peri = container_of(cis, struct is_device_sensor_peri, cis);
	v4l2_device_unregister_subdev(subdev);
	peri->subdev_cis = NULL;
	cis->subdev = NULL;
	cis->cis_ops = NULL;
	kfree(cis->cis_data);
	cis->cis_data = NULL;
	i2c_set_clientdata(client, NULL);
	kfree(subdev);
	return 0;
}

static const struct of_device_id sensor_cis_ov5647_match[] = {''')
replace('\t.probe = cis_ov5647_probe,','\t.probe = cis_ov5647_probe,\n\t.remove = cis_ov5647_remove,')
(directory/'is-cis-ov5647.c').write_text(text)
(base/'driver-change.patch').write_text(''.join(difflib.unified_diff(original.splitlines(True),text.splitlines(True),
    fromfile='original/is-cis-ov5647.c',tofile='roi/is-cis-ov5647.c')))
print('Generated ROI CIS driver and review patch')
