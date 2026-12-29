#!/usr/bin/env python3
"""Keep chosen objects sharp in a video and blur everything else.

  python blur_video.py sheet  VIDEO OUT.jpg [--n 16]    contact sheet with frame numbers
  python blur_video.py frame  VIDEO N OUT.png           one frame with a coordinate grid
  python blur_video.py run    JOB.json [--limit A B]    segment, blur, export
  python blur_video.py click  VIDEO                     pick objects with the mouse, then run
  python blur_video.py watch  FOLDER                    run every FOLDER/<name>/job.json that appears
  python blur_video.py info                             show the graphics card and the settings it gets

JOB.json: {"video": "in.mp4", "out": "in_blur.mp4", "sigma": 36, "quality": "auto",
           "objects": [{"name": "device", "frame": 120, "points": [[x, y], ...], "negative": [[x, y], ...],
                        "range": [first, last], "fill_holes": true}],
           "roi": [x0, y0, x1, y1]}
Points use the coordinates of the "frame" command (a copy whose long side is 1920 px). "sigma" is the blur radius in pixels
for a video whose long side is 3840 px. "roi" (optional) is a window that holds all objects in every frame: only it is
searched, which gives finer edges for small or thin objects. "quality" is auto, best, balanced, fast or light.
"step" (optional): segment every n-th frame only and follow the motion in between; by default about 8 frames per second.
The full job format is in references/job-format.md next to SKILL.md.

Environment: LVB_MASKS=1 also saves the masks next to the output as <out>.masks.npz (for debugging).\nLVB_DEVICE=cpu runs everything on the CPU even when a graphics card is there (for speed comparisons).

SPDX-License-Identifier: AGPL-3.0-or-later
"""
import argparse, contextlib, itertools, json, os, queue, re, shutil, subprocess, sys, threading, time
from collections import Counter
from concurrent.futures import ThreadPoolExecutor

__version__ = '1.0.0'

# Apple GPUs: let PyTorch run the few operations it lacks there on the CPU instead of failing.
os.environ.setdefault('PYTORCH_ENABLE_MPS_FALLBACK', '1')

try:
    import cv2
    import numpy as np
except ImportError as _e:      # reported by need() when a command runs, so that --help works without them
    cv2 = np = None
    _missing = _e.name

INSTALL = ('Install the dependencies with blur.bat / blur.sh (first run), or:\n'
           '  pip install -r requirements.txt   (install PyTorch for your graphics card first: https://pytorch.org)')


def need(torch=False):
    """Exit with a clear message when a required package is missing."""
    if cv2 is None:
        sys.exit(f'missing Python package "{ {"cv2": "opencv-python"}.get(_missing, _missing)}". {INSTALL}')
    if torch:
        for m in ('torch', 'ultralytics'):
            try:
                __import__(m)
            except ImportError:
                sys.exit(f'missing Python package "{m}". {INSTALL}')

PROXY = 1920      # long side of the copy used for marking and tracking
# quality: (weights, input size). Slowest and most accurate first; the next one is tried when memory runs out.
MODELS = {'best': ('sam2.1_l.pt', 1024), 'balanced': ('sam2.1_b.pt', 1024),
          'fast': ('sam2.1_l.pt', 768), 'light': ('sam2.1_s.pt', 768)}
ORDER = list(MODELS)


# ---------------------------------------------------------------- files and ffmpeg

def tool():
    p = shutil.which('ffmpeg')
    if p:
        return p
    try:
        import imageio_ffmpeg
        return imageio_ffmpeg.get_ffmpeg_exe()
    except ImportError:
        sys.exit('ffmpeg not found: install ffmpeg or "pip install imageio-ffmpeg"')


def info(video):
    c = cv2.VideoCapture(video, cv2.CAP_FFMPEG)
    ok, f = c.read()
    if not ok:
        sys.exit(f'cannot read {video}')
    r = dict(h=f.shape[0], w=f.shape[1], fps=c.get(cv2.CAP_PROP_FPS) or 30.0)
    c.release()
    # pixel format and colours, for example "yuv420p10le(tv, bt2020nc/bt2020/arib-std-b67, progressive)"
    t = subprocess.run([tool(), '-hide_banner', '-i', video], capture_output=True).stderr.decode('utf-8', 'replace')
    m = re.search(r'Video:.*?\b((?:yuvj?|p0|nv|gbr|rgb|gray)\w+)(?:\(([^)]*)\))?', t)
    r['deep'] = bool(m and re.search(r'1[026](le|be)|p01', m[1]))
    part = [x.strip() for x in (m[2] or '').split(',')] if m else []
    r['range'] = 'pc' if 'pc' in part or (m and m[1].startswith('yuvj')) else 'tv'
    c = next((x for x in part if '/' in x), None)
    c = c.split('/') if c else [next((x for x in part if re.match(r'(bt|smpte|fcc)', x)), 'bt709')] * 3
    r['color'] = ['bt709' if x in ('unknown', 'reserved', '') else x for x in c]     # matrix, primaries, transfer
    return r


def save(path, im):
    """cv2.imwrite that also works with non-ASCII paths on Windows."""
    cv2.imencode(os.path.splitext(path)[1], im)[1].tofile(path)


def wide_pipe():
    """(read fd, write fd) with a large buffer: the small default makes raw 4K video slow, above all on Windows."""
    if os.name == 'nt':
        import _winapi, msvcrt
        rh, wh = _winapi.CreatePipe(None, 1 << 25)
        return msvcrt.open_osfhandle(rh, os.O_RDONLY | os.O_BINARY), msvcrt.open_osfhandle(wh, os.O_BINARY)
    rf, wf = os.pipe()
    try:
        import fcntl
        fcntl.fcntl(wf, 1031, 1 << 20)      # F_SETPIPE_SZ
    except (ImportError, OSError):
        pass
    return rf, wf


def reading(cmd):
    rf, wf = wide_pipe()
    p = subprocess.Popen(cmd, stdin=subprocess.DEVNULL, stdout=wf, stderr=subprocess.DEVNULL)
    os.close(wf)
    p.pipe = os.fdopen(rf, 'rb', buffering=0)
    return p


