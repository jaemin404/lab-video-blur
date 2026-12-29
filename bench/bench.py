#!/usr/bin/env python3
"""Compare lab-video-blur on the graphics card and on the CPU, and make before/after clips for the README.

  python bench/bench.py JOB.json [JOB.json ...] [--cpu-seconds 5] [--out bench/results]

For every job it runs:
  gpu   the whole video, on the graphics card (the normal way)
  cpu   the first --cpu-seconds of the video with LVB_DEVICE=cpu (a CPU takes seconds per frame,
        so the whole video would take very long; the speed is reported per frame so the two compare)
and writes, in --out:
  results.md                 a table of times and frames per second, ready to paste into the README
  <clip>_compare.mp4 / .gif  the original and the GPU result side by side (first 6 seconds)

Each job is a normal job.json (see skills/lab-video-blur/references/job-format.md). Mark the objects
with the "frame" command first. The machine and versions are written at the top of results.md.

SPDX-License-Identifier: AGPL-3.0-or-later
"""
import argparse, json, os, platform, re, shutil, subprocess, sys, time

HERE = os.path.dirname(os.path.abspath(__file__))
BLUR = os.path.join(HERE, '..', 'skills', 'lab-video-blur', 'scripts', 'blur_video.py')


def ffmpeg():
    p = shutil.which('ffmpeg')
    if p:
        return p
    try:
        import imageio_ffmpeg
        return imageio_ffmpeg.get_ffmpeg_exe()
    except ImportError:
        sys.exit('ffmpeg not found: install ffmpeg or "pip install imageio-ffmpeg"')


def probe(video):
    import cv2
    c = cv2.VideoCapture(video)
    r = dict(w=int(c.get(cv2.CAP_PROP_FRAME_WIDTH)), h=int(c.get(cv2.CAP_PROP_FRAME_HEIGHT)),
             fps=c.get(cv2.CAP_PROP_FPS) or 30.0, n=int(c.get(cv2.CAP_PROP_FRAME_COUNT)))
    c.release()
    return r


def run(job, out, mode, limit, log):
    """Run one job; returns (seconds, log text)."""
    j = json.load(open(job, encoding='utf-8'))
    d = os.path.dirname(os.path.abspath(job))
    j['video'] = os.path.join(d, j['video']) if not os.path.isabs(j['video']) else j['video']
    j['out'] = out
    tmp = os.path.join(os.path.dirname(out), os.path.basename(out) + '.job.json')
    json.dump(j, open(tmp, 'w', encoding='utf-8'))
    env = dict(os.environ, PYTHONIOENCODING='utf-8')
    if mode == 'cpu':
        env['LVB_DEVICE'] = 'cpu'
    cmd = [sys.executable, BLUR, 'run', tmp] + (['--limit', str(limit[0]), str(limit[1])] if limit else [])
    t = time.time()
    p = subprocess.run(cmd, env=env, capture_output=True, text=True, encoding='utf-8', errors='replace')
    dt = time.time() - t
    text = p.stdout + p.stderr
    open(log, 'w', encoding='utf-8').write(text)
    os.remove(tmp)
    if p.returncode:
        print(f'  {mode} FAILED, see {log}', flush=True)
        return None, text
    return dt, text


def compare(video, result, out_mp4, out_gif, seconds=6):
    f = ffmpeg()
    graph = ('[0:v]scale=-2:540,setsar=1,drawtext=text=original:x=20:y=20:fontsize=32:fontcolor=white:box=1:boxcolor=black@0.5[a];'
             '[1:v]scale=-2:540,setsar=1,drawtext=text=lab-video-blur:x=20:y=20:fontsize=32:fontcolor=white:box=1:boxcolor=black@0.5[b];'
             '[a][b]hstack')
    base = [f, '-v', 'error', '-y', '-t', str(seconds), '-i', video, '-t', str(seconds), '-i', result]
    ok = subprocess.run(base + ['-filter_complex', graph, '-an', '-c:v', 'libx264', '-crf', '23', '-pix_fmt', 'yuv420p',
                                out_mp4]).returncode == 0
    if not ok:      # ffmpeg builds without drawtext: same thing without the labels
        graph = '[0:v]scale=-2:540,setsar=1[a];[1:v]scale=-2:540,setsar=1[b];[a][b]hstack'
        ok = subprocess.run(base + ['-filter_complex', graph, '-an', '-c:v', 'libx264', '-crf', '23',
                                    '-pix_fmt', 'yuv420p', out_mp4]).returncode == 0
    if ok:
        subprocess.run([f, '-v', 'error', '-y', '-i', out_mp4, '-vf',
                        'fps=10,scale=960:-2:flags=lanczos,split[x][y];[x]palettegen=max_colors=128[p];[y][p]paletteuse=dither=bayer',
                        out_gif])
    return ok


