# Engines — install many, use one at a time

Owner's rule (7 Dec 2026): *"We can install multiple engines but use one at a
time."* This page says what that means in XploClone, how to install and choose
an engine, and what was measured.

## The rules

- **One job, one engine.** A generation runs on exactly one engine from start
  to end.
- **The choice is explicit.**
  1. The engine you pick for that job: Generate page → **Engine**, or the API
     field `engine` on `POST /v1/tts`.
  2. Otherwise the language's default from `.env`: `XPLOCLONE_ENGINE_EN`
     (empty = Chatterbox) and `XPLOCLONE_ENGINE_UR` (empty = OmniVoice).
- **No silent fallback.** These are a `400` with the reason:
  - an unknown engine,
  - an engine that does not speak the voice's language,
  - an engine that is not installed.

  An engine that fails is a `503` with its reason. The API never switches to
  another engine on its own. The Generate page offers **Try with …** buttons
  instead, and only you press them.
- **One at a time.** English engines share one synthesis slot, Urdu has its own
  slot, so a second job waits in the queue. This is what makes the queue
  position and the Cancel button truthful.
- **The cache knows the engine.** Its key contains the engine id and its pinned
  revision, so audio made by one engine (or by older weights) is never served
  for another.

## What is available

| Engine | Language | Where it runs | Licence (weights) | Watermark | Installed with |
|---|---|---|---|---|---|
| `chatterbox-nano` | English | API process, CPU | MIT | `perth-preserved` | always (CPU mode) |
| `chatterbox-turbo` | English | API process, GPU | MIT | `perth-unverified` | always (GPU mode) |
| `omnivoice` | Urdu | `urdu` container | **CC-BY-NC-4.0** (non-commercial) | `perth-preserved` | `--urdu` |
| `qwen3-tts-1.7b` | English | `qwen` container | Apache-2.0 | `perth-preserved` | `--engines qwen3-tts` |

Notes on the table:
- Only one Chatterbox variant runs per server: Nano on CPU, Turbo on GPU.
- The watermark column is what was **measured** on each engine's marked output
  (`scripts/benchmark/watermark_survival.py`; numbers in `docs/BUILD-LOG.md`).
  OmniVoice and Qwen add no watermark themselves; the API applies PerTh to
  their audio.
- `GET /v1/engines` (and the Health page) lists every engine with:
  - whether it is installed here,
  - its current state,
  - licence and watermark,
  - the measured cost.

  It never loads an engine.
- The Voices page shows which engine can speak which voice.

### Qwen3-TTS (optional second English engine)

- **Model:** `Qwen/Qwen3-TTS-12Hz-1.7B-Base`, pinned at `fd4b254`. Apache-2.0,
  not gated.
- **Package:** `qwen-tts` 0.1.1, in its own image (`Dockerfile.qwen`), because
  it pins `transformers` 4.57.3.
- **Lazy loading:** nothing loads at startup.
  - The first Qwen job downloads 4.3 GB once, then loads (31 s measured).
    The job shows **loading** meanwhile; the load is not counted as
    sentence time.
  - Load is refused, with `not_enough_memory` and the reason, when less than
    `XPLOCLONE_QWEN_MIN_FREE_GB` (default 8) is free. That happens, for
    example, while the Urdu engine holds its memory on a 12 GB host.
  - It unloads after `XPLOCLONE_QWEN_IDLE_UNLOAD_S` (default 600 s) without
    jobs, or on Health → Qwen3-TTS → **Free its memory now**. The memory
    really goes back to the system: measured 9.3 GB in use while loaded,
    0.5 GB after unloading.
  - The free-memory check does not count page cache the kernel can drop
    (e.g. the weights just read).
- **Cloning:** speaker embedding only (`x_vector_only_mode`). English voices
  keep no transcript of their recording, and Qwen's in-context mode needs the
  exact words.
- **Presets:** style presets and sampling knobs are Chatterbox settings. With
  Qwen they are refused with `400 preset_not_supported`; the Generate page does
  not send them.
- **Cancel and progress:**
  - Cancel works inside the model, as for Urdu.
  - Progress is an **estimate** shown as "decoding (estimate)": Qwen does not
    know the audio length in advance, so it is capped at 95 % until done.

## Install, switch, remove

```bash
bash install.sh --engines qwen3-tts           # add Qwen3-TTS (keeps everything else)
bash install.sh --engines qwen3-tts,urdu      # add both optional engines
bash install.sh --engine-en qwen3-tts-1.7b    # make it the English default
bash install.sh --engine-en default           # back to Chatterbox as default
bash install.sh --no-qwen                     # remove the Qwen container again
```

Windows: `.\install.ps1 -Engines qwen3-tts`, `-EngineEn qwen3-tts-1.7b`,
`-NoQwen`.

The installer writes these to `.env`:
- `COMPOSE_PROFILES`, one profile per optional engine: `urdu`, `qwen`.
- `XPLOCLONE_QWEN_URL`.
- A random `XPLOCLONE_QWEN_TOKEN` (the shared secret between the API and the
  Qwen container).

The Qwen container has no published port (8002 is internal).

## Compare two engines

On the Generate page:
1. Pick the voice.
2. Tick **Compare two engines** and choose the second engine.
3. Press **Generate with both, one after the other**.

The same text runs on your chosen (or default) engine, then on the second.
Each result is a normal, watermarked generation saved in the Library, shown
side by side.

From the command line:

```bash
python scripts/benchmark/compare_engines.py --api http://127.0.0.1:8000 \
  --key "$XPLOCLONE_API_KEY" --voice mubashir-en-us \
  --engines chatterbox-nano,qwen3-tts-1.7b --out outputs/compare
```

It writes one WAV per engine and a JSON file with timings. It ranks nothing:
listen, or run the blind test (`docs/BENCHMARK-500M-BLIND-TEST.md`).

## What was measured (sandbox, 2026-12-14)

Host: 2 CPUs, AVX2 off (`ATEN_CPU_CAPABILITY=default`), to resemble the owner's
VM. Reference: a synthetic flite voice, never a real person.

| | Chatterbox Nano | OmniVoice (Urdu) | Qwen3-TTS 1.7B |
|---|---|---|---|
| Example | 3.7 s audio in 8.1 s (2 threads, **AVX2 on**) | 1.9 s audio in 150 s | 3.0 s audio in 38.7 s |
| Real-time factor | 2.2 | 78 | 13 |
| RAM | ~1.5 GB | 5.9 GB peak | 8.0 GB loaded, 9.1 GB peak |
| First load | (startup) | 42 s | 31 s, on the first job |
| Cancel → CPU idle | — | 0.23 s, CPU 200 % → 0.3 % in 1 s | 5 ms, idle in 1 s |
| PerTh after 16 kHz / 8 kHz μ-law / MP3 64k | 1.0 (3 Dec) | 1.0 (3 Dec) | 1.0 (unmarked control 0.0) |
| ECAPA similarity to the synthetic reference | 0.58 | — | 0.58 |

How to read these numbers:
- **Similarity:** on a robotic flite reference it only shows that cloning took
  effect. It does not say which engine sounds more like a real person. Only
  the blind listening test decides that.
- **Qwen speed:** one example. Qwen is about 6× slower than Nano on this host
  and needs ~6 GB more RAM, so on the owner's 2-vCPU, 11.7 GB VM it is an
  occasional "second opinion" engine, not a daily one.
