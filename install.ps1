# XploClone — one-click install (Windows, PowerShell 5.1+, Docker Desktop with WSL 2).
#
#   .\install.ps1                      # auto: GPU if nvidia-smi works, else CPU
#   .\install.ps1 -Mode cpu            # CPU (Chatterbox Nano, file generation)
#   .\install.ps1 -Mode gpu            # GPU (Chatterbox Turbo, CUDA 13.0)
#   .\install.ps1 -Lan                 # web UI reachable from other PCs (port 3000)
#   .\install.ps1 -Urdu                # also install the Urdu engine (non-commercial weights)
#   .\install.ps1 -NoUrdu              # turn the Urdu engine off again
#   .\install.ps1 -Engines qwen3-tts   # add Qwen3-TTS, an optional 2nd English engine (~9 GB RAM in use)
#   .\install.ps1 -NoQwen              # turn Qwen3-TTS off again
#   .\install.ps1 -EngineEn qwen3-tts-1.7b  # default English engine (each job can still choose)
#   .\install.ps1 -Voice my-us.wav     # add a recording of YOUR voice (US); -VoiceGb for GB
#   .\install.ps1 -ResetPassword       # print a new web password
#   .\install.ps1 -CheckOnly / -DryRun # change nothing
#
# Port of install.sh (audit P1-3, 2026-12-03): same .env keys, same pinned
# model revisions, same waits, voice upload through the API, self-test and
# summary. Differences: Docker Desktop must already be installed (it cannot
# be installed silently on Windows); .env is restricted to the current user
# with icacls instead of chmod 600.
#
# Tested 2026-12-03 in PowerShell 7 on Linux against a running XploClone API
# (with a stub `docker` command). NOT yet run on Windows itself or on
# Windows PowerShell 5.1 — if it fails there, follow docs/INSTALL.md
# (manual install) and report the exact error.
param(
  [ValidateSet("auto", "cpu", "gpu")]
  [string]$Mode = "auto",
  [switch]$Lan,
  [switch]$Urdu,
  [switch]$NoUrdu,
  [string]$Engines = "",
  [switch]$NoQwen,
  [string]$EngineEn = "",
  [string]$Voice = "",
  [string]$VoiceGb = "",
  [switch]$ResetPassword,
  [switch]$CheckOnly,
  [switch]$DryRun
)
$ErrorActionPreference = "Stop"
Set-Location $PSScriptRoot

# Pinned model revisions — must equal install.sh and api/config.py
# (tests/test_installers.py checks it).
$NanoRevision = "71ccd1d0081b430592cea481f4307e764e07bc64"
$TurboRevision = "749d1c1a46eb10492095d68fbcf55691ccf137cd"
$Api = "http://127.0.0.1:8000"

function Log($m) { Write-Host "[xploclone] $m" }
function Warn($m) { Write-Host "[xploclone] WARNING: $m" -ForegroundColor Yellow }
function Die($m) { Write-Host "[xploclone] ERROR: $m" -ForegroundColor Red; exit 1 }

