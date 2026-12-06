# XploClone

Self-hosted voice-cloning TTS built for Mubashir Ali's own voice — English
(US accent), English (British accent) and Urdu — to remove the per-minute
ElevenLabs bill from his products (Xplogent, xplosole) and give him a voice
no vendor can change, reprice, or take away.

Since 2026-12-03 the people working with him can test it with **their own
voices**: the owner creates their logins; each person adds their own voices,
records a spoken consent statement, then reads prompts that cover every sound
of the language on the **Record page**. A voice is used only by its own
person — nobody else, the owner included, can generate with it.

Implements **PLAN-v2** (`PLAN-v2.md`, which supersedes `PLAN-v1.md` after
`AUDIT-v1.md`). Phase 0 + Phase 1 (English MVP) are in this branch.
Urdu is available as an **experimental, optional** engine (OmniVoice, CPU; `bash install.sh --urdu`; weights non-commercial) — see `docs/URDU-ENGINE.md`. It is intelligible in tests but not yet blind-tested against the owner's real voice.

## What is built (Phase 0 + Phase 1)

- FastAPI service (`api/`) — `GET /health`, `GET /metrics`,
  `GET /v1/voices`, `POST /v1/tts` (24 kHz WAV / PCM16, streaming).
  Chatterbox Turbo 350M (MIT) for English, lazy-loaded so the API starts
  and tests without a GPU. Every output carries a PerTh watermark, labelled
  per engine in `X-Watermark` (see "Watermark" below).
- Next.js 16.4.6 web UI (`web/`) behind a login (owner + member logins,
  see below): Generate, Voices, Record, Library, Users (owner), API keys
  (owner) and Health pages. HTTPS on the LAN (`https://<ip>:3443`, Caddy
  with its own local CA) so the Record page can use the microphone. The browser
  never talks to the GPU server; the API key never ships to the browser
  (server-side proxy route, per-session rate limit).
- Recording scripts (`docs/recording-scripts/`), consent template
  (`docs/CONSENT.md`), cost sheet (`docs/COST-SHEET.md`), benchmark
  template (`docs/BENCHMARK.md`), Urdu spike template (`docs/URDU-SPIKE.md`).
- CPU-only CI (`.github/workflows/ci.yml`, runs on GitHub): ruff lint +
  format check, mypy, pytest (incl. the model licence gate), web
  typecheck + unit tests + build + `npm audit`, shellcheck, Compose
  config check, gitleaks over the full history, a history check for
  voice recordings, and a `docker build` of all four Dockerfiles
  (built, never run — no model is downloaded in CI). Real-engine checks
  are manual and logged in `docs/BUILD-LOG.md`.
- MIT `LICENSE` + third-party `NOTICE.md` at the repo root.

## Human-voice checklist (does it sound like him, not like AI?)

- [ ] **Reference quality:** recorded with natural range (neutral,
  warm, firm, questioning — `docs/recording-scripts/` §G), not a
  monotone clean read. Zero-shot cloning reads only the clearest 15 s
  (several recordings can be uploaded; the best is used); the 20-minute
  set is for the future fine-tuning step. His clone uses only his own
  recordings.
- [ ] **Preset:** start from `natural` (exaggeration 0.7 / CFG 0.3).
  Change one knob at a time, re-listen to the SAME script.
  (Turbo ignores exaggeration/CFG — presets work through
  sampling variation; see `docs/API.md`.)
- [ ] **Blind listen:** owner + ≥ 2 native listeners, randomised
  order, same script across presets and vs ElevenLabs v4 Turbo.
- [ ] **Long-form test:** 2+ minute continuous sample, SIM at start
  vs end (`scripts/benchmark/similarity.py --long-form`, |drift| ≤ 0.05).
- [ ] **SIM (ECAPA-TDNN) ≥ 0.80** vs the clean original reference —
  a speaker check, not a quality check. WER is a floor only and
  must never rank models.

