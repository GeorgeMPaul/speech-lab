@echo off
REM Turns public access off at once. Speech Elf itself refuses visitors from the
REM internet as soon as public.on is gone, even if Tailscale can't be reached.
set "TS=tailscale"
if exist "%ProgramFiles%\Tailscale\tailscale.exe" set "TS=%ProgramFiles%\Tailscale\tailscale.exe"
set "DATA=%~dp0."
if exist "%ProgramData%\SpeechElf\serve.cmd" set "DATA=%ProgramData%\SpeechElf\data"

if exist "%DATA%\public.on" del "%DATA%\public.on"
if exist "%DATA%\public.on" (
    echo   COULD NOT TURN IT OFF. Close Speech Elf now, or switch off the internet.
) else (
    echo   Speech Elf now refuses everyone who comes from the internet.
)
"%TS%" funnel reset
"%TS%" serve --bg 8000
echo.
"%TS%" serve status
echo.
echo   The line above must say "tailnet only", not "Funnel on".
if not "%~1"=="/quiet" pause
