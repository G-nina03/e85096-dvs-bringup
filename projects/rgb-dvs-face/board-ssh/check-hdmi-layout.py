"""Offline four-view compositor checks. Pillow is optional for preview/build only."""
import argparse
import base64
from pathlib import Path
import runpy
import time
from types import SimpleNamespace
import zlib

import numpy as np


HERE = Path(__file__).resolve().parent
SOURCE = HERE/'hdmi-layout.py'
parser = argparse.ArgumentParser()
parser.add_argument('--build-labels', action='store_true')
parser.add_argument('--preview', action='store_true')
args = parser.parse_args()


def build_labels():
    from PIL import Image, ImageDraw, ImageFont
    labels = runpy.run_path(str(SOURCE))['_HUD_LABELS']
    data = bytearray()
    for key in [*labels,*'0123456789.배+']:
        sz = 19 if key in ('raw','of','dvs') else 23
        font = ImageFont.truetype('C:/Windows/Fonts/malgunbd.ttf',sz)
        text = labels.get(key,key)
        w,h = int(font.getlength(text)+.99)+1,sz+6
        art = Image.new('L',(w,h))
        ImageDraw.Draw(art).text((0,h//2-1),text,fill=255,font=font,anchor='lm')
        coverage = np.asarray(art).ravel() >> 4
        if len(coverage)%2:
            coverage = np.append(coverage,np.uint8(0))
        data += w.to_bytes(2,'little')+bytes((h,))
        data += ((coverage[::2]<<4) | coverage[1::2]).tobytes()
    b64 = base64.b64encode(zlib.compress(data,9)).decode('ascii')
    source = SOURCE.read_text(encoding='utf-8')
    start = source.index('_HUD_BITMAP = (') + len('_HUD_BITMAP = (')
    end = source.index('\n)',start)
    encoded = ''.join("\n    '"+b64[i:i+96]+"'" for i in range(0,len(b64),96))
    SOURCE.write_text(source[:start]+encoded+source[end:],encoding='utf-8',newline='\n')


if args.build_labels:
    build_labels()
HdmiLayout = runpy.run_path(str(SOURCE))['HdmiLayout']


def rect(cx,cy,rx,ry):
    return np.array([[cx-rx,cy-ry],[cx+rx,cy-ry],[cx+rx,cy+ry],[cx-rx,cy+ry]])


def render():
    y,x = np.ogrid[:480,:640]
    base = np.full((480,640),0x25344b,np.uint32)
    face = ((x-320)/97)**2 + ((y-192)/132)**2
    base[((x-320)/220)**2 + ((y-512)/176)**2 < 1] = 0x42617f
    base[face < 1] = 0xb4a499
    base[(face<1)&(y<103)] = 0x372e32
    base[((x-320)/32)**2 + ((y-251)/8)**2 < 1] = 0x884442
    for cx in (278,362):
        base[((x-cx)/17)**2 + ((y-170)/7)**2 < 1] = 0x182826
    base[186:215,318:323] = 0x997970
    annotated = base.copy()
    annotated[(face<1.025)&(face>.975)]=0x58ff7d
    for cx in (278,362):
        eye = ((x-cx)/19)**2 + ((y-170)/10)**2
        annotated[(eye<1.25)&(eye>.8)] = 0x58ff7d
    annotated[[48,338],207:433] = 0x2bdcff
    annotated[48:339,[207,432]] = 0x2bdcff
    dvs = np.full((720,960),0xff000000,np.uint32)
    small = np.diff(base[::1,::1].astype(float),axis=1,prepend=0)
    sampled=small[np.arange(360)[:,None]*4//3,np.arange(480)*4//3]
    dvs[::2,::2][sampled>0]=0xff00ff00
    dvs[::2,::2][sampled<0]=0xffff0000
    return base,annotated,dvs


raw,marked,dvs = render()
rois = (10,[rect(278,170,28,14),rect(362,170,28,14),rect(320,251,41,21)],None,None,None,True)
fusion = SimpleNamespace(status='LOCAL EVENT BURSTS',rois=rois,
                         active=[False,True,False],display_ratios=[1.3,4.2,.9])
initial = raw.copy()
for ww,hh in ((1920,1080),(1280,720),(1280,1024),(640,480)):
    surface = np.zeros((hh,ww+12),np.uint32)
    screen = surface[:,:ww]
    layout = HdmiLayout(screen)
    layout.draw(None,None,dvs,fusion,9,False,True)
    assert not (screen==layout._HOT).any()
    layout.draw(raw,marked,dvs,fusion,10,True,False)
    assert (screen==layout._HOT).any()
    assert not (layout.previews[0]==0xff2bdcff).any()
    assert (layout.previews[1]==0xff2bdcff).any()
    assert np.array_equal(raw, initial)
    if ww==1920:
        assert screen[90,585] == raw[40,46] | 0xff000000
        assert layout.main.shape == (1080,1440)
        assert layout.previews[2][65,125] == dvs[130,250]
        if args.preview:
            from PIL import Image
            preview = Image.fromarray(screen.copy().view(np.uint8).reshape(hh,ww,4)[:,:,2::-1])
            preview.save(HERE.parent/'logs'/'hdmi-layout-demo.png')
        start = time.perf_counter()
        for _ in range(20):
            layout.draw(raw,marked,dvs,fusion,10,True,False)
        print('Local full redraw %.2f ms' % ((time.perf_counter()-start)*50))
    layout.draw(raw,marked,dvs,fusion,10.21,False,False)
    assert not (screen==layout._HOT).any()
    assert np.array_equal(layout.main[layout.px(90):],layout._back[layout.px(90):])
    fusion.status='HEAD MOTION - SUPPRESSED'
    layout.draw(raw,marked,dvs,fusion,10.11,False,False)
    assert not (screen==layout._HOT).any()
    fusion.status='KEEP CALIBRATED POSE'
    fusion.calibration=dict(face_eye_center_rgb=[365.,206.],face_eye_distance_rgb=92.)
    fusion.current_center=np.array([320.,170.])
    layout.draw(raw,marked,dvs,fusion,10.11,False,False)
    scale=layout.main.shape[1]/640
    dot=round(170*scale),round(320*scale)
    assert layout.main[dot] == layout._TEAL
    assert (layout.main[layout.px(90):]==layout._WARN).any()
    if ww==1920 and args.preview:
        preview = Image.fromarray(screen.copy().view(np.uint8).reshape(hh,ww,4)[:,:,2::-1])
        preview.save(HERE.parent/'logs'/'hdmi-pose-demo.png')
    fusion.current_center=None
    layout.draw(raw,marked,dvs,fusion,10.11,False,False)
    assert layout.main[dot] == layout._back[dot]
    fusion.calibration['face_eye_center_rgb']=[639.,478.]
    layout.draw(raw,marked,dvs,fusion,10.11,False,False)
    fusion.status='WAITING FOR FACE'
    layout.draw(raw,marked,dvs,fusion,10.11,False,False)
    assert np.array_equal(layout.main[layout.px(90):],layout._back[layout.px(90):])
    fusion.status='LOCAL EVENT BURSTS'
    layout.draw(raw,marked,dvs,fusion,10.12,False,False)
    assert (screen==layout._HOT).any()
    layout.draw(raw,marked,dvs,fusion,12.3,False,True)
    assert (layout.main[layout.px(90):] ==layout._INK).all()
    assert not surface[:,ww:].any()
print('PASS: orientation, 4:3, alerts, raw preview isolation, pose guide, stale signals, stride')
