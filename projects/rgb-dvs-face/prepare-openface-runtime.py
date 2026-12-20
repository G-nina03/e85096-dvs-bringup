"""Disable redundant backbone download in the user's project-local package."""
from pathlib import Path
import importlib.util

root=Path(__file__).resolve().parent
spec=importlib.util.find_spec('openface')
if spec is None or not spec.submodule_search_locations:
    raise SystemExit('Install openface-test==0.1.26 first')
package=Path(next(iter(spec.submodule_search_locations))).resolve()
if not package.is_relative_to(root):
    raise SystemExit('Refusing to edit outside this project; use its .venv or .runtime')
target=package/'model/MTL.py'
text=target.read_text(encoding='utf-8')
before='timm.create_model(base_model_name, pretrained=True)'
after='timm.create_model(base_model_name, pretrained=False)'
if text.count(before)==1:
    target.write_text(text.replace(before,after),encoding='utf-8',newline='\n')
elif text.count(after)!=1:
    raise SystemExit('Unexpected MTL initialization; inspect the upstream version')
print('Project-local MTL initialization ready; final checkpoint weights unchanged')
