"""Short camera-free probe of the board's existing DVS recorder ABI."""

import ctypes
import gzip
from pathlib import Path
import tempfile
import time

library = ctypes.CDLL('/usr/local/lib/libdvsview.so')
library.dvs_record.argtypes = [ctypes.c_char_p]
library.dvs_record.restype = ctypes.c_int

with tempfile.TemporaryDirectory(prefix='e850-dvs-record-') as directory:
    path = Path(directory) / 'empty.raw.gz'
    started = library.dvs_record(str(path).encode())
    if started != 0:
        raise RuntimeError(f'dvs_record start returned {started}')
    try:
        time.sleep(0.05)
    finally:
        stopped = library.dvs_record(None)
    if stopped != 0:
        raise RuntimeError(f'dvs_record stop returned {stopped}')
    if not path.is_file():
        raise RuntimeError('No recorder output file')
    raw = gzip.decompress(path.read_bytes())
    print(f'dvs_record start/stop OK; gzip bytes={path.stat().st_size}; '
          f'raw bytes without camera={len(raw)}', flush=True)
