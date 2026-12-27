<#
Speech Elf: run the app under its own Windows account.

Without this, a flaw in Speech Elf would let an attacker do whatever you can do on
this computer. With it, the app
  - can't open your documents, photos, browser data or other private files
  - can't change its own program files
  - can't connect to the internet or to other computers, so nothing can be sent out
Only its own data folder (C:\ProgramData\SpeechElf\data) can be written to.

Run once, in a PowerShell window opened with "Run as administrator":
    powershell -ExecutionPolicy Bypass -File windows\isolate.ps1
To go back:
    powershell -ExecutionPolicy Bypass -File windows\isolate.ps1 -Undo

Use run.bat once before this, and use each model once, so that everything is
downloaded. Run it again after moving the folder or downloading another model.
#>
param([switch]$Undo)
$ErrorActionPreference = "Stop"

$App  = Split-Path -Parent $PSScriptRoot
$Base = Join-Path $env:ProgramData "SpeechElf"
$Data = Join-Path $Base "data"
$Name = "SpeechElf"
$Rule = "Speech Elf: no connections out"
$Me   = [Security.Principal.WindowsIdentity]::GetCurrent()

if (-not ([Security.Principal.WindowsPrincipal]$Me).IsInRole("Administrators")) {
    Write-Host "Open PowerShell with 'Run as administrator' and run this again."
    exit 1
}

function Run($exe) {
    $out = & $exe @args 2>&1
    if ($LASTEXITCODE -ne 0) { throw "$exe failed: $out" }
}

# What the app has to read. Nothing here lets it change anything.
$Python = & "$App\.venv\Scripts\python.exe" -c "import sys; print(sys.base_prefix)"
if (-not $Python) { Write-Host "Start run.bat once first."; exit 1 }
$Hub = if ($env:HF_HUB_CACHE) { $env:HF_HUB_CACHE } elseif ($env:HF_HOME) { "$env:HF_HOME\hub" } else { "$env:USERPROFILE\.cache\huggingface\hub" }
# Stanza (Tamil morphology) moves its folder between versions, so ask the one installed.
$ask = @'
import importlib.util as u
try:
    from stanza.resources.common import DEFAULT_MODEL_DIR as d
except Exception:
    d = ''
print(d)
print('yes' if u.find_spec('en_core_web_sm') else 'no')
'@
$Stanza, $English = & "$App\.venv\Scripts\python.exe" -c $ask
if (-not $Stanza) { $Stanza = "$env:USERPROFILE\stanza_resources" }
$EasyOcr = "$env:USERPROFILE\.EasyOCR\model"
$Readable = @("$App\backend", "$App\frontend", "$App\.venv", "$App\config.env", $Python, $Hub, $Stanza, $EasyOcr) |
    Where-Object { Test-Path $_ }

if ($Undo) {
    Unregister-ScheduledTask -TaskName "Speech Elf" -Confirm:$false -ErrorAction SilentlyContinue
    Get-NetFirewallRule -DisplayName $Rule -ErrorAction SilentlyContinue | Remove-NetFirewallRule
    if (Get-LocalUser $Name -ErrorAction SilentlyContinue) {
        foreach ($p in $Readable) { Run icacls $p /remove $Name /Q }
        Remove-LocalUser $Name
    }
    foreach ($f in "users.json", "requests.json", "device.key") {
        if (Test-Path "$Data\$f") { Move-Item "$Data\$f" "$App\$f" -Force }
    }
    Remove-Item "$Base\serve.cmd", "$Data\public.on" -Force -ErrorAction SilentlyContinue
    Write-Host "Done. run.bat runs Speech Elf under your own account again."
    exit 0
}

