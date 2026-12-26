@echo off
REM Lets anyone on the internet open the sign-in page, through Tailscale Funnel.
REM go-private.bat turns it off again.
set "TS=tailscale"
if exist "%ProgramFiles%\Tailscale\tailscale.exe" set "TS=%ProgramFiles%\Tailscale\tailscale.exe"
set "DATA=%~dp0."
if exist "%ProgramData%\SpeechElf\serve.cmd" set "DATA=%ProgramData%\SpeechElf\data"

if not exist "%ProgramData%\SpeechElf\serve.cmd" (
    echo   Run windows\isolate.ps1 first, so that a flaw in Speech Elf can't reach the
    echo   rest of this computer. Nothing was changed.
    pause
    exit /b 1
)
echo.
echo   This lets ANYONE on the internet open the Speech Elf sign-in page.
echo   Do this only after an independent security test and with ethics approval
echo   that covers it. Run go-private.bat at any time to turn it off.
echo.
set "SURE="
set /p SURE="Type PUBLIC to continue: "
if not "%SURE%"=="PUBLIC" (
    echo   Nothing was changed.
    pause
    exit /b 1
)
"%TS%" funnel --bg 8000
if errorlevel 1 (
    echo   Tailscale could not turn it on. Nothing is public.
    pause
    exit /b 1
)
echo on> "%DATA%\public.on"
"%TS%" serve status
pause
