@echo off
REM Speech Elf, completely local. Only this computer can open it.
cd /d "%~dp0"

if not exist config.env copy config.example.env config.env >nul

if exist config.env (
    for /f "usebackq eol=# tokens=1,* delims==" %%A in ("config.env") do set "%%A=%%B"
)

if exist .venv\Scripts\activate.bat goto ready
python --version >nul 2>&1
if errorlevel 1 (
    echo Python is not installed. Get it from https://www.python.org/downloads/
    echo and tick "Add Python to PATH" while installing. Then start run.bat again.
    pause
    exit /b 1
)
echo Preparing Speech Elf. The first time takes a while...
python -m venv .venv
if errorlevel 1 (
    pause
    exit /b 1
)

:ready
call .venv\Scripts\activate.bat
if defined HF_HUB_OFFLINE goto installed
echo Checking that everything is installed...
pip install -r backend\requirements.txt -q
if errorlevel 1 (
    echo Something could not be installed. Check the internet connection and try again.
    pause
    exit /b 1
)
python backend\check_updates.py --weekly

:installed
if exist "C:\Program Files\eSpeak NG\libespeak-ng.dll" set "PHONEMIZER_ESPEAK_LIBRARY=C:\Program Files\eSpeak NG\libespeak-ng.dll"
if exist "C:\Program Files\Tesseract-OCR\tesseract.exe" set "TESSERACT_CMD=C:\Program Files\Tesseract-OCR\tesseract.exe"

REM After windows\isolate.ps1, the app runs under its own Windows account.
set "ELF=%ProgramData%\SpeechElf"
if exist "%ELF%\serve.cmd" set "SPEECH_ELF_DATA=%ELF%\data"

REM The first start asks for a username, a password and an authenticator app.
python backend\auth.py setup
if errorlevel 1 (
    pause
    exit /b 1
)

if exist "%ELF%\serve.cmd" goto isolated

cd backend
echo.
echo   Speech Elf is at http://localhost:8000 on this computer only.
echo   Keep this window open while you use it. Close it to stop.
echo.
start "" http://localhost:8000
uvicorn main:app --host 127.0.0.1 --port 8000
pause
exit /b

:isolated
schtasks /run /tn "Speech Elf" >nul
if errorlevel 1 (
    echo Speech Elf could not be started. Run windows\isolate.ps1 again.
    pause
    exit /b 1
)
echo.
echo   Speech Elf is running under its own Windows account, at http://localhost:8000
echo   It keeps running if you close this window. Press a key here to stop it.
echo   If something is wrong, look in %ELF%\data\server.log
echo.
start "" http://localhost:8000
pause >nul
schtasks /end /tn "Speech Elf" >nul
echo   Stopped.
