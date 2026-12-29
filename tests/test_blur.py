"""Tests that need no model and no graphics card."""
import json, os, subprocess, sys

import numpy as np
import pytest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), '..', 'skills', 'lab-video-blur', 'scripts'))
import blur_video as b


def job(tmp_path, **k):
    (tmp_path / 'in.mp4').write_bytes(b'x')
    (tmp_path / 'job.json').write_text(json.dumps({'video': 'in.mp4', 'objects': [], **k}))
    return str(tmp_path)


def test_job_defaults(tmp_path):
    assert b.check(job(tmp_path))['out'] == 'in_blur.mp4'


@pytest.mark.parametrize('k', [{'video': '../in.mp4'}, {'video': 'C:\\in.mp4'}, {'video': '/etc/passwd'}, {'out': '../x.mp4'},
                               {'out': 'in.mp4'}, {'out': 'x.exe'}, {'video': None}, {'quality': '../evil.pt'}])
def test_job_refuses(tmp_path, k):
    with pytest.raises(ValueError):
        b.check(job(tmp_path, **k))


def test_job_waits_for_the_video(tmp_path):
    d = job(tmp_path)
    os.remove(os.path.join(d, 'in.mp4'))
    assert b.check(d) is None


def test_quality_follows_memory():
    assert [b.pick_quality('cuda:0', g) for g in (24, 12, 8, 6, 4, 2)] == ['best', 'best', 'balanced', 'balanced', 'fast', 'light']
    assert b.pick_quality('cpu', 0) == 'light' and b.pick_quality('cuda:0', 24, 'fast') == 'fast'


def test_fill_holes():
    m = np.full((64, 64), -5, np.float32)
    m[10:50, 10:50] = 5
    m[20:30, 20:30] = -5
    m = b.fill_holes(m)
    assert (m[10:50, 10:50] > 0).all() and (m[:9] < 0).all()


