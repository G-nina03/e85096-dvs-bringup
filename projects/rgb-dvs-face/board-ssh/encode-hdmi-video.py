"""Convert an actual recorded HDMI stream to a shareable, timed H.264 MP4."""
import argparse
import json
import os
from pathlib import Path
import subprocess
import re

ROOT=Path(__file__).resolve().parents[1]
parser=argparse.ArgumentParser()
parser.add_argument('metadata',type=Path)
parser.add_argument('--board',action='store_true',help='Use the current, identified Debian project board session')
args=parser.parse_args()
if args.board:
    if Path('/sys/class/net/wlan0/address').read_text().strip()!='00:00:0f:08:f5:4c':
        raise SystemExit('Unexpected project board')
    session=(Path.home()/'.e850-dual/current').read_text().strip()
    if not re.fullmatch(r'/run/e850-dual\.[A-Za-z0-9]{8}',session):
        raise SystemExit('Invalid project session')
    ROOT=Path(session)
metadata=args.metadata.resolve()
if ROOT not in metadata.parents: raise SystemExit('Project input required')
meta=json.loads(metadata.read_text())
if Path(meta['file']).name!=meta['file']: raise SystemExit('Invalid stream filename')
source=metadata.with_name(meta['file'])
rows=meta['frames'];duration=float(meta['duration_s'])
if not rows or not 5<=duration<=10: raise SystemExit('Invalid recording duration')
if not (0<source.stat().st_size==meta['bytes']<=32*1024*1024): raise SystemExit('Invalid stream size')
work=metadata.with_suffix('.frames');work.mkdir(exist_ok=False)
timeline=[]
last=0
with source.open('rb') as stream:
    for i,row in enumerate(rows):
        if row['offset']!=last or not 0<row['bytes']<=10*1024*1024: raise SystemExit('Invalid frame index')
        image=stream.read(row['bytes']);last+=len(image)
        if len(image)!=row['bytes'] or not image.startswith(b'\xff\xd8') or not image.endswith(b'\xff\xd9'):
            raise SystemExit('Truncated JPEG')
        (work/f'frame-{i:04d}.jpg').write_bytes(image)
        timestamp=float(row['monotonic_s'])
        next_time=float(rows[i+1]['monotonic_s']) if i+1<len(rows) else float(rows[0]['monotonic_s'])+duration
        if not 0<next_time-timestamp<=duration: raise SystemExit('Invalid frame timestamps')
        timeline.extend((f"file 'frame-{i:04d}.jpg'",f'duration {next_time-timestamp:.9f}'))
    if stream.read(1): raise SystemExit('Extra stream bytes')
timeline.append(f"file 'frame-{len(rows)-1:04d}.jpg'")
concat=work/'timeline.txt';concat.write_text('\n'.join(timeline)+'\n')
output=metadata.with_suffix('.mp4')
cache=ROOT/('frames/video-temp' if args.board else 'logs/video-temp');cache.mkdir(exist_ok=True)
os.environ['TMPDIR']=str(cache)
subprocess.run(['ffmpeg','-hide_banner','-loglevel','error','-nostdin','-n','-filter_threads','1',
    '-f','concat','-safe','0','-i',str(concat),'-t',str(duration),
    '-vf','scale=in_range=full:out_range=tv,fps=30,format=yuv420p',
    '-c:v','libx264','-threads','2','-preset','veryfast','-crf','18',
    '-pix_fmt','yuv420p','-color_range','tv','-movflags','+faststart',str(output)],check=True)
probe=subprocess.run(['ffprobe','-v','error','-show_entries',
    'stream=codec_name,width,height,pix_fmt,r_frame_rate:format=duration,size',
    '-of','json',str(output)],check=True,capture_output=True,text=True)
report=json.loads(probe.stdout)
report['recorded_frames']=len(rows)
report['recorded_duration_s']=duration
report['note']='MP4 is 30fps; recorded HDMI sampling target was %sfps. Duplicate frames preserve playback time.'%meta['target_fps']
output.with_suffix('.verification.json').write_text(json.dumps(report,indent=2)+'\n')
print(str(output));print(json.dumps(report))
