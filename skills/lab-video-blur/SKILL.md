---
name: lab-video-blur
description: Blur the background of a lab or demo video while chosen objects (the test device, a laptop, the hands working on them) stay sharp, using SAM 2 video segmentation on the GPU. Use when the user sends a video and asks to blur everything except certain objects (배경 블러, 실험장치랑 노트북 빼고 블러).
license: AGPL-3.0-or-later. Complete terms in LICENSE.txt
compatibility: Needs Python 3.10+, PyTorch and ffmpeg (bundled through imageio-ffmpeg). A graphics card is strongly recommended (NVIDIA CUDA, AMD ROCm on Linux, Intel XPU, Apple MPS); a CPU works but is very slow.
metadata:
  version: "1.0.0"
---

# Lab video background blur

Keep the named objects sharp for the whole video and blur the rest. Reply in the user's language.

## Defaults
- Sharp when the user names nothing: the test device, the laptop, and hands that touch them. Everything else is blurred.
- A hand or arm that touches a sharp object stays sharp as a whole; a hand cut off at the object's edge looks broken. Say so in the reply.
- `sigma` 36. Use 72 for a strong blur, 20 for a light one.
- Resolution, frame rate, HDR and sound stay. The result is `<original>_blur.mp4`; never overwrite the original.
- If code, a terminal, messages or names can be read on a screen in the video, mention it in one line.

## Where it runs
`scripts/blur_video.py` needs a graphics card for reasonable speed. Run `python scripts/blur_video.py info` to see what is there. Run `--help` before reading the source; the script is long and is meant to be used as a black box.

- **This shell has a graphics card:** use `run` directly.
- **The card is in another computer (usually the user's PC) that this shell cannot use:** a small watcher program on that computer runs the jobs. Follow [references/remote-watcher.md](references/remote-watcher.md).
- **No graphics card anywhere:** it works on a CPU but takes seconds per frame. Say so first. For one flat, rigid object without hands (a keyboard, a board), matching features of every frame to one reference frame and moving a polygon with the homography is much faster.

First run: `scripts/blur.bat` (Windows) or `scripts/blur.sh` (Linux, macOS) creates a private Python environment with [uv](https://docs.astral.sh/uv/) and installs PyTorch for the card it finds. By hand, the user can drag a video onto `blur.bat` and click the objects.

## Marking the objects
1. `sheet VIDEO sheet.jpg`, then `frame VIDEO N f.png` for the frames to mark. Look at both.
2. Write `job.json` ([references/job-format.md](references/job-format.md), example in `assets/job.example.json`). Give each object 3-6 points spread over all its differently coloured parts (housing, plate; screen, bezel, keyboard) and 2-4 `negative` points on things right next to it. Mark it in a frame where it is fully visible.
3. Make a shaft, knob or cable end that stands on the device its own object, or it blurs when a hand comes in front of it.
4. Give a hand its own object with `range` = the frames where it appears and `"fill_holes": false`.
5. If everything to keep stays inside one part of the picture, set `"roi": [x0, y0, x1, y1]` with a margin: small and thin parts come out much finer. It must hold the objects in every frame.
6. Thin poles, handles and hanging parts: own objects, `"fill_holes": false`, negative points in the gaps. If an object turns round, mark it in two frames with ranges that overlap a little.
7. Draw the points on the frame and look before starting a long run.

## Check before sending
- Look at about 12 frames: the first, the last, the hand entering, the fastest movement, and one full-size crop of the device edge.
- Usual faults: a part of the device blurred (add a point on it), a sliver of background along an edge (add a negative point there), a jump when a hand passes (split the object's `range` and mark it again).
- Try changes with `run job.json --limit A B`; the range must contain the marked frame.

## Speed
Measured on an RTX 3090 (24 GB) with quality `best`: a 24-second 4K 30 fps clip with four objects took 55 s, a 33-second 4K 60 fps HDR clip 2 min 17 s. Copying the video and checking come on top. Cards with less memory get a smaller model automatically (`quality` `auto`).
- Run a few seconds first (`--limit`, or a short cut of the video as its own job), look at it, then do the whole video once. Do not repeat full runs to compare settings unless the user asks.
- By default about 8 frames per second are segmented and the frames in between follow the motion. Set `"step": 1` or `2` only if a fast hand or a thin moving part looks wrong.
