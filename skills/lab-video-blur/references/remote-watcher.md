# Running jobs on another computer's graphics card

Use this when the graphics card is in the user's own PC and the shell Claude works in cannot use it, but Claude can write to a folder on that PC (for example through a connected folder in Claude's desktop app or Claude Code running there).

A small watcher that stays open on that PC runs every job folder that appears.

## Setup
1. The program lives in one folder that Claude can write to, for example `Downloads/lab-video-blur`, with everything from `scripts/`. Ask for access to the folder if it is not connected.
2. Read `jobs/watcher.json` there. `time` (Unix seconds) less than a minute old means the watcher is on. If not, start it (below). It runs until its window is closed. The first start installs PyTorch, which is a large download.

## Sending a job
1. Create `jobs/<video name>/`, copy the video into it, then write `job.json` last, with `video` as a bare file name. The watcher refuses paths outside the job folder and waits until the video's size stops changing.
2. The watcher writes `status.json` (`running`, `done`, `failed`) and `log.txt` in the job folder.
3. On `failed`, read the log. An empty file named `cancel` in the job folder stops a running job. If `watcher.json` stops updating, read `jobs/watcher_error.json`. For another try make a new job folder.

## Starting the watcher
- **Windows:** double-click `start_watch.bat`. If Claude has a computer-use tool on that PC, Claude can do it: ask for access to File Explorer only, with a reason such as "start the video blur program", open the program folder (leave the user's other windows alone), and double-click `start_watch.bat`. Start nothing else there.
- **Linux, macOS:** `./blur.sh watch` in the program folder.
- Wait about 20 seconds and check that `time` in `watcher.json` is fresh. A second start does no harm: it notices the first and stops.
- If the PC cannot be reached (asleep, app closed) or access is declined, ask the user to start it.
