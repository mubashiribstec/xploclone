# API Reference — XploClone (v0.1.0)

Updated 2026-12-23. Base URL (local): `http://127.0.0.1:8000`. The browser
never calls this directly — the Next.js web UI proxies through its own
`/api/*` routes server-side. Direct browser calls are not supported (no CORS
middleware; `TrustedHostMiddleware` allows only localhost / 127.0.0.1 / api /
web by default). Engine containers (Urdu :8001, Qwen :8002) are internal and
not published.

**Auth.** Every `/v1/*` call needs `Authorization: Bearer <API key>` (the
server stores only its SHA-256, `XPLOCLONE_API_KEY_HASH`). Wrong / missing key
→ 401; no key hash and dev mode off → 503 `auth_not_configured`.

**Who is calling.** The web UI adds the logged-in person:
`X-XploClone-User: <name>` and `X-XploClone-Role: admin|member`. A call
without them is an integration using the owner's key and acts as the admin.
Rules (`api/access.py`): only a voice's **owner** may use it (generate,
record, upload, export, hear its library) — the admin cannot use a member's
voice either; the admin may list and delete everyone's voices.

**Limits.** 5,000 chars per request, 60 req/min per key, one synthesis at a
time per language (English and Urdu have separate slots; Qwen shares the
English slot), FIFO queue max 10. Time limits are in `api/config.py` (queue
wait 15 min on CPU / 30 s on GPU; a sentence may take max(300 s, 15 s per
character) on CPU until this host's speed is measured, then 4× the measured
rate; a whole job 30 min CPU / 5 min GPU).

## Contents

- Health & metrics: `GET /health`, `GET /metrics`
- Speech: `POST /v1/tts`, jobs (`/v1/jobs…`), engines (`/v1/engines…`)
- Voices: list / create / delete, recordings (clips + selection), Record-page
  prompts and takes
- Studio projects, pronunciation, text preview
- Library, users, logs, web proxy routes

## GET /health — public

Liveness + readiness **per language**. Always answers `status: ok` while the
process runs (also during a synthesis). Never loads an engine.

```json
{
  "status": "ok", "ready": true, "version": "0.1.0",
  "device": "cpu", "engine": "nano",
  "engines": {"en": "loaded", "ur": "loaded"},
  "voices": {"mubashir-en-us": "loaded", "mubashir-en-gb": "unavailable", "mubashir-ur": "loaded"},
  "readiness": {"en": {"ready": true, "reason": "English engine loaded"},
                "ur": {"ready": false, "reason": "Last Urdu generation failed: ..."}},
  "engine_details": {"en": {"engine": "chatterbox-nano", "revision": "71ccd1d…", "loaded_in_s": 12.3},
                     "ur": {"workers": 1, "started_at": "…", "loaded_in_s": 42.5, "num_step": 16,
                            "revision_loaded": "3fc979d…", "current_job": null, "rss_gb": 1.1}},
  "synthesis": {"english": {"busy": false, "running": null, "running_s": 0, "waiting": 0},
                "urdu": {"busy": true, "running": "mubashir-ur (80 chars)", "running_s": 79.4, "waiting": 0}},
  "speed_s_per_char": {"omnivoice": 11.6},
  "chatterbox_revision": "749d1c1…", "chatterbox_revision_resolved": null
}
```

`readiness.<lang>.ready` is true only when that language's engine is loaded,
reachable and its last generation did not fail; `reason` says why not.
`speed_s_per_char` is this server's measured speed (drives ETA and timeouts).

## GET /metrics — public

Prometheus text: `xploclone_requests_total{voice_id,status}`,
`xploclone_chars_total`, `xploclone_latency_ms_p50/p95`,
`xploclone_errors_total{voice_id,code}`,
`xploclone_audio_cache_hits/misses`, `uptime_seconds`. Counters reset on
restart. No secrets, no text, no audio.

## POST /v1/tts

