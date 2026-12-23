# XploClone — Build log (Phase 0 + Phase 1, branch `muse/xploclone-mvp`)

Date: 2026-10-30. Implementer: Muse (subagent). Plan: PLAN-v2 (authoritative).

## Audit, new web UI, Studio (2026-12-23, Claude Code)

Head before: `00a0035`. Findings and reasons: `docs/AUDIT-2026-12-23.md`
(12, all fixed). Host: build sandbox, 4 cores, 15 GB, Docker, Nano with 2 torch
threads. Real path, Chromium against the rebuilt images:

- 1,312 s / 42 MB call: `call_s` 1312.5, 475.5 s of the voice, 6 candidates,
  14.8 s (before: cut to 850.8 s).
- Cancel: each job starts once; "Cancelled" after 1.4 s, 16.0 s for the first
  one after a restart.
- Studio: 3 paragraphs in 24 s; one edited, only that one made again; WAV
  247,724 bytes, MP3 83,373 bytes, captions with 3 entries.
- `[pause 2s]`: longest silence 2.37 s. Speed 0.8 / 1.0 / 1.3: 2.44 / 1.68 /
  1.36 s for one sentence (each a new reading, so not exact ratios).
- Watermark detector: 1.0 after 0.8–1.3× speed and after MP3 128k, on Nano and
  Qwen output; 0.0 on an unmarked control.
- 11 pages in light, dark and 390 px: no sideways scrolling, no unlabelled
  fields. Generate on a phone: 2,814 → 1,053 px high.
- Urdu with speed 0.9 and a 1 s pause: 4.77 s of audio in 418 s, watermarked.
- Qwen from the new page: 1 s of speech in 219 s, model loading included.
- Not run: a real phone, Safari and Firefox.
- `semver` 7.8.5 → 7.8.6 (GHSA-rfgr-cjwv-66j6, published during this work).
- Checks: pytest 454 passed, 1 skipped; web 20; ruff and mypy clean.

## Audit of the 7 Dec round + fixes (2026-12-14, Claude Code)

Head before: `f09e976`. Full table: `docs/AUDIT-2026-12-14.md` — 8 findings,
all fixed. Real-path re-checks (sandbox, Qwen container 2 CPUs, AVX2 off):

- Qwen "Free its memory now":
  - Before the fix the service kept 3.0 GB and the host showed 7.2 GB free,
    so the next load was refused.
  - After the fix: **0.54 GB** kept, 9.6 GB free, the next job loads and
    finishes (200 in 27 s).
- First Qwen job: "loading" for about 15 s (the model loads through
  `POST /load`), then "generating"; 200 in 54 s.
- Call path (93.8 s phone `.m4a`): same 31.9 s / 2 candidates, now in 1.0 s,
  with no file name stored.
- Checks: pytest 401 passed, 1 skipped (10 new); web 11; ruff and mypy
  clean.

## Step 4 — play English while it generates (audit P2-11) (2026-12-14, Claude Code)

Head before: `c896956` (main, after PR #7). Host: build sandbox (Docker,
4 cores; Nano with 2 torch threads, AVX2 on).

**Problem (P2-11):** the web proxy buffered the API's whole answer, so the
API's per-sentence `pcm16` streaming never reached the browser.

**Change:**
- `POST /api/tts/stream` passes each sentence through as it arrives
  (`streamFromApi`).
- If the API breaks the transfer off (a failure or a cancel mid-stream,
  audit P1-8), the browser's stream **errors**: it never ends as a shorter
  "complete" answer.
- Generate page: **Play while it generates** (English; on by default,
  remembered per browser).
  - Each sentence plays through Web Audio as it arrives.
  - At the end the WAV is built for download, and the Library id is read
    from the finished job.
  - A broken stream shows as failed or cancelled, and what was heard is not
    kept.
- API: a streamed job now ends like a whole-file job (`_finish_job`): its
  audio is kept for a reloaded page, and `/v1/jobs/{id}/audio` is always a
  WAV. The stream also sends `X-XploClone-Engine`.
