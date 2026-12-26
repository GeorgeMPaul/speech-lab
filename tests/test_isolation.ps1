# Runs on a throwaway Windows machine only (GitHub Actions): it adds an account and
# a firewall rule. Checks that Speech Elf works under its own account, and what that
# account can't do.
$ErrorActionPreference = "Stop"
if (-not $env:GITHUB_ACTIONS) { throw "Only for a throwaway machine." }

$App = "$env:USERPROFILE\Downloads\speech lab"   # a private folder, with a space
robocopy (Split-Path $PSScriptRoot) $App /E /NFL /NDL /NJH /NJS | Out-Null
$global:LASTEXITCODE = 0
$Py = "$App\.venv\Scripts\python.exe"
$Data = "$env:ProgramData\SpeechElf\data"
Set-Content "$env:USERPROFILE\Documents\private.txt" "private"
Set-Content "$App\website.key" "private"
Copy-Item "$App\config.example.env" "$App\config.env"
(Get-Content "$App\config.env") -replace "^WARMUP_MODEL=.*", "WARMUP_MODEL=" | Set-Content "$App\config.env"

# a stand-in for Stanza, which keeps its models in a folder of its own choosing
$models = "$env:LOCALAPPDATA\StanfordNLP\stanza\resources"
New-Item -ItemType Directory -Force "$models\ta", "$App\.venv\Lib\site-packages\stanza\resources" | Out-Null
Set-Content "$models\ta\model.pt" "model"
Set-Content "$App\.venv\Lib\site-packages\stanza\__init__.py" ""
Set-Content "$App\.venv\Lib\site-packages\stanza\resources\__init__.py" ""
Set-Content "$App\.venv\Lib\site-packages\stanza\resources\common.py" "DEFAULT_MODEL_DIR = r'$models'"

# a made-up person, saved the way the app does
$seed = @'
import json, sys
sys.path.insert(0, sys.argv[1] + r"\backend")
import auth
s = auth.new_totp_secret()
auth.set_login("asha", {**auth.new_login("Correct-horse-battery-9", s), "admin": True})
print(s)
'@
Set-Content "$env:TEMP\seed.py" $seed
$secret = & $Py "$env:TEMP\seed.py" $App
& powershell -ExecutionPolicy Bypass -File "$App\windows\isolate.ps1"
if ($LASTEXITCODE) { throw "isolate.ps1 failed" }
if (Test-Path "$App\users.json") { throw "users.json was left behind" }

function Wait-Task { while ((Get-ScheduledTask "Speech Elf").State -eq "Running") { Start-Sleep 1 } }

# ---- what the account can and can't do
$probe = @'
import json, os, socket, sys
app, home, data = sys.argv[1:4]
def can(f):
    try: f(); return True
    except OSError: return False
def net(host, port): socket.create_connection((host, port), 8).close()
def write(p):
    with open(p, "a") as f: f.write("")