def machine():
    lines = [f'- OS: {platform.system()} {platform.release()}', f'- CPU: {platform.processor() or platform.machine()}, '
             f'{os.cpu_count()} threads', f'- Python {platform.python_version()}']
    try:
        import torch
        lines.append(f'- PyTorch {torch.__version__}')
        if torch.cuda.is_available():
            q = torch.cuda.get_device_properties(0)
            lines.append(f'- GPU: {q.name}, {q.total_memory / 2 ** 30:.0f} GB')
    except ImportError:
        pass
    return '\n'.join(lines)


def main():
    a = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    a.add_argument('jobs', nargs='+')
    a.add_argument('--cpu-seconds', type=float, default=5, help='seconds of each video to run on the CPU (default 5, 0 = skip)')
    a.add_argument('--out', default=os.path.join(HERE, 'results'))
    a.add_argument('--no-gpu', action='store_true', help='only the CPU run')
    z = a.parse_args()
    os.makedirs(z.out, exist_ok=True)
    rows = []
    for job in z.jobs:
        j = json.load(open(job, encoding='utf-8'))
        video = j['video'] if os.path.isabs(j['video']) else os.path.join(os.path.dirname(os.path.abspath(job)), j['video'])
        name = os.path.splitext(os.path.basename(video))[0]
        i = probe(video)
        print(f'{name}: {i["w"]}x{i["h"]}, {i["fps"]:.2f} fps, {i["n"]} frames', flush=True)
        modes = ([] if z.no_gpu else [('gpu', None)])
        if z.cpu_seconds > 0:
            last = max(0, min(i['n'], round(z.cpu_seconds * i['fps'])) - 1)
            marked = [o['frame'] for o in j['objects']]
            if max(marked) > last:
                print(f'  cpu: marked frame {max(marked)} is after the first {z.cpu_seconds:g} s; '
                      f'running frames 0-{max(marked)} instead', flush=True)
                last = max(marked)
            modes.append(('cpu', (0, last)))
        for mode, limit in modes:
            out = os.path.join(z.out, f'{name}_{mode}.mp4')
            print(f'  {mode} ...', flush=True)
            dt, text = run(job, out, mode, limit, os.path.join(z.out, f'{name}_{mode}.log'))
            frames = (limit[1] - limit[0] + 1) if limit else i['n']
            q = re.search(r'quality "(\w+)"', text)
            enc = re.search(r'exporting with (\S+)', text)
            dev = re.search(r'segmenting on (.+?), \d+ GB', text)
            rows.append(dict(clip=name, size=f'{i["w"]}x{i["h"]}', fps=i['fps'], mode=mode, frames=frames, seconds=dt,
                             quality=q[1] if q else '?', encoder=enc[1] if enc else '?', device=dev[1] if dev else '?'))
            if dt:
                print(f'  {mode}: {dt:.0f} s for {frames} frames ({frames / dt:.2f} frames/s)', flush=True)
            if mode == 'gpu' and dt:
                compare(video, out, os.path.join(z.out, f'{name}_compare.mp4'), os.path.join(z.out, f'{name}_compare.gif'))
    with open(os.path.join(z.out, 'results.md'), 'w', encoding='utf-8') as f:
        f.write(f'# lab-video-blur benchmark\n\n{time.strftime("%Y-%m-%d")}\n\n{machine()}\n\n')
        f.write('| Clip | Size | Run | Device | Quality | Encoder | Frames | Time | Frames/s |\n| - | - | - | - | - | - | - | - | - |\n')
        for r in rows:
            t = f'{r["seconds"]:.0f} s' if r['seconds'] else 'failed'
            s = f'{r["frames"] / r["seconds"]:.2f}' if r['seconds'] else '-'
            f.write(f'| {r["clip"]} | {r["size"]} | {r["mode"]} | {r["device"]} | {r["quality"]} | {r["encoder"]} | '
                    f'{r["frames"]} | {t} | {s} |\n')
        f.write('\nThe CPU run covers only the first seconds of each clip (see Frames). Times include reading, '
                'segmenting, blurring and encoding, but not downloading the model weights.\n')
    print(f'\nresults: {os.path.join(z.out, "results.md")}', flush=True)


if __name__ == '__main__':
    main()
