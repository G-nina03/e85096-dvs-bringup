"""Download a private Debian cross toolchain and MNN into the project."""
import gzip
import hashlib
from pathlib import Path
import subprocess
import tarfile
import urllib.request
import time

ROOT = Path(__file__).resolve().parents[1]
DEST = ROOT / "gpu-runtime"
DEST.mkdir(exist_ok=True)


def download(url, path):
    if not path.exists():
        print("Downloading", path.name, flush=True)
        for attempt in range(4):
            try:
                with urllib.request.urlopen(url, timeout=90) as response, path.with_suffix(".part").open("wb") as output:
                    while data := response.read(1024 * 1024):
                        output.write(data)
                path.with_suffix(".part").replace(path)
                break
            except OSError:
                if attempt == 3:
                    raise
                time.sleep(2)
    return path


index = download("https://deb.debian.org/debian/dists/bookworm/main/binary-amd64/Packages.gz",
                 DEST / "debian-bookworm-amd64-Packages.gz")
packages = {}
for entry in gzip.decompress(index.read_bytes()).decode().split("\n\n"):
    fields = dict(line.split(": ", 1) for line in entry.splitlines() if ": " in line and not line.startswith(" "))
    if "Package" in fields:
        packages[fields["Package"]] = fields
names = ("gcc-12-aarch64-linux-gnu", "g++-12-aarch64-linux-gnu", "cpp-12-aarch64-linux-gnu",
         "gcc-12-cross-base", "libgcc-12-dev-arm64-cross", "libstdc++-12-dev-arm64-cross",
         "libstdc++6-arm64-cross", "libgcc-s1-arm64-cross", "libc6-arm64-cross",
         "libc6-dev-arm64-cross", "linux-libc-dev-arm64-cross", "binutils-aarch64-linux-gnu",
         "libbinutils", "libegl-dev", "libgles-dev", "libglvnd-core-dev", "libgl-dev", "libglx-dev")
toolchain = DEST / "toolchain"
toolchain.mkdir(exist_ok=True)
for name in names:
    info = packages[name]
    archive = download("https://deb.debian.org/debian/" + info["Filename"], DEST / Path(info["Filename"]).name)
    if hashlib.sha256(archive.read_bytes()).hexdigest() != info["SHA256"]:
        raise RuntimeError("Package checksum mismatch: " + name)
    subprocess.run(["dpkg-deb", "-x", str(archive), str(toolchain)], check=True)
index_arm = download("https://deb.debian.org/debian/dists/bookworm/main/binary-arm64/Packages.gz",
                     DEST / "debian-bookworm-arm64-Packages.gz")
for entry in gzip.decompress(index_arm.read_bytes()).decode().split("\n\n"):
    fields = dict(line.split(": ", 1) for line in entry.splitlines() if ": " in line and not line.startswith(" "))
    if fields.get("Package") in ("libegl1", "libgles2"):
        archive = download("https://deb.debian.org/debian/" + fields["Filename"], DEST / Path(fields["Filename"]).name)
        if hashlib.sha256(archive.read_bytes()).hexdigest() != fields["SHA256"]:
            raise RuntimeError("ARM library checksum mismatch")
        subprocess.run(["dpkg-deb", "-x", str(archive), str(toolchain)], check=True)
source = download("https://codeload.github.com/alibaba/MNN/tar.gz/refs/tags/3.0.4", DEST / "MNN-3.0.4.tar.gz")
if not (DEST / "MNN-3.0.4" / "CMakeLists.txt").exists():
    with tarfile.open(source) as archive:
        archive.extractall(DEST, filter="data")
print("Private toolchain and MNN sources ready", flush=True)