## What is NOT built yet (with gates)

| Item | Phase | Gate / blocker |
|---|---|---|
| Urdu engine (`mubashir-ur`) | experimental | Optional OmniVoice container (`install.sh --urdu`, `docs/URDU-ENGINE.md`). Without it — or while it loads, or with no Urdu recording — `mubashir-ur` returns **503 `engine_unavailable`**, never a silent fallback. The blind test (`docs/BENCHMARK.md`) is still to do. |
| Live-call **Gate 3** (WebSocket `/v1/tts/stream` itself IS built: 8 kHz μ-law, English only — `docs/TELEPHONY-PORT-PHASE1.md`) | 3 | Not yet: barge-in, Xplogent integration, a real phone line, end-to-end turn p95 < 800 ms, GPU-down fallback tested. |
| LoRA fine-tune per voice | 4 | Only if zero-shot fails Gate 1; must beat zero-shot by ≥ 0.5 MOS or revert. |
| Backup/restore (tested), hardening, handover audit | 5 | Audit of the built project; all critical issues fixed or recorded. |
| MP3 output | — | Not in v1. WAV / PCM16 only. Add behind a flag + test if needed. |
| GPU inference | 1 | **Not tested in this environment (no GPU here).** Needs owner/GPU verification — see `docs/BUILD-LOG.md`. Latency figures in PLAN-v2 are targets, not measurements. |

## What is verified, and what is not (audit P2-16, 2026-12-03)

| Item | Status |
|---|---|
| CPU API image, web image | Built and run in the build sandbox (real Chatterbox Nano); built in CI (`docker` job) |
| GPU API image (`Dockerfile.api`) | Image **builds** in CI. GPU inference **NOT tested** (no GPU here) |
| Urdu image (`Dockerfile.urdu`) | Built and run in the sandbox with the real OmniVoice model; built in CI |
| `install.sh` on Linux | Run end to end in a CPU-only container with Docker already present |
| `install.sh` installing Docker itself | **NOT tested** — the pinned script's checksum is verified, the install step was never run here |
| `install.ps1` (Windows) | Parsed and run with `-DryRun` in PowerShell 7 on Linux with a stub `docker`. **NOT run on Windows** |
| Live call | WebSocket `/v1/tts/stream` run in the sandbox with real Nano. **No real phone line, no Xplogent, no GPU latency** |
| Watermark | Measured for Nano and Urdu (see Safety rules). Turbo **unverified** |
| Record page + member voices (2026-12-03) | End to end in the sandbox: Chromium with a **fake microphone** (synthetic voice) over the HTTPS front on 127.0.0.1, real Nano. **Not yet with a real microphone, a real person, or a phone/PC on a real LAN** |
| Voice quality | The blind test (Gate 1) has **NOT been run** — needs the owner's recordings and listeners (`docs/BENCHMARK-500M-BLIND-TEST.md`) |

## Quick start — one click

```bash
./install.sh            # auto: GPU if nvidia-smi works, else CPU
./install.sh --gpu      # GPU mode (Turbo, CUDA 13.0)
./install.sh --cpu      # CPU mode (Nano, file generation only)
./install.sh --check-only   # preflight only, changes nothing
```

Then open **http://localhost:3000/login**. The installer prints the
web password **once** — save it. Full instructions:
`docs/INSTALL.md`. Windows: `.\install.ps1` (same options as
`install.sh`; not yet run on Windows itself — see `docs/INSTALL.md`). Preflight without installing:
`python3 scripts/doctor.py`.

Without reference recordings the English voices report `unavailable` and
`/v1/tts` returns 503. That is correct behaviour, not a bug: no recording,
no voice. Place clips in `api/reference/` (gitignored, never commit them):
`mubashir-en-us.wav`, `mubashir-en-gb.wav` (48 kHz, 16-bit, mono WAV).
Then `docker compose restart api`.

## CPU test mode (no GPU)