function HexSecret([int]$bytes) {
  $b = New-Object byte[] $bytes
  [System.Security.Cryptography.RandomNumberGenerator]::Create().GetBytes($b)
  -join ($b | ForEach-Object { $_.ToString("x2") })
}
function Sha256Hex([string]$text) {
  $sha = [System.Security.Cryptography.SHA256]::Create()
  -join ($sha.ComputeHash([System.Text.Encoding]::UTF8.GetBytes($text)) | ForEach-Object { $_.ToString("x2") })
}
# UTF-8 WITHOUT a byte-order mark and with LF line ends: Out-File -Encoding
# utf8 on PowerShell 5.1 writes a BOM.
$Utf8NoBom = New-Object System.Text.UTF8Encoding $false
function Write-EnvFile([string[]]$lines) {
  [System.IO.File]::WriteAllText((Join-Path $PSScriptRoot ".env"), (($lines -join "`n") + "`n"), $Utf8NoBom)
}
function Read-EnvLines() { [System.IO.File]::ReadAllLines((Join-Path $PSScriptRoot ".env")) }
function Get-EnvKey([string]$key) {
  foreach ($l in Read-EnvLines) { if ($l.StartsWith("$key=")) { return $l.Substring($key.Length + 1) } }
  return $null
}
function Set-EnvKey([string]$key, [string]$value) {
  $lines = @(Read-EnvLines)
  $found = $false
  for ($i = 0; $i -lt $lines.Count; $i++) {
    if ($lines[$i].StartsWith("$key=")) { $lines[$i] = "$key=$value"; $found = $true }
  }
  if (-not $found) { $lines += "$key=$value" }
  Write-EnvFile $lines
}
function Protect-EnvFile() {
  # Only the current user may read .env (it holds the API key).
  if ($env:OS -eq "Windows_NT") {
    & icacls .env /inheritance:r /grant:r "$($env:USERDOMAIN)\$($env:USERNAME):(R,W)" | Out-Null
    if ($LASTEXITCODE -ne 0) { Warn "Could not restrict .env permissions (icacls exit $LASTEXITCODE)." }
  } else {
    & chmod 600 .env
  }
}
function Get-Health() {
  try { return Invoke-RestMethod "$Api/health" -TimeoutSec 5 } catch { return $null }
}
function Get-Voices() {
  try { return Invoke-RestMethod "$Api/v1/voices" -TimeoutSec 5 } catch { return $null }
}

$Qwen = $false
foreach ($e in ($Engines -split ",") | Where-Object { $_ }) {
  switch ($e.Trim()) {
    { $_ -in @("qwen3-tts", "qwen", "qwen3-tts-1.7b") } { $Qwen = $true }
    { $_ -in @("urdu", "omnivoice") } { $Urdu = [switch]$true }
    { $_ -like "chatterbox*" } { }
    default { Die "Unknown engine: $e (known: qwen3-tts, urdu)" }
  }
}
if ($Urdu -and $NoUrdu) { Die "Use -Urdu or -NoUrdu, not both." }
if ($Qwen -and $NoQwen) { Die "Use -Engines qwen3-tts or -NoQwen, not both." }
if ($EngineEn -and $EngineEn -notin @("chatterbox-nano", "chatterbox-turbo", "qwen3-tts-1.7b", "default")) {
  Die "Unknown English engine: $EngineEn (chatterbox-nano, chatterbox-turbo, qwen3-tts-1.7b, default)"
}
foreach ($f in @($Voice, $VoiceGb)) {
  if ($f -and -not (Test-Path -LiteralPath $f -PathType Leaf)) { Die "Voice file not found: $f" }
  if ($f -and (Split-Path -Leaf $f).StartsWith("AUD-20261023")) {
    Die "$f is someone else's recording (AUD-20261023). Only use recordings of your own voice."
  }
}

# --- preflight ----------------------------------------------------------------
Log "Preflight checks"
if (-not (Get-Command docker -ErrorAction SilentlyContinue)) {
  Die "Docker is not installed. Install Docker Desktop (WSL 2 backend), start it, then re-run."
}
Log ("Docker: " + (docker --version))
$composeVersion = (docker compose version --short 2>$null)
if (-not $composeVersion) { Die "Docker Compose not found. Update Docker Desktop." }
$composeVersion = "$composeVersion".Trim().TrimStart("v")
if ([version]($composeVersion -replace "[^0-9.].*$", "") -lt [version]"2.24.0") {
  Die "Docker Compose $composeVersion is too old (need 2.24.0+). Update Docker Desktop."
}
Log "Compose: $composeVersion"

