#!/usr/bin/env python3
"""The "no skill" baseline: what a plain prompt usually produces for "blur everything but X".

A box around each object's marked points is followed with OpenCV's MIL tracker on the CPU, and
everything outside the (feathered) box is blurred. It reads the same job.json as blur_video.py,
so both get the same hints.

  python bench/baseline_box.py JOB.json OUT.mp4

SPDX-License-Identifier: AGPL-3.0-or-later
"""
import json, os, shutil, subprocess, sys, time

import cv2
import numpy as np


def main(job, out):
    t0 = time.time()
    J = json.load(open(job, encoding='utf-8'))
    v = J['video'] if os.path.isabs(J['video']) else os.path.join(os.path.dirname(os.path.abspath(job)), J['video'])
    c = cv2.VideoCapture(v)
    W, H, fps = int(c.get(3)), int(c.get(4)), c.get(5) or 30
    n_all = int(c.get(7))
    k = max(W, H) / 1920       # job coordinates are on a copy whose long side is 1920 px
    sigma = float(J.get('sigma', 36)) * max(W, H) / 3840
    objs = []
    for o in J['objects']:
        p = np.array(o['points'], float) * k
        x0, y0 = p.min(0) - 40 * k
        x1, y1 = p.max(0) + 40 * k
        a, b = o.get('range') or (0, n_all - 1)
        objs.append(dict(frame=o['frame'], range=(a, b), box=(int(x0), int(y0), int(x1 - x0), int(y1 - y0)), boxes={}))
    frames_needed = n_all
    # track forwards and backwards from each marked frame
    frames = []
    while True:
        ok, f = c.read()
        if not ok:
            break
        frames.append(cv2.resize(f, (W // 2, H // 2)))      # tracking on half size, as a prompt would to save time
    for o in objs:
        for direction in (1, -1):
            tr = cv2.TrackerMIL_create()
            x, y, w, h = o['box']
            tr.init(frames[o['frame']], (x // 2, y // 2, w // 2, h // 2))
            o['boxes'][o['frame']] = o['box']
            n = o['frame'] + direction
            while o['range'][0] <= n <= o['range'][1] and 0 <= n < len(frames):
                ok, bb = tr.update(frames[n])
                if ok:
                    o['boxes'][n] = tuple(int(q * 2) for q in bb)
                n += direction
    del frames
    ff = shutil.which('ffmpeg') or __import__('imageio_ffmpeg').get_ffmpeg_exe()
    p = subprocess.Popen([ff, '-v', 'error', '-y', '-f', 'rawvideo', '-pix_fmt', 'bgr24', '-s', f'{W}x{H}', '-r', f'{fps}',
                          '-i', '-', '-i', v, '-map', '0:v', '-map', '1:a?', '-c:a', 'copy', '-c:v', 'libx264',
                          '-preset', 'veryfast', '-crf', '18', '-pix_fmt', 'yuv420p', out], stdin=subprocess.PIPE)
    c = cv2.VideoCapture(v)
    n = 0
    while True:
        ok, f = c.read()
        if not ok:
            break
        m = np.zeros((H, W), np.float32)
        for o in objs:
            b = o['boxes'].get(n)
            if b and o['range'][0] <= n <= o['range'][1]:
                x, y, w, h = b
                m[max(0, y):y + h, max(0, x):x + w] = 1
        m = cv2.GaussianBlur(m, (0, 0), 15 * k)[..., None]
        bl = cv2.GaussianBlur(f, (0, 0), sigma)
        p.stdin.write((f * m + bl * (1 - m)).astype(np.uint8).tobytes())
        n += 1
    p.stdin.close()
    p.wait()
    print(f'done: {out}, {n} frames, {time.time() - t0:.0f} s')


if __name__ == '__main__':
    main(*sys.argv[1:3])