```bash
./install.sh --cpu
# or: docker compose -f docker-compose.yml -f docker-compose.cpu.yml up --build -d
python3 scripts/cpu_smoke.py   # API-logic smoke test, no model, no real voice
```

CPU mode uses **Chatterbox Nano** (110M, MIT, `XPLOCLONE_ENGINE=nano`,
`XPLOCLONE_DEVICE=cpu`) — vendor claim 3× real-time on 8 CPU cores,
**unmeasured here**; on a 2-core VM expect slower than real-time.
File generation only, never live calls. Turbo on CPU is a fallback,
not a mode. See `docs/PC-REQUIREMENTS.md` (Tier A) and
`docs/OPEN-SOURCE-CLONERS-2026.md` (§2, incl. the honest ONNX Q4
answer: no official ONNX Q4 Nano release was found).

## Documentation

| Doc | What it covers |
|---|---|
| `docs/INSTALL.md` | One-click, manual, CPU, GPU install; recordings; updates |
| `docs/USER-GUIDE.md` | Web UI: login, Generate, Voices, API keys, Health |
| `docs/API.md` | All endpoints, auth, limits, errors, curl examples |
| `docs/ARCHITECTURE.md` | Components, request flow, data, deployment |
| `docs/TROUBLESHOOTING.md` | Docker, GPU, voices, auth, 401/429/503, CI |
| `docs/PC-REQUIREMENTS.md` | 3 tiers (CPU test / dev GPU / production) + checklist + `scripts/doctor.py` |
| `docs/OPEN-SOURCE-CLONERS-2026.md` | 14 open cloners compared (licence, VRAM, CPU, sample, verdict) |
| `docs/COST-SHEET.md` | Cloud GPU prices + break-even vs ElevenLabs |
| `docs/BENCHMARK.md` | Blind-test template (not run yet) |
| `docs/URDU-SPIKE.md` | Gated Urdu research spike (template, not started) |
| `docs/CONSENT.md` | Voice consent template |
| `docs/BUILD-LOG.md` | Build + fix log, pinned versions, deviations |

## Dev (no Docker — API logic only, no voice)

```bash
cp .env.example .env          # then generate real keys — see .env.example header
#   API key:  python -c "import secrets; print(secrets.token_hex(32))"
#   Key hash: python -c "import hashlib; print(hashlib.sha256(b'YOUR_KEY').hexdigest())"
uv sync --python 3.14         # creates .venv, installs pinned deps
uv run uvicorn api.main:app --reload --port 8000
curl localhost:8000/health
```

## Web UI login

The web UI requires a login. The owner leaves the username empty (or types
`admin`) and uses the password from `XPLOCLONE_WEB_PASSWORD_HASH` (SHA-256,
set by the installer). Team members get a username and password from the
owner on the **Users** page (stored as salted scrypt hashes in the private
reference folder, `api/users.py`). There is no signup and no default
password. From another PC use `https://<server-ip>:3443/login` (the
installer prints it); the browser warns once because the certificate comes
from the server's own CA — `docs/INSTALL.md` "HTTPS on your network". The proxy
routes are also rate-limited per web session (60 req/min).

## Production (GPU)

```bash
docker compose up --build    # api (CUDA 13.0 / cu130 — see docs/BUILD-LOG.md) + web
```

Both services bind to `127.0.0.1` on the host by default — localhost /
VPN only. Do NOT expose `web:3000` publicly as-is; put it behind a
reverse proxy with TLS (or a VPN) first. The API is same-origin via the
Next.js proxy only; direct browser calls are not supported and no CORS
middleware is enabled.

