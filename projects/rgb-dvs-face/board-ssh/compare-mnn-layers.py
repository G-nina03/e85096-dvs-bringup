"""Find the first layer whose CPU and GPU output statistics diverge."""
from pathlib import Path


def read(path):
    rows = {}
    for line in path.read_text().splitlines():
        parts = line.split()
        if len(parts) == 7 and parts[0] == "E850_STAT":
            rows[(parts[1], parts[2])] = [float(value) for value in parts[3:]]
    return rows


root = Path.home() / ".e850-star"
cpu = read(root / "mnn-0-0.log")
gpu = read(root / "mnn-6-0.log")
print("Layer statistics", len(cpu), len(gpu))
different = []
for key, reference in cpu.items():
    if key not in gpu:
        continue
    actual = gpu[key]
    error = max(abs(a - b) for a, b in zip(reference[1:], actual[1:]))
    scale = max(1, *(abs(value) for value in reference[1:]))
    if error > 0.01 * scale:
        different.append((key, reference, actual))
for key, reference, actual in different[:8]:
    print("DIFFERENT", key, "CPU", reference, "GPU", actual)
