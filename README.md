# lab-video-blur

A [Claude skill](https://support.claude.com/en/articles/12512176-what-are-skills) and command-line tool that blurs the background of lab and demo videos while the objects you choose (the test device, a laptop, the hands working on them) stay sharp for the whole video.

[한국어 안내는 아래에 있습니다.](#한국어)

<p align="center"><a href="docs/demo/before_after.gif"><picture><source media="(min-width: 768px)" srcset="docs/demo/before_after.gif"><img src="docs/demo/before_after.jpg" width="100%" alt="Before and after: only the chosen worker stays sharp"></picture></a></p>

> **Beta.** On a graphics card it has only been run on Windows with an NVIDIA RTX 3090. AMD, Intel, Apple and the mouse-click window (`click`, dragging a video onto `blur.bat`) are written but untested; reports are welcome.

## Demo

Left: original. Middle: simple box tracking (`bench/baseline_box.py`). Right: this skill. Both got the same marked points, and only one worker was marked in the second clip.

### A vehicle turning, hand-held camera

<a href="docs/demo/demo_car.gif"><picture><source media="(min-width: 768px)" srcset="docs/demo/demo_car.gif"><img src="docs/demo/demo_car.jpg" width="100%" alt="Vehicle: original, simple box tracking, lab-video-blur"></picture></a>

### One of two workers, dressed alike

The box loses her at the pillar and stays there.

<a href="docs/demo/demo_worker.gif"><picture><source media="(min-width: 768px)" srcset="docs/demo/demo_worker.gif"><img src="docs/demo/demo_worker.jpg" width="100%" alt="Workers: original, simple box tracking, lab-video-blur"></picture></a>

### Kettle, mug, hands and the stream of coffee

Six small objects, including a thin spout.

<a href="docs/demo/demo_coffee.gif"><picture><source media="(min-width: 768px)" srcset="docs/demo/demo_coffee.gif"><img src="docs/demo/demo_coffee.jpg" width="100%" alt="Coffee: original, simple box tracking, lab-video-blur"></picture></a>

Faces are pixelated in these GIFs for privacy. The program itself does not do that.

Credits: the vehicle clip is by the author. The workers are from [intel-iot-devkit/sample-videos](https://github.com/intel-iot-devkit/sample-videos) (`worker-zone-detection.mp4`, [CC BY 4.0](https://creativecommons.org/licenses/by/4.0/)), cut, resized, blurred and faces pixelated. The coffee clip is a sample from [facebookresearch/sam2](https://github.com/facebookresearch/sam2) (`demo/data/gallery/04_coffee.mp4`, repository licensed under Apache-2.0), cut, resized and blurred.

## How well it works

The three clips above, measured with the same marked points for both methods.

### Time

| Clip | Simple box, CPU | This skill, same CPU | This skill, RTX 3090 |
| - | - | - | - |
| Worker, 7.6 s, 1080p 60 fps, 1 object | 82 s | 197 s | **14-17 s** |
| Vehicle, 7 s, 1080p 60 fps, 2 marks | 77 s | 183 s | **13-20 s** |
| Coffee, 9.6 s, 720p 30 fps, 6 objects | 97 s | 767 s | **18-21 s** |

CPU: 2 cores in a cloud workspace. Times are the program's own and leave out installing it, marking the points and checking the result. With a graphics card the skill is quick; on a CPU it is 2 to 8 times slower than the box, and every extra object costs time.

### Quality

| Clip | Method | Object kept sharp | Background inside the sharp area |
| - | - | - | - |
| Worker | Simple box | 69% | 67% |
| | **This skill, RTX 3090** | **97%** | **2%** |
| | This skill, CPU | 96% | 5% |
| Vehicle | Simple box | 76% | 18% |
| | **This skill, RTX 3090** | **99.6%** | **0.3%** |
| | This skill, CPU | 99% | 2% |
| Coffee | Simple box | 74% | 51% |
| | **This skill, RTX 3090** | **99%** | **1%** |
| | This skill, CPU | 98% | 3% |

Averages over all frames; higher is better in the first column, lower in the second. In the worker clip the box loses the person after 4.5 s and never finds her again.

**Read these numbers with care.** There is no hand-drawn ground truth: the reference is the skill's own large model run on every single frame, checked by eye on sample frames. That favours the skill, so its rows show how little is lost by segmenting only about 8 frames per second, not absolute accuracy. The box rows are a fair picture of what a rectangle keeps and misses. Three clips are also a small sample.

### When it is worth using

| Works well | Expect trouble |
| - | - |
| Objects you can point at: devices, laptops, vehicles, tools, people | Overlapping objects of the same colour |
| Moving or hand-held cameras, objects that turn | A very fast hand: a few frames may be off (`"step": 1` helps) |
| Thin parts, when marked as their own object | An object that looks completely different later: mark it again in a second frame |
| A computer with a graphics card | CPU only, with long clips or many objects |

If a rough rectangle is good enough, the object hardly moves and there is no graphics card, a simple box is faster.

## What it does

- You (or Claude) mark a few points on each object in one frame.
- [SAM 2.1](https://github.com/facebookresearch/sam2) (through [Ultralytics](https://github.com/ultralytics/ultralytics)) tracks the objects through the video on the graphics card. About 8 frames per second are segmented and the frames in between follow the motion with optical flow.
- The mask edges are snapped to the picture, the background is blurred without halos, and the video is encoded again with the hardware encoder when there is one (NVENC, AMF, Quick Sync, VideoToolbox), else x264/x265.
- Resolution, frame rate, 10-bit HDR and sound are kept. The original is never overwritten; the result is `<name>_blur.mp4`.

## Repository layout

```
.claude-plugin/marketplace.json   Claude Code plugin marketplace entry
docs/                             GIFs in this README
tests/                            pytest tests
bench/                            comparisons: simple box baseline, graphics card vs CPU
skills/lab-video-blur/
├── SKILL.md                      instructions Claude follows
├── LICENSE.txt
├── scripts/
│   ├── blur_video.py             the program (sheet, frame, run, click, watch, info)
│   ├── blur.bat / blur.sh        first-run setup and launcher (Windows / Linux, macOS)
│   ├── start_watch.bat           starts the job watcher on Windows
│   └── requirements.txt
├── references/
│   ├── job-format.md             every job.json key
│   └── remote-watcher.md         running jobs on another PC's graphics card
└── assets/job.example.json
```

## Requirements

- Python 3.10 or newer (the launchers install Python 3.12 with [uv](https://docs.astral.sh/uv/) for you).
- A graphics card is strongly recommended. The program picks the first it finds:
  NVIDIA (CUDA), AMD (ROCm build of PyTorch, Linux), Intel Arc (XPU), Apple silicon (MPS).
  Without one it runs on the CPU, at several seconds per frame.
- ffmpeg is taken from `PATH`, or from the `imageio-ffmpeg` package.
- On first use Ultralytics downloads the SAM 2.1 weights for the chosen quality.

## Install

### Claude Code

```
/plugin marketplace add jaemin404/lab-video-blur
/plugin install lab-video-blur@lab-video-blur
```

Then send a video and ask, for example, "blur everything except the test rig and my laptop".

### Claude.ai and the Claude desktop app

Zip the `skills/lab-video-blur` folder and upload it as a custom skill, as described in [Using skills in Claude](https://support.claude.com/en/articles/12512180-using-skills-in-claude). The program itself has to run on a computer with a graphics card: see `references/remote-watcher.md`.

### Command line only

```
# Windows: double-click blur.bat once, or drag a video onto it
# Linux, macOS:
cd skills/lab-video-blur/scripts
./blur.sh info            # first run creates the environment and installs PyTorch for your card
./blur.sh video.mp4       # opens a window: click what stays sharp, press Enter
./blur.sh job.json        # run a prepared job
```

Or install the packages yourself (install PyTorch for your card from [pytorch.org](https://pytorch.org) first):

```
pip install -r skills/lab-video-blur/scripts/requirements.txt
python skills/lab-video-blur/scripts/blur_video.py --help
```

## Usage

| Command | What it does |
| - | - |
| `info` | Shows the graphics card, the quality it gets and the encoder. |
| `sheet VIDEO OUT.jpg [--n 16]` | Contact sheet with frame numbers. |
| `frame VIDEO N OUT.png` | One frame with a coordinate grid, for picking points. |
| `click VIDEO` | Pick the objects with the mouse, then run. |
| `run JOB.json [--limit A B]` | Segment, blur and export. `--limit` tries a few frames first. |
| `watch FOLDER` | Runs every `FOLDER/<name>/job.json` that appears. |

The job format is in [references/job-format.md](skills/lab-video-blur/references/job-format.md).

## Compared with simple box tracking (CPU)

<details>
<summary>Show the GIF of this clip (3.6 MB)</summary>

<a href="docs/demo.gif"><picture><source media="(min-width: 768px)" srcset="docs/demo.gif"><img src="docs/demo.jpg" width="100%" alt="Original, simple box tracking and lab-video-blur on the 30 s clip"></picture></a>

*Left: original. Middle: what a plain prompt gave (a box tracker), which keeps a rectangle sharp and loses the vehicle. Right: lab-video-blur. Bystanders' faces in the left and middle panels were blurred for this demo.*

</details>

The same 30-second 1080p 60 fps clip (a vehicle turning from front to side to rear, people and booths around it) was processed twice in a cloud workspace with 4 CPU threads and no graphics card. Both versions got the same hints: points on the object in three frames. This is one clip against one simple method that a plain prompt may lead to, not a general comparison with prompting.

| Version | How it works | Time | Result |
| - | - | - | - |
| Simple box | box around the points, OpenCV MIL tracker, blur outside the box | 277 s | A rectangle stays sharp, so people and booths inside it stay sharp too. After about 13 s the box drifts to a walking person and the object is blurred. |
| lab-video-blur | SAM 2.1 small (picked automatically on a CPU), optical flow between segmented frames | 392 s | The object's outline stays sharp through the whole turn; the people and booths around it are blurred. |

For this one-object clip the skill was about 1.4x slower on a CPU, and the result is clearly better; the clips above show 2 to 8 times. Times on a graphics card for this comparison have not been measured yet.

To run the comparison on your own clips:

```
python bench/baseline_box.py job.json simple_box.mp4        # simple box baseline
python bench/bench.py job.json [job.json ...]               # graphics card vs CPU, writes bench/results/results.md
```

`LVB_DEVICE=cpu` forces the CPU (and a software encoder) for a fair comparison on a machine with a graphics card.

## Speed

Measured on an NVIDIA RTX 3090 with quality `best`:

| Clip | Objects | Time |
| - | - | - |
| 24 s, 4K, 30 fps | 4 | 55 s |
| 33 s, 4K, 60 fps, HDR | 4 | 2 min 17 s |

Cards with less memory get a smaller model automatically. Other cards have not been measured yet.

## Limits

Blur is not redaction: text or faces can sometimes still be made out. Check the result, and crop or cover anything that must stay secret. A very fast hand can be off for a few frames; `"step": 1` segments every frame.

## License

AGPL-3.0-or-later (see [LICENSE](LICENSE)). The program uses [Ultralytics](https://github.com/ultralytics/ultralytics), which is AGPL-3.0, and Meta's [SAM 2.1](https://github.com/facebookresearch/sam2) weights, which are Apache-2.0 and are downloaded at first run.

---

## 한국어

실험·시연 영상에서 실험장치, 노트북, 작업하는 손처럼 지정한 물체만 선명하게 두고 나머지 배경을 블러하는 Claude 스킬이자 명령줄 프로그램입니다.

- 한 프레임에서 물체마다 점 몇 개를 찍으면, SAM 2.1이 그래픽카드에서 영상 끝까지 물체를 따라갑니다.
- 해상도, 프레임레이트, 10비트 HDR, 소리는 그대로 유지되고 원본은 덮어쓰지 않습니다(`<이름>_blur.mp4`).
- 지원 그래픽카드: NVIDIA(CUDA), AMD(ROCm, 리눅스), Intel Arc(XPU), Apple 실리콘(MPS). 없으면 CPU로 돌지만 매우 느립니다.

### 전후 비교

위 [Demo](#demo)의 GIF는 왼쪽부터 원본, 단순 박스 추적, 이 스킬입니다. 두 방식에 같은 점을 찍어 주었습니다.

- **차:** 손으로 들고 찍은 영상에서 차가 옆에서 뒤로 도는 장면
- **작업자:** 비슷한 옷을 입은 두 사람 중 한 명만 선명하게. 박스 방식은 기둥에서 사람을 놓칩니다.
- **커피:** 주전자, 가는 주둥이, 컵, 양손, 커피 줄기

GIF의 얼굴은 개인정보 보호를 위해 따로 모자이크했습니다. 이 프로그램에 얼굴 모자이크 기능은 없습니다.

### 얼마나 효과가 있나

| 영상 | 박스 (CPU) | 스킬 (같은 CPU) | 스킬 (RTX 3090) |
| - | - | - | - |
| 작업자 7.6초 | 82초 | 197초 | **14~17초** |
| 차 7초 | 77초 | 183초 | **13~20초** |
| 커피 9.6초, 물체 6개 | 97초 | 767초 | **18~21초** |

| 영상 | 물체가 선명하게 남은 비율 (박스 → 스킬) | 선명한 영역에 섞인 배경 (박스 → 스킬) |
| - | - | - |
| 작업자 | 69% → **97%** | 67% → **2%** |
| 차 | 76% → **99.6%** | 18% → **0.3%** |
| 커피 | 74% → **99%** | 51% → **1%** |

- 그래픽카드가 있으면 빠르고 결과도 좋습니다. CPU만 있으면 박스보다 2~8배 느리고, 물체가 많을수록 더 느립니다.
- 사람이 직접 그린 정답이 아니라 이 스킬의 큰 모델로 모든 프레임을 분석한 결과를 기준으로 잰 값이라 스킬에 유리합니다. 영상도 3개뿐입니다.
- 색이 비슷한 물체가 겹치거나 손이 아주 빠르게 움직이면 몇 프레임 어긋날 수 있습니다.

### 알아둘 점

- 베타입니다. 그래픽카드로는 Windows와 RTX 3090에서만 시험했습니다. AMD, Intel, Apple 그래픽카드와 마우스 클릭 화면은 아직 시험하지 못했습니다.
- 블러는 글씨나 얼굴을 완전히 지우는 방법이 아닙니다. 꼭 숨겨야 하는 정보는 결과를 확인하고 잘라 내거나 덮으세요.

### 설치

- **Claude Code:** `/plugin marketplace add jaemin404/lab-video-blur` 후 `/plugin install lab-video-blur@lab-video-blur`
- **Claude.ai·데스크톱 앱:** `skills/lab-video-blur` 폴더를 zip으로 묶어 사용자 지정 스킬로 업로드합니다. 프로그램은 그래픽카드가 있는 PC에서 돌아야 하며, 방법은 `references/remote-watcher.md`에 있습니다.
- **명령줄만:** Windows는 `blur.bat`을 한 번 실행하거나 영상을 그 위로 끌어다 놓고, 리눅스·macOS는 `./blur.sh info`로 처음 설정한 뒤 `./blur.sh 영상.mp4`를 실행합니다.

### 속도

RTX 3090, 품질 `best` 기준으로 4K 30fps 24초 영상(물체 4개)이 55초, 4K 60fps HDR 33초 영상이 2분 17초 걸렸습니다. 다른 그래픽카드는 아직 측정하지 않았습니다.

### 단순 박스 추적과 비교 (CPU, 영상 1개)

같은 30초 1080p 60fps 영상(앞→옆→뒤로 도는 물체, 주변에 사람과 부스)을 그래픽카드 없는 CPU 4스레드 환경에서 두 번 처리했어요. 두 방식 모두 같은 힌트(세 프레임에 찍은 점)를 받았어요.

- **단순 박스 추적:** 277초. 네모 박스만 선명해서 박스 안의 사람·부스도 남고, 13초쯤부터 박스가 걷는 사람 쪽으로 옮겨가 물체가 흐려졌어요.
- **lab-video-blur:** 392초. 도는 동안 물체 윤곽만 선명하고 주변은 블러됐어요.

물체가 하나인 이 영상에서는 CPU로 약 1.4배 느렸지만 결과는 확실히 나아요. 그래픽카드에서의 비교 시간은 아직 재지 않았어요. 비교는 `bench/baseline_box.py`와 `bench/bench.py`로 직접 돌려 볼 수 있어요.

### 라이선스

AGPL-3.0-or-later. 사용하는 Ultralytics가 AGPL-3.0이고, SAM 2.1 가중치는 Apache-2.0입니다.