$hasGpu = $false
try { nvidia-smi -L | Out-Null; $hasGpu = ($LASTEXITCODE -eq 0) } catch { $hasGpu = $false }
if ($hasGpu) { Log "NVIDIA GPU detected." } else { Warn "No NVIDIA GPU detected. GPU mode will fail; CPU mode is the fallback." }
if ($Mode -eq "auto") { $Mode = if ($hasGpu) { "gpu" } else { "cpu" }; Log "Mode auto-detected: $Mode" } else { Log "Mode: $Mode" }
$cores = [Environment]::ProcessorCount
$composeArgs = @("compose", "-f", "docker-compose.yml")
if ($Mode -eq "cpu") { $composeArgs += @("-f", "docker-compose.cpu.yml") }

if ($CheckOnly) { Log "check-only: all checks above are the result. Nothing was changed."; exit 0 }
if ($DryRun) {
  Log "[dry-run] would create .env with fresh secrets (if missing), then run: docker $($composeArgs -join ' ') up --build -d"
  if ($Lan) { Log "[dry-run] -Lan: the web UI would listen on all interfaces, port 3000" }
  if ($Voice) { Log "[dry-run] would upload $Voice as a recording for mubashir-en-us" }
  if ($VoiceGb) { Log "[dry-run] would upload $VoiceGb as a recording for mubashir-en-gb" }
  Log "[dry-run] nothing was changed."
  exit 0
}

