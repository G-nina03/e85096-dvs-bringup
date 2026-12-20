"""Offline paired-point calibration; reads/writes only this project's artifacts."""
import argparse
import base64
import json
import os
from pathlib import Path
import time
import queue
import subprocess
import threading

os.environ.setdefault('OMP_NUM_THREADS', '1')
import cv2
import numpy as np

cv2.setNumThreads(1)
ROOT = Path(__file__).resolve().parents[1]
LABELS = ['화면 왼쪽 눈 바깥쪽', '화면 왼쪽 눈 안쪽', '화면 오른쪽 눈 안쪽',
          '화면 오른쪽 눈 바깥쪽', '입 왼쪽 끝', '입 오른쪽 끝',
          '코끝 (검증용)', '턱 끝 (검증용)']


def fit_calibration(rgb, dvs, rgb_size=(320,240), rgb_profile=None):
    rgb, dvs = np.asarray(rgb, float), np.asarray(dvs, float)
    if rgb.shape != (8, 2) or dvs.shape != (8, 2):
        raise ValueError('8쌍의 대응점이 필요합니다.')
    h, inliers = cv2.findHomography(rgb[:6], dvs[:6], cv2.RANSAC, 8)
    if h is None or inliers.sum() < 6:
        raise ValueError('6개 보정점이 하나의 변환에 맞지 않습니다. 대응점을 다시 확인하세요.')
    projected = cv2.perspectiveTransform(rgb[None].astype(np.float64), h)[0]
    errors = np.linalg.norm(projected-dvs, axis=1)
    fit_rms = float(np.sqrt(np.mean(errors[:6]**2)))
    if fit_rms > 12 or max(errors[6:]) > 18:
        raise ValueError(f'보정 오차가 큽니다. 학습 RMS {fit_rms:.1f}px, 별도 검증 {errors[6:].round(1)}px. '
                         '점을 재선택하거나 카메라 시점을 더 가깝게 맞추세요.')
    eye_centers = np.stack((rgb[:2].mean(axis=0), rgb[2:4].mean(axis=0)))
    return dict(version=1, homography=h.tolist(), rgb_size=list(rgb_size), rgb_profile=rgb_profile, dvs_size=[960, 720],
                rgb_horizontal_flip=True, dvs_vertical_flip=True, fit_rms_px=fit_rms,
                validation_errors_px=errors[6:].tolist(), source_points=rgb.tolist(),
                target_points=dvs.tolist(), face_eye_distance_rgb=float(np.linalg.norm(eye_centers[0]-eye_centers[1])),
                face_eye_center_rgb=eye_centers.mean(axis=0).tolist(),
                created_utc=time.strftime('%Y-%m-%dT%H:%M:%SZ', time.gmtime()),
                method='face-plane homography; six fit points + two held-out points',
                rgb_exposure_synchronized=False)


