@echo off
REM Opens the PUBLIC Cloudflare link. For demos only, never with patient data:
REM Cloudflare decrypts everything that goes through it. Start run.bat first.
REM Close this window to take the link down.

echo.
echo   Public link for DEMOS ONLY. Do not use it with patient data.
echo   Close this window to take the link down.
echo.
pause
cloudflared tunnel run --url http://localhost:8000 speechelf
pause
