# Third-party licences (NOTICE)

XploClone's own code is MIT licensed — see `LICENSE` (Copyright (c) 2026
Mubashir Ali) — **except three files ported from VoiceStudio, which are
AGPL-3.0-only (below).** How the combined work is licensed is an OPEN
DECISION for the owner (audit P0-2, `docs/TELEPHONY-PORT-PHASE1.md`):
MIT and AGPL-3.0 cannot both cover the same conveyed work. This note is
not legal advice.

## Code copied INTO this repository

- **VoiceStudio** (`debpalash/VoiceStudio`) — **AGPL-3.0-only**
  (`pyproject.toml` `license = "AGPL-3.0-only"`, LICENSE = GNU AGPL v3;
  checked 2026-12-03). Ported, with changes, into:
  `api/telephony_audio.py` (from `backend/services/telephony/audio.py`),
  `api/telephony_stream.py` (from `backend/api/routers/tts_stream.py`),
  `api/telephony_session.py` (from `backend/services/telephony/session.py`).
  Each file states its origin and licence in its header. VoiceStudio also
  sells a separate commercial licence for its code (its README).

This project **uses** (at runtime, via `uv.lock` / `web/package-lock.json`)
the following third-party software, each under its own licence. The
software listed here is not redistributed as source by this repository;
consult each package's own licence file for its exact terms.

## Voice engine (the only model code this service loads)

- **Chatterbox Turbo** (`chatterbox-tts` git master 5de7a54, Hugging Face
  `ResembleAI/chatterbox-turbo`) — **MIT**, by Resemble AI. This is the
  English TTS engine for `mubashir-en-us` / `mubashir-en-gb`. It applies
  the PerTh watermark inside `generate()`; never strip it.
- **resemble-perth** (git `resemble-ai/Perth` @ `ff1c8ac`) — the PerTh
  watermark library. Chatterbox uses it for English; the API also uses it
  to mark Urdu output, which OmniVoice does not mark. MIT (LICENSE file
  at that commit, checked 2026-12-02). Survival measured on the CPU path
  only — see README "Watermark".

## Urdu engine (optional container, `install.sh --urdu`)

- **OmniVoice** (`k2-fsa/OmniVoice`, PyPI `omnivoice` 0.2.1) — code
  **Apache-2.0**; model weights **CC-BY-NC-4.0 (non-commercial)**; the
  bundled audio tokenizer is under the **Boson Higgs Audio 2 Community
  License**. Weights download at runtime into a Docker volume and are never
  stored in this repo. Non-commercial: private, personal use only — never in
  a product, client work or anything that earns money (see
  `docs/MODEL-LICENSES.md`).

## Runtime libraries (selected — full pins in `uv.lock`)

- **PyTorch / torchaudio** — BSD-style licence (see the PyTorch project).
- **transformers** 5.2.0, **diffusers** 0.29.0 — Apache License 2.0.
- **huggingface-hub** 1.33.0 — Apache License 2.0.
- **FastAPI, Pydantic, Uvicorn, soundfile, NumPy, httpx** — MIT / BSD
  licences as distributed on PyPI.
- **Next.js, React, Tailwind CSS, sharp, TypeScript** (web UI) — MIT /
  Apache-2.0 licences as distributed on npm; see `web/package-lock.json`.

## Explicitly NOT in this repository

No F5-TTS, XTTS v2, Voxtral, or Breeze TTS 2 weights or code are shipped
in the production image — those models are non-commercial and are
benchmark-only (PLAN-v2 §3.2 / §12.5). No voice recordings, embeddings,
or API keys are committed anywhere in this repo.
