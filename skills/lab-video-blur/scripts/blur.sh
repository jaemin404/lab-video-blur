#!/bin/sh
# Linux and macOS: ./blur.sh VIDEO | ./blur.sh job.json | ./blur.sh watch [FOLDER] | ./blur.sh info
set -e
here=$(cd "$(dirname "$0")" && pwd)
env="${XDG_DATA_HOME:-$HOME/.local/share}/lab-video-blur"
py="$env/bin/python"
command -v uv >/dev/null 2>&1 || { echo "Install uv first: https://docs.astral.sh/uv/getting-started/installation/"; exit 1; }
if [ ! -f "$env/ready.txt" ]; then
  echo "First run: installing PyTorch for your graphics card. This is a large download."
  uv venv --python 3.12 --clear "$env"
  uv pip install --python "$py" --torch-backend=auto -r "$here/requirements.txt"
  echo ok > "$env/ready.txt"
fi
abs() { case "$1" in /*) echo "$1" ;; *) echo "$PWD/$1" ;; esac; }
case "$1" in
  "") sed -n 2p "$0"; exit 1 ;;
  info) set -- info ;;
  watch) set -- watch "$(abs "${2:-$here/jobs}")" ;;
  *.json) set -- run "$(abs "$1")" ;;
  *) set -- click "$(abs "$1")" ;;
esac
cd "$env"
exec "$py" "$here/blur_video.py" "$@"
