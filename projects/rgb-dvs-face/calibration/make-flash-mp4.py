"""Export a fixed-position blinking 44-dot target as tablet-friendly H.264 MP4."""
from pathlib import Path

import cv2
import numpy as np
from PIL import Image


ROOT = Path(__file__).resolve().parent
GIF = ROOT/'target-flash.gif'
OUTPUT = ROOT/'target-flash-3min-h264.mp4'
FPS = 24
SECONDS = 180

with Image.open(GIF) as animation:
    frames=[]
    for index in range(2):
        animation.seek(index)
        frame=cv2.cvtColor(np.array(animation.convert('RGB')),cv2.COLOR_RGB2BGR)
        frames.append(cv2.resize(frame,(420,594),interpolation=cv2.INTER_AREA))

height,width=frames[0].shape[:2]
writer=cv2.VideoWriter(str(OUTPUT),cv2.VideoWriter_fourcc(*'avc1'),FPS,
                       (width,height))
if not writer.isOpened():
    raise RuntimeError('H.264 MP4 encoder unavailable')
try:
    for index in range(FPS*SECONDS):
        writer.write(frames[(index//2)%2])
finally:
    writer.release()

reader=cv2.VideoCapture(str(OUTPUT))
try:
    if not reader.isOpened():
        raise RuntimeError('Encoded MP4 could not be opened')
    fourcc=int(reader.get(cv2.CAP_PROP_FOURCC))
    codec=''.join(chr((fourcc>>(8*index))&255) for index in range(4))
    count=int(reader.get(cv2.CAP_PROP_FRAME_COUNT))
    okay,first=reader.read()
    reader.set(cv2.CAP_PROP_POS_FRAMES,3)
    second_ok,second=reader.read()
    if not okay or not second_ok or codec.lower() not in ('h264','avc1'):
        raise RuntimeError(f'Unexpected readback: {codec} {count} frames')
    pixel=(51*2,42*2)
    contrast=abs(float(first[pixel][0])-float(second[pixel][0]))
    if count < FPS*SECONDS*.9 or contrast < 40:
        raise RuntimeError(f'Blink not preserved: {count} frames, {contrast} contrast')
finally:
    reader.release()
print(f'{OUTPUT} | {codec} | {count} frames | {SECONDS}s | '
      f'{OUTPUT.stat().st_size} bytes | blink contrast {contrast:.0f}')
