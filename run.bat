@echo off
REM Speech Elf - run locally (Windows).
REM Loads fixed settings from config.env if present. Logins are in users.json.

cd /d "%~dp0"

REM Load config.env (KEY=VALUE lines; lines starting with # are skipped).
if exist config.env (
    for /f "usebackq eol=# tokens=1,* delims==" %%A in ("config.env") do set "%%A=%%B"
)

if not exist .venv (
    echo Creating virtual environment...
    python -m venv .venv
)
call .venv\Scripts\activate.bat

REM Install/update dependencies every start (fast when already satisfied),
REM so newly added packages are picked up automatically.
echo Checking dependencies...
pip install -r backend\requirements.txt -q

REM Point phonemizer at the eSpeak NG DLL (default install path), if present.
if exist "C:\Program Files\eSpeak NG\libespeak-ng.dll" (
    set PHONEMIZER_ESPEAK_LIBRARY=C:\Program Files\eSpeak NG\libespeak-ng.dll
)

REM Every account needs a password and an authenticator app. This asks for
REM whatever is missing, and says nothing when all accounts are ready.
python backend\auth.py setup
if errorlevel 1 (
    pause
    exit /b 1
)

REM This starts no public link. For access from other devices, see "Using it from
REM another device" in README.md.

cd backend
echo.
echo   Speech Elf running at:  http://localhost:8000
echo   Model: %WHISPER_MODEL%   (the first transcription downloads it once)
echo.
start "" http://localhost:8000
uvicorn main:app --host 127.0.0.1 --port 8000

