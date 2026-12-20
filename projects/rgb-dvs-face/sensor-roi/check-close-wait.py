"""Regression: an empty cmdline precedes completion of a Linux device close."""
import ast
from pathlib import Path
import signal
from types import SimpleNamespace

source=Path(__file__).with_name('ov-roi-control.py')
node=next(n for n in ast.parse(source.read_text()).body if getattr(n,'name',None)=='stop_sender')


def trial(states,timeout=False):
    records=[]
    clock=SimpleNamespace(now=0,sleeps=0)
    def sleep(seconds):
        clock.now+=seconds
        clock.sleeps+=1
    class StatPath:
        def __init__(self,path):self.path=path
        def __truediv__(self,part):return StatPath(self.path+'/'+part)
        def read_text(self):
            state,start=states.pop(0) if len(states)>1 else states[0]
            return '101 (python worker) '+state+' '+'0 '*18+str(start)+' 0 0'
    calls=[]
    def processes():
        calls.append(1)
        # This mirrors exit_mm: after the first lookup cmdline is gone, although
        # the task can still be alive and closing its V4L2 files.
        return [101] if len(calls)==1 else []
    namespace=dict(Path=StatPath,sender_processes=processes,
                   os=SimpleNamespace(kill=lambda pid,sig:records.append((pid,sig))),
                   signal=signal,time=SimpleNamespace(monotonic=lambda:clock.now,sleep=sleep))
    exec(compile(ast.Module(body=[node],type_ignores=[]),str(source),'exec'),namespace)
    try:
        namespace['stop_sender']()
        assert not timeout
    except RuntimeError:
        assert timeout
    assert records==[(101,signal.SIGTERM)]
    assert len(calls)==1
    return clock.sleeps


assert trial([('R',42),('S',42),('D',42),('Z',42)])==2
assert trial([('R',42),('R',43)])==0  # PID reused; do not wait on another task.
assert trial([('R',42),('D',42)],timeout=True)>100
print('PASS: wait beyond cmdline disappearance through device close; PID reuse; bounded timeout')