```bash
curl -X POST localhost:8000/v1/tts \
  -H "Authorization: Bearer $XPLOCLONE_API_KEY" \
  -H "Content-Type: application/json" \
  -d '{"voice_id":"mubashir-en-gb","text":"Hello, thank you for calling.","format":"wav"}' \
  --output out.wav
```

| Field | Type | Notes |
|---|---|---|
| `voice_id` | string, required | a voice from `GET /v1/voices` that you own |
| `text` | string, required | 1–5,000 chars (empty after normalisation → 400) |
| `format` | `wav` (default) \| `mp3` \| `pcm16` | `mp3` is 128 kbit/s; `pcm16` streams sentence by sentence |
| `speed` | 0.8–1.3, default 1 | faster or slower without changing the pitch; works with every engine |
| `engine` | string, optional | engine for this job (`GET /v1/engines`); omitted = the language default (`XPLOCLONE_ENGINE_EN` / `_UR`). Never switched silently — see `docs/ENGINES.md` |
| `job_id` | string, optional | 8–64 hex/dash, chosen by the client. Makes this a **watched job**: poll `GET /v1/jobs/{id}`, cancel with `POST /v1/jobs/{id}/cancel`; it survives the client's reload (fetch the audio from `/v1/jobs/{id}/audio`) and is stopped when nobody polls it for 60 s and no request waits on it |
| `take` | int 1–10, default 1 | take N is a new generation (the engines sample), not a cache hit of take 1 |
| `preset` / `style` | string | `default` \| `natural` \| `warm` \| `firm` — Chatterbox only |
| `exaggeration`, `cfg_weight` | 0.0–1.0 | accepted + logged, **ignored by Turbo/Nano** (see below) |
| `temperature` 0.1–1.5, `top_p` 0.05–1.0, `repetition_penalty` 1.0–2.0 | number | override the preset (Chatterbox honours them) |

Without `job_id` the call is a plain API call: if the client disconnects, the
job is stopped (inside the model) and counted as `499 client_disconnected`.

**Response headers:** `X-XploClone-Voice`, `X-XploClone-Engine` (the engine
that made this audio), `X-XploClone-Chars`, `X-XploClone-Latency-Ms`,
`X-Watermark` (what is true about the marking of this engine's output:
`perth-preserved` = applied and survival measured, `perth-unverified` =
applied, survival not measured, `none`), `X-Cache` (`hit`/`miss`; the key
includes voice, text, format, prosody, take, engine and its pinned revision),
`X-Take`, `X-Job-Id`, `X-Library-Id` (when saved to the library),
`X-XploClone-Preset`, `X-XploClone-Speed`, `X-Prosody-Exaggeration-Effective`,
`X-Prosody-Cfg-Effective`, `X-Request-Id`.

### Prosody presets — what they actually do (read this first)

| Preset | exaggeration | CFG | temperature | top_p | rep. penalty |
|---|---|---|---|---|---|
| `default` | 0.5 | 0.5 | 0.8 | 0.95 | 1.2 |
| `natural` *(recommended)* | 0.7 | 0.3 | 0.9 | 0.95 | 1.2 |
| `warm` | 0.6 | 0.4 | 0.85 | 0.95 | 1.2 |
| `firm` | 0.4 | 0.6 | 0.75 | 0.90 | 1.3 |

**Verified limitation (chatterbox source, 2026-10-30/31):**
`ChatterboxTurboTTS.generate()` accepts `exaggeration` and
`cfg_weight` but IGNORES them — it warns so itself, Turbo sets
`emotion_adv = False` (the exaggeration tensor is dead), and
`inference_turbo` hardcodes `cfg_weight=0.0`. The full ChatterboxTTS
(500M) honours both; it is a Phase 2 candidate, not in this build.
So on Turbo the presets' audible effect comes from
`temperature` / `top_p` / `repetition_penalty` (more sampling
variation = less flat, metronomic delivery). The API still accepts
and logs `exaggeration` / `cfg_weight` and passes them to
`generate()` (future-proof if the engine changes), and every
response says so honestly in its headers — never claim a preset
changed exaggeration or CFG on Turbo.