# --- .env -----------------------------------------------------------------------
$webPassword = ""
if (-not (Test-Path .env)) {
  Log "Creating .env with fresh random secrets (never shipped in the repo)..."
  $apiKey = HexSecret 32
  $webPassword = HexSecret 8
  $engine = if ($Mode -eq "cpu") { "nano" } else { "turbo" }
  $device = if ($Mode -eq "cpu") { "cpu" } else { "cuda" }
  $threads = if ($Mode -eq "cpu") { "$cores" } else { "0" }
  Write-EnvFile @(
    "# XploClone — generated by install.ps1 on $((Get-Date).ToUniversalTime().ToString('yyyy-MM-dd')). NEVER commit .env.",
    "# API key (plaintext, server-side proxy only) — keep this file private.",
    "XPLOCLONE_API_KEY=$apiKey",
    "XPLOCLONE_API_KEY_HASH=$(Sha256Hex $apiKey)",
    "XPLOCLONE_DEVICE=$device",
    "XPLOCLONE_ENGINE=$engine",
    "XPLOCLONE_TORCH_THREADS=$threads",
    "XPLOCLONE_REF_DIR=api/reference",
    "XPLOCLONE_CHATTERBOX_REVISION=$TurboRevision",
    "XPLOCLONE_CHATTERBOX_NANO_REVISION=$NanoRevision",
    "XPLOCLONE_RATE_LIMIT_PER_MIN=60",
    "XPLOCLONE_QUEUE_MAX=10",
    "XPLOCLONE_MAX_CHARS=5000",
    "XPLOCLONE_API_URL=http://localhost:8000",
    "XPLOCLONE_WEB_PASSWORD_HASH=$(Sha256Hex $webPassword)",
    "XPLOCLONE_WEB_SESSION_SECRET=$(HexSecret 32)",
    "XPLOCLONE_WEB_BIND=127.0.0.1",
    "XPLOCLONE_WEB_COOKIE_SECURE=1"
  )
  Protect-EnvFile
  Log ".env created (current user only)."
} else {
  Log ".env already exists — keeping its secrets."
  # Older installers wrote an EMPTY Nano pin. Fill it in (not a secret).
  if ((Get-EnvKey "XPLOCLONE_CHATTERBOX_NANO_REVISION") -eq "") {
    Set-EnvKey "XPLOCLONE_CHATTERBOX_NANO_REVISION" $NanoRevision
    Log "Filled in the pinned Nano model revision in .env."
  }
  if ($Mode -eq "cpu") { Set-EnvKey "XPLOCLONE_TORCH_THREADS" "$cores" }
}
if ($ResetPassword -and -not $webPassword) {
  $webPassword = HexSecret 8
  Set-EnvKey "XPLOCLONE_WEB_PASSWORD_HASH" (Sha256Hex $webPassword)
  Log "Web password reset."
}
$hadProfiles = [string](Get-EnvKey "COMPOSE_PROFILES")
if (-not $Urdu -and -not $NoUrdu -and $hadProfiles -like "*urdu*") { $Urdu = [switch]$true }  # keep
if (-not $Qwen -and -not $NoQwen -and $hadProfiles -like "*qwen*") { $Qwen = $true }  # keep
if ($EngineEn -eq "qwen3-tts-1.7b" -and -not $Qwen) { Die "-EngineEn qwen3-tts-1.7b needs -Engines qwen3-tts" }
$profiles = @()
if ($Urdu) { $profiles += "urdu" }
if ($Qwen) { $profiles += "qwen" }
if ($profiles.Count -gt 0 -or $hadProfiles) { Set-EnvKey "COMPOSE_PROFILES" ($profiles -join ",") }
if ($Urdu) {
  Set-EnvKey "XPLOCLONE_URDU_URL" "http://urdu:8001"
  Set-EnvKey "XPLOCLONE_URDU_THREADS" "$cores"
  # 8 decoding steps on a small CPU: about 2x faster, small similarity loss
  # (measured 2026-12-03, see install.sh). AVX2 cannot be checked reliably
  # from PowerShell, so only the core count decides here.
  Set-EnvKey "XPLOCLONE_URDU_STEPS" $(if ($cores -le 2) { "8" } else { "16" })
  # Shared secret API <-> Urdu container (audit P2); kept if already set.
  if (-not (Get-EnvKey "XPLOCLONE_URDU_TOKEN")) { Set-EnvKey "XPLOCLONE_URDU_TOKEN" (HexSecret 32) }
} elseif ($NoUrdu -and (Get-EnvKey "XPLOCLONE_URDU_URL")) {
  Set-EnvKey "XPLOCLONE_URDU_URL" ""
  Log "Urdu engine turned off."
  & docker @composeArgs --profile urdu stop urdu 2>$null | Out-Null
  & docker @composeArgs --profile urdu rm -f urdu 2>$null | Out-Null
}
if ($Qwen) {
  Log "Qwen3-TTS: on (optional English engine, Apache-2.0). Chosen per job; never a fallback."
  Set-EnvKey "XPLOCLONE_QWEN_URL" "http://qwen:8002"
  Set-EnvKey "XPLOCLONE_QWEN_THREADS" "$cores"
  if (-not (Get-EnvKey "XPLOCLONE_QWEN_TOKEN")) { Set-EnvKey "XPLOCLONE_QWEN_TOKEN" (HexSecret 32) }
} elseif ($NoQwen -and (Get-EnvKey "XPLOCLONE_QWEN_URL")) {
  Set-EnvKey "XPLOCLONE_QWEN_URL" ""
  if ((Get-EnvKey "XPLOCLONE_ENGINE_EN") -like "qwen*") { Set-EnvKey "XPLOCLONE_ENGINE_EN" "" }
  Log "Qwen3-TTS turned off."
  & docker @composeArgs --profile qwen stop qwen 2>$null | Out-Null
  & docker @composeArgs --profile qwen rm -f qwen 2>$null | Out-Null
}
if ($EngineEn) {
  Set-EnvKey "XPLOCLONE_ENGINE_EN" $(if ($EngineEn -eq "default") { "" } else { $EngineEn })
  Log "Default English engine: $EngineEn"
}
if ($Lan) {
  Set-EnvKey "XPLOCLONE_WEB_BIND" "0.0.0.0"
  # Plain http on the LAN: browsers drop Secure cookies there (login loop).
  Set-EnvKey "XPLOCLONE_WEB_COOKIE_SECURE" "0"
  # HTTPS on port 3443 for the Record page (microphone needs https).
  $sites = @("https://localhost:3443")
  try {
    $ips = [System.Net.Dns]::GetHostAddresses([System.Net.Dns]::GetHostName()) |
      Where-Object { $_.AddressFamily -eq "InterNetwork" -and -not $_.ToString().StartsWith("127.") }
    foreach ($ip in $ips) { $sites += "https://$($ip):3443" }
  } catch { }
  Set-EnvKey "XPLOCLONE_HTTPS_SITES" ($sites -join ", ")
  # Browsers send no server name for a bare IP: Caddy then uses this one.
  Set-EnvKey "XPLOCLONE_HTTPS_DEFAULT_SNI" $(if ($sites.Count -gt 1) { $sites[1] -replace '^https://', '' -replace ':3443$', '' } else { "localhost" })
  Log "-Lan: the web UI will listen on all network interfaces (http :3000, https :3443). The API stays on 127.0.0.1."
}
New-Item -ItemType Directory -Force -Path api\reference | Out-Null
if (-not (Test-Path api\reference\.gitkeep)) { New-Item -ItemType File -Path api\reference\.gitkeep | Out-Null }

