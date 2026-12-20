"""Fetch isolated Mali userspace candidates; verify each Git blob checksum."""
from pathlib import Path
import hashlib
import json
import time
import urllib.request

root = Path(__file__).resolve().parents[1] / 'gpu-runtime' / 'vendor-probe'
root.mkdir(exist_ok=True)

def fetch(url):
    for attempt in range(4):
        try:
            req = urllib.request.Request(url, headers={'User-Agent': 'ondevice-runtime-study'})
            with urllib.request.urlopen(req, timeout=60) as response:
                return response.read()
        except Exception:
            if attempt == 3:
                raise
            time.sleep(2)

index = json.loads(fetch('https://api.github.com/repos/JeffyCN/mirrors/contents/lib/aarch64-linux-gnu?ref=libmali'))
names = ['libmali-bifrost-g52-g13p0-dummy-gbm.so', 'libmali-bifrost-g52-g24p0-dummy.so']
manifest = []
for name in names:
    entry = next(item for item in index if item['name'] == name)
    target = root / name
    data = target.read_bytes() if target.exists() else fetch(entry['download_url'])
    blob = hashlib.sha1(b'blob ' + str(len(data)).encode() + b'\0' + data).hexdigest()
    if blob != entry['sha']:
        raise ValueError('Git blob checksum mismatch')
    target.write_bytes(data)
    manifest.append({'file': name, 'bytes': len(data), 'git_blob_sha1': blob,
                     'sha256': hashlib.sha256(data).hexdigest(), 'url': entry['download_url']})
licence = fetch('https://raw.githubusercontent.com/JeffyCN/mirrors/libmali/END_USER_LICENCE_AGREEMENT.txt')
(root / 'END_USER_LICENCE_AGREEMENT.txt').write_bytes(licence)
(root / 'manifest.json').write_text(json.dumps(manifest, indent=2) + '\n')
print(json.dumps(manifest, indent=2))