def run(snapshot, output):
    import tkinter as tk
    from tkinter import messagebox
    for p in (snapshot, output):
        if not p.resolve().is_relative_to(ROOT):
            raise ValueError('프로젝트 내부 파일만 사용합니다.')
    def read_images():
        nonlocal rgb_size, rgb_profile
        with np.load(snapshot, allow_pickle=False) as data:
            rgb, dvs = data['rgb'][:, :, ::-1], data['dvs']
            rgb_size = (rgb.shape[1],rgb.shape[0])
            rgb_profile = str(data['rgb_profile']) if 'rgb_profile' in data.files else None
            if not bool(data['dvs_vertical_flip']):
                raise ValueError('DVS 상하반전 상태가 다릅니다.')
            if 'dvs_color' not in data.files:
                raise ValueError('컬러 DVS 캡처가 없습니다. 새 HDMI 서비스를 적용한 뒤 다시 촬영하세요.')
            color = data['dvs_color']
            if color.shape != (720, 960, 3) or color.dtype != np.uint8:
                raise ValueError('컬러 DVS 영상 형식이 다릅니다.')
        return [rgb, color], int(np.count_nonzero(dvs))
    rgb_size, rgb_profile = None, None
    images, activity = read_images()
    window = tk.Tk()
    window.title('OV5647 ↔ 컬러 DVS 얼굴 위치 보정 — 재촬영 / 8쌍 선택')
    def show_window():
        # A hidden console launcher must not hide the interactive Tk window.
        window.withdraw()
        window.deiconify()
        window.lift()
        if os.name == 'nt':
            import ctypes
            user32 = ctypes.windll.user32
            user32.GetAncestor.argtypes = [ctypes.c_void_p, ctypes.c_uint]
            user32.GetAncestor.restype = ctypes.c_void_p
            user32.ShowWindow.argtypes = [ctypes.c_void_p, ctypes.c_int]
            handle = user32.GetAncestor(window.winfo_id(), 2)
            user32.ShowWindow(handle, 9)
    window.after(200, show_window)
    status = tk.StringVar()
    tk.Label(window, text='왼쪽 RGB에서 지점 클릭 → 오른쪽 DVS에서 같은 지점 클릭. 카메라/얼굴의 위치를 유지하세요.',
             font=('Malgun Gothic', 11)).pack()
    tk.Label(window, text='지점 이름은 RGB 화면 기준입니다. DVS에서 좌우가 반대로 보이면, 사람의 실제 같은 부위를 선택하세요.',
             font=('Malgun Gothic', 10), fg='#a03020').pack()
    tk.Label(window, text='DVS: 초록 ON / 빨강 OFF 이벤트 (실제 사물의 색이 아님). 재촬영 시 얼굴을 정면에 두고 작게 움직여 주세요.',
             font=('Malgun Gothic', 10)).pack()
    canvas = tk.Canvas(window, width=1280, height=480, bg='black')
    canvas.pack()
    pictures = []
    def redraw_images():
        pictures.clear()
        canvas.delete('photo')
        for i, image in enumerate(images):
            image = cv2.resize(image, (640, 480), interpolation=cv2.INTER_NEAREST)
            ok, encoded = cv2.imencode('.png', image[:, :, ::-1])
            photo = tk.PhotoImage(data=base64.b64encode(encoded).decode())
            pictures.append(photo)
            canvas.create_image(i*640, 0, image=photo, anchor='nw', tags='photo')
        canvas.tag_lower('photo')
    redraw_images()
    selected = [[], []]
    side = 0
    busy = False

    def refresh():
        nonlocal side
        side = 0 if len(selected[0]) == len(selected[1]) else 1
        n = len(selected[1])
        status.set('8쌍 완료. 저장을 누르면 별도 2개 지점으로 오차를 검증합니다.' if n == 8 else
                   f'{n+1}/8: {LABELS[n]} — ' + ('왼쪽 RGB 클릭' if side == 0 else '오른쪽 DVS 클릭'))
        canvas.delete('marker')
        for s in (0, 1):
            for j, (x, y) in enumerate(selected[s]):
                xx = x * (640/rgb_size[0] if s == 0 else 2/3) + 640*s
                yy = y * (480/rgb_size[1] if s == 0 else 2/3)
                canvas.create_oval(xx-4, yy-4, xx+4, yy+4, outline='#ffdf20', width=2, tags='marker')
                canvas.create_text(xx+9, yy-9, text=str(j+1), fill='#ffdf20', tags='marker')

    def click(event):
        if busy or len(selected[1]) >= 8 or int(event.x >= 640) != side:
            return
        x = event.x - side*640
        fx = rgb_size[0]/640 if side == 0 else 1.5
        fy = rgb_size[1]/480 if side == 0 else 1.5
        selected[side].append([x*fx, event.y*fy])
        refresh()

    def undo():
        if busy:
            return
        if len(selected[0]) > len(selected[1]):
            selected[0].pop()
        elif selected[1]:
            selected[1].pop()
        refresh()

    def save():
        if busy:
            return
        try:
            data = fit_calibration(*selected,rgb_size=rgb_size,rgb_profile=rgb_profile)
            data['snapshot'] = snapshot.name
            import hashlib
            data['snapshot_sha256'] = hashlib.sha256(snapshot.read_bytes()).hexdigest()
            output.write_text(json.dumps(data, indent=2), encoding='utf-8')
            messagebox.showinfo('저장 완료', f'검증 오차: {np.round(data["validation_errors_px"], 1)} DVS px\n'
                                '보정값을 프로젝트 폴더에 저장했습니다. 채팅에 ㅇ을 보내주세요.')
            window.destroy()
        except ValueError as error:
            messagebox.showerror('보정 확인 필요', str(error))

    results = queue.Queue()
    def capture_worker():
        try:
            result = subprocess.run(['pwsh', '-NoProfile', '-ExecutionPolicy', 'Bypass', '-File',
                                     str(ROOT/'board-ssh/Get-FusionSnapshot.ps1'), '-Output', str(snapshot)],
                                    cwd=ROOT, capture_output=True, timeout=105,
                                    creationflags=getattr(subprocess, 'CREATE_NO_WINDOW', 0))
            if result.returncode:
                raise RuntimeError(result.stderr.decode('utf-8', errors='replace')[-1500:])
            results.put(None)
        except Exception as error:
            results.put(str(error))

    def check_capture():
        nonlocal busy, images
        try:
            error = results.get_nowait()
        except queue.Empty:
            window.after(100, check_capture)
            return
        busy = False
        retake_button.config(state='normal')
        if error:
            messagebox.showerror('재촬영 실패', error)
        else:
            try:
                images, activity = read_images()
                selected[0].clear()
                selected[1].clear()
                redraw_images()
                if activity < 200:
                    messagebox.showwarning('움직임 부족', 'DVS 윤곽이 약합니다. 얼굴을 조금 움직이며 다시 촬영하세요.')
            except ValueError as error:
                messagebox.showerror('새 영상 확인 필요', str(error))
        refresh()

    def countdown(remaining):
        if remaining:
            status.set(f'{remaining}초 후 촬영 — 정면을 보며 얼굴을 조금 움직여 주세요.')
            window.after(1000, lambda: countdown(remaining-1))
        else:
            status.set('컬러 DVS와 RGB 영상을 받는 중…')
            threading.Thread(target=capture_worker, daemon=True).start()
            window.after(100, check_capture)

    def retake():
        nonlocal busy
        if busy:
            return
        busy = True
        retake_button.config(state='disabled')
        countdown(3)

    canvas.bind('<Button-1>', click)
    tk.Label(window, textvariable=status, font=('Malgun Gothic', 12)).pack(pady=8)
    buttons = tk.Frame(window)
    buttons.pack()
    retake_button = tk.Button(buttons, text='3초 후 다시 촬영 (선택 초기화)', command=retake)
    retake_button.pack(side='left', padx=10)
    tk.Button(buttons, text='마지막 클릭 취소', command=undo).pack(side='left', padx=10)
    tk.Button(buttons, text='검증 후 저장', command=save).pack(side='left', padx=10)
    tk.Button(buttons, text='닫기', command=window.destroy).pack(side='left', padx=10)
    refresh()
    window.mainloop()


if __name__ == '__main__':
    parser = argparse.ArgumentParser()
    parser.add_argument('snapshot', type=Path)
    parser.add_argument('--output', type=Path, default=ROOT/'board-ssh/fusion-calibration.json')
    args = parser.parse_args()
    run(args.snapshot, args.output)
