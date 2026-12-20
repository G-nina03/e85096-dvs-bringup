"""Three 4:3 previews and one 4:3 activity view. No runtime graphics libraries."""
import time
import base64
import zlib
import numpy as np


_HUD_LABELS = {
    'raw': '01   OV5647  원본', 'of': '02   OpenFace  얼굴 추적',
    'dvs': '03   DVS  이벤트', 'result': '04   부위별 움직임',
    'legend': '상태: OV  변화량: DVS', 'burst': '국소 움직임 감지',
    'left': '화면 왼쪽 눈', 'right': '화면 오른쪽 눈', 'mouth': '입',
    'eye_open': '눈 뜸', 'eye_closed': '눈 감음',
    'mouth_open': '입 열림', 'mouth_closed': '입 닫힘',
    'part_unknown': '상태 확인 중',
    'LOCAL EVENT BURSTS': '측정 중',
    'DVS TRACKING': 'DVS 움직임 추적 중',
    'OUTSIDE SHARED VIEW': '두 카메라 공통 시야 밖',
    'OUTSIDE CALIBRATED DEPTH': '보정된 거리 범위 밖',
    'DVS RESET': 'DVS 신호 재연결 중',
    'BASELINE WARMUP': '기준값 측정 중',
    'CALIBRATION REQUIRED': '카메라 시점 보정 필요',
    'CALIBRATION INVALID': '보정값 확인 필요',
    'WAITING FOR FACE': '얼굴 대기 중',
    'KEEP CALIBRATED POSE': '두 눈을 노란 원에 맞춰 주세요',
    'HEAD MOTION - SUPPRESSED': '머리 움직임으로 측정 보류',
    'GLOBAL ACTIVITY - SUPPRESSED': '전체 화면 변화로 측정 보류',
    'EVENT CLOCK STALE': 'DVS 시간 확인 필요',
    'NO RECENT DVS EVENTS': 'DVS 수신 대기 중',
    'OV LOST': 'OV5647 수신 대기 중',
    'other': '측정 대기 중',
}
# Packed alpha masks for the captions above and the decimal counter. Regenerate
# with check-hdmi-layout.py --build-labels on Windows, never on the board.
_HUD_BITMAP = (
    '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'
    'fwjqDJCCAz28frb2/wEoVuhT'
)


