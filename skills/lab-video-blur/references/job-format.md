# job.json

```json
{
  "video": "experiment.mp4",
  "out": "experiment_blur.mp4",
  "sigma": 36,
  "quality": "auto",
  "step": 4,
  "roi": [200, 100, 1700, 1000],
  "objects": [
    {"name": "device", "frame": 120,
     "points": [[960, 540], [1010, 600], [900, 480]],
     "negative": [[1200, 540]]},
    {"name": "hand", "frame": 300, "range": [250, 900], "fill_holes": false,
     "points": [[700, 650], [740, 700]]}
  ]
}
```

| Key | Required | Meaning |
| - | - | - |
| `video` | yes | Input video. Relative paths are relative to the job file. In a watched job folder: a bare file name. |
| `out` | no | Output `.mp4`. Default `<video>_blur.mp4`. Must not be the input. |
| `sigma` | no | Blur radius in pixels for a video whose long side is 3840 px (scaled for other sizes). Default 36; 20 is light, 72 strong. |
| `quality` | no | `auto` (by graphics memory), `best` (SAM 2.1 large, 1024 px), `balanced` (base, 1024), `fast` (large, 768), `light` (small, 768). When memory runs out, the next lighter one is tried. |
| `step` | no | Segment every n-th frame (1-8) and follow the motion in between with optical flow. Default: about 8 segmented frames per second. |
| `roi` | no | `[x0, y0, x1, y1]`: a window that holds every object in every frame. Only it is segmented, which gives finer edges for small or thin objects. |
| `objects` | yes | What stays sharp. |

Each object:

| Key | Required | Meaning |
| - | - | - |
| `frame` | yes | Frame where the points are marked; the object is tracked forwards and backwards from it. |
| `points` | yes | `[x, y]` points on the object. |
| `negative` | no | `[x, y]` points next to the object that are not part of it. |
| `range` | no | `[first, last]` frames in which the object exists. Default: the whole video. |
| `fill_holes` | no | Close holes in the mask. Default `true`; use `false` for hands and thin or open parts. |
| `name` | no | Shown in error messages. |

All coordinates are in the picture that the `frame` command writes: a copy of the video whose long side is 1920 px.

Try settings on part of the video with `blur_video.py run job.json --limit A B`; the range must contain every marked frame.