@pytest.mark.parametrize('deep', [False, True])
@pytest.mark.parametrize('size', [(1920, 1080), (1080, 1920)])
def test_sharp_inside_blurred_outside(size, deep):
    (W, H), kind, k = size, np.uint16 if deep else np.uint8, 4 if deep else 1
    y = np.random.default_rng(0).integers(16 * k, 235 * k, (H, W), kind)
    raw = bytearray(y.tobytes() + np.full(W * H // 2, 128 * k, kind).tobytes())
    m = np.full((256, 256), -10, np.float32)
    m[64:192, 64:192] = 10
    z = (W, H, W, H, W // 4, H // 4)
    frames = [b.cpu_frame(raw, m, z, 4.5, deep)]
    pytest.importorskip('torch')
    frames.append(b.GPUFrame(z, 4.5, 'cpu', deep)(raw, m))
    for f in frames:
        o = np.frombuffer(f, kind)[:W * H].reshape(H, W)
        assert len(f) == len(raw)
        c = np.s_[H * 3 // 8:H * 5 // 8, W * 3 // 8:W * 5 // 8]
        assert (o[c] == y[c]).all()
        assert o[:H // 8].std() < 8 * k
    a, c = (np.frombuffer(f, kind).astype(int) for f in frames)
    assert np.abs(a - c).mean() < 1.5 * k


def test_roi_moves_the_mask():
    W, H = 1080, 1920
    raw = bytearray(np.random.default_rng(1).integers(16, 235, W * H * 3 // 2, np.uint8).tobytes())
    y, m, z = np.frombuffer(raw, np.uint8)[:W * H].reshape(H, W), np.full((256, 256), 10, np.float32), (W, H, W, H, 270, 480)
    for f in (b.cpu_frame(raw, m, z, 4.5, False, (200, 600, 800, 1200)), b.GPUFrame(z, 4.5, 'cpu', False, (200, 600, 800, 1200))(raw, m)):
        o = np.frombuffer(f, np.uint8)[:W * H].reshape(H, W)
        assert (o[650:1150, 250:750] == y[650:1150, 250:750]).all() and o[:500].std() < 8 and o[1300:].std() < 8


@pytest.mark.parametrize('pix,tags', [('yuv420p', ['bt709'] * 3), ('yuv420p10le', ['bt2020nc', 'bt2020', 'arib-std-b67'])])
def test_export_keeps_depth_and_colours(tmp_path, pix, tags):
    v, o = str(tmp_path / 'a.mp4'), str(tmp_path / 'b.mp4')
    subprocess.run([b.tool(), '-v', 'error', '-f', 'lavfi', '-i', 'testsrc2=s=1080x1920:d=0.2:r=30', '-pix_fmt', pix,
                    '-colorspace', tags[0], '-color_primaries', tags[1], '-color_trc', tags[2],
                    '-c:v', 'libx265' if '10' in pix else 'libx264', '-x265-params', 'log-level=error', v]
                   if '10' in pix else
                   [b.tool(), '-v', 'error', '-f', 'lavfi', '-i', 'testsrc2=s=1080x1920:d=0.2:r=30', '-pix_fmt', pix,
                    '-colorspace', tags[0], '-color_primaries', tags[1], '-color_trc', tags[2], '-c:v', 'libx264', v],
                   check=True)
    i = b.info(v)
    assert (i['deep'], i['color']) == ('10' in pix, tags)
    b.export(v, o, i, 1080, 1920, {}, 36, 0, None, True)
    j = b.info(o)
    assert (j['w'], j['h'], j['deep'], j['color']) == (1080, 1920, i['deep'], tags)


def clip(path, n=12, W=640, H=360, step=8):
    """A bright textured square that moves right over a noisy background."""
    rng = np.random.default_rng(3)
    bg, box = rng.integers(40, 90, (H, W, 3), np.uint8), rng.integers(150, 250, (120, 120, 3), np.uint8)
    raw = b''
    for k in range(n):
        f = bg.copy()
        f[100:220, 60 + step * k:180 + step * k] = box
        raw += f.tobytes()
    subprocess.run([b.tool(), '-v', 'error', '-f', 'rawvideo', '-pix_fmt', 'bgr24', '-s', f'{W}x{H}', '-r', '30', '-i', '-',
                    '-c:v', 'libx264', '-crf', '12', '-pix_fmt', 'yuv420p', path], input=raw, check=True)
    return path


def test_proxy_keeps_marked_frames(tmp_path):
    v = clip(str(tmp_path / 'c.mp4'))
    every, few = b.proxy(v, b.info(v))[0], b.proxy(v, b.info(v), 4, [5, 8])[0]
    assert sorted(every) == list(range(12)) and sorted(few) == [0, 4, 5, 8]
    for n in few:
        assert np.abs(b.unjpeg(few[n]).astype(int) - b.unjpeg(every[n])).mean() < 1


def test_masks_between_follow_the_motion(tmp_path):
    v = clip(str(tmp_path / 'c.mp4'))
    frames, w, h = b.proxy(v, b.info(v))
    x, y = np.meshgrid((np.arange(256) + .5) * 640 / 256, (np.arange(256) + .5) * 360 / 256)
    true = lambda n: np.where((x > 60 + 8 * n) & (x < 180 + 8 * n) & (y > 100) & (y < 220), 8, -8).astype(np.float16)
    got = b.between({n: true(n) for n in (0, 4, 8)}, frames, (0, 0, w, h))
    assert sorted(got) == list(range(9))
    for n in range(9):
        a, c = got[n] > 0, true(n) > 0
        assert (a & c).sum() / (a | c).sum() > .93, n


def test_p010_is_the_same_picture():
    W, H = 640, 360
    z, m = (W, H, W, H, 480, 270), np.full((256, 256), -8, np.float32)
    m[80:160, 60:190] = 8
    raw = np.random.default_rng(5).integers(64, 940, W * H * 3 // 2, np.uint16).tobytes()
    plain = b.GPUFrame(z, 4.5, 'cpu', True)(raw, m)
    room = np.empty(len(raw), np.uint8)
    assert b.GPUFrame(z, 4.5, 'cpu', True, None, True)(raw, m, room) is room
    assert room.tobytes() == b.to_p010(plain, W * H)


def test_a_failing_frame_ends_the_export(tmp_path, monkeypatch):
    v = clip(str(tmp_path / 'c.mp4'), 40)

    def broken(*_):
        raise ValueError('broken')
    monkeypatch.setattr(b, 'cpu_frame', broken)
    monkeypatch.setattr(b, 'pick_device', lambda: ('cpu', 'CPU', 0))
    with pytest.raises(SystemExit, match='broken'):
        b.export(v, str(tmp_path / 'o.mp4'), b.info(v), 640, 360, {}, 36, 0, None, True)


def test_a_second_watcher_stops(tmp_path, capsys):
    import time
    (tmp_path / 'watcher.json').write_text(json.dumps({'state': 'on', 'time': time.time()}))
    b.watch(str(tmp_path))      # would never return if it started waiting
    assert 'Already waiting' in capsys.readouterr().out