- The other Step 4 items were already done: one Urdu worker plus memory caps
  (PR #6), the cache key with engine and revision (PR #6), and the Library
  hot path (ND-P2-3, PR #6).

**Measured** (4 sentences, ~9 s of speech, Chromium through the web proxy,
warm):

| | First audio | All audio |
|---|---|---|
| Play while it generates | **4.5 s / 5.4 s** | 15.8 s / 15.9 s |
| Whole file (before) | 12.8 s / 10.9 s | the same moment |

- The first, cold request after a restart took 14.7 s to its first audio.
- **Cancel mid-stream** in the browser: after 2.1 s of audio the reader
  failed (not a clean end) and the job shows `cancelled`.
- Generate page: result and history shown, saved in the Library; a cached
  repeat links to the same Library item; no console errors on a fresh run.

**Checks:** web `npm test` 11 passed (3 new: chunks pass through unbuffered,
a broken-off stream is an error, API errors are passed back); pytest, ruff,
mypy, tsc, next build.

Limit: a reload during a streamed generation stops it (the stream is its
only listener); a whole-file generation survives a reload. Urdu is always
whole-file (one sentence, nothing to play early).

## Step 3b — your voice from a call recording (2026-12-14, Claude Code)

Head before this entry: `f6a38dc` (main, after PR #6). Host: build sandbox
(Docker, 4 cores).

**Decision:** no pyannote for now.
- Its models are gated (they need the owner's HF token and accepting its
  terms).
- Instead the method verifies against the voice's existing recording, using
  the English engine's own voice encoder (Chatterbox `ve.safetensors`, MIT).
  No new model, no new licence.
- Details and limits: `docs/DIARISATION.md`.

**Spike:** LibriSpeech dev-clean, CC-BY-4.0.
- Speakers 84 (F), 174 (M) and 251 (M): 4 owner/other pairs × 2 calls × clean
  / 8 kHz μ-law / stereo.
- Final settings:
  - **precision** worst 0.979, mean 0.998;
  - **recall** clean 0.67, phone 0.40, stereo 0.67.
- 18-point settings sweep recorded.
- About 1 s per 100 s of call on 2 CPUs with AVX2 off.
- Bug found: the speech detector failed on calls that are nearly all speech.
  Fixed: the threshold is capped 20 dB under the loud end.

**Real path** (API + web images, Chromium):
- Voices → English (British) → From a call recording. Setup:
  - enrolment: 14 s of speaker 174;
  - call: a 93.8 s phone-quality `.m4a` of 174 + 251, 47.4 s of it 174.
- The button stays disabled until both boxes are ticked.
- **31.9 s found → 2 candidates in 11.2 s.**
- "Add as a recording" added a scored clip (quality 53.3); the active voice
  did not change (ND-P1).
- Afterwards no copy of the call is left: no temp files, only the reference,
  the recordings and the candidate not yet added.
- The log line holds numbers only.

**Checks:** pytest (16 new tests: extraction with a pitch-based fake encoder,
both consents required, owner-only, needs a recording, end-to-end endpoints,
no call audio on disk), ruff, mypy, web `tsc` / `next build`.

Not done: a real phone call of the owner (needs one where the other person
agreed), Urdu calls, noise, more than two speakers.

## Improvement plan 7 Dec — Steps 2 and 3 on the real path (2026-12-14, Claude Code)

Branch `claude/xploclone-improvement-dec-2026`, head before this entry
`741c769`. Host: build sandbox (Docker, 4 cores, 15 GB). The Urdu and Qwen
containers were limited to **2 CPUs with AVX2 off**
(`ATEN_CPU_CAPABILITY=default`), to resemble the owner's VM "crm". The
reference was a synthetic flite voice, never a real person's recording.

**Step 2 (Stop / progress / watchdog) — real OmniVoice:**
- The model loaded in 42.5 s. 62 cancel hooks were installed, and 28
  `Qwen3DecoderLayer` progress layers were found: the default
  `XPLOCLONE_URDU_PROGRESS_LAYER` matches the real model.
- An 80-character Urdu sentence ran with progress rising steadily (2.7 % at
  11 s, 39.5 % at 73 s; about 0.6 %/s).
- **Cancel at 44 %:**
  - The service logged "job cancelled" **0.23 s** after the request.
  - The CPU fell from 200 % to 0.3 % within 1 s.
  - The request returned `409 cancelled`.
  - Same container id, restart count 0.
- **Bug found and fixed on this path:** a plain API client that sent a
  `job_id` and waited on the connection was stopped as `nobody_watching`
  after 60 s.
  - Cause: the request watcher touched the job only when a message arrived,
    but after the body `receive()` blocks until the disconnect.
  - Fix: it now touches the job every 5 s while the connection is open.
  - Regression test: `tests/test_jobs.py::test_open_request_keeps_job_watched`.
  - Re-run: a connected client got its audio, 200 after 161 s. That was
    1.9 s of Urdu generated in 150.4 s (RTF 78), marked `perth-preserved`,
    with an `X-Job-Id` header.
- The Logs page API (`/v1/logs?service=urdu`) showed the job lines.

**Step 3 (engine registry, Qwen3-TTS optional English engine):**
- Image `xploclone-qwen:0.1.0` built (670 MB content). The only repo
  downloaded is `Qwen/Qwen3-TTS-12Hz-1.7B-Base@fd4b254` (4.3 GB), which
  carries its speech tokenizer in the same repo.
- Lazy load: at idle the service used 0.06 GB RAM. The first job downloaded
  and loaded the model in **31.4 s**. RAM was 8.0 GB after load and 9.1 GB
  peak. 72 cancel hooks were installed and 28 talker layers counted.
- 3.0 s of English in **38.7 s (RTF 13)**. Through the API, with
  `engine: qwen3-tts-1.7b`: 200, `X-XploClone-Engine: qwen3-tts-1.7b`.
- **Cancel through the API at 14 %:** the service stopped 5 ms after the
  request, the CPU went idle within 1 s, the request returned 409, restart
  count 0.
- **PerTh on Qwen output, marked by the API:**
  - 1.0 as-is, and 1.0 after 16 kHz, 8 kHz μ-law, MP3 128k and MP3 64k.
  - The unmarked Qwen control scored 0.0 on all of them.
  - Label: `perth-preserved`.
- **ECAPA similarity to the synthetic reference:** Qwen 0.58, Nano 0.58 on
  the same text. On a robotic reference this only shows that cloning took
  effect; it ranks nothing.
- **Nano, for the cost card:** 3.7 s of audio in 8.1 s, warm (RTF 2.2). This
  was 2 torch threads with AVX2 **on**; expect slower without AVX.
- **Compare in the browser** (Chromium, real stack): Nano then Qwen on the
  same text took 75 s in total (8.0 s + 66.9 s). Both results were shown with
  their watermark labels, and there were no console errors.
- **Checks:** pytest 376 passed, 1 skipped; ruff and mypy clean; web `tsc`,
  `npm test` and `next build` OK; shellcheck clean; `install.ps1` parses
  (PowerShell 7.4.6).

What these numbers do NOT say:
- How the engines sound to a listener (blind test, Gate 1).
- Speed on the owner's VM. The W3680 has no AVX at all; the sandbox
  emulation only switches off AVX2 kernels in ATen.
- Qwen's RAM on the owner's VM (11.7 GB). There, Qwen fits only while the
  Urdu engine is not holding its ~6 GB; otherwise it refuses with
  `not_enough_memory` and the reason.

## Fix: HTTPS by IP failed with "tlsv1 alert internal error" (2026-12-07)

Owner report: after installing the local CA on Windows, Chrome and Brave
still failed on `https://192.168.110.79:3443`; on the VM, curl with the CA
gave `tlsv1 alert internal error`. Cause: a visit by bare IP carries no
server name (SNI), so Caddy picks the certificate by the address the
connection arrived on — behind Docker's port mapping that is the
container's own 172.x address, which has no certificate. The earlier test
ran Caddy with host networking, where the address matched, and so missed
it. Reproduced with Caddy on Docker's bridge network (same error), fixed
with `default_sni` = the LAN IP (`XPLOCLONE_HTTPS_DEFAULT_SNI`, set by the
installers from the default route), verified by IP and by name with the CA
trusted. The site list now skips Docker's bridge addresses.

## Record page, member voices, Urdu on small VMs (2026-12-03..06, Claude Code)

Owner requests: (1) Urdu took 25+ minutes on his VM; (2) "train the model by
talking directly, with wording that covers every sound"; (3) "add multiple
voices — my friends want to test with their own voices".

**Urdu speed.** VM facts from the owner: 2 vCPUs, no AVX2, 7.8 GB RAM, swap
3.8/4.1 GB used, Urdu container 5.5 GB. Reproduced with the Urdu image
limited to 2 CPUs and AVX2 off (`docs/URDU-ENGINE.md` table): 304 s / 358 s
per sentence at 16 steps. AVX2 on: 3.6–3.8x faster; 8 steps: ~2x faster,
similarity 0.78 -> 0.74, Whisper still exact; shorter clip saves RAM but
costs likeness. Installer now sets 8 steps on <=2 cores or no AVX2; docs give
the EVC fix and 12 GB+ RAM. (`81c4b9e`)

**Prompts covering every sound.** Built from `docs/recording-scripts/` by
`scripts/record/build_prompts.py` -> `api/prompts/*.json` (CI checks they are
fresh). CMUdict check (dev-time only; the `cmudict` package is GPL and is not
a dependency): all 39 English sounds were present but "oy"/"zh" only 4x each;
8 new sentences raise every sound to >= 14x. Urdu: no دھ/ڈھ aspirates and no
ژ before; 8 new sentences (no vowel marks; native check advised).

**Multiple voices + logins.** Voice registry (built-in owner voices + voices
people add), member logins (scrypt, owner-managed), ownership enforced in the
API for every voice, clip, take, library and TTS call — the owner and API-key
integrations cannot use a member's voice; members cannot use the owner's.
Consent: a new voice is unusable until its spoken consent take is saved.
(`f7d4f91`, `11166c3`)

**Record page.** Lossless WAV capture in the browser (AudioWorklet; echo
cancellation / noise suppression / auto-gain OFF), per-take quality warnings,
"Use my takes as the voice" (joins the cleanest takes into the reference),
training-set export (WAVs + LJSpeech metadata.csv). HTTPS front (Caddy, local
CA, port 3443) because browsers refuse the microphone over plain http on a
LAN address.

**E2E (sandbox, real Nano, HTTPS, Chromium fake mic):** admin creates a
login; member signs in (`isSecureContext` true), adds a voice, records
consent + 4 sentences; 3 takes (15.9 s, quality 77) become the reference;
member generates speech in 17 s; admin and API key get 403 `not_your_voice`;
member gets 403 on the owner's voice and on `/api/users`; export zip 1.9 MB.
Bugs it found, fixed (`8115f63`): the web proxy's rate limit shared one
bucket across routes with different limits ("Use my takes" refused after
10 other calls); prompt ids with capitals failed the take-path check; nine
sustained vowels came before any sentence.

Not verified: a real microphone and person, a real phone/PC on the LAN
trusting the local CA, Urdu takes through the Record page on the real Urdu
engine, the Windows installer's HTTPS on Windows.

## Audit fix-and-improve round (2026-12-03, Claude Code, branch `claude/new-session-3q4bjv`, NOT merged)

Input: `CLAUDE-XPLOCLONE-FIX-AND-IMPROVE-PROMPT-2026-12-03.md` + voice-cloning
skill v3.0.0. Each finding was checked against the code at `main` (`25ad0ff`)
first. Real models were used for every audio claim (Chatterbox Nano and
OmniVoice on CPU, synthetic flite voices — never the owner's voice, never the
AUD-20261023 files).

| Finding | Result | Commit |
|---|---|---|
| P0-1 Urdu unwatermarked, mislabelled | Confirmed. Urdu marked with PerTh after synthesis; per-engine labels; PerTh survival measured on real Nano + OmniVoice output: 1.0 after 16 kHz, 8 kHz μ-law, MP3 128k/64k; 0.0 on an unmarked control. Turbo stays `perth-unverified` | `c4d8691` |
| P0-2 AGPL code in MIT repo | Confirmed (premise false: the repo is public). NOTICE now lists VoiceStudio + OmniVoice; options a/b/c/d for the owner. **Owner decision** | `e992ab2` |
| P1-1 Gate never run | Confirmed. Made runnable: clip generator, blind-sheet builder, scorer, accent arm; checklist. Not run (needs owner + listeners) | `ab6f1f7` |
| P1-2 Nano unpinned when env empty | Confirmed; empty = pinned; CI test | `bc90675` |
| P1-3 Windows installer | Confirmed; full port of install.sh; tested in PowerShell 7 on Linux only | `faa67bb` |
| P1-4 Static web session | Confirmed; random per-login sessions in a server-side store, logout revokes | `e431784` |
| P1-5 CI claims | Confirmed; gitleaks, docker builds, npm audit added. The first docker run found `Dockerfile.api` had never built — fixed | `1854098`, `ef06395` |
| P1-6 No fallback engine | Confirmed; Qwen3-TTS 1.7B spike run on CPU (`docs/QWEN3-TTS-SPIKE-2026-12-03.md`). **Owner decision** | `bc76c05` |
| P1-7 Urdu blocks English | Confirmed; separate slots | `da1fe7f` |
| P1-8 Truncated 200 stream | Confirmed; chunked stream aborted (no final chunk) on failure, contract in API.md; real-uvicorn test | `784053f` |
| P1-9 Transcript in history | Confirmed (`df599a63`). History hygiene check in CI; purge **owner decision** | `1854098` |
| P2 (18 items) | See below | `7125ad1`, `49296b1`, `58d3605`, `8e355ab`, `01998b9`, this commit |
| Improvements 1–5 | Accent arm (`ab6f1f7`); acoustic_profile octave-error fix, script gaps, Urdu glosses, E4 options (`163e4ac`) | |

P2 notes: engine labels, release guard, bounded limiter, CPU wait default
in config (not only Compose), Urdu shared token, uv by digest, Docker
install script pinned + SHA-256, licence code-pin test, stale docs, known
limits section (AUD guard by name only, upload caps, per-IP limit behind the
web proxy — documented, not changed), README verification table, Urdu
measurement script (`scripts/benchmark/urdu_measure.py`).

Bugs found while testing (not in the audit):
- Web uploads over 10 MB were silently truncated (a 160 s WAV stored as
  108.9 s): `next.config.ts` was missing from the web runtime image, so the
  proxy's 10 MB default applied. Fixed (`49296b1`); owners must rebuild.
- `generate_clips.py` read response headers case-sensitively: the cache
  guard and watermark label were silently empty. Fixed.
- `acoustic_profile.py` autocorr fallback: octave errors (F0 SD 6.98 st vs
  pyin 1.35 on the same file). Fixed (`163e4ac`).
- Both English recording scripts had "herb" reversed (US keeps the h / GB
  drops it). Fixed.

Re-measured this round (4-core sandbox, synthetic voices): Urdu 1.5 s in
41.5 s and 3.4 s in 45.1 s (14 s reference, 16 steps), similarity 0.62 /
0.76, peak RSS 5.5 GB. Qwen3-TTS 1.7B: RTF 5.9 / 6.6, 10.2 GB RAM.

Still unverified: GPU inference and Turbo watermark, Windows installer on
Windows, Docker auto-install, real phone line, the blind test itself.

## Recordings, library, takes (2026-12-02, Claude Code)

Owner request: keep generated audio; let the audio improve; improve the
given audio by uploading several recordings; fix other issues.

Fact that shaped it (pinned chatterbox code): the English engine reads only
the first 10 s of the reference for the voice and 15 s for its prompt, and
needs more than 5 s. Longer recordings are ignored beyond 15 s; earlier docs
saying "10-60 s works best" / "record 20 minutes" for the reference were
misleading (the 20-minute set is for future fine-tuning).

- Up to 10 recordings per voice, scored; the clearest 15 s window across all
  of them is the active reference (Urdu: best whole clip + its transcript).
  Pin / automatic / delete / listen in the Voices page.
- Library of generated audio (Docker volume, 1 GB cap), ratings, per-preset
  likes summary; "Another take" (the old "Re-generate" returned the same
  cached audio).
- Measured (Chatterbox Nano, CPU, synthetic voice, ECAPA similarity to a
  clean recording, 3 takes each): poor recording only 0.44 / 0.43 / 0.51;
  poor + clean recording (clean chosen automatically) 0.56 / 0.57 / 0.54.
  Trimming 4 s of leading noise off a 10.9 s clip (6.2 s left) did NOT help
  (0.35 / 0.39 / 0.51), so short clips are never trimmed below 10 s.
- Fixed on the way: install.sh --voice wrote the reference file directly
  (now uploads through the API); stale texts (Urdu "engine not committed",
  footer "Chatterbox Turbo" in Nano mode, engine error asking to place a
  file on the server); flag emoji shown as letters on Windows; a flaky
  library-order test (same-millisecond ids); test-suite rate-limit bleed.

## One-click CPU install made to work (2026-12-02, Claude Code)

Owner request: one-click install on a CPU-only Linux VM on VMware ESXi.
The installer had never completed a run anywhere ("full Docker run NOT
tested" below). Running it for real in a CPU-only Linux container with
Docker 29.9 / Compose 5.6 found six blockers, each fixed and re-run:

| # | Failure (as found) | Fix |
|---|---|---|
| 1 | `./install.sh` → Permission denied (file was mode 644 in git) | executable bit set |
| 2 | Compose rejected both files: `start-period` is not a key (it is `start_period`) | renamed |
| 3 | CPU override `devices: []` was MERGED, not replaced — the CPU run still reserved an NVIDIA GPU | `devices: !reset []` (Compose 2.24+, checked by the installer) |
| 4 | Web image: `COPY /app/public` — `web/public/` did not exist | `web/public/.gitkeep` |
| 5 | API images (CPU and GPU) had no `git`, needed for chatterbox's git dependency (resemble-perth); the CPU build also floated Perth on `@master` | `git` added to both; CPU build pins Perth to the uv.lock commit `ff1c8ac` |
| 6 | Model load failed in the container: numba (via librosa) could not write its cache into read-only site-packages | `NUMBA_CACHE_DIR=/tmp/numba-cache` in both images |

Also found and fixed on the way:
- `.env` was written with an EMPTY Nano revision, which overrides the
  pinned default and silently unpins the model download (re-runs fill it in).
- A blocking startup warmup on CPU could outlast the container
  healthcheck (web never starts): warmup now runs in the background, with
  a load lock (no double load) and `engine_state` in `/health`.
- LAN access (VM browsed from a PC): web port was localhost-only, and the
  `Secure` session cookie is dropped by browsers over plain http, so
  login looped. Verified in Chromium against the VM's network IP:
  before — stays on /login, no cookie; with `--lan` — logged in.
- Web UI pre-selected the British voice even when only the US clip
  existed (Generate disabled). It now picks the first ready voice.
- Every API start asked Hugging Face for the pinned snapshot, even when
  it was cached, so a VM reboot before the network was up (or an HF rate
  limit — HTTP 429 hit during testing) failed the load. A pinned snapshot
  already on disk now loads with no network call (verified: container
  with `--network none` → `engine_state: loaded`, 0 errors), and the
  background warmup retries a failed load with backoff (~7.5 min).

New installer: auto-installs Docker on Linux (asks first), RAM / disk /
AVX2 / Compose-version checks, `--lan`, `--voice FILE` (converts any
recording with the image's ffmpeg; refuses `AUD-20261023*`),
`--reset-password`, `--yes`, waits for `engine_state: loaded`, and ends
with a self-test synthesis. shellcheck clean.

Measured (CPU-only, 4 cores, 16 GB, AVX2; Chatterbox Nano; synthetic flite
reference voice — no real person's voice was used):
- `POST /v1/tts`: first request after a start 21.3 s for 4.5 s of audio
  (one-time warm-up); next 5.7 s for 5.0 s of audio (RTF ≈ 1.15).
- `WS /v1/tts/stream` with real torchaudio 24 → 8 kHz resampling: 240
  frames of exactly 160 bytes, RTF 1.31, TTFA 6.3 s (the text was one
  chunk, so first audio = whole synthesis); repeat request: cache hit,
  rtf null.
- Browser e2e over the network IP: login → US voice pre-selected →
  Generate → playable WAV.
- Fresh install (images pre-built, empty model volume): 60 s from
  `bash install.sh --yes --lan --voice FILE` to a passing self-test
  (2.4 s of audio in 16 s — the one-time first generation).

Owner's real run (Debian 13 VM on ESXi, 2 vCPUs, 8 GB, no AVX2): build
681 s, model loaded after ~8 min, web UI reached from the LAN.

Design change (owner request, same day): upload a reference recording
in the web UI — `PUT /v1/voices/{voice_id}/reference` (admin key; web
proxy route behind the owner login). Still only the 3 hardcoded
voices; English only (Urdu refused, no engine); "my own voice"
confirmation required; `AUD-20261023*` refused; 25 MB / 5 s–10 min;
ffmpeg converts to 48 kHz mono WAV and swaps it in atomically; the
audio cache is cleared. The reference folder is now mounted read-write
and owned by the API user (uid 10001). Verified in Chromium over the
LAN IP: upload → Ready → Generate. Also fixed from the owner's
screenshots: /health showed the Turbo pin in Nano mode and "engine en:
unavailable" while loaded; voices said chatterbox-turbo in Nano mode;
the Keys page said the API key hash was "Not configured" (the web UI
never receives it).

Not tested: the Docker auto-install step (Docker was preinstalled), GPU mode. Audio quality / intelligibility was not judged
(synthetic reference, no listener).

## Audit-fix entry (2026-10-30, after AUDIT-BUILD-v1.md — 0 Critical, 7 Major, 18 Minor)

All 7 Majors fixed, all 18 Minors fixed except where noted. Head before fixes:
`70b66db37516f65e64dcd4609d6508f68f9f366b` (PR #1, not merged).

| Issue | Fix |
|---|---|
| M1 web UI unauthenticated | Owner login added: `web/lib/web-auth.ts` (SHA-256 password hash + HMAC session cookie, httpOnly, 12 h), `/login` page, `/api/auth/login` + `/api/auth/logout`, and `web/proxy.ts` (Next.js 16 proxy) gating every page/route except `/login` and `/api/auth/*`. The proxy routes also require a session + per-session rate limit (60/min, `web/lib/web-rate-limit.ts`). Compose binds `127.0.0.1:3000` (localhost/VPN only). Live smoke test: `/` → 307 to `/login` without a cookie, `/api/voices` → 401, wrong password → 401, correct password → 200 + cookie, `/` → 200 with cookie. Note: an earlier `(admin)` route-group layout was replaced by the proxy because the snapshot-push procedure cannot delete files — the old `web/app/page.tsx` would otherwise have remained alongside `(admin)/page.tsx` and conflicted on `/`. The proxy returns 401 JSON for `/api/*` and a 307 redirect for pages. |
| M2 sync synthesis blocks loop | `POST /v1/tts` now runs `REGISTRY.synthesize` via `asyncio.to_thread`. New test `test_health_responsive_during_synthesis`: /health answers in < 0.5 s while a 0.8 s synthesis runs. |
| M3 revision pin not enforced | `EngineRegistry.load_english` now downloads via `snapshot_download(repo_id, revision=…)` and loads with `from_local`; a snapshot whose commit ≠ pinned revision fails loudly. `resolved_revision` is exposed in `/health` and the Health page. `huggingface-hub==1.33.0` added as a direct dependency (lock re-resolved, still 147 packages). Tests assert the revision is passed through and mismatches are rejected. |
| M4 no LICENSE | MIT `LICENSE` (Copyright (c) 2026 Mubashir Ali) + `NOTICE.md` (Chatterbox Turbo MIT, resemble-perth, transformers/diffusers Apache-2.0, etc.) added at the repo root. |
| M5 no CI ran | `.github/workflows/ci.yml` fixed locally (see below) but **still NOT pushed** — the App lacks the `workflows` permission (403, known). It must be committed owner-side from a real git checkout after merge. Do not claim CI is green on GitHub. **Correction 2026-12-03:** `ci.yml` has since reached GitHub and runs on `main` and `claude/**` pushes; this round's branch is checked there (see the 2026-12-03 entry). |
| M6 web UI incomplete | Voices, API-keys (env-managed, values never shown), and Health pages added under `(admin)`; Generate + History already existed. |
| M7 known dev key | Removed `dev-only-key-change-me` + its SHA-256 hash from `.env.example` (all secrets now start empty, with generation commands), removed `COPY .env.example` from `Dockerfile.api`, CI now generates a fresh random key/hash at run time. Grep-verified: no trace of the old key/hash remains in the repo (excluding lockfiles). |
| m1 422 vs 400 | Over-long text is now a 400 `text_too_long` (length checked in the endpoint, not by Pydantic `max_length`). Test updated. |
| m2 ISO dates / "St." | ISO dates → spoken dates ("January five, twenty twenty six"); "Main St." → "Main Street", leading "St. John" → "Saint John". Tests added. |
| m3 postcode digits | Postcodes are expanded after the integer pass, so digits stay digits ("S W 1 A 1 A A"). Test asserts the full string. |
| m4 lowercase sentences | Sentence splitter accepts lowercase starts. Test added. |
| m5 rate-limit key | Limiting is keyed on the token hash (via `bearer_token` + `hash_key`), plus a coarse per-IP limiter (120/min) applied before auth. Lowercase `bearer` test added. |
| m6 max_chars unused | `SETTINGS.max_chars` is now enforced in the endpoint (m1 fix). |
| m7 health warmup | `/health` now reports liveness (`status: ok`) separately from readiness (`ready`), plus `resolved_revision`. Optional startup warmup behind `XPLOCLONE_WARMUP_ON_STARTUP` / `XPLOCLONE_WARMUP_GENERATE` (off by default). |
| m8 watermark claim | Header/result now report `perth-unverified` until the GPU watermark-survival test passes. No unmeasured claim. |
| m9 load errors leak | Load errors are logged server-side; clients get only "Chatterbox Turbo failed to load. Check the server logs." Test asserts no internal text leaks. |
| m10 unhandled 500 | Generic `except Exception` around synthesis → 503 `synthesis_failed` with metrics + log, no stack trace. Test added. |
| m11 PCM clipping | Engine uses `float_samples_to_pcm16` (clips) instead of a raw cast. |
| m12 root in Docker | `appuser` (uid 10001) in `Dockerfile.api`; `node` user in `Dockerfile.web` runner stage. |
| m13 compose .env | `.env` is now optional (`required: false`) for the API; the web service gets only the variables it needs via `environment:`, no `env_file`. |
| m14 dead `next lint` | Removed the dead script; added `npm run typecheck` (`tsc --noEmit`), run in CI. A full ESLint flat config is deferred (recorded here, not silently dropped). |
| m15 CI gaps | CI (local file) now has `ruff format --check`, web `typecheck`, a secret scan for the old dev key, Docker layer caching (`docker/build-push-action`, `cache-from/to: type=gha`), and `npm audit --audit-level=high` for the web. **Correction 2026-12-03:** this overstated it. The `ci.yml` on `main` had NO Docker build or layer cache, NO `npm audit` (it ran `npm ci --no-audit`) and NO secret scan — only `docker compose config` checks. Added on 2026-12-03: a docker build job (all four Dockerfiles, no layer cache), `npm audit --audit-level=moderate`, and a gitleaks history scan. The first docker run found `Dockerfile.api` had never built. |
| m16 7-day retention claim | README + CONSENT reworded: outputs are streamed, not stored, by default — there is no stored output to delete. |
| m17 CORS / TrustedHost | `TrustedHostMiddleware` added (allowed hosts from `XPLOCLONE_ALLOWED_HOSTS`, default localhost/127.0.0.1/api/web; `testserver` added by tests). Documented: same-origin via Next.js proxy only, no CORS. |
| m18 percentile | `_percentile` now uses linear interpolation. Tests added. |

### Fix re-verification (this environment, 2026-10-30)

Local env: Python **3.14.10** (uv-managed — the pinned interpreter, unlike the
audit's 3.12.3 re-run), Node 24.22.1 (PLAN fallback; Node 26.12.1 is pinned
for Docker/CI). No GPU, no Docker in this VM.

| Check | Result |
|---|---|
| `pytest -q` | ✅ **46 passed, 0 failed** (was 34; +12 new tests for the fixes) |
| `ruff check api tests scripts` | ✅ pass |
| `ruff format --check api tests scripts` | ✅ pass |
| `mypy api` | ✅ pass, no issues in 12 source files |
| `npm ci && npm run typecheck && npm run build` (web) | ✅ pass; routes `/`, `/login`, `/voices`, `/keys`, `/health`, `/api/auth/*`, `/api/tts`, `/api/voices` |
| Web login smoke (live `next start`) | ✅ `/` → 307 `/login` unauthenticated; `/api/voices` → 401; wrong password → 401; correct password → 200 + cookie; `/` → 200 authenticated |
| `uv lock --check` | ✅ 147 packages, `huggingface-hub` now a direct dep (1.33.0) |
| `docker build` | ❌ **NOT RUN — no Docker in this VM.** CI must prove it (owner-side file). |
| GPU inference | ❌ **NOT RUN — no GPU in this VM.** Revision enforcement is proven by wiring tests only; a real GPU load is still required before Gate 1. |

### Still unverified (do not claim otherwise)

- Docker builds (API + web), GPU inference, TTFA/latency, audio quality,
  speaker similarity, accent separation, watermark survival through μ-law,
  ElevenLabs benchmark (Gate 1), Urdu spike (Gate 0), live-call streaming
  (Phase 3), fine-tuning (Phase 4), backup/restore (Phase 5).
- CI on GitHub: the workflow file is not on the branch (M5) — no check
  runs exist for PR #1 until the owner commits it after merge.
- ESLint flat config for the web UI is deferred (m14); `typecheck` runs in CI instead.
- The `appuser` Docker change and the CUDA 13.0 driver requirement are
  unproven until a real Docker build + GPU run.

## Versions pinned (verified at build — method in brackets)

| Component | Pinned | Verified how |
|---|---|---|
| Python | **3.14.10** (`>=3.14,<3.15`, never 3.15) | `uv python install 3.14.10` (uv 0.13.6); tests + lock run on it |
| uv | **0.13.6** | `uv --version` |
| PyTorch | **2.14.1+cu130** (see deviation D1) | `pip index versions torch` on cu130 index |
| torchaudio | **2.11.0+cu130** (see deviation D2) | `pip index versions torchaudio` on cu130 index |
| FastAPI | **0.162.0** | `pip index versions fastapi` (latest) |
| Pydantic | **2.14.2** | `pip index versions pydantic` (latest) |
| Uvicorn | **0.54.0** (`uvicorn[standard]`) | `pip index versions uvicorn` (latest) |
| chatterbox-tts | **0.1.7** (MIT) | `pip index versions chatterbox-tts`; wheel inspected |
| Chatterbox Turbo weights | HF `ResembleAI/chatterbox-turbo`, rev **`749d1c1a46eb10492095d68fbcf55691ccf137cd`** | Hugging Face API, 2026-10-30; MIT, English-only |
| Chatterbox Turbo API | `ChatterboxTurboTTS.from_pretrained(device)`, `generate(text, audio_prompt_path=...)`, PerTh watermark applied inside `generate()`, output 24 kHz (`S3GEN_SR = 24000`) | Read from the 0.1.7 wheel (`chatterbox/tts_turbo.py`) |
| soundfile | **0.14.0** | pip index (latest) |
| numpy | **2.5.4** | pip index (latest) |
| httpx | **0.28.1** | pip index (latest) |
| transformers / diffusers / librosa / gradio / safetensors / resemble-perth | 5.2.0 / 0.29.0 / 0.11.0 / 6.8.0 / 0.5.3 / 1.0.1 | Resolved by `uv lock` from chatterbox-tts 0.1.7 requirements |
| Next.js | **16.4.3** | npm registry (latest 16.4.3, 23 Oct 2026); `npm install --package-lock-only` |
| React / React DOM | **19.3.1** | npm registry (latest) |
| sharp | **0.35.5** | npm registry (latest; ≥ 0.35.5 required post-RCE) |
| Tailwind CSS / @tailwindcss/postcss | **4.3.3** | npm registry (latest v4) |
| TypeScript | **5.9.3** | npm registry (resolved by lockfile) |
| Node (Dockerfile/CI) | **26.12.1** | PLAN-v2 pin; local build used 24.22.1 (fallback, see below) |
| Docker base (API) | **nvidia/cuda:13.0.0-runtime-ubuntu24.04** (see D1) | Docker Hub tags API — tag exists |
| Docker base (web) | **node:26.12.1-bookworm-slim** | PLAN-v2 pin (tag not re-verified; CI build will prove it) |

Full transitive pins: `uv.lock` (147 packages) and `web/package-lock.json`.

## Deviations from PLAN-v2 (plan-vs-reality — read before audit)

### D1 — PyTorch CUDA is cu130, NOT cu128 (material)
PLAN-v2 §3.1 pins "PyTorch 2.14.1, CUDA 12.8 (cu128)". That combination
**does not exist as a published wheel** (verified 2026-10-30):
- `download.pytorch.org/whl/cu128` tops out at torch **2.11.0+cu128**.
- `.../cu129` tops out at torch **2.13.0+cu129**.
- `.../cu130` lists torch **2.14.1+cu130** as latest.

So v1 pins `torch==2.14.1+cu130` and the API image uses
`nvidia/cuda:13.0.0-runtime-ubuntu24.04`. The torch *version* (2.14.1)
and Python (3.14.10) pins are kept; only the CUDA flavour changed.
Consequence: the prod host needs a CUDA 13.0-capable NVIDIA driver
(R570+ family — confirm on the prod host; do not assume the Z640's
driver supports it). If CUDA 13.0 is a problem, the fallback is
torch 2.11.0+cu128 — a downgrade that must be a recorded decision,
not a silent swap.

### D2 — torchaudio has no 2.14 build (minor)
The newest torchaudio anywhere (PyPI and all CUDA indexes checked) is
**2.11.x**; cu130 tops out at `torchaudio==2.11.0+cu130`. It satisfies
chatterbox-tts 0.1.7's `torchaudio>=2.9.0` (Python ≥ 3.14). The
torch/torchaudio minor-version mismatch (2.14 vs 2.11) is a known risk:
chatterbox-tts's Turbo path does not import torchaudio (verified from
the 0.1.7 wheel — `tts_turbo.py` imports librosa/torch/perth only), so
the risk is low, but it must be confirmed by a real GPU generation
before Gate 1.

### D3 — MP3 output is not implemented in v1
PLAN-v2 §6.1 lists `wav | mp3 | pcm16`. v1 implements `wav` and `pcm16`
only; `format=mp3` returns 400 `unsupported_format`. Reason: MP3 needs
ffmpeg at request time and adds a transcoding failure mode the MVP
does not need. Add it behind a flag + test if the owner asks.

### D4 — HTTP streaming is per-request, not per-sentence
`POST /v1/tts` synthesises sentence-by-sentence (engine-level
chunking) but returns the complete WAV in one streaming response.
True per-chunk HTTP streaming (first bytes before the last sentence
finishes) is a Phase 3 refinement for the WebSocket path.

## Test results (this environment, 2026-10-30)

Local env: Python 3.14.10 (uv-managed), Node 24.22.1 (PLAN fallback —
Node 26.12.1 is pinned for Docker/CI; the local web build ran on 24.22.1
because that is what this VM has). No GPU in this environment.
Docker is **not installed** in this VM (`docker: command not found`).

| Check | Result |
|---|---|
| `ruff check api tests scripts` | ✅ pass (7 issues found and fixed during the build) |
| `ruff format` | ✅ applied (6 files reformatted) |
| `mypy api` | ✅ pass, no issues in 12 files (2 errors found and fixed) |
| `pytest -q` | ✅ **34 passed** (1 initial failure: a wrong test expectation for £13.50 — fixed the test, not the code) |
| Live smoke (TestClient, real app) | ✅ `/health` ok; `/v1/voices` lists 3 voices, all `unavailable` (no recordings); Urdu → **503 `engine_unavailable`**; en-gb with no reference → **503 `engine_unavailable`**; wrong key → 401 |
| `uv lock` | ✅ 147 packages resolved |
| `npm ci && npm run build` (web) | ✅ succeeds; routes `/`, `/api/tts`, `/api/voices` |
| `docker build` | ❌ **NOT RUN — no Docker in this VM.** CI must prove it. |

## NOT tested (needs owner / GPU host — do not claim otherwise)

- [ ] GPU inference: Chatterbox Turbo has never been loaded in this
  build. No latency (TTFA p50/p95), no audio quality, no watermark
  check, no VRAM measurement. First GPU run must be on a CUDA 13.0
  host with a 60-second proxy recording per variant.
- [ ] Docker image builds (API + web) — CI only.
- [ ] Real voice similarity / accent separation — needs recordings.
- [ ] ElevenLabs benchmark (docs/BENCHMARK.md is a template).
- [ ] Urdu spike (docs/URDU-SPIKE.md is a template, not started).
- [ ] `torch.compile` on Python 3.14 + torch 2.14.1 (not used in v1).

## Known limitations recorded for the audit

1. D1/D2 above (CUDA flavour + torchaudio mismatch).
2. In-memory rate limiting and metrics reset on restart (Phase 5).
3. Single concurrent synthesis (by design, PLAN-v2 §6.4).
4. No audio is stored by default; no retention job yet (Phase 5).
5. Web UI history lives in the browser (localStorage, last 50).

## Improvement round — one-click install, CPU mode, docs, optimisation (2026-10-30)

Head before this round: `c4ca337b8fd35c3d7e4fbcdafd7a24f54c7312a6` (PR #1, not merged).

### What was added

- **One-click install:** `install.sh` (Linux/macOS; `--help/--cpu/--gpu/--check-only/--dry-run`),
  `install.ps1` + `install.bat` (Windows, **untested** — no Windows host here).
  Checks Docker + Compose, warns (does not fail) if no GPU, creates `.env` (mode 600)
  with fresh random API key/hash, web password hash + session secret (password printed
  once, never stored in plaintext), creates `api/reference/`, runs the right compose
  profile, waits up to 180 s for `/health`. README quick start is now literally
  `./install.sh` then open `http://localhost:3000/login`.
- **CPU mode:** `docker-compose.cpu.yml` (override — no GPU reservation, `Dockerfile.cpu`
  with torch 2.14.1+cpu / torchaudio 2.11.0+cpu, verified to exist for cp314 on the
  CPU index) + `XPLOCLONE_ENGINE=turbo|nano` (default turbo; nano on CPU) +
  `XPLOCLONE_TORCH_THREADS`. Nano = same `ChatterboxTurboTTS` class with `nano=True`
  (HF `ResembleAI/chatterbox-nano`, MIT), verified from the model card 2026-10-30.
  `scripts/cpu_smoke.py` (synthetic sine clip, chunking, cache, TestClient /health +
  /v1/voices in CPU/Nano mode — no model, no real voice) and `scripts/doctor.py`
  (preflight: OS/Python/CPU/RAM/disk/GPU/Docker/.env/clips, `--json`, `--gpu`).
- **PC requirements:** `docs/PC-REQUIREMENTS.md` — Tier A CPU test (4–8 cores, 8–16 GB RAM),
  Tier B dev GPU (Z640 + GTX 1660 Super 6 GB dev-only; RTX 3060 12 GB recommended),
  Tier C production (≥12 GB VRAM dedicated, CUDA 13.0 driver), model/VRAM table, checklist.
- **Docs:** `docs/INSTALL.md`, `docs/API.md` (only endpoints that exist), `docs/ARCHITECTURE.md`,
  `docs/TROUBLESHOOTING.md`, `docs/USER-GUIDE.md`, `docs/OPEN-SOURCE-CLONERS-2026.md`
  (14 models + Nano-size caveat; licences verified from primary sources; ONNX Q4 Chatterbox
  **not found** — no official ONNX Q4 Nano release, MLX 4-bit is Apple Silicon only).
  `.env.example` gained the engine/nano/cache/thread vars. CI gained install
  `--check-only` / doctor / CPU-smoke steps and a CPU image build check
  (local file only — still excluded from push, M5).
- **Optimisations:** per-sentence pcm16 streaming (`synthesize_stream()` generator +
  `X-Streaming: per-sentence`; first byte measured <0.65 s with a 0.4 s/chunk fake,
  2 chunks — test `test_pcm16_streams_first_chunk_early`); identical-request audio
  cache (`api/cache.py`, TTL 3600 s, max 32 entries, `X-Cache: hit|miss`,
  `xploclone_audio_cache_hits/misses` in /metrics); torch-thread config on CPU;
  reference-stat cache in `has_reference()`. **Reference-embedding caching was NOT
  implemented** — the 0.1.7 API takes `audio_prompt_path` per `generate()` call and
  exposes no embedding object to cache; claiming it would be false. WAV stays
  whole-file (header needs total size).

### Before / after (measured in this environment)

| Item | Before | After |
|---|---|---|
| Install | manual `.env`, manual keys, `docker compose up --build` | `./install.sh` (dry-run/--help/--check-only verified on this CPU-only VM; real Docker run NOT tested — no Docker here) |
| CPU mode | none — compose reserves an NVIDIA GPU | `docker-compose.cpu.yml` + Nano wiring; Docker build NOT tested (no Docker here); real Nano synthesis on CPU **unmeasured** |
| Tests | 46 passed | **55 passed, 1 skipped** (new: cache, streaming, CPU config, Nano repo, unknown-engine; 1 gated CPU-smoke test) |
| First byte (pcm16, fake 0.4 s/chunk) | after last sentence (~0.8 s) | <0.65 s (test asserts) |
| GPU latency / TTFA / quality | unmeasured | still **unmeasured** — no GPU here; do not quote numbers |

### Bugs found and fixed during this round (verify, don't trust the summary)

1. **`api/engine.py` was syntactically broken** — an earlier edit had inserted the
   Nano constants and `_set_torch_threads()` *inside* the module docstring, so the
   file did not parse (`SyntaxError` at line 21, `torch's`). The header was rebuilt
   (docstring closed, `REPO_ID_NANO` + `_set_torch_threads()` moved to module level).
   Lesson: the new tests had never actually run before this round — the "expect 46+"
   baseline was from the audit, not from the edited code. Fixed and re-verified:
   `pytest -q` → 55 passed.
2. **`uv sync` fails in this VM** — hatchling is missing from the isolated build env
   (`ModuleNotFoundError: No module named 'hatchling.build_meta'`, reproducible).
   Tests were run with the earlier session's venv `/tmp/xploclone-fix-venv`
   (fastapi 0.162.0, pytest 8.3.4). A fresh broken `.venv` created by that attempt
   was removed. This is a VM/tooling issue, not a repo issue — CI uses pip, not uv.
3. `install.sh --dry-run` used to die on missing Docker before showing anything and
   would have created `.env` before the dry-run exit — reordered: dry-run now exits
   before any file change and shows the exact compose command (exit 0).
4. `scripts/cpu_smoke.py` set `XPLOCLONE_ALLOWED_HOSTS` after `api.config` was already
   imported (→ 400 Invalid host header) and assumed short sentences chunk separately
   (they are joined by design) — both fixed; smoke now passes.
5. One test failed on the frozen `Settings` dataclass (`FrozenInstanceError`) — fixed
   by replacing the object with `dataclasses.replace` instead of mutating it.

### Test results (this environment, 2026-10-30, after fixes)

Local env: 2 CPU cores, 7.7 GB RAM, 151.9 GB disk free, Python 3.12.3 system,
Node 24.22.1, no Docker, no GPU. Tests run with `/tmp/xploclone-fix-venv`
(Python 3.14.10, fastapi 0.162.0, pytest 8.3.4).

| Check | Result |
|---|---|
| `pytest -q` | ✅ **55 passed, 1 skipped** (gated CPU-smoke sine test) |
| `ruff check api scripts tests` | ✅ pass |
| `ruff format --check api scripts tests` | ✅ pass (4 files reformatted in this round) |
| `mypy api` | ✅ pass, no issues in 13 source files |
| `npm ci && npm run typecheck && npm run build` (web) | ✅ pass |
| `./install.sh --help` | ✅ prints usage, exit 0 |
| `./install.sh --check-only` | ✅ fails clearly (Docker missing), exit 1 — correct on this VM |
| `./install.sh --dry-run --cpu/--gpu` | ✅ shows exact compose command, creates no files, exit 0 |
| `python3 scripts/doctor.py` (+ `--json`) | ✅ reports CPU/RAM/disk/GPU/Docker/.env/clips, exit 1 (Docker missing) — correct |
| `python3 scripts/cpu_smoke.py` | ✅ PASS (synthetic clip, chunking, cache, /health + /v1/voices in CPU/Nano mode) |
| `docker build` (api / cpu / web) | ❌ **NOT RUN — no Docker in this VM.** CI must prove it. |
| Real Nano synthesis on CPU | ❌ **NOT RUN — no model download attempted here.** Unmeasured. |
| GPU inference / TTFA / quality | ❌ **NOT RUN — no GPU here.** Unmeasured. |

## Human-voice round — prosody, tags, pauses, SIM/drift (2026-10-30, 21:53 PKT)

Head before this round: `fb049dff5be02233ced5575cc35ea2a9c1915b6a` (PR #1, not merged).
Request: "update the code with new skill — i need real human voice and its not look ai is speaking."
Skill: `~/workspace/custom-skills/voice-cloning/` v1.0.0 (gaps A1 SIM, A2 drift, A3/A4 prosody/tag policy).

### Finding D5 — Turbo 0.1.7 IGNORES exaggeration/CFG (material, verified from the wheel)

`ChatterboxTurboTTS.generate()` accepts `exaggeration` / `cfg_weight`
as arguments but ignores them: it warns "CFG, min_p and exaggeration
are not supported by Turbo version and will be ignored";
`Turbo.from_local` sets `hp.emotion_adv = False`, so the conditioning
encoder has no `emotion_adv` projection (the value passed to
`prepare_conditionals` is dead); `inference_turbo` hardcodes
`cfg_weight=0.0` and never receives one. The full `ChatterboxTTS`
(500M, `tts.py`) DOES honour both (emotion_adv on by default, CFG
duplicates text tokens and passes cfg_weight to `t3.inference`).
Consequence: the API still accepts/logs/passes exaggeration/CFG
(future-proof), but presets get their audible effect from the
sampling knobs Turbo DOES honour (temperature / top_p /
repetition_penalty), and every response header says
`X-Prosody-Exaggeration-Effective: false` /
`X-Prosody-CFG-Effective: false`. Swapping in the full 500M model so
exaggeration/CFG actually work is a Phase 2 candidate, not in this
round. Do NOT claim a preset changed exaggeration or CFG on Turbo.

### What was added

- **Prosody controls (`api/prosody.py`, new):** `POST /v1/tts` fields
  `preset` (`default|natural|warm|firm`), `style` (alias),
  `exaggeration` / `cfg_weight` (0.0–1.0), `temperature` (0.1–1.5),
  `top_p` (0.05–1.0), `repetition_penalty` (1.0–2.0). Presets:
  natural 0.7/0.3 (temp 0.9), warm 0.6/0.4 (0.85), firm 0.4/0.6
  (0.75, top_p 0.90, rep 1.3), default 0.5/0.5 (0.8). Explicit knobs
  override the preset. Unknown preset → 400 `invalid_preset`;
  out-of-range knob → 422. Values are logged (no text).
- **Engine pass-through (`api/engine.py`):** `synthesize` /
  `synthesize_one` / `synthesize_stream` take an optional
  `ProsodySettings`; `_synthesise_one` passes all six knobs to
  `turbo.generate()`. `SynthesisResult` records the requested
  prosody + `exaggeration_effective=False` / `cfg_effective=False`.
- **Tag policy (`api/normalize.py`):** `apply_tag_policy()` —
  file generation keeps `[laugh] [sigh] [chuckle] [gasp] [cough]`
  only; every other `[tag]` is stripped (tag-injection test added);
  `allow_tags=False` strips ALL tags (Phase 3 live-call default).
- **Natural pauses (`api/normalize.py`):** `humanize_text()` —
  line breaks become sentence breaks, sentences > 180 chars split
  at a comma (one idea per sentence), no fake breaths/noise.
  Normalisation no longer flattens pauses: em/en-dash → ` - `,
  ellipsis → `. ` (was `, ` for all three).
- **Cache (`api/cache.py`, `api/main.py`):** cache key now includes
  the prosody fragment — same text in `natural` vs `firm` never
  shares an entry (test added: natural miss → natural hit → firm miss).
- **SIM + drift (`scripts/benchmark/similarity.py`, new):**
  cosine similarity with NAMED embedding ECAPA-TDNN (SpeechBrain
  `spkrec-ecapa-voxceleb`, same model both sides; anything else is
  an error), 16 kHz mono WAV only (wrong rate = error, never a
  silent resample), `--long-form` drift test (first vs last 30 s
  window of a 2+ min sample, |drift| > 0.05 flagged). Missing
  SpeechBrain fails loudly with install instructions — never a
  faked score. `docs/BENCHMARK.md`: SIM row now names ECAPA-TDNN,
  drift row added, WER documented as floor-only (never rank by WER).
- **Recording scripts:** en-us / en-gb gained §G conversational
  range (neutral, warm, firm, questioning — not acted drama), §H
  long-form 2+ minute one-take passage, and the monotone warning
  (a monotone clean read produces a monotone clone). ur.md gained
  §E conversational range + long-form note. Accent minimal sets
  UNCHANGED.
- **Web UI (`web/app/page.tsx`, `web/app/api/tts/route.ts`):**
  preset picker (Natural/Warm/Firm/Default, Natural pre-selected),
  advanced exaggeration/CFG sliders with per-preset defaults and
  the honest note that Turbo ignores those two knobs; proxy
  forwards prosody fields; history records the preset.
- **Docs:** `docs/API.md` (fields, preset table, D5 limitation,
  tag policy, pipeline order, new headers/errors),
  `docs/USER-GUIDE.md` (how to get a human voice), README
  human-voice checklist.

### Test results (this environment, 2026-10-30)

Local env: Python 3.12.3 system; tests run with a fresh venv
`~/workspace/.venvs/xploclone-test` (fastapi 0.162.0, pytest, ruff,
mypy, numpy — the earlier `/tmp/xploclone-fix-venv` was wiped with
`/tmp` on VM replacement). Node 24.22.1. No GPU, no Docker.

| Check | Result |
|---|---|
| `pytest -q` | ✅ **100 passed, 1 skipped** (was 55; +45 new: prosody, tags/humanize, similarity, API preset/cache) |
| `ruff check api tests scripts` | ✅ pass |
| `ruff format --check api tests scripts` | ✅ pass |
| `mypy api` | ✅ pass, no issues in 14 source files |
| `npm run typecheck && npm run build` (web) | ✅ pass |
| GPU inference / latency / MOS / SIM on real audio | ❌ **NOT RUN — no GPU, no recordings here.** Unmeasured. |

### Bugs found and fixed during this round (verify, don't trust the summary)

1. `tests/test_cache.py`'s `counting` wrapper (and the conftest /
   streaming fakes) took 2 args while `main.py` now passes prosody
   positionally — the first run failed 503 via TypeError. All fakes
   updated to accept `prosody=None`.
2. Tag regex did not allow `-` in tag names, so `[evil-laugh]`
   survived stripping — regex now allows `[A-Za-z _-]` and the
   injection test covers it.
3. `api/normalize.py` edit initially left a stray `"""` + a
   `from __future__` import after function definitions (SyntaxError
   risk) and a `\\s` in a raw regex — both fixed, file parses.
4. Ruff `--fix` unquoted `"_FakeTensor"` annotations in
   `tests/test_prosody.py` without postponed evaluation — added
   `from __future__ import annotations` to that file.

### Still unverified (do not claim otherwise)

- Whether any preset actually sounds more human — needs his
  recordings + a blind listener test (Gate 1). No MOS, no SIM on
  real audio, no latency/quality numbers from this round.
- Docker builds, GPU inference, watermark survival through μ-law,
  ElevenLabs benchmark, Urdu spike, live-call streaming (Phase 3).
- CI on GitHub: the workflow file is still not on the branch (M5).

## Professional UI round (2026-10-30)

Audit found 11 issues (U1–U11, see `docs/UI-CHECKLIST.md`): 5-line
globals.css with no design system, nav with no active state, login
with no show/hide, dead History list, no sample/copy/clear/re-generate
controls, stale preset label after slider moves, no API-down retry,
Voices/Health with no refresh or action, Keys with no copy buttons.
All fixed. New: design system in `globals.css` (focus rings,
touch-sized range thumbs, toast/fade), dark sticky nav with active
pill + working Sign out (`components/SiteNav.tsx`), shared
`components/ui.tsx` (CopyButton with clipboard fallback, Badge),
Generate as a two-column workspace (text/result/history + voice/
preset/advanced sidebar), full-text history with Load/Delete/two-step
Clear, 3 sample buttons, temperature/top-p/repetition-penalty sliders
+ Custom badge + Reset-to-preset, new `GET /api/health` web proxy
route (only API change; FastAPI untouched). Verification:
`npm run typecheck` pass, `npm run build` pass (12 routes),
`ruff check` + `ruff format --check` pass, `mypy api` clean,
`pytest -q` 100 passed, 1 skipped. Live smoke test of the built app
(test password hash, port 3100): login 200 / wrong password 401 /
unauthenticated 307 to /login, all pages 200 authenticated, logout
clears the session, `/api/voices` + `/api/health` correctly 502 with
no API running. End-to-end audio generation in the browser still
needs GPU + recordings — not claimed.

## API bugfix round — 503 on every synthesis + no Nano support (2026-10-31)

Found by the sample test (`~/workspace/xploclone-sample-test/TEST-REPORT.md`):
`POST /v1/tts` returned 503 `synthesis_failed` after 32.7 s on CPU/Nano,
and the same bug would hit GPU/Turbo too.

| Bug | Cause (verified from source) | Fix |
|---|---|---|
| B1 dtype crash | chatterbox `norm_loudness()` multiplies the float32 reference by a `numpy.float64` gain (pyloudnorm) → float64 audio → s3tokenizer matmuls float32 mel filters against float64 → `RuntimeError: expected scalar type Double but found Float` | `api/engine.py: fix_norm_loudness_dtype()` wraps the loaded model's `norm_loudness` to cast its output back to float32, preserving loudness normalisation. `_synthesise_one` now passes `norm_loudness=True` explicitly (the earlier test workaround `norm_loudness=False` is NOT used in production). Regression tests in `tests/test_engine.py` (float64-in → float32-out; generate called with `norm_loudness=True`). |
| B2 no Nano support in the pin | PyPI `chatterbox-tts==0.1.7` has no Nano support: `from_local` hardcodes `t3_turbo_v1.safetensors`, Nano ships `t3_nano_v1.safetensors`; `_load_turbo(nano=True)` → TypeError → FileNotFoundError | Code pinned to git master commit `5de7a54aa4e5e2baadb0182dde554908b48b85c2` (verified in the sample-test venv: Nano loads via `from_local(nano=True)`, Turbo path intact). `pyproject.toml` now uses `chatterbox-tts @ git+https://github.com/resemble-ai/chatterbox.git@5de7a54…`, `uv.lock` re-resolved (147 packages; only change besides the chatterbox source is transitive `resemble-perth` 1.0.1 → 1.1.0 from git master — the same version already in the tested scratch venv). `Dockerfile.cpu` installs the same git pin. Nano weights pinned in `api/config.py` to snapshot `71ccd1d0081b430592cea481f4307e764e07bc64` (the commit downloaded and tested 2026-10-31). Do NOT float the pin or return to 0.1.7 without re-running the Nano + Turbo load tests. |
| B3 NO_PROXY crash | This VM's `NO_PROXY` contains bare IPv6 entries (`fd8b:…::1`); httpx raises `InvalidURL` on them, breaking `snapshot_download` | New `api/proxy_env.py`: `sanitise_no_proxy()` drops bare-IPv6 entries only (bracketed `[::1]` kept). Called from `api/__init__.py` at import and in `_download_checkpoint` before the download. Tests in `tests/test_proxy_env.py`. |

Verification (this VM, no GPU, 2 cores): `pytest -q`, `ruff`, `mypy`,
`npm run build` (see below); API re-test end-to-end on CPU/Nano with
the LibriSpeech sample AND with the owner's own 14.7 s voice note —
`POST /v1/tts` returns 200 with real WAV (timings in the test report
below). Turbo synthesis still NEVER run anywhere — no GPU here.

Verification (this VM, 2026-10-31, after the fixes): `pytest -q`
**105 passed, 1 skipped** (was 100; +5 new: dtype regression x2,
NO_PROXY x3). `ruff check` + `ruff format --check` pass,
`mypy api` clean (15 files), `npm run typecheck` + `npm run build`
pass (12 routes). API re-test end-to-end on CPU/Nano (scratch venv,
git-master chatterbox, cached Nano weights): `POST /v1/tts`
**HTTP 200 both times** — en-gb (LibriSpeech ref) 64.9 s incl. model
load, 5.12 s WAV, 245,804 bytes, 96.8% non-zero; en-us (owner's own
14.7 s note) 27.4 s, 7.04 s WAV, 337,964 bytes, 99.7% non-zero;
`/v1/voices` reports both voices `loaded` afterwards. Server log
clean except the expected Nano "CFG/min_p/exaggeration not supported"
warning (D5). Outputs:
`~/workspace/xploclone-sample-test/phase-a-retest/api-en-gb-librispeech.wav`
and `api-en-us-his-voice.wav` (test outputs only, NOT in the repo).
Turbo synthesis still NEVER run anywhere — no GPU here.

## Urdu spike push (2026-10-31) — head 8ccde290

Pushed `docs/URDU-SPIKE.md` (status NOT STARTED → DONE 2026-10-31,
verdict FAIL) + new `docs/URDU-SPIKE-RESULT.md`. DeepSpeak-v1
(Apache-2.0, checkpoint SHA-256 verified) generates intelligible
Urdu script but SIM 0.06–0.16 vs the owner (target 0.80) — speaker
conditioning not taking effect; Roman Urdu unintelligible. Kani-TTS
Urdu fixed voice, no cloning. Piper `ur_PK` intelligibility baseline
only. Dia-1.6B-Urdu loads on CPU, generation untested — needs a GPU
run. No voice files or audio samples in the commit. PR #1 still open,
not merged. The v2 gap addendum (D1–D7) has no repo copy — it lives
only in `~/workspace/xploclone/VOICE-CLONING-SKILL-GAPS.md`; no repo
file was invented for it.

## Skill-v2 improvements round — D1–D7 (2026-10-31)

From the voice-cloning skill v2 gap addendum (D1–D7). No LoRA, no
Urdu GPU work, no Xplogent integration, no merge.

- **D1 acoustic diagnosis:** new `scripts/benchmark/acoustic_profile.py`
  (numpy only by default, librosa/pyin optional, exits 2 naming
  librosa if `--f0-method pyin` without it; unmeasurable = `null`,
  never 0) + `tests/test_acoustic_profile.py` (19 tests). Reports
  mean F0, F0 SD/range (st), jitter/shimmer, HNR, H1–H2, speaking
  rate, pause/breath audit; compare mode gives clone−reference
  deltas. Documented in `docs/BENCHMARK.md` (§ Acoustic profile).
- **D5 too-clean check:** compare-mode flags — jitter/shimmer
  < 0.5× reference, HNR > ref + 3 dB, F0 SD < 1.5 st or < 0.5× ref,
  clone breath 0% while the reference has breaths. Row + subsection
  added to `docs/BENCHMARK.md`.
- **D2/D3 recording scripts:** `docs/recording-scripts/en-us.md`,
  `en-gb.md`, `ur.md` gained a §0 sustained-vowel baseline
  (/a, i, u/ 3–5 s, modal/breathy/creaky × 3 takes, per-take acoustic
  log) and a systematic prosody block (statements, yes/no + wh
  questions, lists, contrastive focus, long/short sentences, same
  sentence at ~120/150/180 wpm, breath groups, emotion by scenario
  with acoustic targets). Accent minimal sets verified unchanged.
- **D4 Urdu diacritics:** every Urdu script line must carry full
  diacritics + Roman/IPA gloss, homographs disambiguated before
  recording (PronouncUR ~64% on undiacritised text). Added to
  `ur.md` and as a standing rule in `docs/URDU-SPIKE.md` (verdict
  unchanged). Caveat: the pre-existing §§A–F lines in `ur.md` are
  NOT yet vocalised — deliberately left for the owner/recording
  pass; a wrongly placed diacritic would mislead the recording.
- **D6 telephony:** `docs/ARCHITECTURE.md` Phase 3 section states
  G.711 keeps 300–3,400 Hz only and "identity must survive in
  300 Hz–3.4 kHz — test SIM and listener identity *through* μ-law,
  not just on 24 kHz WAV"; PerTh-through-μ-law explicitly
  UNVERIFIED (`perth-unverified` kept).
- **D7 citations:** `docs/BENCHMARK.md` corrected — TTSDS2 over
  11,000 ratings (not ~11,800), ρ −0.11 to −0.45 is the expected
  sign for an error metric; long-form drift Qwen3-TTS 0.780 → 0.560
  over 0–210 s (Lim et al., Oct 2026), "~0.80 → ~0.52" labelled an
  approximate model-specific illustration.
- **500M blind-test prep:** new `docs/BENCHMARK-500M-BLIND-TEST.md`
  — Turbo vs full 500M vs ElevenLabs v4 Turbo, same script/reference,
  blind protocol, scoring sheet, Gate 1 criteria. Prep only: 500M
  synthesis NOT run here (needs GPU; Turbo ignores exaggeration/CFG,
  full 500M honours them — the reason for the test).

Verification (this VM, 2026-10-31): `pytest -q` **124 passed,
1 skipped** (was 105; +19 acoustic-profile tests). `ruff check` +
`ruff format --check` pass, `mypy api` clean (15 files),
`npm run typecheck` + `npm run build` pass (12 routes).
Acoustic profile re-run by the coordinator on the Phase A samples
(librosa pyin): api-en-us-his-voice.wav — mean F0 255.4 Hz, F0 SD
1.97 st, jitter 1.07%, shimmer 36.7%, HNR 10.39 dB, H1–H2 3.81 dB,
articulation 4.4 syll/s, 1 pause (3.27%, 0% breath). Compare mode
(ref en-us vs API en-us) fires `f0_flat` (clone SD 1.97 vs ref
4.62 st) — INVALID as a D5 result (different texts); it only
exercises the code path. Shimmer 36.7% is far above clinical
local-shimmer bands: treat it as a relative signal until the
estimator is cross-checked against Parselmouth/Praat.
