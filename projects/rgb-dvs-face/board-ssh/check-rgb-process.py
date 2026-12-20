"""Actual subprocess: coherent pixels, latest-only handoff, profile reset, teardown."""
import runpy, tempfile, time, json, struct, pathlib, numpy as np
root=pathlib.Path(__file__).resolve().parent
api=runpy.run_path(str(root/'dual-hdmi.py'),run_name='rgb_test')
with tempfile.TemporaryDirectory(dir=root) as tmp:
    session=pathlib.Path(tmp);frames=session/'frames';frames.mkdir()
    (frames/'ov-profile.json').write_text(json.dumps({'profile':'test-a'}))
    worker=api['RgbProcess'](session,root/'dual-hdmi.py')
    def send(sequence,color):
        part=frames/'ov.part';part.write_bytes(struct.pack('!I',sequence)+np.full((480,640,3),color,np.uint8).tobytes());part.replace(frames/'ov.bgr')
    def wait(sequence):
        until=time.monotonic()+5
        while time.monotonic()<until:
            packet=worker.read()
            if packet is not None and packet[0]['sequence']==sequence:return packet
            time.sleep(.01)
        raise AssertionError('RGB worker failed to publish')
    try:
        send(1,10);a=wait(1)
        assert a[0]['points'] is None and np.all(a[1]==10)
        assert np.all(a[2]==0x0a0a0a) and np.array_equal(a[2],a[3])
        # HDMI stalls while producer publishes; no unbounded result backlog.
        for n in range(2,9):send(n,20+n);time.sleep(.04)
        time.sleep(.1);b=wait(8)
        assert np.all(b[1]==28) and np.all(a[1]==10)
        (frames/'ov-profile.json').write_text(json.dumps({'profile':'test-b'}))
        send(1,50);c=wait(1)
        assert c[0]['profile']=='test-b' and np.all(c[1]==50)
    finally:worker.close()
    assert worker.child.poll() is not None and not worker.path.exists()
print('PASS: independent RGB, coherent/latest-only handoff, profile reset and teardown')
