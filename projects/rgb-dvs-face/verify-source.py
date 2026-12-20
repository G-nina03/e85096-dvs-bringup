"""No cameras/network/serial: syntax, excluded data, hashes and synthetic checks."""
from pathlib import Path
import argparse
import ast
import hashlib
import json
import os
import re
import subprocess
import sys

ROOT=Path(__file__).resolve().parent
parser=argparse.ArgumentParser(description=__doc__)
parser.add_argument('--syntax-only',action='store_true')
parser.add_argument('--report',type=Path)
args=parser.parse_args()
files=[p for p in ROOT.rglob('*') if p.is_file() and
       not any(q in ('.venv','cache','__pycache__','build') or q.startswith('.runtime')
               for q in p.relative_to(ROOT).parts)]
py=[p for p in files if p.suffix=='.py']
for p in py:ast.parse(p.read_text(encoding='utf-8-sig'),filename=str(p))
for p in files:
    if p.suffix in ('.npz','.npy','.mp4','.jpg','.png','.pth','.pkl','.onnx','.mnn','.img','.dpapi'):
        raise SystemExit('Unexpected private/generated binary: '+str(p.relative_to(ROOT)))
    if p.suffix in ('.py','.ps1','.sh','.json','.md','.c','.h','.cpp','.inc','.txt'):
        data=p.read_text(encoding='utf-8-sig')
        # These are literal key/PSK material patterns, not generic credential API names.
        if re.search(r'-----BEGIN [A-Z ]*PRIVATE KEY-----|^\s*psk=[0-9a-f]{64}\s*$',data,re.M):
            raise SystemExit('Private material pattern: '+str(p.relative_to(ROOT)))
manifest=ROOT/'source-manifest.json'
if manifest.exists():
    for row in json.loads(manifest.read_text(encoding='utf-8')):
        p=ROOT/row['path']
        if hashlib.sha256(p.read_bytes()).hexdigest()!=row['sha256']:
            raise SystemExit('Manifest mismatch: '+row['path'])
checks=[]
if not args.syntax_only:
    env=os.environ.copy()
    env['PYTHONDONTWRITEBYTECODE']='1'
    env['PYTHONUTF8']='1'
    for relative in ('board-ssh/check-event-fusion.py','board-ssh/check-event-blobs.py',
                     'board-ssh/check-dvs-activity.py','board-ssh/check-fusion-worker.py',
                     'board-ssh/check-fusion-pipe.py','board-ssh/check-hdmi-layout.py',
                     'board-ssh/check-overlay-public.py','calibration/check-solve.py'):
        result=subprocess.run([sys.executable,'-B',str(ROOT/relative)],cwd=ROOT,env=env,
                              capture_output=True,text=True,encoding='utf-8',errors='replace',timeout=90)
        checks.append({'check':relative,'passed':result.returncode==0,
                       'output':result.stdout[-1800:],'errors':result.stderr[-1800:]})
    if not all(c['passed'] for c in checks):
        print(json.dumps(checks,ensure_ascii=False,indent=2))
        raise SystemExit('One or more synthetic checks failed')
report={'scope':'Offline source and synthetic checks; no devices, captures or new face data',
        'python':sys.version.split()[0],'python_files_parsed':len(py),'checks':checks,
        'manifest_checked':manifest.exists()}
if args.report:
    destination=args.report.resolve()
    if not destination.is_relative_to(ROOT):raise SystemExit('Report must stay inside source folder')
    destination.write_text(json.dumps(report,ensure_ascii=False,indent=2)+'\n',encoding='utf-8')
print(json.dumps(report,ensure_ascii=False,indent=2))