out = {
    "user": os.environ.get("USERNAME"),
    "read app code": can(lambda: open(app + r"\backend\main.py").read()),
    "read Stanza's models": can(lambda: open(home + r"\AppData\Local\StanfordNLP\stanza\resources\ta\model.pt").read()),
    "write own data": can(lambda: write(data + r"\probe.txt")),
    "NOT read my documents": can(lambda: open(home + r"\Documents\private.txt").read()),
    "NOT list my home": can(lambda: os.listdir(home)),
    "NOT read website.key": can(lambda: open(app + r"\website.key").read()),
    "NOT change app code": can(lambda: write(app + r"\backend\main.py")),
    "NOT add to app code": can(lambda: write(app + r"\backend\new.py")),
    "NOT change run.bat": can(lambda: write(app + r"\run.bat")),
    "NOT change python": can(lambda: write(sys.executable + ".new")),
    "NOT change how it starts": can(lambda: write(os.path.dirname(data) + r"\serve.cmd")),
    "NOT connect to the internet": can(lambda: net("1.1.1.1", 443)),
    "NOT connect to pypi": can(lambda: net("pypi.org", 443)),
}
json.dump(out, open(data + r"\probe.json", "w"))
'@
Set-Content "$App\backend\probe.py" $probe
& $Py -c "import socket; socket.create_connection(('1.1.1.1', 443), 8)"
if ($LASTEXITCODE) { throw "this machine has no internet, so the check would prove nothing" }
$serve = "$env:ProgramData\SpeechElf\serve.cmd"
if (-not (Select-String -Path $serve -SimpleMatch "STANZA_RESOURCES_DIR=$models`"" -Quiet)) { throw "wrong Stanza folder" }
Copy-Item $serve "$env:TEMP\serve.cmd"
Set-Content $serve "@`"$Py`" `"$App\backend\probe.py`" `"$App`" `"$env:USERPROFILE`" `"$Data`" > `"$Data\probe.log`" 2>&1"
schtasks /run /tn "Speech Elf"; Start-Sleep 2; Wait-Task
Get-Content "$Data\probe.log"
$r = Get-Content "$Data\probe.json" | ConvertFrom-Json
$r | Format-List | Out-String | Write-Host
$bad = $r.PSObject.Properties | Where-Object { $_.Name -ne "user" -and $_.Value -eq $_.Name.StartsWith("NOT") }
if ($bad) { throw "Wrong: $($bad.Name -join '; ')" }
if ($r.user -ne "SpeechElf") { throw "ran as $($r.user)" }
Copy-Item "$env:TEMP\serve.cmd" $serve -Force
Remove-Item "$App\backend\probe.py"

# ---- the app itself, started and stopped as run.bat does
schtasks /run /tn "Speech Elf"
$ok = $false
foreach ($i in 1..15) {
    try { $ok = (Invoke-WebRequest http://127.0.0.1:8000/login.html -UseBasicParsing -TimeoutSec 5).StatusCode -eq 200; break } catch { Start-Sleep 1 }
}
(Get-ScheduledTask "Speech Elf").State
(Get-ScheduledTaskInfo "Speech Elf").LastTaskResult
Get-Content "$Data\server.log"
if (-not $ok) { Get-Content $serve; Get-CimInstance Win32_Process -Filter "name='python.exe' or name='cmd.exe'" | Select-Object ProcessId, CommandLine | Format-List }
if (-not $ok) { throw "the app did not start" }
$use = @'
import io, sys, time
sys.path.insert(0, sys.argv[1] + r"\backend")
import auth, fitz, httpx2 as httpx
c = httpx.Client(base_url="http://127.0.0.1:8000", timeout=60)
r = c.post("/api/login", json={"username": "asha", "password": "Correct-horse-battery-9",
                               "code": auth.totp_code(sys.argv[2], int(time.time()) // 30)})
assert r.status_code == 200, r.text
doc = fitz.open(); doc.new_page().insert_text((72, 72), "Hello from a made-up patient")
r = c.post("/api/ocr", files={"file": ("a.pdf", doc.tobytes())}, data={"settings": '{"mode": "text"}'})
assert "made-up patient" in r.text, r.text
assert c.get("/login.html", headers={"Tailscale-Funnel-Request": "?1"}).status_code == 403
print("signed in and read a document")
'@
Set-Content "$env:TEMP\use.py" $use
& $Py "$env:TEMP\use.py" $App $secret
if ($LASTEXITCODE) { throw "using the app failed" }
if (Get-ChildItem "$Data\tmp\speech-elf-work" -File) { throw "an upload was left behind" }
Set-Content "$Data\public.on" "on"
cmd /c "`"$App\go-private.bat`" /quiet"
if (Test-Path "$Data\public.on") { throw "go-private.bat left public.on" }
schtasks /end /tn "Speech Elf"; Start-Sleep 3
try { Invoke-WebRequest http://127.0.0.1:8000/login.html -UseBasicParsing | Out-Null; $up = $true } catch { $up = $false }
if ($up) { throw "still running after it was stopped" }

# ---- and back
& powershell -ExecutionPolicy Bypass -File "$App\windows\isolate.ps1" -Undo
if ($LASTEXITCODE) { throw "-Undo failed" }
if (Get-LocalUser SpeechElf -ErrorAction SilentlyContinue) { throw "the account is still there" }
if (-not (Test-Path "$App\users.json")) { throw "the accounts were lost" }
Write-Host "All checks passed."
exit 0
