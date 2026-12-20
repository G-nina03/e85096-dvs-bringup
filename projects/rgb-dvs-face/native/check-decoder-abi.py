"""Check required exports of an already installed DVS library; no capture."""
import argparse
import ctypes
parser=argparse.ArgumentParser(description=__doc__)
parser.add_argument('library',help='Explicit project decoder .so path')
args=parser.parse_args()
library=ctypes.CDLL(args.library)
names=('dvs_start','dvs_ingest','dvs_stop','dvs_frame','dvs_act_bin','dvs_surface')
missing=[name for name in names if not hasattr(library,name)]
if missing:raise SystemExit('Missing extended decoder exports: '+', '.join(missing))
print('Required exports found. This does not validate sensor input or struct layout.')