Tuning procedure: start from `natural`; listen to the SAME script;
change ONE knob at a time (e.g. temperature 0.9 → 1.0 if still flat,
0.9 → 0.85 if unstable); re-listen. Never change two knobs at once.

### Tag policy (vocalisation tags)

File generation (`POST /v1/tts`) only. Whitelisted tags are kept:
`[laugh]`, `[sigh]`, `[chuckle]`, `[gasp]`, `[cough]`. Every other
`[tag]` (except pauses, below) is stripped before synthesis — `[scream]` or an invented
tag never reaches the model. The live-call path (Phase 3) strips
ALL tags, whitelisted or not.

### Pauses

`[pause]` is 0.6 s of silence. `[pause 2s]`, `[pause 1.5s]` and
`[pause 800ms]` set the length (10 s at most). Every engine, both languages.

### Text pipeline (order matters)

0. The caller's pronunciation list, pauses, then:

1. Tag policy (raw text) → 2. normalisation (numbers, dates,
postcodes) → 3. `humanize_text`: line breaks become sentence breaks,
long sentences (> 180 chars) split at a comma into two short
sentences — one idea per sentence. Punctuation pauses are preserved
as different pauses (comma < full stop < em-dash < line break),
never flattened to commas. No fake breath sounds, no added words.

Response: `200` with `audio/wav` (24 kHz, 16-bit, mono) or
`audio/L16; rate=24000` for pcm16. Headers:
`X-XploClone-Voice`, `X-XploClone-Chars`, `X-XploClone-Latency-Ms`
(whole-file responses only), `X-Watermark` (per engine: `perth-preserved` for Nano and Urdu —
measured through 8 kHz μ-law and MP3 on 2026-12-03 — `perth-unverified`
for Turbo until the GPU test is run, `none` if the marker is unavailable),
`X-Cache: hit|miss`, `X-XploClone-Preset`, and the honest effective
flags `X-Prosody-Exaggeration-Effective: false` /
`X-Prosody-CFG-Effective: false` (Turbo), and for pcm16
streaming `X-Streaming: per-sentence`.

The audio cache key includes the prosody (preset + knobs): the same
text in `natural` vs `firm` is different audio and never shares a
cache entry.

Per-sentence streaming (pcm16 only, on by default via
`XPLOCLONE_STREAM_PER_SENTENCE=1`): the first chunk is sent after
the first sentence is synthesised, not after the last one. WAV is
always whole-file (its header needs the total size up front).
Set `XPLOCLONE_STREAM_PER_SENTENCE=0` to disable streaming.

Identical requests are cached in memory (TTL 3600 s, max 32 entries,
configurable via `XPLOCLONE_AUDIO_CACHE_TTL_S` /
`XPLOCLONE_AUDIO_CACHE_MAX_ENTRIES`; 0 disables). A cache hit skips
synthesis entirely and returns `X-Cache: hit`.

### Errors (all JSON: `{"detail": {"code": ..., "message": ...}}`)

| Status | Code | Meaning |
|---|---|---|
| 400 | `unknown_voice` | no such voice_id |
| 400 | `text_too_long` | text > 5,000 chars |
| 400 | `empty_text` | text empty after normalisation |
| 400 | `unsupported_format` | format is not wav/pcm16 |
| 400 | `invalid_preset` | unknown preset, preset/style conflict, or out-of-range knob (bypassing Pydantic) |
| 400 | `unknown_engine` / `engine_language` / `engine_not_installed` | the `engine` field names no engine, one that does not speak this voice's language, or one not installed here — never replaced by another |
| 400 | `preset_not_supported` | style presets / knobs sent with a non-Chatterbox engine |
| 400 | `bad_job_id` | `job_id` is not 8–64 hex / dash characters |
| 403 | `not_your_voice` / `needs_consent` | only a voice's owner may use it; a new voice is unusable until its consent statement is recorded |
| 409 | `cancelled` | the job was cancelled (by you, or because nobody watched it any more) |
| 409 | `job_running` | a job with this `job_id` is already running |
| 499 | `client_disconnected` | (metrics only) a plain API call whose client left; its job was stopped |
| 504 | `sentence_timeout` / `job_timeout` | a sentence or the whole job exceeded its time limit; stopped inside the model |
| 422 | — | out-of-range prosody knob (`exaggeration`/`cfg_weight` 0–1, `temperature` 0.1–1.5, `top_p` 0.05–1, `repetition_penalty` 1–2) |
| 401 | — | missing / invalid API key |
| 429 | `rate_limited` | 60 req/min per key (Retry-After header) |
| 503 | `engine_unavailable` | Urdu engine not installed / still loading / no Urdu recording, or English engine/reference missing |
| 503 | `engine_busy` | queue full / timed out (Retry-After: 5) |
| 503 | `auth_not_configured` | no key hash set and dev mode off |
| 503 | `synthesis_failed` | unexpected synthesis error (generic message only) |

