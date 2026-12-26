@echo off
REM Starts Speech Elf without contacting the internet. Use run.bat once first,
REM and use each model once, so that everything needed is on this computer.
set HF_HUB_OFFLINE=1
set TRANSFORMERS_OFFLINE=1
call "%~dp0run.bat"
