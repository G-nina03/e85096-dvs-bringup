"""Count executed STAR convolution MACs independently of the MNN runtime."""
from collections import Counter
import json
from pathlib import Path
import numpy as np
import torch
from reproduce_image import import_models, load_star

root = Path(__file__).resolve().parent
output = root / 'results' / 'star-benchmark'
torch.set_num_threads(2)
torch.set_num_interop_threads(1)
_, landmark_type, _ = import_models()
network = load_star(root / 'weights', output, landmark_type).alignment.alignment.eval()
layers = []
handles = []
for name, module in network.named_modules():
    if isinstance(module, torch.nn.Conv2d):
        def hook(mod, inputs, result, name=name):
            mac = result.numel() * (mod.in_channels // mod.groups) * mod.kernel_size[0] * mod.kernel_size[1]
            layers.append({'name': name, 'input': list(inputs[0].shape), 'output': list(result.shape), 'mac': mac})
        handles.append(module.register_forward_hook(hook))
crop = np.load(output / 'star-reference.npz', allow_pickle=False)['face_crop']
with torch.inference_mode():
    network(torch.from_numpy(crop))
for handle in handles:
    handle.remove()
report = {'input_nchw': list(crop.shape), 'parameters': sum(p.numel() for p in network.parameters()),
    'convolution_calls': len(layers), 'convolution_mac': sum(layer['mac'] for layer in layers),
    'convolution_flops_if_multiply_and_add_count_separately': 2 * sum(layer['mac'] for layer in layers),
    'stacks': network.nstack, 'layers': layers}
(output / 'star-work-analysis.json').write_text(json.dumps(report, indent=2) + '\n')
print(json.dumps({key: value for key, value in report.items() if key != 'layers'}, indent=2))