**Mid-stream failures (pcm16 streaming, audit P1-8, 2026-12-03).** The
`200` and headers are sent before the first sentence, so a failure on a
later sentence cannot change the status. Instead the server **aborts the
chunked transfer**: the connection closes without the final zero-length
chunk. Every HTTP client reports this as an error — e.g. httpx raises
`RemoteProtocolError` ("incomplete chunked read"), `curl` exits with code
18, browser `fetch` rejects while reading the body. Callers must:

- treat any stream that does not end cleanly as a failure, never as
  shorter audio;
- not play or store the partial audio as a finished result;
- retry the request (a truncated stream is never cached, so the retry is
  a fresh synthesis).

The failure is recorded server-side as a `503` with code
`synthesis_failed` / `engine_unavailable` in `/metrics`. Tested on a real
uvicorn server in `tests/test_streaming_cpu.py`.

## Jobs — progress, cancel, resume

Every generation is a job. Only its owner (or the admin) can see or cancel it.

| Call | What it does |
|---|---|
| `GET /v1/jobs` | your running jobs (a reloaded page resumes the first) |
| `GET /v1/jobs/{id}` | stage (`queued`, `loading`, `generating`, `encoding`, `done`, `error`, `cancelled`), `percent` (finished parts + the engine's own decoding progress; 100 only when done), `sentence` / `sentences`, `inner.fraction` + `inner.detail` (`decoding`, `decoding (estimate)` for Qwen), `eta_s` (null = `estimating`, from this server's measured speed), `queue.position` / `queue.holder`, `sentence_timeout_s`, `error`, `cancel_reason`. Polling keeps a watched job alive |
| `POST /v1/jobs/{id}/cancel` (alias `POST /v1/tts/{id}/cancel`) | stop it: while queued, between sentences, and **inside the running model call** (also inside the Urdu / Qwen service). Frees the slot; nothing is restarted or killed. The waiting request gets `409 cancelled` |
| `GET /v1/jobs/{id}/audio` | the finished audio of a watched job (headers `X-Job-Id`, `X-XploClone-Engine`, `X-Library-Id`) |

## Engines

| Call | What it does |
|---|---|
| `GET /v1/engines` | every engine this build knows: `engine_id`, `languages`, licences, `commercial_use`, pinned `revision`, `watermark`, `installed` + `installed_detail`, `state` (`loaded`, `not_loaded` = loads on first use, `loading`, `failed`, `unreachable`, `not_installed`), `default_for`, `measured` (host, rtf, ram_gb, load_s, note). Never loads anything |
| `POST /v1/engines/urdu/restart` | admin: cancels Urdu jobs, the Urdu service exits and Docker starts the same container again (no Docker socket, no kill) |
| `POST /v1/engines/qwen/unload` | admin: free the Qwen3-TTS memory now; the next Qwen job loads it again |

## Voices