# --- build + start ----------------------------------------------------------------
Log "Building and starting ($Mode mode). The first build downloads ~3 GB and can take 10-20 minutes..."
if ($Urdu) { Log "  + Urdu engine image (another ~3 GB to download and build)." }
if ($Qwen) { Log "  + Qwen3-TTS image (~3 GB); its 4.3 GB of weights download at the first Qwen job." }
& docker @composeArgs up --build -d
if ($LASTEXITCODE -ne 0) { Die "docker compose up failed (exit $LASTEXITCODE). Is Docker Desktop running?" }

Log "Waiting for the API at $Api/health ..."
$apiUp = $false
for ($i = 0; $i -lt 60; $i++) {
  if (Get-Health) { $apiUp = $true; break }
  Start-Sleep 3
}
if (-not $apiUp) { Die "The API did not answer within 3 minutes. Check: docker $($composeArgs -join ' ') logs api" }
Log "API is up."

if ($Mode -eq "cpu") {
  Log "Downloading + loading the voice model in the background (first run: ~1 GB; up to 20 minutes)..."
  $state = ""
  for ($i = 1; $i -le 240; $i++) {
    $h = Get-Health
    $state = if ($h) { "$($h.engine_state)" } else { "" }
    if ($state -eq "loaded" -or $state -eq "failed") { break }
    if ($i % 6 -eq 0) { Log "  still $(if ($state) { $state } else { 'starting' }) ($($i * 5) s)..." }
    Start-Sleep 5
  }
  switch ($state) {
    "loaded" { Log "Voice model loaded." }
    "failed" { Warn "The voice model could not be loaded (the API keeps retrying for ~8 minutes). Check: docker $($composeArgs -join ' ') logs api" }
    default { Warn "The model is still loading — it will be ready shortly. Check the Health page." }
  }
}

if ($Urdu) {
  Log "Downloading + loading the Urdu engine (first run: ~2.5 GB; can take 30 minutes)..."
  $ustate = ""
  for ($i = 1; $i -le 360; $i++) {
    $h = Get-Health
    $ustate = if ($h) { "$($h.engines.ur)" } else { "" }
    if ($ustate -eq "loaded") { break }
    if ($i % 12 -eq 0) { Log "  Urdu engine still $(if ($ustate) { $ustate } else { 'starting' }) ($($i * 5) s)..." }
    Start-Sleep 5
  }
  if ($ustate -eq "loaded") { Log "Urdu engine loaded. Add your voice for Urdu: web UI -> Voices -> Urdu card." }
  else { Warn "The Urdu engine is not ready yet (state: $ustate). It keeps loading; check the Health page." }
}

