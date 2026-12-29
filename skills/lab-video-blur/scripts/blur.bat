@echo off
chcp 65001 >nul
setlocal
set "HERE=%~dp0"
set "ENV=%LOCALAPPDATA%\lab-video-blur"
set "UV=uv"
where uv >nul 2>nul || set "UV=%LOCALAPPDATA%\Microsoft\WinGet\Links\uv.exe"
if "%UV%"=="uv" goto haveuv
if not exist "%UV%" winget install --id astral-sh.uv -e --accept-source-agreements --accept-package-agreements
if not exist "%UV%" echo uv was not found. Open a new window and run this again. & pause & exit /b 1
:haveuv
if exist "%ENV%\ready.txt" goto run
echo First run: installing PyTorch for your graphics card. This is a large download.
"%UV%" venv --python 3.12 --clear "%ENV%" || goto fail
"%UV%" pip install --python "%ENV%\Scripts\python.exe" --torch-backend=auto -r "%HERE%requirements.txt" || goto fail
echo ok> "%ENV%\ready.txt"
:run
cd /d "%ENV%"
"%ENV%\Scripts\python.exe" "%HERE%blur_video.py" info
if "%~1"=="" goto job
if /i "%~1"=="watch" goto watch
if /i "%~x1"==".json" ("%ENV%\Scripts\python.exe" "%HERE%blur_video.py" run "%~f1") else ("%ENV%\Scripts\python.exe" "%HERE%blur_video.py" click "%~f1")
goto end
:watch
"%ENV%\Scripts\python.exe" "%HERE%blur_video.py" watch "%HERE%jobs"
goto end
:job
if not exist "%HERE%job.json" echo Drag a video file onto blur.bat. & goto end
"%ENV%\Scripts\python.exe" "%HERE%blur_video.py" run "%HERE%job.json"
goto end
:fail
echo Installation failed. Copy this window's text into your issue or your chat with Claude.
:end
pause