| Call | What it does |
|---|---|
| `GET /v1/voices` | without a key: the built-in voices (public). With it: your own voices with `status` (`loaded`, `unavailable`, `needs_consent`) and `reason` (`no_recording`, `no_transcript`, `engine_not_installed`, `engine_loading`, …); admin `?all=1` lists everyone's voices (friends' voices are listed, not hidden — listing is not using) |
| `POST /v1/voices` `{"person", "variant": "en-us"\|"en-gb"\|"ur"}` | a new voice for the caller (max 6 per person, 40 in total); unusable until its consent statement is recorded on the Record page |
| `DELETE /v1/voices/{id}` | delete a voice and everything recorded or generated with it (owner, or admin for members' voices) |
| `PUT /v1/voices/{id}/reference` | upload a recording (raw body, any format ffmpeg reads). Headers: `X-Own-Voice-Confirmed: true` (required), `X-Upload-Filename` (optional; `AUD-20261023*` files are refused), `X-Reference-Transcript` (URL-encoded; **required for Urdu**: exactly what is said). It is added to the voice's recordings; the first one becomes active, a later cleaner one is only **suggested** |
| `GET /v1/voices/{id}/clips` | recordings with scores, `selection` (`mode`, `active`, `suggested`, `previous_active`) |
| `DELETE /v1/voices/{id}/clips/{clip}` | remove a recording (if it was active, the best remaining one becomes active) |
| `POST /v1/voices/{id}/selection` `{"mode": "auto"\|"pinned"\|"accept", "clip_id"?}` | `auto` keeps the active clip and suggests a cleaner one; `pinned` always uses `clip_id`; `accept` switches to the suggested (or given) clip — the owner's explicit approval of a voice change. Every change is logged |
| `GET /v1/voices/{id}/clips/{clip}/audio` | listen to a recording (`clip` = `active` for the reference in use) |
| `GET /v1/voices/{id}/prompts` | Record page: what to read, in order (consent statement first), each with its take |
| `PUT /v1/voices/{id}/takes/{prompt}` | save the take for one prompt (raw body; `X-Own-Voice-Confirmed: true`) |
| `GET` / `DELETE /v1/voices/{id}/takes/{prompt}` (`…/audio` to listen) | hear or remove a take |
| `POST /v1/voices/{id}/takes/use-as-reference` | join the cleanest takes into one recording and make it the active reference |
| `GET /v1/voices/{id}/takes/export` | every take + `metadata.csv` as a zip (a fine-tuning set) |

### Your voice from a call recording (`docs/DIARISATION.md`)

| Call | What it does |
|---|---|
| `POST /v1/voices/{id}/call` | raw body: a recorded call (mono, or stereo with one person per side; ≤ 200 MB, ≤ 60 min). Required headers: `X-Own-Voice-Confirmed: true`, `X-Other-Party-Consent: true`; `X-Upload-Filename` is checked (`AUD-20261023*` refused). The voice needs an existing recording (`409 needs_reference`). Returns `call_s`, `channel`, `speech_s`, `yours_s`, `candidates` (id, duration_s, from_s, to_s, similarity), `notes`. Uses the English synthesis slot (`503 engine_busy` while it is taken). The call and the other person's speech are never stored |
| `GET /v1/voices/{id}/call-candidates` | candidates not yet added |
| `GET /v1/voices/{id}/call-candidates/{cid}/audio` | listen first |
| `POST /v1/voices/{id}/call-candidates/{cid}/accept` `{"transcript"?}` | add it as a normal recording (Urdu: `transcript` required); the voice changes only if you accept it as usual |
| `DELETE /v1/voices/{id}/call-candidates/{cid}` | discard it |

## Studio, pronunciation, text preview (2026-12-23)

A project is a long script kept as paragraphs (blocks). Each block keeps its
own copy of its audio. Only the owner of a project can open it. Limits are in
`api/projects.py`.

| Call | What it does |
|---|---|
| `GET /v1/projects`, `POST /v1/projects` `{"title", "voice_id", "text"?}` | list / create; empty lines in `text` separate the blocks |
| `GET` / `DELETE /v1/projects/{pid}` | read / delete (Library items stay) |
| `PATCH /v1/projects/{pid}` `{"title"?, "voice_id"?, "gap_ms"?, "blocks"?: [{"id"?, "text"}]}` | save; the list gives the order, a block without a known `id` is new. A block whose text or voice changed is `stale` |
| `POST /v1/projects/{pid}/blocks/{bid}/audio` `{"library_id"}` | use this generation for the block |
| `GET /v1/projects/{pid}/blocks/{bid}/audio` | listen to one block |
| `GET /v1/projects/{pid}/export?format=wav\|mp3\|srt` | the whole script, or its captions. `409 parts_missing` names the paragraphs that are missing or stale: never a file with a hole |
| `GET` / `PUT /v1/pronunciation` `{"en": [{"word", "say"}], "ur": […]}` | the caller's own list, used in all their generations |
| `POST /v1/text/preview` `{"voice_id", "text"}` | the exact words the engine will get, with the pauses; makes no audio |

## Library

| Call | What it does |
|---|---|
| `GET /v1/library?voice_id=&q=&rating=&limit=&offset=` | generated audio kept on the server, newest first — your own voices only; `bytes_used` counts only what you can see |
| `GET /v1/library/summary` | likes / dislikes per voice and preset |
| `GET /v1/library/{id}/audio` | the WAV, or `?format=mp3` |
| `PATCH /v1/library/{id}` `{"rating": -1\|0\|1}` | 👍 / 👎 |
| `DELETE /v1/library/{id}` | delete it |

Each item records voice, text, preset, take, engine, watermark and the
reference clip used. Limits: `XPLOCLONE_LIBRARY_MAX_MB` (1024) /
`_MAX_ITEMS` (1000), oldest first (unrated and disliked before liked).

## Users (friends' logins)

| Call | What it does |
|---|---|
| `POST /v1/auth/verify` `{"username", "password"}` | the web login checks a member's password (the admin's password is checked by the web UI itself) |
| `GET /v1/users`, `POST /v1/users` `{"username", "password"}` | admin: list / add members |
| `POST /v1/users/{name}/password` `{"password"}` | admin resets anyone's; a member changes their own |
| `DELETE /v1/users/{name}` | admin: remove a login AND its voices, recordings and generated audio |