def writing(cmd):
    rf, wf = wide_pipe()
    p = subprocess.Popen(cmd, stdin=rf)
    os.close(rf)
    p.pipe = os.fdopen(wf, 'wb', buffering=0)
    return p


def write_all(pipe, b):
    v = memoryview(b)
    while v:
        v = v[pipe.write(v):]


def decode(video, w, h, fmt, scale, keep=None):
    a = [tool(), '-v', 'error', '-hwaccel', 'auto', '-i', video, '-map', '0:v:0']
    f = [f"select='{keep}'"] if keep else []
    if scale:
        f.append(f'scale={w}:{h}:flags=area')
    return reading(a + (['-vf', ','.join(f)] if f else []) +
                   ['-fps_mode', 'passthrough', '-pix_fmt', fmt, '-f', 'rawvideo', '-'])


def fill(pipe, room):
    """Read one frame into room; False at the end of the video."""
    v = memoryview(room)
    while v:
        n = pipe.readinto(v)
        if not n:
            return False
        v = v[n:]
    return True


def read_exact(pipe, size):
    b = bytearray(size)
    v, k = memoryview(b), 0
    while k < size:
        c = pipe.readinto(v[k:])
        if not c:
            return None
        k += c
    return b


def proxy(video, i, step=1, marked=(), seen=None):
    """{frame number: JPEG at proxy size} for every step-th frame and the marked ones. seen(n, future) is called early."""
    k = PROXY / max(i['w'], i['h'])
    w, h = round(i['w'] * k / 2) * 2, round(i['h'] * k / 2) * 2
    extra = sorted(n for n in set(marked) if n % step)
    keep = '+'.join([f'not(mod(n,{step}))'] + [f'eq(n,{n})' for n in extra]) if step > 1 else None
    p, jobs = decode(video, w, h, 'bgr24', True, keep), {}
    enc = lambda b: cv2.imencode('.jpg', np.frombuffer(b, np.uint8).reshape(h, w, 3), [1, 95])[1]
    n, waiting = 0, []
    with ThreadPoolExecutor(max(2, min(8, os.cpu_count() or 2))) as ex:
        while True:
            b = read_exact(p.pipe, w * h * 3)
            if b is None:
                break
            jobs[n] = ex.submit(enc, b)
            waiting.append(jobs[n])
            if seen:
                seen(n, jobs[n])
            if len(waiting) > 48:
                waiting.pop(0).result()      # keep only a few raw frames waiting
            n = min([(n // step + 1) * step] + [x for x in extra if x > n])
        frames = {n: j.result() for n, j in jobs.items()}
    p.wait()
    if not frames:
        sys.exit(f'no frames in {video}')
    return frames, w, h


def unjpeg(j):
    return cv2.imdecode(j, 1)


# ---------------------------------------------------------------- graphics card

def pick_device():
    """(device, name, memory in GB). Covers NVIDIA, AMD with ROCm, Intel Arc and Apple; otherwise the CPU.
    LVB_DEVICE=cpu forces the CPU, for example to compare speeds."""
    import torch
    if os.environ.get('LVB_DEVICE', '').lower() == 'cpu':
        return 'cpu', 'CPU (forced with LVB_DEVICE=cpu)', 0.0
    if torch.cuda.is_available():       # NVIDIA, and AMD in the ROCm build
        k = max(range(torch.cuda.device_count()), key=lambda n: torch.cuda.get_device_properties(n).total_memory)
        q = torch.cuda.get_device_properties(k)
        return f'cuda:{k}', q.name, q.total_memory / 2 ** 30
    x = getattr(torch, 'xpu', None)
    if x is not None and x.is_available():
        q = x.get_device_properties(0)
        return 'xpu:0', q.name, q.total_memory / 2 ** 30
    if getattr(torch.backends, 'mps', None) and torch.backends.mps.is_available():
        return 'mps', 'Apple GPU', 8.0
    return 'cpu', 'CPU (no supported graphics card: very slow)', 0.0


def pick_quality(dev, gb, wish='auto'):
    if wish in MODELS:
        return wish
    if dev == 'cpu':
        return 'light'
    return 'best' if gb >= 9.5 else 'balanced' if gb >= 5.5 else 'fast' if gb >= 3.5 else 'light'


def is_oom(e):
    return 'out of memory' in str(e).lower() or type(e).__name__ == 'OutOfMemoryError'


def free(dev):
    import gc, torch
    gc.collect()
    if dev.startswith('cuda'):
        torch.cuda.empty_cache()
    elif dev.startswith('xpu'):
        torch.xpu.empty_cache()
    elif dev == 'mps':
        torch.mps.empty_cache()


# ---------------------------------------------------------------- segmentation

class Tracker:
    """SAM 2.1 video tracking with one image encoding per frame, shared by all objects and directions."""

    def __init__(self, dev, name, gb, quality, roi):
        import torch
        from ultralytics.models.sam import SAM2VideoPredictor
        self.t, self.dev, self.roi = torch, dev, roi
        weights, self.size = MODELS[quality]
        # half precision gives empty masks on GTX 16 cards and is slow on a CPU
        self.half = dev.startswith(('cuda', 'xpu')) and 'GTX 16' not in name
        self.batch = 4 if gb >= 9.5 else 2 if gb >= 5.5 else 1
        p = SAM2VideoPredictor(overrides=dict(task='segment', mode='predict', imgsz=self.size, model=weights,
                                              save=False, verbose=False, device='cpu'))
        p.setup_model(None, verbose=False)
        m = p.model.half() if self.half else p.model.float()
        m.fp16 = self.half
        p.model = m.to(dev).eval()
        p.device = torch.device(dev)
        p.torch_dtype = torch.float16 if self.half else torch.float32
        p.imgsz = [self.size, self.size]
        p.model.set_imgsz(p.imgsz)
        p._bb_feat_sizes = [[self.size // k] * 2 for k in (4, 8, 16)]
        self.p, self.pos = p, None
        self.mean = torch.tensor([123.675, 116.28, 103.53], device=dev).view(1, 3, 1, 1)
        self.std = torch.tensor([58.395, 57.12, 57.375], device=dev).view(1, 3, 1, 1)
        self.kept, self.kept_bytes = {}, 0
        try:
            import psutil
            self.budget = int(psutil.virtual_memory().available * .4)
        except ImportError:
            self.budget = 2 << 30
        self.room = 0       # bytes of features that may stay on the card
        if dev.startswith('cuda'):
            self.room = max(0, int((torch.cuda.mem_get_info(dev)[0] - 6e9) * .5))

    def small(self, jpeg):
        # stretched to a square, as SAM 2 was trained: uses the full input resolution for wide video
        x0, y0, x1, y1 = self.roi
        im = unjpeg(jpeg)[y0:y1, x0:x1]
        big = im.shape[0] < self.size or im.shape[1] < self.size
        return cv2.resize(im, (self.size, self.size), interpolation=cv2.INTER_LINEAR if big else cv2.INTER_AREA)

    def encode(self, ims):
        t = self.t
        x = t.from_numpy(np.stack(ims)[..., ::-1].copy()).to(self.dev).permute(0, 3, 1, 2).float()
        x = (x - self.mean) / self.std
        o = self.p.model.forward_image(x.half() if self.half else x)
        if self.pos is None:
            self.pos = [q[:1].clone() for q in o['vision_pos_enc']]
        return [[f[k:k + 1] for f in o['backbone_fpn']] for k in range(len(ims))]

    def keep(self, n, f):
        size = sum(q.nbytes for q in f)
        if self.room > size:
            self.kept[n] = [q.clone() for q in f]       # a clone, or the whole batch would stay
            self.room -= size
        elif self.kept_bytes + size < self.budget:
            self.kept[n] = [q.cpu() for q in f]
            self.kept_bytes += size
        else:
            return False
        return True

    def features(self, seq, frames, uses, pool):
        """Yield the features of the frames in seq, encoded in batches; keep in RAM what is needed again."""
        ready, ahead, k = {}, {}, 0

        def look():
            for n in seq[k:k + 4 * self.batch]:
                if n not in ready and n not in self.kept and n not in ahead:
                    ahead[n] = pool.submit(self.small, frames[n])
        while k < len(seq):
            n = seq[k]
            look()
            if n not in ready:
                if n in self.kept:
                    ready[n] = [f.to(self.dev, non_blocking=True) for f in self.kept[n]]
                else:
                    todo = []
                    for q in seq[k:]:
                        if q not in ready and q not in self.kept and q not in todo:
                            todo.append(q)
                        if len(todo) == self.batch:
                            break
                    look()
                    ims = [ahead.pop(q).result() if q in ahead else self.small(frames[q]) for q in todo]
                    ready.update(zip(todo, self.encode(ims)))
            f = ready[n]
            uses[n] -= 1
            again = n in seq[k + 1:k + 2]
            if uses[n] <= 0:
                old = self.kept.pop(n, None)
                if old:
                    size = sum(q.nbytes for q in old)
                    if old[0].device.type == 'cpu':
                        self.kept_bytes -= size
                    else:
                        self.room += size
            elif n not in self.kept and not again:
                self.keep(n, f)
            if not again:
                del ready[n]
            yield n, f
            k += 1

    def track(self, objects, seq, frames, uses, pool):
        """Yield (frame, logits of all objects at low resolution). seq[0] is the marked frame."""
        t, p, s = self.t, self.p, self.size
        x0, y0, x1, y1 = self.roi
        state = p._init_state(len(seq))
        for i, (n, f) in enumerate(self.features(seq, frames, uses, pool)):
            p.backbone_out = dict(vision_features=f[-1], vision_pos_enc=list(self.pos), backbone_fpn=list(f))
            state['im'] = None
            p.inference_state = state
            if i == 0:
                for k, o in enumerate(objects):
                    neg = o.get('negative') or []
                    q = (np.float32(o['points'] + neg) - [x0, y0]) * [s / (x1 - x0), s / (y1 - y0)]
                    q = np.float32(q)
                    p.add_new_prompts(obj_id=k, frame_idx=0,
                                      points=t.from_numpy(q)[None].to(self.dev, p.torch_dtype),
                                      labels=t.tensor([[1] * len(o['points']) + [0] * len(neg)], dtype=t.int32,
                                                      device=self.dev))
            p.propagate_in_video_preflight()
            _, m, _ = p.propagate_in_video(state, i)
            yield n, m.float().cpu().numpy()


class Early:
    """Loads the model and encodes frames while the video is still being read."""

    def __init__(self, J, roi):
        self.J, self.roi, self.q, self.T, self.quality = J, roi, queue.Queue(), None, None
        self.end = False
        self.thread = threading.Thread(target=self.work, daemon=True)
        self.thread.start()

    def seen(self, n, future):
        for o in self.J['objects']:
            a, b = o.get('range') or (0, n)
            if a <= n <= b or n == o['frame']:
                return self.q.put((n, future))

    def work(self):
        try:
            import torch
            dev, name, gb = pick_device()
            quality = pick_quality(dev, gb, self.J.get('quality', 'auto'))
            if dev == 'cpu':
                return
            with torch.inference_mode():
                T = Tracker(dev, name, gb, quality, self.roi)
                self.T, self.quality = T, quality
                more = True
                while more and not self.end:
                    todo = []
                    while len(todo) < T.batch:
                        x = self.q.get()
                        if x is None:
                            more = False
                            break
                        todo.append(x)
                    if todo:
                        for (n, _), f in zip(todo, T.encode([T.small(j.result()) for _, j in todo])):
                            if not T.keep(n, f):
                                return
        except Exception as e:      # only a head start: segment() does the rest, or reports the error
            if self.T is None or is_oom(e):
                self.T = None
            print(f'no head start ({str(e).splitlines()[0][:100] if str(e) else type(e).__name__})', flush=True)

    def tracker(self):
        """(tracker or None, its quality) once the video has been read."""
        self.end = True
        self.q.put(None)
        self.thread.join()
        T, self.T = self.T, None
        return T, self.quality


def fill_holes(m):
    """Close every hole of one object's low resolution mask."""
    b = (m > 0).astype(np.uint8)
    c = cv2.findContours(b, cv2.RETR_EXTERNAL, cv2.CHAIN_APPROX_NONE)[0]
    full = np.zeros_like(b)
    cv2.drawContours(full, c, -1, 1, -1)
    m[(full > 0) & (b == 0)] = 8.0
    return m


def window(J, w, h):
    x0, y0, x1, y1 = (int(x) for x in J.get('roi') or (0, 0, w, h))
    x0, y0, x1, y1 = max(0, x0), max(0, y0), min(w, x1), min(h, y1)
    if x1 - x0 < 64 or y1 - y0 < 64:
        sys.exit('"roi" is too small')
    for o in J['objects']:
        if not all(x0 <= x < x1 and y0 <= y < y1 for x, y in o['points']):
            sys.exit(f"a point of {o.get('name', 'an object')} lies outside the picture or \"roi\"")
    return x0, y0, x1, y1


def segment(J, frames, roi, lo, hi, early=None):
    """{frame: float16 logits, the largest of all objects}"""
    import torch
    dev, name, gb = pick_device()
    q = pick_quality(dev, gb, J.get('quality', 'auto'))
    groups, keys = {}, sorted(n for n in frames if lo <= n <= hi)
    for o in J['objects']:
        a, b = o.get('range') or (lo, hi)
        if o['frame'] not in frames:
            sys.exit(f"the video has no frame {o['frame']}")
        if not lo <= o['frame'] <= hi:
            sys.exit(f"--limit must contain the marked frame {o['frame']}")
        groups.setdefault((o['frame'], max(a, lo), min(b, hi)), []).append(o)
    passes = []
    for (f0, a, b), obs in groups.items():
        # the marked frame goes in twice: its first mask is rough, the tracked copy is smooth
        passes.append((obs, [f0] + [n for n in keys if f0 <= n <= b]))
        back = [n for n in reversed(keys) if a <= n < f0]
        if back:
            passes.append((obs, [f0] + back))
    head, ready = early.tracker() if early else (None, None)
    while True:
        print(f'segmenting on {name}, {gb:.0f} GB, quality "{q}" ({MODELS[q][0]})', flush=True)
        T, out = None, {}
        uses = Counter(n for _, s in passes for n in s)
        total, done, t0 = sum(len(s) for _, s in passes), 0, None
        try:
            with torch.inference_mode(), ThreadPoolExecutor(max(2, min(6, os.cpu_count() or 2))) as pool:
                T = head if head and ready == q else Tracker(dev, name, gb, q, roi)
                head = None
                if T.kept:
                    print(f'{len(T.kept)} of {len(uses)} frames were prepared while reading', flush=True)
                for obs, seq in passes:
                    for i, (n, m) in enumerate(T.track(obs, seq, frames, uses, pool)):
                        t0 = t0 or time.time()
                        done += 1
                        if done % 50 == 0:
                            print(f'  {done}/{total}  {done / max(.001, time.time() - t0):.1f} frames/s', flush=True)
                        if i == 0:
                            continue
                        for k, o in enumerate(obs):
                            x = fill_holes(m[k]) if o.get('fill_holes', True) else m[k]
                            out[n] = np.maximum(out[n], x) if n in out else x
            return {n: x.astype(np.float16) for n, x in out.items()}
        except RuntimeError as e:
            if not is_oom(e) or q == ORDER[-1]:
                raise
            q = ORDER[ORDER.index(q) + 1]
            print(f'not enough graphics memory, trying "{q}"', flush=True)
        finally:
            T = None
            free(dev)


def between(masks, frames, roi):
    """Masks for the frames between two segmented ones: both neighbours, moved along the optical flow."""
    x0, y0, x1, y1 = roi
    keys = sorted(masks)
    if not keys or all(b == a + 1 for a, b in zip(keys, keys[1:])):
        return masks
    S = masks[keys[0]].shape[0]
    grid = np.stack(np.meshgrid(np.arange(S), np.arange(S)), -1).astype(np.float32)
    gray = lambda n: cv2.resize(cv2.cvtColor(unjpeg(frames[n])[y0:y1, x0:x1], cv2.COLOR_BGR2GRAY), (512, 512),
                                interpolation=cv2.INTER_AREA)

    def fill(a, b):
        dis = cv2.DISOpticalFlow_create(cv2.DISOPTICAL_FLOW_PRESET_FAST)
        flow = cv2.resize(dis.calc(gray(a), gray(b), None), (S, S), interpolation=cv2.INTER_AREA) * (S / 512)
        A, B, o = masks[a].astype(np.float32), masks[b].astype(np.float32), {}
        for n in range(a + 1, b):
            w = (n - a) / (b - a)
            p = cv2.remap(A, grid - w * flow, None, cv2.INTER_LINEAR, borderMode=cv2.BORDER_REPLICATE)
            q = cv2.remap(B, grid + (1 - w) * flow, None, cv2.INTER_LINEAR, borderMode=cv2.BORDER_REPLICATE)
            o[n] = ((1 - w) * p + w * q).astype(np.float16)
        return o
    out = dict(masks)
    # a wide gap is a stretch without objects, not a step
    pairs = [(a, b) for a, b in zip(keys, keys[1:]) if 1 < b - a <= 16]
    with ThreadPoolExecutor(max(2, min(8, os.cpu_count() or 2))) as ex:
        for o in ex.map(lambda x: fill(*x), pairs):
            out.update(o)
    return out


# ---------------------------------------------------------------- blur and export

def refine(m, img, r=6, eps=60.):
    """Snap a soft mask edge to the picture (guided filter)."""
    m = cv2.GaussianBlur(m, (0, 0), 2)
    g = img if img.ndim == 2 else cv2.cvtColor(img, cv2.COLOR_BGR2GRAY)
    g = g.astype(np.float32)
    box = lambda x: cv2.blur(x, (2 * r + 1,) * 2)
    a, b = box(g), box(m)
    A = (box(g * m) - a * b) / (box(g * g) - a * a + eps)
    q = box(A) * g + box(b - A * a)
    return np.clip((q - .5) * 3 + .5, 0, 1)


def cpu_frame(b, logits, z, s, deep=False, roi=None):
    W, H, w, h, bw, bh = z
    kind, top = (np.uint16, 1023) if deep else (np.uint8, 255)
    a, k, o = np.frombuffer(b, kind), 0, []
    x0, y0, x1, y1 = roi or (0, 0, w, h)
    m = np.zeros((h, w), np.float32)
    m[y0:y1, x0:x1] = cv2.resize(logits, (x1 - x0, y1 - y0), interpolation=cv2.INTER_CUBIC) > 0
    m = refine(m, cv2.resize(a[:W * H].reshape(H, W), (w, h), interpolation=cv2.INTER_AREA) / (top / 255))
    # blur from background pixels only, so that the sharp objects leave no halo
    bg = 1 - cv2.resize(cv2.dilate(m, np.ones((17, 17), np.uint8)), (bw, bh), interpolation=cv2.INTER_AREA) + 1e-4
    wt = cv2.GaussianBlur(bg, (0, 0), s)
    for x, y in ((W, H), (W // 2, H // 2), (W // 2, H // 2)):
        p = a[k:k + x * y].reshape(y, x)
        k += x * y
        q = cv2.GaussianBlur(cv2.resize(p, (bw, bh), interpolation=cv2.INTER_AREA).astype(np.float32) * bg, (0, 0), s) / wt
        q = cv2.resize(np.clip(q + .5, 0, top).astype(kind), (x, y), interpolation=cv2.INTER_CUBIC)
        al = cv2.resize(m, (x, y))
        if deep:
            o.append(np.clip(q + (p.astype(np.float32) - q) * al + .5, 0, top).astype(kind).tobytes())
        else:
            o.append(cv2.blendLinear(p, q, al, 1 - al).tobytes())
    return b''.join(o)


def to_p010(b, luma):
    """yuv420p10le as p010le, which the hardware encoders take without a slow conversion."""
    a = np.frombuffer(b, np.uint16) << 6
    return np.concatenate([a[:luma], a[luma:].reshape(2, -1).T.ravel()]).tobytes()


class GPUFrame:
    """cpu_frame on the graphics card."""

    def __init__(self, z, s, dev, deep=False, roi=None, p010=False):
        import torch
        self.p010 = p010
        self.deep, self.top, self.roi = deep, 1023 if deep else 255, roi or (0, 0, z[2], z[3])
        self.t, self.F, self.z, self.d = torch, torch.nn.functional, z, dev

        def kernel(q):
            r = max(1, int(q * 4 + .5))
            x = torch.arange(-r, r + 1, device=dev, dtype=torch.float32)
            x = torch.exp(-x * x / (2 * q * q))
            return x / x.sum()
        self.k2, self.ks = kernel(2.), kernel(s)

    def gauss(self, x, k):
        F, r = self.F, len(k) // 2
        x = F.conv2d(F.pad(x, (r, r, 0, 0), 'reflect'), k[None, None, None])
        return F.conv2d(F.pad(x, (0, 0, r, r), 'reflect'), k[None, None, :, None])

    def __call__(self, b, logits, dst=None):
        """The finished frame as bytes, or written straight into dst (a byte array)."""
        t, F = self.t, self.F
        W, H, w, h, bw, bh = self.z
        with t.inference_mode():
            a = t.frombuffer(b, dtype=t.int16 if self.deep else t.uint8).to(self.d).float()
            m = t.from_numpy(logits).to(self.d)[None, None]
            x0, y0, x1, y1 = self.roi
            m = (F.interpolate(m, (y1 - y0, x1 - x0), mode='bicubic', align_corners=False) > 0).float()
            m = F.pad(m, (x0, w - x1, y0, h - y1))
            Y, C = a[:W * H].view(1, 1, H, W), a[W * H:].view(2, 1, H // 2, W // 2)
            box = lambda x: F.avg_pool2d(F.avg_pool2d(F.pad(x, (6,) * 4, 'reflect'), (13, 1), 1), (1, 13), 1)
            g, m = F.interpolate(Y, (h, w), mode='area') * (255 / self.top), self.gauss(m, self.k2)
            A, D = box(g), box(m)
            c = (box(g * m) - A * D) / (box(g * g) - A * A + 60)
            m = (((box(c) * g + box(D - c * A)) - .5) * 3 + .5).clamp(0, 1)
            bg = 1 - F.interpolate(F.max_pool2d(F.max_pool2d(m, (17, 1), 1, (8, 0)), (1, 17), 1, (0, 8)), (bh, bw), mode='area') + 1e-4
            wt, o = self.gauss(bg, self.ks), []
            for p in (Y, C):
                q = self.gauss(F.interpolate(p, (bh, bw), mode='area') * bg, self.ks) / wt
                q = F.interpolate(q, p.shape[-2:], mode='bicubic', align_corners=False).clamp(0, self.top)
                al = F.interpolate(m, p.shape[-2:], mode='bilinear', align_corners=False)
                o.append((q + (p - q) * al + .5).clamp(0, self.top).to(t.int16 if self.deep else t.uint8).flatten())
            if self.p010:
                o = [o[0] << 6, t.stack(tuple(o[1].view(2, -1)), 1).flatten() << 6]
            o = t.cat(o)
            if dst is None:
                return o.cpu().numpy().tobytes()
            t.from_numpy(dst).view(o.dtype).copy_(o)
            return dst


def encoder(deep=False):
    """The first hardware encoder that really works here, else x264 or x265. 10 bit video becomes HEVC."""
    if deep:
        tries = (['hevc_nvenc', '-profile:v', 'main10', '-preset', 'p4', '-rc', 'vbr', '-cq', '21', '-b:v', '0'],
                 ['hevc_amf', '-profile:v', 'main10', '-quality', 'quality', '-rc', 'cqp', '-qp_i', '21', '-qp_p', '23'],
                 ['hevc_qsv', '-profile:v', 'main10', '-global_quality', '22'],
                 ['hevc_videotoolbox', '-profile:v', 'main10', '-q:v', '65'])
        soft, pix = ['libx265', '-preset', 'veryfast', '-crf', '20', '-x265-params', 'log-level=error'], 'p010le'
    else:
        tries = (['h264_nvenc', '-preset', 'p4', '-rc', 'vbr', '-cq', '19', '-b:v', '0'],
                 ['h264_amf', '-quality', 'quality', '-rc', 'cqp', '-qp_i', '19', '-qp_p', '21'],
                 ['h264_qsv', '-global_quality', '20'],
                 ['h264_videotoolbox', '-q:v', '65'])
        soft, pix = ['libx264', '-preset', 'veryfast', '-crf', '18'], 'yuv420p'
    tag = ['-tag:v', 'hvc1'] if deep else []
    if os.environ.get('LVB_DEVICE', '').lower() == 'cpu':
        tries = ()      # a machine without a graphics card has no hardware encoder either
    for a in tries:
        r = subprocess.run([tool(), '-v', 'error', '-f', 'lavfi', '-i', 'color=black:s=1280x720:d=0.2',
                            '-pix_fmt', pix, '-c:v', *a, '-f', 'null', '-'], capture_output=True)
        if r.returncode == 0:
            return ['-c:v', *a, '-pix_fmt', pix, *tag]
    return ['-c:v', *soft, '-pix_fmt', 'yuv420p10le' if deep else 'yuv420p', *tag]


def export(video, out, i, w, h, masks, sigma, lo, hi, whole, roi=None, step=1):
    W, H = i['w'] // 2 * 2, i['h'] // 2 * 2
    if (W, H) != (i['w'], i['h']):
        sys.exit('the video needs an even width and height')
    k = 480 / max(W, H)
    bw, bh, s = max(2, round(W * k)), max(2, round(H * k)), max(.3, sigma / 8)
    deep = i['deep']
    raw = 'yuv420p10le' if deep else 'yuv420p'
    z, size = (W, H, w, h, bw, bh), W * H * 3 // 2 * (2 if deep else 1)
    dev, enc = pick_device()[0], encoder(deep)
    p010 = 'p010le' in enc
    empty = np.full((256, 256), -10, np.float32)
    work = [GPUFrame(z, s, dev, deep, roi, p010) if dev != 'cpu' else None]

    def one(b, m, room):
        m = empty if m is None else m.astype(np.float32)
        gpu = work[0]
        if gpu:
            try:
                return gpu(b, m, room)
            except (RuntimeError, NotImplementedError) as e:
                print(f'blurring on the CPU instead ({str(e).splitlines()[0][:100]})', flush=True)
                work[0] = None
                free(dev)
        x = cpu_frame(b, m, z, s, deep, roi)
        return to_p010(x, W * H) if p010 else x
    cmd = [tool(), '-v', 'error', '-y', '-f', 'rawvideo', '-pix_fmt', 'p010le' if p010 else raw, '-s', f'{W}x{H}',
           '-r', f"{i['fps']:.6f}", '-i', '-']
    if whole:
        cmd += ['-i', video, '-map', '0:v', '-map', '1:a?', '-c:a', 'copy']
    matrix, primaries, transfer = i['color']
    print(f'exporting with {enc[1]}, {10 if deep else 8} bit, {transfer}', flush=True)
    src = decode(video, W, H, raw, False)
    # some hardware encoders drop the colour options, so the frames carry them too
    mark = f"setparams=range={i['range']}:color_primaries={primaries}:color_trc={transfer}:colorspace={matrix}"
    dst = writing(cmd + ['-vf', mark] + enc + ['-color_range', i['range'], '-color_primaries', primaries, '-color_trc', transfer,
                                        '-colorspace', matrix, '-movflags', '+faststart', out])
    qi, qo, bad = queue.Queue(), queue.Queue(), []

    def rooms(n=6):
        """Frame buffers that are used again and again. Locked memory moves to and from an NVIDIA card much faster."""
        q = queue.Queue()
        for _ in range(n):
            x = None
            if dev.startswith('cuda'):
                import torch
                try:
                    x = torch.empty(size, dtype=torch.uint8, pin_memory=True).numpy()
                except RuntimeError:
                    pass
            q.put(np.empty(size, np.uint8) if x is None else x)
        return q
    free_in, free_out = rooms(), rooms()
    lanes, local = 1, threading.local()
    if dev.startswith('cuda'):
        import torch
        lanes = 3 if torch.cuda.get_device_properties(dev).total_memory > 7.5e9 else 1

    def stream():
        if lanes == 1:
            return contextlib.nullcontext()
        import torch
        if not hasattr(local, 'stream'):
            local.stream = torch.cuda.Stream(dev)
        return torch.cuda.stream(local.stream)

    last = max(masks, default=0)
    tail = masks.get(last)      # up to a step of frames after the last segmented one

    def reader():
        try:
            for n in itertools.count():
                if hi is not None and n > hi:
                    break
                b = free_in.get()
                if not fill(src.pipe, b):
                    break
                if n < lo:
                    free_in.put(b)
                else:
                    qi.put((b, masks[n] if n in masks else tail if last < n < last + step else None))
        except Exception as e:
            bad.append(e)
        qi.put(None)

    def writer():
        while True:
            x = qo.get()
            if x is None:
                return
            try:
                x, room = x.result()
            except Exception as e:
                bad.append(e)
                free_out.put(np.empty(size, np.uint8))
                continue
            if not bad:
                try:
                    write_all(dst.pipe, x)
                except Exception as e:
                    bad.append(e)
            free_out.put(room)
    ts = [threading.Thread(target=f, daemon=True) for f in (reader, writer)]
    for x in ts:
        x.start()
    count = 0

    def finish(b, m, room):
        try:
            with stream():
                return one(b, m, room), room
        finally:
            free_in.put(b)
    # several frames at once: one is uploaded while another is being downloaded
    with ThreadPoolExecutor(lanes) as ex:
        for b, m in iter(qi.get, None):
            if bad:
                break
            qo.put(ex.submit(finish, b, m, free_out.get()))
            count += 1
    qo.put(None)
    ts[1].join()
    src.terminate()
    ts[0].join(5)
    if not ts[0].is_alive():     # closing a pipe that is being read can block for ever
        src.pipe.close()
    if bad:
        dst.kill()
    try:
        dst.pipe.close()
    except OSError as e:
        bad.append(e)
    if dst.wait() or bad:
        sys.exit(f'export failed: {bad[0] if bad else "encoder error"}')
    if count < max(1, last - lo + 1):
        sys.exit(f'export failed: only {count} frames')
    return count


def run(J, limit=None):
    t0, v = time.time(), J['video']
    if not J.get('objects'):
        sys.exit('no objects in the job')
    out = J.get('out') or os.path.splitext(v)[0] + '_blur.mp4'
    if os.path.abspath(out) == os.path.abspath(v):
        sys.exit('"out" must not be the original')
    i = info(v)
    step = int(J.get('step') or max(1, round(i['fps'] / 7.5)))
    if not 1 <= step <= 8:
        sys.exit('"step" must be from 1 to 8')
    k = PROXY / max(i['w'], i['h'])
    roi = window(J, round(i['w'] * k / 2) * 2, round(i['h'] * k / 2) * 2)
    early = Early(J, roi) if not limit else None
    frames, w, h = proxy(v, i, step, [o['frame'] for o in J['objects']], early and early.seen)
    lo, hi = limit or (0, max(frames))
    t1 = time.time()
    print(f"{i['w']}x{i['h']}, {i['fps']:.3f} fps, {len(frames)} frames to segment (step {step})", flush=True)
    masks = between(segment(J, frames, roi, lo, hi, early), frames, roi)
    if os.environ.get('LVB_MASKS'):
        np.savez_compressed(os.path.splitext(out)[0] + '.masks.npz', **{str(n): np.packbits(m > 0) for n, m in masks.items()})
    del frames
    t2 = time.time()
    export(v, out, i, w, h, masks, float(J.get('sigma', 36)), lo, hi if limit else None, not limit, roi, step)
    t3 = time.time()
    print(f'done: {out}\nread {t1 - t0:.0f} s, segment {t2 - t1:.0f} s, blur and export {t3 - t2:.0f} s, '
          f'total {t3 - t0:.0f} s', flush=True)
    return out


# ---------------------------------------------------------------- helpers for choosing the objects

def sheet(v, out, n):
    frames, w, h = proxy(v, info(v))
    t = []
    for k in np.linspace(0, len(frames) - 1, n).astype(int):
        f = cv2.resize(unjpeg(frames[k]), (640, 640 * h // w))
        cv2.putText(f, str(k), (8, 42), 0, 1.4, (0, 0, 255), 3)
        t.append(f)
    t += [t[0] * 0] * (-len(t) % 4)
    save(out, np.vstack([np.hstack(t[k:k + 4]) for k in range(0, len(t), 4)]))
    print(f'{len(frames)} frames, copy of {w}x{h}')


def frame(v, n, out):
    frames, w, h = proxy(v, info(v))
    f = unjpeg(frames[n])
    for x in range(0, w, 100):
        cv2.line(f, (x, 0), (x, h), (255, 255, 0), 1)
        cv2.putText(f, str(x), (x + 2, 14), 0, .5, (0, 0, 255), 2)
    for y in range(0, h, 100):
        cv2.line(f, (0, y), (w, y), (255, 255, 0), 1)
        cv2.putText(f, str(y), (2, y - 3), 0, .5, (0, 0, 255), 2)
    save(out, f)


def click(v):
    frames, w, h = proxy(v, info(v))
    done, cur, pos, s = [], dict(p=[], n=[], f=None), 0, min(1400 / w, 850 / h)
    win = 'Click what stays sharp'
    print('Left click: keep sharp | Right click: not this object | N: next object | A / D: 10 frames back / on\n'
          'Z: undo | ENTER: start | ESC: quit')

    def mouse(e, x, y, *_):
        if e in (cv2.EVENT_LBUTTONDOWN, cv2.EVENT_RBUTTONDOWN):
            cur['p' if e == cv2.EVENT_LBUTTONDOWN else 'n'].append([int(x / s), int(y / s)])
            cur['f'] = pos
    cv2.namedWindow(win)
    cv2.setMouseCallback(win, mouse)
    while True:
        f = cv2.resize(unjpeg(frames[pos]), None, fx=s, fy=s)
        dots = [(q, (255, 160, 0)) for o in done if o['frame'] == pos for q in o['points']]
        dots += [(q, (0, 255, 0)) for q in cur['p']] + [(q, (0, 0, 255)) for q in cur['n']]
        for q, c in dots:
            cv2.circle(f, (int(q[0] * s), int(q[1] * s)), 6, c, -1)
        cv2.putText(f, f'frame {pos}/{len(frames) - 1}   objects {len(done)}', (10, 30), 0, .8, (0, 255, 255), 2)
        cv2.imshow(win, f)
        k = cv2.waitKey(30) & 255
        if k in (ord('n'), 13):
            if cur['p']:
                done.append(dict(name=f'object{len(done) + 1}', frame=cur['f'], points=cur['p'], negative=cur['n']))
            cur.update(p=[], n=[], f=None)
            if k == 13 and done:
                break
        elif k in (ord('a'), ord('d')) and not cur['p'] and not cur['n']:
            pos = min(max(pos + (10 if k == ord('d') else -10), 0), len(frames) - 1)
        elif k == ord('z'):
            if cur['p'] or cur['n']:
                cur.update(p=[], n=[], f=None)
            elif done:
                done.pop()
        elif k == 27:
            sys.exit()
    cv2.destroyAllWindows()
    del frames
    run(dict(video=v, objects=done))


# ---------------------------------------------------------------- watched folder

def put(p, d):
    """Write a small status file; a locked file must never stop the watcher."""
    for _ in range(20):
        try:
            with open(p, 'w', encoding='utf-8') as f:
                f.write(json.dumps(d, ensure_ascii=False))
            return
        except OSError:
            time.sleep(.25)


def load(p):
    with open(p, encoding='utf-8') as f:
        return json.load(f)


def check(d):
    """A watched job may only use plain file names inside its own folder."""
    J = load(os.path.join(d, 'job.json'))
    if not isinstance(J, dict):
        raise ValueError('job.json must hold an object')
    J.setdefault('out', os.path.splitext(str(J.get('video')))[0] + '_blur.mp4')
    for k in ('video', 'out'):
        n = J.get(k)
        if not isinstance(n, str) or n in ('', '.', '..') or any(c in n for c in '/\\:'):
            raise ValueError(f'"{k}" must be a file name in the job folder')
    if not J['out'].lower().endswith('.mp4') or J['out'] == J['video']:
        raise ValueError('"out" must be a new .mp4 name')
    if J.get('quality', 'auto') not in ('auto', *MODELS):
        raise ValueError('unknown "quality"')
    v = os.path.join(d, J['video'])
    return J if os.path.isfile(v) and not os.path.islink(v) else None      # None: not copied yet


def scan(root, old):
    beat = os.path.join(root, 'watcher.json')
    put(beat, {'state': 'on', 'time': time.time()})
    for n in sorted(os.listdir(root)):
        d = os.path.join(root, n)
        sf = os.path.join(d, 'status.json')
        if os.path.islink(d) or not os.path.isfile(os.path.join(d, 'job.json')):
            continue
        try:
            if os.path.exists(sf) and load(sf).get('state') != 'waiting':
                continue
            J = check(d)
        except ValueError as e:
            put(sf, {'state': 'failed', 'error': str(e)})
            print(n, 'refused:', e, flush=True)
            continue
        except OSError:
            continue
        if J is None:
            continue
        z = os.path.getsize(os.path.join(d, J['video']))
        if old.get(n) != z:     # the size must hold still for one round
            old[n] = z
            continue
        print(time.strftime('%H:%M:%S'), 'start', n, flush=True)
        put(sf, {'state': 'running'})
        t = time.time()
        with open(os.path.join(d, 'log.txt'), 'w', encoding='utf-8') as L:
            p = subprocess.Popen([sys.executable, os.path.abspath(__file__), 'run', os.path.join(d, 'job.json')],
                                 stdout=L, stderr=subprocess.STDOUT, env=dict(os.environ, PYTHONIOENCODING='utf-8'))
            while p.poll() is None:
                time.sleep(1)
                if os.path.exists(os.path.join(d, 'cancel')):       # an empty file stops the job
                    p.kill()
                put(beat, {'state': 'busy', 'job': n, 'time': time.time()})
        ok = p.returncode == 0 and os.path.isfile(os.path.join(d, J['out']))
        put(sf, {'state': 'done' if ok else 'failed', 'out': J['out'], 'seconds': round(time.time() - t)})
        print(time.strftime('%H:%M:%S'), 'done' if ok else 'FAILED, see log.txt', n, flush=True)


def watch(root):
    os.makedirs(root, exist_ok=True)
    try:
        if abs(time.time() - load(os.path.join(root, 'watcher.json'))['time']) < 10:
            print('Already waiting for jobs in another window. This one can be closed.', flush=True)
            return
    except (OSError, ValueError, KeyError, TypeError):
        pass
    print(f'Waiting for jobs in {root}\nClose this window to stop.', flush=True)
    for n in os.listdir(root):      # a job cut off by closing the window starts again
        p = os.path.join(root, n, 'status.json')
        try:
            if load(p).get('state') == 'running':
                put(p, {'state': 'waiting'})
        except (OSError, ValueError):
            pass
    old = {}
    while True:
        try:
            scan(root, old)
        except Exception:
            import traceback
            e = traceback.format_exc()
            print(e, flush=True)
            put(os.path.join(root, 'watcher_error.json'), {'time': time.time(), 'error': e})
        time.sleep(2)


def main():
    a = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    a.add_argument('--version', action='version', version=f'lab-video-blur {__version__}')
    s = a.add_subparsers(dest='c', required=True, metavar='COMMAND')
    q = s.add_parser('sheet', help='contact sheet of the video with frame numbers')
    q.add_argument('video'); q.add_argument('out', help='image to write, e.g. sheet.jpg')
    q.add_argument('--n', type=int, default=16, help='number of frames on the sheet (default 16)')
    q = s.add_parser('frame', help='one frame with a coordinate grid, for picking points')
    q.add_argument('video'); q.add_argument('n', type=int, help='frame number'); q.add_argument('out', help='image to write')
    q = s.add_parser('run', help='segment, blur and export as described by a job file')
    q.add_argument('job', help='job.json')
    q.add_argument('--limit', type=int, nargs=2, metavar=('A', 'B'),
                   help='only frames A to B, to try settings (must contain the marked frames)')
    q = s.add_parser('click', help='pick the objects with the mouse, then run')
    q.add_argument('video')
    q = s.add_parser('watch', help='run every FOLDER/<name>/job.json that appears')
    q.add_argument('folder')
    s.add_parser('info', help='show the graphics card and the settings it gets')
    z = a.parse_args()
    need(torch=z.c in ('run', 'click', 'info'))
    if z.c == 'sheet':
        sheet(z.video, z.out, z.n)
    elif z.c == 'frame':
        frame(z.video, z.n, z.out)
    elif z.c == 'click':
        click(z.video)
    elif z.c == 'info':
        import torch
        d, name, gb = pick_device()
        print(f'{name}, {gb:.1f} GB, device {d}, quality "{pick_quality(d, gb)}", encoder {encoder()[1]}, '
              f'PyTorch {torch.__version__}')
        if d == 'cpu':
            print('No supported graphics card found. If you have one, install the PyTorch build for it '
                  '(CUDA for NVIDIA, ROCm for AMD on Linux, XPU for Intel): https://pytorch.org')
    elif z.c == 'watch':
        try:
            watch(os.path.abspath(z.folder))
        except KeyboardInterrupt:
            pass
    else:
        d = os.path.dirname(os.path.abspath(z.job))
        try:
            J = load(z.job)
        except (OSError, ValueError) as e:
            sys.exit(f'cannot read {z.job}: {e}')
        for k in ('video', 'out'):
            if J.get(k) and not os.path.isabs(J[k]):
                J[k] = os.path.join(d, J[k])
        run(J, z.limit)


if __name__ == '__main__':
    main()
