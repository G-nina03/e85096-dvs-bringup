"""Offline checks for the optional COM5 protocol. No camera or port is opened."""
import hashlib
import io
import json
import os
from pathlib import Path
import runpy
import sys
import tempfile
import time
from types import SimpleNamespace
from unittest.mock import MagicMock, patch


ROOT = Path(__file__).resolve().parents[1]
server = runpy.run_path(str(ROOT / "board-ssh/fusion-pipe.py"))
with patch.dict(sys.modules, {name: MagicMock() for name in
                              ("cv2", "numpy", "torch", "serial", "reproduce_image")}):
    pc = runpy.run_path(str(ROOT / "OpenFace-3.0/live_com5.py"))
header = pc["PIPE_HEADER"]
assert server["CHUNK"] == pc["PAIR_CHUNK"]


def packet(action, data=b""):
    return header.pack(action, len(data)) + data


class RecordedPort:
    def __init__(self, requests, responses):
        self.expected = io.BytesIO(requests)
        self.received = io.BytesIO(responses)
        assert self.received.readline() == pc["FUSION_READY"]

    def write(self, block):
        assert self.expected.read(len(block)) == block

    def read(self, size):
        return self.received.read(min(2501, size))


with tempfile.TemporaryDirectory(dir=ROOT / "board-ssh") as folder:
    directory = Path(folder)
    frames = directory / "frames"
    frames.mkdir()
    (directory / "display.log").write_bytes(b"HDMI draws 12.6/s\n")
    (frames / "fusion-status.json").write_text(json.dumps(dict(
        status="LOCAL EVENT BURSTS", bins=5, bursts=2, updated_monotonic=time.monotonic())))
    pair = b"PK\x03\x04" + os.urandom(650005)
    chunks = b"".join(packet(7, server["OFFSET"].pack(offset))
                      for offset in range(0, len(pair), server["CHUNK"]))
    first = packet(7, server["OFFSET"].pack(0))
    requests = packet(4) + packet(5) + packet(1) + packet(6) + first + chunks + packet(3)
    output = io.BytesIO()
    encoder = SimpleNamespace(get=lambda: (123, b"JPEG"))
    with patch("select.select", return_value=([1], [], [])), patch.dict(
            server["serve"].__globals__, {"capture_pair": lambda path: pair}):
        server["serve"](directory, io.BytesIO(requests), output, encoder,
                        {"FACE_FRAME": pc["FRAME_SEQUENCE"]})
    responses = bytearray(output.getvalue())
    # Damage a chunk in transit and require the retry before committing the file.
    responses[responses.index(pair[:128]) + 20] ^= 1
    port = RecordedPort(requests, responses)
    assert pc["display_status"](port) == "HDMI draws 12.6/s"
    status = json.loads(pc["fusion_request"](port, 5, 4096))
    assert status["bins"] == 5 and status["bursts"] == 2 and "status_age_ms" in status
    assert pc["pipe_request"](port, 1)[:2] == (123, b"JPEG")
    target = directory / "sample.npz"
    target.write_bytes(b"previous pair")
    with patch.dict(pc["fetch_pair"].__globals__, {"STOP_FILE": directory / "stop"}):
        pc["fetch_pair"](port, target)
        assert target.read_bytes() == pair
        responses[responses.index(hashlib.sha256(pair).digest())] ^= 1
        start = responses.index(header.pack(6, 36))
        bad = RecordedPort(packet(6) + first + chunks, pc["FUSION_READY"] + responses[start:])
        target.write_bytes(b"previous pair")
        pc["fetch_pair"](bad, target)
        assert target.read_bytes() == b"previous pair"
    port.write(packet(3))
    assert not port.expected.read() and not port.received.read()
    print("PASS HDMI, live DVS status, preview JPEG, chunk retry and SHA256 rejection")
    options=b'{"duration_s":8,"fps":15}'
    requests=packet(8,options)+packet(9)+packet(3)
    output=io.BytesIO()
    with patch('select.select',return_value=([1],[],[])):
        server['serve'](directory,io.BytesIO(requests),output,encoder,{})
    assert json.loads((frames/'hdmi-video.request').read_text())==json.loads(options)
    port=RecordedPort(requests,output.getvalue())
    assert json.loads(pc['fusion_request'](port,8,512,options))['requested']
    assert json.loads(pc['fusion_request'](port,9,4096))['state']=='idle'
    port.write(packet(3))
    print('PASS explicit HDMI recording request and status; no camera opened')