## Logs (admin)

`GET /v1/logs?service=api|urdu|qwen|web&level=&job_id=&q=&limit=200&health=false`
returns the newest JSON log lines of one service (daily files, 7 days kept;
`/health` request lines hidden unless `health=true`). Lines never contain the
spoken text, passwords or keys. `GET /v1/logs/download?service=&day=YYYY-MM-DD`
returns one day's file.

## Web UI proxy routes (Next.js, login-gated)

The pages call `/api/*` on the web server, which forwards to the API with the
key and the logged-in person (session cookie; rate-limited per session).
Unauthenticated → 401 JSON for `/api/*`, 307 to `/login` for pages. Main
routes: `/api/auth/login|logout`, `/api/me`, `/api/tts` (forwards `job_id`
and `engine`), `/api/tts/stream` (same fields; passes the API's per-sentence
`pcm16` through unbuffered — a failure mid-stream breaks the browser's
stream, it never ends as a shorter "complete" answer), `/api/jobs`, `/api/jobs/{id}`, `/api/jobs/{id}/cancel`,
`/api/jobs/{id}/audio`, `/api/engines`, `/api/engines/qwen/unload`,
`/api/engines/urdu/restart`, `/api/voices…` (incl. `…/call` and `…/call-candidates…`), `/api/library…`, `/api/projects…`, `/api/pronunciation`, `/api/preview`, `/api/users…`,
`/api/logs`, `/api/logs/download`, `/api/health`. See `docs/USER-GUIDE.md`.

Uploads: `proxy.ts` buffers request bodies and cuts them at
`proxyClientMaxBodySize` (48 MB, above the 40 MB take limit). Call recordings
(up to 200 MB) skip it; that route checks the session itself.

## Where the code is

`api/main.py` only builds the app. Endpoints are in `api/routes/` (one file per
area), shared objects in `api/state.py`, access helpers in `api/common.py`.
