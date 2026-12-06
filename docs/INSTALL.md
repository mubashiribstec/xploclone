# Install — XploClone

## One-click (recommended)

```bash
bash install.sh              # auto: GPU if nvidia-smi works, else CPU
bash install.sh --lan        # also open the web UI to your local network
bash install.sh --voice ~/my-voice-note.opus   # add YOUR voice as the US reference clip
bash install.sh --voice-gb FILE                # ... and/or the British one
bash install.sh --cpu | --gpu                  # force a mode
bash install.sh --reset-password               # forgot the web password
bash install.sh --urdu | --no-urdu             # optional Urdu engine (docs/URDU-ENGINE.md)
bash install.sh --check-only | --dry-run       # look, change nothing
bash install.sh --yes                          # never ask (unattended)
```

The installer prints the web password **once** — save it. It is never
written to disk in plaintext. Re-running is safe: secrets in `.env` are
kept, images rebuild from cache, the downloaded model stays in a Docker
volume.

### CPU-only Linux VM (e.g. on VMware ESXi) — step by step

1. **VM size:** 4+ vCPUs (8 better), 8+ GB RAM (16 better), 25+ GB disk.
   Ubuntu 22.04/24.04 or Debian 12 are the easiest; RHEL-family works too.
2. **ESXi CPU setting:** CPU mode is much faster with AVX2. If the
   installer warns that AVX2 is missing, the VM's **EVC mode** is hiding
   it: power the VM off, set EVC (VM → Edit Settings → CPU, or the
   cluster's EVC setting) to your host's CPU generation or disable it,
   power on, re-run.
3. **Get the code** (the repo is private, so use your GitHub login —
   an SSH key or a personal access token):
   ```bash
   sudo apt-get update && sudo apt-get install -y git   # Debian/Ubuntu
   git clone https://github.com/mubashiribstec/xploclone.git
   cd xploclone
   ```
4. **Install** (Docker is installed for you if missing — it asks first):
   ```bash
   bash install.sh --lan --voice ~/PTT-20261030-WA0006_2_1yfz.opus
   ```
   First run: ~10-20 min for the build plus the ~1 GB model download.
   It waits until the model is loaded and prints the URL.
5. **Open** `http://<vm-ip>:3000/login` from your PC and log in with the
   printed password.

Without `--lan` the web UI listens only on the VM itself; from your PC
use an SSH tunnel instead (`ssh -L 3000:127.0.0.1:3000 you@<vm-ip>`,
then `http://localhost:3000/login`). `--lan` serves plain http on your
network — fine for a private LAN, never for the internet. The API
(port 8000) is never exposed, with or without `--lan`.

You can also skip `--voice` and upload your recording later in the
web UI: **Voices → Upload your recording**.

Only ever pass **your own** recordings to `--voice`. The installer
refuses the `AUD-20261023*` files (other people).

### What was tested (2026-12-02)

End to end in a CPU-only Linux container (4 cores, 16 GB, Docker 29.9,
Compose 5.6): image builds, `.env`, startup, background model download,
`--voice` conversion, `/health`, web login (Chromium, over the machine's
network IP) and a real Chatterbox Nano synthesis. A fresh install from
built images took 60 s to a passing self-test. A restart with **no
network at all** loads the cached model (VM reboots are safe), and a
failed first download (Hugging Face rate limit, seen in testing) is
retried automatically for ~8 minutes. Not testable there: the Docker auto-install step (Docker was
preinstalled) and a real ESXi VM. Earlier versions of this installer
had never completed a run — see `docs/BUILD-LOG.md` (2026-12-02).

Windows (PowerShell 5.1+, Docker Desktop with WSL 2):
```powershell
.\install.ps1                         # auto-detect GPU / CPU
.\install.ps1 -Mode cpu -Lan          # CPU, web UI reachable from other PCs
.\install.ps1 -Urdu                   # + Urdu engine (non-commercial weights)
.\install.ps1 -Voice C:\rec\me-us.wav  # add a recording of YOUR voice (-VoiceGb for GB)
.\install.ps1 -ResetPassword          # print a new web password
.\install.ps1 -CheckOnly              # or -DryRun: change nothing
```
Or double-click `install.bat`. Since 2026-12-03 (audit P1-3) it does
what `install.sh` does: same `.env` keys and pinned model revisions,
`.env` restricted to your user (icacls), waits for the model download,
uploads `-Voice` files through the API, runs a self-test. Docker
Desktop must already be installed and running. **Tested in PowerShell 7
on Linux against a running API (stub `docker`); not yet run on Windows
or Windows PowerShell 5.1.** If it fails there, use the manual install
below and report the exact error.

What the installer does: preflight (cores, RAM, disk, AVX2, GPU),
installs Docker + Compose if missing (Linux, asks first), creates `.env`
with fresh random secrets (API key + hash, web password hash, session
secret), creates `api/reference/`, runs the right compose profile,
waits for `http://127.0.0.1:8000/health`, and in CPU mode waits until
the model reports `engine_state: loaded`.

## Manual install

### GPU mode
```bash
cp .env.example .env
# Generate real secrets (never reuse a shipped key):
python3 -c "import secrets; print(secrets.token_hex(32))"        # API key
python3 -c "import hashlib; print(hashlib.sha256(b'YOUR_KEY').hexdigest())"  # its hash
python3 -c "import hashlib; print(hashlib.sha256(b'YOUR_WEB_PASSWORD').hexdigest())"
python3 -c "import secrets; print(secrets.token_hex(32))"        # session secret
# Put the values in .env (see .env.example for the variable names).
docker compose up --build -d
curl http://127.0.0.1:8000/health
```

### CPU mode (test only)
```bash
cp .env.example .env   # fill in secrets as above, then:
# In .env set: XPLOCLONE_DEVICE=cpu  XPLOCLONE_ENGINE=nano  XPLOCLONE_TORCH_THREADS=8
docker compose -f docker-compose.yml -f docker-compose.cpu.yml up --build -d
```
CPU mode uses `Dockerfile.cpu` (Python 3.14 + torch 2.14.1 CPU wheel,
verified to exist for cp314 on the CPU index, 2026-10-30) and Nano.
It is file generation only — never live calls. See
`docs/PC-REQUIREMENTS.md` Tier A.

### Dev without Docker (API logic only, no voice)
```bash
uv sync --python 3.14
uv run uvicorn api.main:app --reload --port 8000
curl localhost:8000/health
```
The API starts and tests without a GPU (engine is lazy-loaded).
Without recordings, voices report "unavailable" and `/v1/tts`
returns 503 — correct behaviour.

## Reference recordings (required for any voice)

Upload them in the web UI: **Voices → Upload your recording** (or
`bash install.sh --voice FILE`). Each voice keeps up to 10 recordings; the
clearest 15 seconds across all of them are used automatically, because the
voice engine only reads 15 s. So several short, clean recordings beat one
long one. No restart is needed. What to say: `docs/recording-scripts/`. (The
full 20-minute set is for the future fine-tuning step, not needed now.)
Urdu is experimental and optional: install it with `bash install.sh --urdu`
(`docs/URDU-ENGINE.md`), then upload a short Urdu recording **with its exact
transcript** on the Voices page. Without the engine, while it loads, or
without an Urdu recording, Urdu returns 503 `engine_unavailable`.

## HTTPS on your network (needed for the Record page)

Browsers give a web page the microphone only over `https://` (or on the
server itself as `http://localhost`). With `--lan` the installer also starts
a small HTTPS front (Caddy, `deploy/Caddyfile`) on port **3443** and prints
the address, e.g. `https://192.168.110.43:3443/login`.

The certificate is made by your server's own certificate authority, so the
browser warns once ("Your connection is not private" / "not trusted").
Either click Advanced → Proceed, or remove the warning for good by
installing the authority's root certificate on each device:

- The installer copies it to `data/xploclone-local-ca.crt` on the server.
- Windows: double-click it → Install Certificate → Local Machine → "Trusted
  Root Certification Authorities". Android/iPhone: install it as a CA
  certificate in Settings → Security (iPhone: then enable full trust in
  Settings → General → About → Certificate Trust Settings).
- Only install it on your own devices: it can sign certificates for any name.

If the server's IP address changes, re-run `bash install.sh --lan` so the
certificate covers the new address.

## Updating

```bash
git pull            # on the branch you are tracking
docker compose up --build -d
```
`.env` is never overwritten by the installer. If you re-run
`./install.sh` with an existing `.env`, it keeps your secrets.

## Uninstall / stop

```bash
docker compose down            # stop, keep images + .env
docker compose down -v --rmi all  # also remove images (models re-download on next up)
```

## Troubleshooting

See `docs/TROUBLESHOOTING.md`. The common cases: Docker missing,
GPU not found in Docker, voices "unavailable" (no clips), 401
(wrong/missing key), 503 `engine_unavailable` (no recording / Urdu not installed),
slow CPU (expected — Nano on a 2-core VM is slower than real-time).
