# lab-video-blur

A [Claude skill](https://support.claude.com/en/articles/12512176-what-are-skills) and command-line tool that blurs the background of lab and demo videos while the objects you choose (the test device, a laptop, the hands working on them) stay sharp for the whole video.

[한국어 안내는 아래에 있습니다.](#한국어)

![Original, a plain prompt with a box tracker, and lab-video-blur on the same clip](docs/demo.gif)

*Left: original. Middle: a plain prompt (box tracker), which keeps a rectangle sharp and loses the vehicle. Right: lab-video-blur, which keeps only the vehicle's outline sharp. Faces of bystanders in the left and middle panels were blurred for this demo.*

**Processing time**

| Machine | Clip | Time |
| - | - | - |
| NVIDIA RTX 3090, quality `best` | 24 s, 4K, 30 fps, four objects | 55 s |
| NVIDIA RTX 3090, quality `best` | 33 s, 4K, 60 fps, HDR | 2 min 17 s |
| Cloud CPU, 4 threads, no graphics card | the 30 s, 1080p, 60 fps demo clip above | 392 s (a plain prompt: 277 s) |

## What it does

- You (or Claude) mark a few points on each object in one frame.
- [SAM 2.1](https://github.com/facebookresearch/sam2) (through [Ultralytics](https://github.com/ultralytics/ultralytics)) tracks the objects through the video on the graphics card. About 8 frames per second are segmented and the frames in between follow the motion with optical flow.
- The mask edges are snapped to the picture, the background is blurred without halos, and the video is encoded again with the hardware encoder when there is one (NVENC, AMF, Quick Sync, VideoToolbox), else x264/x265.
- Resolution, frame rate, 10-bit HDR and sound are kept. The original is never overwritten; the result is `<name>_blur.mp4`.

## Repository layout

```
.claude-plugin/marketplace.json   Claude Code plugin marketplace entry
bench/                            comparisons: plain-prompt baseline, graphics card vs CPU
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

## Compared with a plain prompt (CPU)

The same 30-second 1080p 60 fps clip (a vehicle turning from front to side to rear, people and booths around it) was processed twice in a cloud workspace with 4 CPU threads and no graphics card. Both versions got the same hints: points on the object in three frames.

| Version | How it works | Time | Result |
| - | - | - | - |
| Plain prompt | box around the points, OpenCV MIL tracker, blur outside the box | 277 s | A rectangle stays sharp, so people and booths inside it stay sharp too. After about 13 s the box drifts to a walking person and the object is blurred. |
| lab-video-blur | SAM 2.1 small (picked automatically on a CPU), optical flow between segmented frames | 392 s | The object's outline stays sharp through the whole turn; the people and booths around it are blurred. |

On a CPU the skill is about 1.4x slower, and the result is clearly better. Times on a graphics card for this comparison have not been measured yet.

To run the comparison on your own clips:

```
python bench/baseline_box.py job.json plain_prompt.mp4      # plain-prompt baseline
python bench/bench.py job.json [job.json ...]               # graphics card vs CPU, writes bench/results/results.md
```

`LVB_DEVICE=cpu` forces the CPU (and a software encoder) for a fair comparison on a machine with a graphics card.

## Speed

Measured on an NVIDIA RTX 3090 with quality `best`:

| Clip | Objects | Time |
| - | - | - |
| 24 s, 4K, 30 fps | 4 | 55 s |
| 33 s, 4K, 60 fps, HDR | | 2 min 17 s |

Cards with less memory get a smaller model automatically. Other cards have not been measured yet.

## License

AGPL-3.0-or-later (see [LICENSE](LICENSE)). The program uses [Ultralytics](https://github.com/ultralytics/ultralytics), which is AGPL-3.0, and Meta's [SAM 2.1](https://github.com/facebookresearch/sam2) weights, which are Apache-2.0 and are downloaded at first run.

---

## 한국어

실험·시연 영상에서 실험장치, 노트북, 작업하는 손처럼 지정한 물체만 선명하게 두고 나머지 배경을 블러하는 Claude 스킬이자 명령줄 프로그램입니다.

- 한 프레임에서 물체마다 점 몇 개를 찍으면, SAM 2.1이 그래픽카드에서 영상 끝까지 물체를 따라갑니다.
- 해상도, 프레임레이트, 10비트 HDR, 소리는 그대로 유지되고 원본은 덮어쓰지 않습니다(`<이름>_blur.mp4`).
- 지원 그래픽카드: NVIDIA(CUDA), AMD(ROCm, 리눅스), Intel Arc(XPU), Apple 실리콘(MPS). 없으면 CPU로 돌지만 매우 느립니다.

### 설치

- **Claude Code:** `/plugin marketplace add jaemin404/lab-video-blur` 후 `/plugin install lab-video-blur@lab-video-blur`
- **Claude.ai·데스크톱 앱:** `skills/lab-video-blur` 폴더를 zip으로 묶어 사용자 지정 스킬로 업로드합니다. 프로그램은 그래픽카드가 있는 PC에서 돌아야 하며, 방법은 `references/remote-watcher.md`에 있습니다.
- **명령줄만:** Windows는 `blur.bat`을 한 번 실행하거나 영상을 그 위로 끌어다 놓고, 리눅스·macOS는 `./blur.sh info`로 처음 설정한 뒤 `./blur.sh 영상.mp4`를 실행합니다.

### 속도

RTX 3090, 품질 `best` 기준으로 4K 30fps 24초 영상(물체 4개)이 55초, 4K 60fps HDR 33초 영상이 2분 17초 걸렸습니다. 다른 그래픽카드는 아직 측정하지 않았습니다.

### 프롬프트만 쓴 방식과 비교 (CPU)

같은 30초 1080p 60fps 영상(앞→옆→뒤로 도는 물체, 주변에 사람과 부스)을 그래픽카드 없는 CPU 4스레드 환경에서 두 번 처리했어요. 두 방식 모두 같은 힌트(세 프레임에 찍은 점)를 받았어요.

- **프롬프트만 (박스 추적):** 277초. 네모 박스만 선명해서 박스 안의 사람·부스도 남고, 13초쯤부터 박스가 걷는 사람 쪽으로 옮겨가 물체가 흐려졌어요.
- **lab-video-blur:** 392초. 도는 동안 물체 윤곽만 선명하고 주변은 블러됐어요.

CPU에서는 약 1.4배 느리지만 결과는 확실히 나아요. 그래픽카드에서의 비교 시간은 아직 재지 않았어요. 비교는 `bench/baseline_box.py`와 `bench/bench.py`로 직접 돌려 볼 수 있어요.

### 라이선스

AGPL-3.0-or-later. 사용하는 Ultralytics가 AGPL-3.0이고, SAM 2.1 가중치는 Apache-2.0입니다.
