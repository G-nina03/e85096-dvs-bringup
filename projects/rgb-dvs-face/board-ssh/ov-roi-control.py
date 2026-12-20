"""Project-only ROI configuration on the COM5 board; no other device/port use."""
import argparse
import errno
import json
import os
from pathlib import Path
import signal
import subprocess
import time

BASE=Path('/tmp/ondevice-ssh')
PARAM=Path('/sys/module/is_cis_ov5647/parameters')
PEER='fe80::200:fff:fe08:f54c%wlan0'


def ssh(command,**kwargs):
    return subprocess.run([str(BASE/'loader'),'--library-path',str(BASE),str(BASE/'dbclient'),
                           '-T','-p','22','-i',str(BASE/'ina_ed25519'),'-l','ina',PEER,command],
                          timeout=20,**kwargs)


def validate(values):
    x,y,w,h=values
    if not (320<=w<=1920 and 240<=h<=1080 and w%32==0 and h%2==0 and
            x>=0 and y>=0 and x%2==0 and y%2==0 and x<=1920-w and y<=1080-h):
        raise ValueError('ROI must fit 1920x1080; x/y even, width multiple32, height even; minimum320x240')
    return values


def sender_processes():
    result=[]
    for directory in Path('/proc').glob('[0-9]*'):
        try:
            arguments=(directory/'cmdline').read_bytes().split(b'\0')
            if b'/tmp/ondevice-ssh/ov-stream.py' in arguments:
                result.append(int(directory.name))
        except (OSError,ValueError):
            pass
    return result


def stop_sender():
    # Linux clears /proc/PID/cmdline during exit_mm, before exit_files has
    # completed a driver's potentially slow close(). Track the original task
    # through to zombie/death instead of treating an empty cmdline as closure.
    def identity(pid):
        try:
            tail=(Path('/proc')/str(pid)/'stat').read_text().rpartition(')')[2].split()
            return tail[0],tail[19]
        except (OSError,IndexError):
            return None
    pending={pid:identity(pid) for pid in sender_processes()}
    for pid in pending:
        try:
            # Background ash jobs ignore SIGINT. The capture program explicitly
            # maps SIGTERM to KeyboardInterrupt so its STREAMOFF/finally runs.
            os.kill(pid,signal.SIGTERM)
        except ProcessLookupError:
            pass
    deadline=time.monotonic()+35
    while pending:
        for pid,original in list(pending.items()):
            current=identity(pid)
            if (current is None or current[0] in ('Z','X') or original is None
                    or current[1]!=original[1]):
                del pending[pid]
        if not pending:
            break
        if time.monotonic()>deadline:
            raise RuntimeError('Project camera has not closed; ROI was not changed')
        time.sleep(.2)


def start_sender():
    remote='set -eu; test "$(cat /sys/class/net/wlan0/address)" = 00:00:0f:08:f5:4c; d=$(cat ~/.e850-dual/current); test ! -e "$d/stopped" && test -d "$d/frames"'
    checked=ssh(remote,stdin=subprocess.DEVNULL,stdout=subprocess.DEVNULL,stderr=subprocess.PIPE)
    if checked.returncode:
        return dict(restarted=False,reason='HDMI service is stopped; authenticate with start-dual-hdmi.sh keep')
    started=time.strftime('%Y%m%d-%H%M%S')
    logs=BASE/('roi-stream-'+started)
    logs.mkdir(mode=0o700,exist_ok=False)
    sender_log=(logs/'ov.log').open('wb')
    relay_log=(logs/'relay.log').open('wb')
    sender=subprocess.Popen(['/opt/e850-hdmi-runtime/python-arm64.sh','-B',str(BASE/'ov-stream.py')],
                            cwd='/opt/e850-hdmi-runtime',stdin=subprocess.DEVNULL,
                            stdout=subprocess.PIPE,stderr=sender_log,start_new_session=True)
    command='set -eu; test "$(cat /sys/class/net/wlan0/address)" = 00:00:0f:08:f5:4c; d=$(cat ~/.e850-dual/current); test ! -e "$d/stopped" && exec python3 -B ~/.e850-dual/dual-hdmi.py relay "$d"'
    relay=subprocess.Popen([str(BASE/'loader'),'--library-path',str(BASE),str(BASE/'dbclient'),
                            '-T','-p','22','-i',str(BASE/'ina_ed25519'),'-l','ina',PEER,command],
                           stdin=sender.stdout,stdout=subprocess.DEVNULL,stderr=relay_log,start_new_session=True)
    sender.stdout.close()
    sender_log.close(); relay_log.close()
    return dict(restarted=True,sender_pid=sender.pid,relay_pid=relay.pid,logs=str(logs))


def main():
    parser=argparse.ArgumentParser()
    parser.add_argument('--roi',help='x,y,width,height in unmirrored 1080p pixel coordinates')
    parser.add_argument('--restart',action='store_true')
    parser.add_argument('--status',action='store_true')
    args=parser.parse_args()
    if args.status:
        print('ROI_STATUS '+json.dumps({name:(PARAM/name).read_text().strip() for name in
              ('roi','roi_applied','roi_bound','roi_generation')}),flush=True)
        return
    if args.roi:
        values=validate(tuple(map(int,args.roi.split(','))))
    elif (BASE/'ov-roi.json').exists():
        values=validate(tuple(json.loads((BASE/'ov-roi.json').read_text(encoding='utf-8-sig'))['roi']))
    else:
        values=(320,120,1280,960)
    stop_sender()
    if not (PARAM/'roi_bound').exists():
        subprocess.run(['sh',str(BASE/'load-roi-driver.sh')],check=True)
    if (PARAM/'roi_bound').read_text().strip()!='Y':
        raise RuntimeError('ROI module did not bind to OV5647')
    value=','.join(map(str,values))
    deadline=time.monotonic()+10
    while True:
        try:
            (PARAM/'roi').write_text(value)
            break
        except OSError as error:
            if error.errno!=errno.EBUSY or time.monotonic()>=deadline:
                raise
            time.sleep(.2)
    if (PARAM/'roi').read_text().strip()!=value:
        raise RuntimeError('ROI setting readback differs')
    result=dict(roi=list(values),fps_mode=30,profile='sensor-roi-v1:'+value,
                sensor_output=list(values[2:]),processing_canvas=[640,480])
    temporary=BASE/'ov-roi.next'
    temporary.write_text(json.dumps(result))
    temporary.replace(BASE/'ov-roi.json')
    if args.restart:
        result.update(start_sender())
    else:
        result['restarted']=False
    print('ROI_CONFIGURED '+json.dumps(result),flush=True)


if __name__=='__main__':
    main()