Requirements: NVIDIA GPU with ≥ 12 GB VRAM, dedicated to TTS (PLAN-v2 D11:
the owner's Z640 / GTX 1660 Super 6 GB is **dev-only**). See
`docs/COST-SHEET.md` for cloud GPU prices and the break-even maths.

## API in brief

```bash
# List voices (public)
curl localhost:8000/v1/voices

# Synthesise (Bearer key required)
curl -X POST localhost:8000/v1/tts \
  -H "Authorization: Bearer $XPLOCLONE_API_KEY" \
  -H "Content-Type: application/json" \
  -d '{"voice_id":"mubashir-en-gb","text":"Hello, thank you for calling.","format":"wav"}' \
  --output out.wav
```

Limits: max 5,000 chars/request, 60 req/min per key, 1 concurrent
synthesis per language (English and Urdu have separate slots;
FIFO queue max 10 per engine slot; a request waits up to 30 s on GPU, 15 min on CPU (`XPLOCLONE_REQUEST_TIMEOUT_S`) → 503 `engine_busy`).

## Repo layout

```
api/            FastAPI app (config, voices, auth, rate limit, normalise,
                chunking, engine adapter, audio, metrics, logging, cache)
web/            Next.js 16.4.6 admin UI (Generate, Voices, API keys, Health;
                login-gated, see web/lib/web-auth.ts)
tests/          Unit tests (no GPU)
scripts/
  benchmark/    Blind-test harness (manifest, randomisation, WER scoring)
  record/       Recording manifest template
  doctor.py     Preflight: CPU/RAM/disk/GPU/Docker/.env/clips
  cpu_smoke.py  CPU smoke test (synthetic clip, no model, no real voice)
docs/
  INSTALL.md  USER-GUIDE.md  API.md  ARCHITECTURE.md  TROUBLESHOOTING.md
  PC-REQUIREMENTS.md  OPEN-SOURCE-CLONERS-2026.md
  COST-SHEET.md  BENCHMARK.md  URDU-SPIKE.md  CONSENT.md  BUILD-LOG.md
  recording-scripts/  en-us.md  en-gb.md  ur.md
Dockerfile.api  Dockerfile.cpu  Dockerfile.web
docker-compose.yml  docker-compose.cpu.yml
install.sh  install.ps1  install.bat
pyproject.toml  uv.lock
LICENSE  NOTICE.md
PLAN-v1.md  PLAN-v2.md  AUDIT-v1.md   (plan history — v2 is authoritative)
```

## Safety rules (non-negotiable)

- **Only a person's own voice, used only by that person.** Every voice has
  one owner login; only that login can record, upload, generate with or
  export it — the owner and API-key integrations included (`api/access.py`,
  tested in `tests/test_multi_voice.py`). A new voice cannot be used until
  its person records the spoken consent statement (Record page, prompt 1),
  which is kept as the record of consent. Deleting a login deletes its
  voices, recordings and generated audio. Other people's recordings (the
  AUD-20261023 files) stay refused.
- Recordings / embeddings are sensitive personal data: encrypted at rest,
  never in this (public) repo, never in logs. New generations ARE stored
  in the server-side Library (Docker volume, 1 GB cap, oldest first);
  delete any of them on the Library page, or turn it off with
  `XPLOCLONE_LIBRARY_MAX_MB=0`.
- **Watermark (measured 2026-12-03, `scripts/benchmark/watermark_survival.py`):**
  English is marked by Chatterbox itself; Urdu (OmniVoice has no marking)
  is marked by the API with the same PerTh library after synthesis. On the
  CPU path (Chatterbox Nano, OmniVoice) PerTh scored 1.0 as-is and after
  16 kHz resampling, 8 kHz μ-law and MP3 128k/64k round trips; the
  unwatermarked reference scored 0.0. So `X-Watermark` says
  `perth-preserved` for Nano and Urdu, `perth-unverified` for Turbo (GPU
  not measured), and `none` if the marker is unavailable. Never strip it.
- Synthetic audio must be marked/disclosed per EU AI Act Art. 50
  (in force 2 Aug 2026; new systems have no grace period). Xplogent calls
  keep the AI + recording disclosure in the greeting.
- No secrets in git or chat. API keys live in `.env` / host secret store.