class HdmiLayout:
    """The caller supplies mirrored OV pixels and the already flipped DVS view.

    All coordinates are expressed in the displayed, mirrored RGB image. Scale
    the entire 16:9 group uniformly and letterbox other monitor aspect ratios.
    """
    _INK = 0xff0b1927
    _WHITE = 0xfff6faff
    _TEAL = 0xff49f8df
    _WARN = 0xffffbe52
    _HOT = 0xffff7245

    def __init__(self, screen, native=None):
        unit = min(screen.shape[1] // 16, screen.shape[0] // 9)
        if unit < 1:
            raise ValueError('Invalid HDMI surface')
        w, h = 4*unit, 3*unit
        self.scale = unit / 120
        self._tags = {}
        self._glyphs = {}
        data = zlib.decompress(base64.b64decode(_HUD_BITMAP))
        # Width: 16 bits, height: 8 bits, quantized antialiasing: 4 bits/pixel.
        start = 0
        for key in [*_HUD_LABELS, *'0123456789.배+']:
            width = int.from_bytes(data[start:start+2], 'little')
            height = data[start+2]
            start += 3
            n = (width * height + 1) // 2
            packed = np.frombuffer(data, np.uint8, n, start)
            start += n
            coverage = np.column_stack((packed >> 4, packed & 15)).ravel()
            a = coverage[:height*width].reshape(height,width)
            nw, nh = self.px(width), self.px(height)
            self._glyphs[key] = a[np.arange(nh)[:,None]*height//nh,
                                  np.arange(nw)*width//nw]
        screen.fill(0xff03080e)
        y, x = (screen.shape[0]-3*h)//2, (screen.shape[1]-4*w)//2
        area = screen[y:y+3*h, x:x+4*w]
        self.previews = [area[i*h:(i+1)*h, :w] for i in range(3)]
        self.main = area[:, w:]
        # Cached separable resampling. Only write to framebuffer memory.
        self._raw = np.empty((480,640), np.uint32)
        self._small = np.empty((480,w), np.uint32)
        self._large = np.empty((480,3*w), np.uint32)
        self._sx = np.arange(w)*640//w
        self._sy = np.arange(h)*480//h
        self._lx = np.arange(3*w)*640//(3*w)
        self._ly = np.arange(3*h)*480//(3*h)
        self._dx = np.arange(w)*960//w
        self._dy = np.arange(h)*720//h
        self._back = np.full(self.main.shape, self._INK, np.uint32)
        self._rects = []
        self._blank = None
        self._last = None
        self.native=native
        if native is not None:
            import ctypes
            native.resize_xrgb.argtypes=[ctypes.c_void_p,ctypes.c_int,ctypes.c_int,ctypes.c_ssize_t,ctypes.c_void_p,ctypes.c_int,ctypes.c_int,ctypes.c_size_t,ctypes.c_uint32]
            native.resize_xrgb.restype=None

    def _resize(self, src, dst, alpha=0):
        self.native.resize_xrgb(src.ctypes.data,src.shape[1],src.shape[0],src.strides[0],dst.ctypes.data,dst.shape[1],dst.shape[0],dst.strides[0],alpha)

    def px(self, value):
        return max(1, round(value*self.scale))

    def _tag(self, key, accent, value=''):
        spec = (key, accent, value)
        if spec in self._tags:
            return self._tags[spec]
        glyph = self._glyphs[key]
        number = np.hstack([self._glyphs[c] for c in value]) if value else None
        pad = self.px(13)
        tw = glyph.shape[1] + pad*2
        if value:
            tw += number.shape[1] + pad
        th = glyph.shape[0] + self.px(16)
        result = np.full((th,tw), self._INK, np.uint32)
        result[:, :self.px(4)] = accent

        def stamp(mask, x, color):
            scale = np.arange(16, dtype=np.uint32)
            ramp = np.full(16, 0xff000000, np.uint32)
            for shift in (0,8,16):
                a, b = self._INK>>shift & 255, color>>shift & 255
                ramp |= ((a*(15-scale) + b*scale + 7)//15) << shift
            y = (th-mask.shape[0])//2
            result[y:y+mask.shape[0],x:x+mask.shape[1]] = ramp[mask]

        stamp(glyph, pad, self._WHITE)
        if value:
            stamp(number, glyph.shape[1]+pad*2, accent)
        if len(self._tags) >= 96:
            del self._tags[next(iter(self._tags))]
        self._tags[spec] = result
        return result

    def _caption(self, target, tag, x, y, remember=False):
        h,w = tag.shape
        if w > target.shape[1] or h > target.shape[0]:
            return
        x = min(max(0,x),target.shape[1]-w)
        y = min(max(0,y),target.shape[0]-h)
        target[y:y+h,x:x+w] = tag
        if remember:
            self._rects.append((x,y,x+w,y+h))

    def _mark(self, rect, i, active, value, part_state=None):
        # Brackets stay on the feature. Move text outwards from the face.
        H,W = self.main.shape
        a,b,c,d = rect
        ink = self._HOT if active else self._TEAL
        label = self._tag(('left','right','mouth')[i],ink,value)
        h,w = label.shape
        margin = self.px(20)
        gap = self.px(42)
        outward = -1 if i==0 or (i==2 and a>W-c) else 1
        side = a if outward < 0 else c
        x = side-w-gap if outward < 0 else side+gap
        # A face by the edge gets an offset label above/below the feature.
        edge = x < margin or x+w+margin > W
        x = min(max(x,margin), W-w-margin)
        mid = (b+d)//2
        y = mid-h//2 + (1 if i==2 else -1)*self.px(28)
        if edge:
            y = d+margin if i==2 else b-h-margin
        y = min(max(y,self.px(82)),H-h-margin)
        p = self.px(3 if active else 2)
        arm = max(1,min((c-a)//3,(d-b)//3,self.px(15)))
        # Bound all leader strokes. Never index across a screen boundary.
        lo = min(a,x)
        hi = max(c,x+w)
        top = min(b,y)
        bottom = max(d,y+h)
        self._rects.append((lo,top,hi,bottom))
        for xx in (a,c-arm):
            for yy in (b,d-p):
                self.main[yy:yy+p,xx:xx+arm] = ink
        for xx in (a,c-p):
            for yy in (b,d-arm):
                self.main[yy:yy+arm,xx:xx+p] = ink
        # L-shaped leader with a short elbow, avoiding the center of the face.
        if edge:
            mx = (a+c)//2
            self.main[min(mid,y+h//2):max(mid,y+h//2),mx:mx+p] = ink
        else:
            end = x+w if outward < 0 else x
            elbow = (side+end)//2
            ly = y+h//2
            self.main[mid:mid+p,min(side,elbow):max(side,elbow)] = ink
            self.main[min(mid,ly):max(mid,ly)+p,elbow:elbow+p] = ink
            self.main[ly:ly+p,min(elbow,end):max(elbow,end)] = ink
        self._caption(self.main,label,x,y)
        if part_state is not None:
            state_key = ('mouth_' if i==2 else 'eye_') + part_state.lower()
            if state_key not in _HUD_LABELS:
                state_key = 'part_unknown'
            state_tag = self._tag(state_key,self._TEAL)
            self._caption(self.main,state_tag,x,y+h+self.px(3),True)

    def _pose_target(self, fusion):
        cal = getattr(fusion, 'calibration', None)
        if not isinstance(cal, dict):
            return None
        try:
            x,y = map(float,cal['face_eye_center_rgb'])
            distance = float(cal['face_eye_distance_rgb'])
        except (KeyError, TypeError, ValueError):
            return None
        if not (0<=x<640 and 0<=y<480 and 0<distance<640):
            return None
        current = getattr(fusion,'current_center',None)
        dot = None
        if current is not None:
            u,v = map(float,current)
            if 0<=u<640 and 0<=v<480:
                dot = (u,v)
        return x,y,distance,dot

    def _guide(self, target):
        x,y,distance,current = target
        H,W = self.main.shape
        scale = W/640
        cx,cy = round(x*scale),round(y*scale)
        half = round(distance*scale/2)
        radius = max(self.px(9),round(.22*half))
        pen = self.px(2)
        # The nominal eye line is horizontal in the calibrated frontal pose.
        # Clip every stroke to its own dirty rectangle for non-fresh redraws.
        a,c = max(0,cx-half-2*radius),min(W,cx+half+2*radius+1)
        b,d = max(0,cy-2*radius),min(H,cy+2*radius+1)
        self._rects.append((a,b,c,d))
        for xx in range(a,c,self.px(12)):
            end = min(c,xx+self.px(6))
            self.main[b:b+pen,xx:end] = self._WARN
            self.main[d-pen:d,xx:end] = self._WARN
        for yy in range(b,d,self.px(12)):
            end = min(d,yy+self.px(6))
            self.main[yy:end,a:a+pen] = self._WARN
            self.main[yy:end,c-pen:c] = self._WARN

        def circle(u,v,r,inner,color):
            left,right = max(0,u-r),min(W,u+r+1)
            top,bottom = max(0,v-r),min(H,v+r+1)
            if left>=right or top>=bottom:
                return
            dy,dx = np.ogrid[top-v:bottom-v,left-u:right-u]
            squared = dy*dy+dx*dx
            self.main[top:bottom,left:right][(squared<=r*r)&(squared>=inner*inner)] = color
            self._rects.append((left,top,right,bottom))

        for u in (cx-half,cx+half):
            circle(u,cy,radius,max(1,radius-self.px(3)),self._WARN)
        if current is not None:
            u,v = (round(q*scale) for q in current)
            circle(u,v,self.px(7),0,self._INK)
            circle(u,v,self.px(5),0,self._TEAL)

    def _hud(self, fusion, now, blank, repaint):
        rois = fusion.rois
        status = 'OV LOST' if blank else fusion.status
        if status == 'LOCAL EVENT BURSTS' and (
                rois is None or not (0 <= now-rois[0] <= .2) or not rois[5]):
            status = 'WAITING FOR FACE'
        valid = status in ('LOCAL EVENT BURSTS','DVS TRACKING')
        active = tuple(map(bool,fusion.active)) if valid else (False,)*3
        ratios = getattr(fusion,'display_ratios', (0,)*3)
        fine = getattr(fusion,'fine_motion',None)
        if valid and fine is not None:
            active = tuple(a or bool(b) for a,b in zip(active,fine.active))
            ratios = [fine.ratios[i] if fine.active[i] else ratios[i] for i in range(3)]
        part = getattr(fusion,'part_states',None)
        part_states = tuple(part.states) if part is not None and valid else (None,)*3
        values = tuple(('99.9+배' if v>99.9 else f'{v:.1f}배')
                       if 0<=v<float('inf') else '' for v in ratios) if valid else ()
        target = self._pose_target(fusion) if status=='KEEP CALIBRATED POSE' else None
        tracker = getattr(fusion,'region_tracker',None)
        motion = ()
        if valid and tracker is not None and tracker.ready:
            motion = tuple(tuple(np.rint(v/10).astype(int)) for v in tracker.velocity)
        nose=getattr(fusion,'nose',None) if valid else None
        nose_state=None if nose is None or not nose['active'] else (tuple(np.rint(nose['polygon']).ravel()),round(nose['ratio'],1),nose['candidate'])
        state = (status,active,values,target,motion,part_states,nose_state)
        if not repaint:
            if self._last == state:
                return
            # Keep DVS responsive between RGB frames and remove expired boxes.
            for x,y,X,Y in self._rects:
                self.main[y:Y,x:X] = self._back[y:Y,x:X]
        self._last = state
        self._rects.clear()
        if target is not None:
            self._guide(target)
        if valid:
            for i, pts in enumerate(rois[1]):
                q = np.asarray(pts)
                if i >= 3 or q.shape!=(4,2) or not np.isfinite(q).all():
                    continue
                p = np.rint(q * (self.main.shape[1]/640)).astype(int)
                a,b = p.min(0).clip(0)
                c,d = p.max(0).clip(0,(self.main.shape[1],self.main.shape[0]))
                if c-a >= self.px(10) and d-b >= self.px(8):
                    self._mark((int(a),int(b),int(c),int(d)),i,active[i],values[i],part_states[i])
                    if motion:
                        vx,vy = tracker.velocity[i]
                        if max(abs(vx),abs(vy)) >= 15:
                            direction = ('RIGHT' if vx>0 else 'LEFT') if abs(vx)>=abs(vy) else ('DOWN' if vy>0 else 'UP')
                            label = f'EV {direction} {round(np.hypot(vx,vy))} PX/S'
                            tx = min(max(0,int(a)),max(0,self.main.shape[1]-len(label)*8))
                            ty = min(self.main.shape[0]-12,max(80,int(d)+4))
                            fusion_text(self.main,label,tx,ty,scale=2)
                            self._rects.append((tx,ty,min(self.main.shape[1],tx+len(label)*8),min(self.main.shape[0],ty+10)))
        if nose_state is not None:
            q=np.asarray(nose['polygon'])*(self.main.shape[1]/640)
            a,b=np.rint(q.min(0)).astype(int);c,d=np.rint(q.max(0)).astype(int)
            a,b=max(0,a),max(0,b);c,d=min(self.main.shape[1],c),min(self.main.shape[0],d)
            if c>a and d>b:
                pen=self.px(2)
                self.main[b:b+pen,a:c]=self._HOT;self.main[d-pen:d,a:c]=self._HOT
                self.main[b:d,a:a+pen]=self._HOT;self.main[b:d,c-pen:c]=self._HOT
                self._rects.append((a,b,c,d))
                label=('FAST NOSE ' if nose['candidate'] else 'NOSE ')+f"{nose['ratio']:.1f}X"
                tx=min(a,max(0,self.main.shape[1]-len(label)*8));ty=max(0,b-12)
                fusion_text(self.main,label,tx,ty,color=self._HOT,scale=2)
                self._rects.append((tx,ty,min(self.main.shape[1],tx+len(label)*8),min(self.main.shape[0],ty+10)))
        accent = self._HOT if any(active) else self._TEAL if valid else self._WARN
        key = 'burst' if any(active) else status if status in _HUD_LABELS else 'other'
        badge = self._tag(key,accent)
        pad = self.px(22)
        heading = self._tag('result',self._TEAL)
        self._caption(self.main,heading,pad,pad,True)
        if valid:
            self._caption(self.main,self._tag('legend',0xff86b3d1),
                          pad+heading.shape[1]+self.px(4),pad,True)
        self._caption(self.main,badge,self.main.shape[1]-pad-badge.shape[1],pad,True)

    def draw_priority(self,fusion,now):
        if self._blank is not False:return False
        urgent=getattr(fusion,'urgent_candidate',None)
        nose=getattr(fusion,'nose',None)
        if not ((urgent is not None and any(urgent)) or (nose is not None and nose.get('candidate'))):return False
        if not 0<=now-getattr(fusion,'observed_monotonic',0)<=.12:return False
        previous=self._last
        self._hud(fusion,now,False,False)
        return self._last!=previous

    def draw(self, raw, annotated, view, fusion, now, fresh, stale):
        timing_start=time.monotonic()
        blank = bool(stale or raw is None)
        repaint = self._blank != blank or (fresh and not blank)
        if repaint:
            self._blank = blank
            if blank:
                self.previews[0].fill(self._INK)
                self.previews[1].fill(self._INK)
                self._back.fill(self._INK)
            elif self.native is not None:
                self._resize(raw,self._back,0xff000000)
                self._resize(raw,self.previews[0],0xff000000)
                self._resize(annotated,self.previews[1],0xff000000)
            else:
                # Add opacity before upscaling, keeping the inputs immutable.
                np.bitwise_or(raw,0xff000000,out=self._raw)
                np.take(self._raw,self._lx,axis=1,out=self._large,mode='clip')
                np.take(self._large,self._ly,axis=0,out=self._back,mode='clip')
                np.take(self._raw,self._sx,axis=1,out=self._small,mode='clip')
                self.previews[0][:] = self._small[self._sy]
                np.take(annotated,self._sx,axis=1,out=self._small,mode='clip')
                np.bitwise_or(self._small[self._sy],0xff000000,out=self.previews[1])
            self.main[:] = self._back
            for i,key in enumerate(('raw','of')):
                self._caption(self.previews[i],self._tag(key,(0xff86bfff,self._TEAL)[i]),
                              self.px(10),self.px(10))
        timing_rgb=time.monotonic()
        if self.native is not None:
            # Signed source stride handles vertically flipped DVS without a copy.
            self._resize(view,self.previews[2])
        elif self.previews[2].shape == (360,480) and view.shape == (720,960):
            self.previews[2][:] = view[::2,::2]
        else:
            self.previews[2][:] = view[self._dy[:,None], self._dx]
        self._caption(self.previews[2],self._tag('dvs',0xffe7c56f),self.px(10),self.px(10))
        timing_dvs=time.monotonic()
        self._hud(fusion, now, blank, repaint)
        self.last_cost=(timing_rgb-timing_start,timing_dvs-timing_rgb,time.monotonic()-timing_dvs)