# --- recordings (through the API, exactly like the Voices page) --------------------
function Add-Voice([string]$file, [string]$voiceId) {
  $key = Get-EnvKey "XPLOCLONE_API_KEY"
  $name = Split-Path -Leaf $file
  Log "Adding $name as a recording for $voiceId..."
  $headers = @{
    "Authorization" = "Bearer $key"; "X-Own-Voice-Confirmed" = "true"; "X-Upload-Filename" = $name
  }
  try {
    $r = Invoke-RestMethod -Method Put -Uri "$Api/v1/voices/$voiceId/reference" -Headers $headers `
      -ContentType "application/octet-stream" -InFile $file -TimeoutSec 300
    Log "Added ($($r.duration_s) s). See and manage it on the Voices page."
  } catch {
    $detail = $_.ErrorDetails.Message
    Warn "Could not add $file : $(if ($detail) { $detail } else { $_.Exception.Message })"
  }
}
if ($Voice) { Add-Voice $Voice "mubashir-en-us" }
if ($VoiceGb) { Add-Voice $VoiceGb "mubashir-en-gb" }

# --- self-test: one real synthesis, absorbs the first-generation warm-up ----------
$voices = Get-Voices
$loaded = @()
if ($voices) { $loaded = @($voices.voices | Where-Object { $_.status -eq "loaded" -and $_.voice_id -like "mubashir-en-*" }) }
if ($loaded.Count -gt 0) {
  $vid = $loaded[0].voice_id
  Log "Self-test: synthesising one sentence with $vid (first one after a start is slow)..."
  $out = [System.IO.Path]::GetTempFileName()
  $body = @{ voice_id = $vid; text = "Hello. This is a quick test of the voice."; format = "wav" } | ConvertTo-Json
  $sw = [System.Diagnostics.Stopwatch]::StartNew()
  try {
    Invoke-WebRequest -Method Post -Uri "$Api/v1/tts" -Body $body -ContentType "application/json" `
      -Headers @{ "Authorization" = "Bearer $(Get-EnvKey 'XPLOCLONE_API_KEY')" } -OutFile $out -TimeoutSec 600 -UseBasicParsing
    $bytes = (Get-Item $out).Length
    # 24 kHz, 16-bit mono WAV: 48,000 bytes per second after the 44-byte header.
    Log ("Self-test passed: {0:N1} s of audio in {1:N0} s." -f (($bytes - 44) / 48000), $sw.Elapsed.TotalSeconds)
  } catch {
    Warn "Self-test failed: $($_.Exception.Message.TrimEnd('.')). Check: docker $($composeArgs -join ' ') logs api"
  } finally {
    Remove-Item -Force $out -ErrorAction SilentlyContinue
  }
}

# --- summary ------------------------------------------------------------------------
Write-Host ""
Log "Done. Mode: $Mode"
if ($voices) { foreach ($v in $voices.voices) { Log "  voice $($v.voice_id): $($v.status)" } }
if ((Get-EnvKey "XPLOCLONE_WEB_BIND") -eq "0.0.0.0") {
  Log "Web UI (from any PC on your network): https://<this-pc-ip>:3443/login  (ipconfig shows the IP)"
  Log "  The Record page needs the https address (microphone). The browser warns once: the certificate is made by this PC."
} else {
  Log "Web UI on this machine: http://localhost:3000/login  (re-run with -Lan for other PCs)"
}
Log "API (this machine only): $Api/health"
if ($webPassword) {
  Write-Host ""
  Write-Host "  *** SAVE THIS — it is printed once and never stored in plaintext ***"
  Write-Host "  Web UI password: $webPassword"
  Write-Host ""
} else {
  Log "Web password: the one printed by your first install (forgot it? .\install.ps1 -ResetPassword)."
}
if (-not $Voice -and -not $VoiceGb -and $loaded.Count -eq 0) {
  Log "Next: add your voice — web UI -> Voices -> Upload your recording (or: .\install.ps1 -Voice FILE)"
}
Log "Docs: docs/INSTALL.md, docs/USER-GUIDE.md, docs/TROUBLESHOOTING.md"