# ---- the account: no known password, no sign-in at the screen or over the network
$chars = New-Object byte[] 48
[Security.Cryptography.RandomNumberGenerator]::Create().GetBytes($chars)
$plain  = "aA1!" + [Convert]::ToBase64String($chars)
$secret = ConvertTo-SecureString $plain -AsPlainText -Force
if (Get-LocalUser $Name -ErrorAction SilentlyContinue) {
    Set-LocalUser $Name -Password $secret
} else {
    New-LocalUser $Name -Password $secret -PasswordNeverExpires -UserMayNotChangePassword `
        -AccountNeverExpires -Description "Runs Speech Elf with few rights" | Out-Null
}
$Sid = (Get-LocalUser $Name).SID.Value

$inf = Join-Path $env:TEMP "speechelf-rights.inf"
$sdb = Join-Path $env:TEMP "speechelf-rights.sdb"
Run secedit /export /areas USER_RIGHTS /cfg $inf /quiet
$have = Get-Content $inf
$new = @("[Unicode]", "Unicode=yes", "[Version]", 'signature="$CHICAGO$"', "Revision=1", "[Privilege Rights]")
foreach ($right in "SeBatchLogonRight", "SeDenyInteractiveLogonRight", "SeDenyRemoteInteractiveLogonRight", "SeDenyNetworkLogonRight") {
    $line = $have | Where-Object { $_ -like "$right = *" }
    $who = @(if ($line) { $line.Split("=", 2)[1].Split(",") | ForEach-Object { $_.Trim() } }) |
        Where-Object { $_ -and $_ -ne "*$Sid" -and $_ -ne $Name }
    $new += "$right = " + ((@($who) + "*$Sid") -join ",")
}
$new | Set-Content $inf -Encoding Unicode
Run secedit /configure /db $sdb /cfg $inf /areas USER_RIGHTS /quiet
Remove-Item $inf, $sdb -Force -ErrorAction SilentlyContinue

# ---- folders
New-Item -ItemType Directory -Force $Base, $Data, "$Data\tmp", "$Data\home" | Out-Null
$mine = "*$($Me.User.Value)"
Run icacls $Base /inheritance:r /grant:r "*S-1-5-18:(OI)(CI)F" "*S-1-5-32-544:(OI)(CI)F" "${mine}:(OI)(CI)F" "*${Sid}:(OI)(CI)RX" /Q
Run icacls $Data /grant:r "*${Sid}:(OI)(CI)M" /Q
$set = Get-Content "$App\config.env" -ErrorAction SilentlyContinue | Where-Object { $_ -match "^BACKUP_DIR=\S" }
if ($set) {
    $Backup = @($set)[-1].Split("=", 2)[1].Trim().Trim('"')
    if (Test-Path $Backup) { Run icacls $Backup /grant:r "*${Sid}:(OI)(CI)M" /Q }
    else { Write-Host "The folder in BACKUP_DIR was not found, so there is no second backup: $Backup" }
}
foreach ($p in $Readable) {
    $rights = if (Test-Path $p -PathType Container) { "(OI)(CI)RX" } else { "R" }
    Run icacls $p /grant:r "*${Sid}:$rights" /Q
}
foreach ($f in "users.json", "requests.json", "device.key") {
    if ((Test-Path "$App\$f") -and -not (Test-Path "$Data\$f")) {
        # Copied, not moved, so that it gets the new folder's rights.
        Copy-Item "$App\$f" "$Data\$f"
        Remove-Item "$App\$f"
    }
}

# ---- no connections out. Answering visitors through Tailscale still works, because
# Tailscale connects to the app from this same computer.
Get-NetFirewallRule -DisplayName $Rule -ErrorAction SilentlyContinue | Remove-NetFirewallRule
New-NetFirewallRule -DisplayName $Rule -Direction Outbound -Action Block -Profile Any `
    -LocalUser "D:(A;;CC;;;$Sid)" | Out-Null

# ---- how it starts
@"
@echo off
if exist "$App\config.env" for /f "usebackq eol=# tokens=1,* delims==" %%A in ("$App\config.env") do set "%%A=%%B"
if exist "C:\Program Files\eSpeak NG\libespeak-ng.dll" set "PHONEMIZER_ESPEAK_LIBRARY=C:\Program Files\eSpeak NG\libespeak-ng.dll"
if exist "C:\Program Files\Tesseract-OCR\tesseract.exe" set "TESSERACT_CMD=C:\Program Files\Tesseract-OCR\tesseract.exe"
set "SPEECH_ELF_DATA=$Data"
set "TEMP=$Data\tmp"
set "TMP=$Data\tmp"
set "USERPROFILE=$Data\home"
set "HF_HOME=$Data\home"
set "HF_HUB_CACHE=$Hub"
set "HF_HUB_OFFLINE=1"
set "TRANSFORMERS_OFFLINE=1"
set "STANZA_RESOURCES_DIR=$Stanza"
set "EASYOCR_MODULE_PATH=$Data\home"
set "EASYOCR_MODEL_DIR=$EasyOcr"
set "PYTHONDONTWRITEBYTECODE=1"
"$App\.venv\Scripts\python.exe" -m uvicorn main:app --app-dir "$App\backend" --host 127.0.0.1 --port 8000 > "$Data\server.log" 2>&1
"@ | Set-Content "$Base\serve.cmd" -Encoding Oem

$action = New-ScheduledTaskAction -Execute "$env:SystemRoot\System32\cmd.exe" -Argument "/c `"$Base\serve.cmd`"" -WorkingDirectory $Data
$settings = New-ScheduledTaskSettingsSet -AllowStartIfOnBatteries -DontStopIfGoingOnBatteries `
    -ExecutionTimeLimit ([TimeSpan]::Zero) -MultipleInstances IgnoreNew -Priority 5
Register-ScheduledTask -TaskName "Speech Elf" -Action $action -Settings $settings `
    -User "$env:COMPUTERNAME\$Name" -Password $plain -RunLevel Limited -Force | Out-Null
$plain = $null

# Let you start and stop it from run.bat without administrator rights.
$service = New-Object -ComObject Schedule.Service
$service.Connect()
$task = $service.GetFolder("\").GetTask("Speech Elf")
$task.SetSecurityDescriptor($task.GetSecurityDescriptor(4) + "(A;;GRGX;;;$($Me.User.Value))", 0)

Write-Host ""
Write-Host "Done. Start Speech Elf with run.bat as before. It now runs as '$Name'."
$missing = @()
if (-not (Test-Path "$Stanza\ta")) { $missing += "Tamil morphology" }
if ($English -ne "yes") { $missing += "English morphology" }
if (-not (Test-Path $EasyOcr)) { $missing += "EasyOCR" }
if ($missing) {
    Write-Host ""
    Write-Host "Not downloaded yet, so these won't work in this mode: $($missing -join ', ')."
    Write-Host "To add them: run this with -Undo, use each one once, then run this again."
    Write-Host ""
}
Write-Host "Accounts asked for on the website are not collected in this mode, because the app"
Write-Host "can't connect out. People ask for an account in Speech Elf itself."
