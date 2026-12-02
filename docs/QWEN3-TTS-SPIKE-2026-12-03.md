# Qwen3-TTS 1.7B Base — CPU spike (audit P1-6, 2026-12-03)

Status: **spike only — the engine was NOT changed.** Switching engines is
the owner's decision (options at the end).

## What was checked, this session

| Item | Result | Source (checked 2026-12-03) |
|---|---|---|
| Weights licence | **Apache-2.0** | HF model card front matter + `license:apache-2.0` tag, `Qwen/Qwen3-TTS-12Hz-1.7B-Base` at commit `fd4b254389122332181a7c3db7f27e918eec64e3` (same for 0.6B at `5d83992…`) |
| Code licence | **Apache-2.0** | PyPI `qwen-tts` 0.1.1 metadata |
| Languages | zh, en, ja, ko, de, fr, ru, pt, es, it — **no Urdu** | model card language table |
| Gated? | no | HF API |
| Weights size | 3.86 GB model + 0.68 GB speech tokenizer | HF API, same commit |

Code Apache ≠ weights Apache was checked separately: both are Apache-2.0,
so a commercial product is allowed by the licence (NOTICE + licence text
required). It cannot replace the Urdu engine: Urdu is not a listed language.

## CPU run (sandbox, 4 cores, 15 GB RAM, torch 2.15.0+cpu, fp32, 4 threads)

Same reference clip and the same sentence (benchmark script 01, "Thanks for
calling, I will be with you in just a moment.") for Qwen and for the
shipped Chatterbox Nano (through the real API). The reference is a
**synthetic test voice** (not the owner, not the AUD files), so the SIM
numbers say nothing about how well either model clones the owner — they
only show the pipeline works and the models are in the same range.
n = 2 per model: an indication, not a measurement to rank models on.

| | Qwen3-TTS 1.7B Base | Chatterbox Nano (shipped) |
|---|---|---|
| Model load | 5.4 s (after an 11 s download) | already loaded in the API |
| Generation, run/take 1 | 35.2 s for 6.0 s audio (RTF 5.9, incl. warm-up) | 3.9 s request for 2.4 s audio |
| Generation, run/take 2 | 26.0 s for 3.9 s audio (RTF 6.6) | 3.8 s request for 2.8 s audio |
| Peak RAM (process) | **10.2 GB** | ~2-3 GB API container (earlier rounds) |
| SIM vs reference (ECAPA-TDNN, `similarity.py`) | 0.70 / 0.66 | 0.62 / 0.54 |
| Whisper transcript (floor check only) | run 1 correct; **run 2 began with "graphics card."** — the last words of the reference transcript leaked into the output | both correct |

Notes:
- Qwen's best clone mode needs an exact transcript of the reference
  (`ref_text`). The transcript here came from Whisper medium and had an
  error in it; the leak above is the in-context-cloning failure mode
  (the model continues the reference text). It needs an exact typed
  transcript and a guard (e.g. ASR check, retake) before production use.
- No watermark: Qwen output is not watermarked. XploClone would apply
  PerTh to it (`api.engine.mark_pcm16`, as for Urdu) and measure survival
  with `scripts/benchmark/watermark_survival.py` first.
- Not measured: GPU latency (the production target, p95 TTFA < 200 ms),
  bf16/int8 on CPU (would cut the 10 GB), the 0.6B model, long-form drift,
  any listener test. SIM never ranks naturalness; WER was not used at all.

## Owner decision (not taken)

1. **Keep Chatterbox; test Qwen only in the blind test (recommended).**
   Add Qwen3-TTS 1.7B as version D in `docs/BENCHMARK-500M-BLIND-TEST.md`
   on the GPU host; switch only if it wins on blind naturalness with the
   accent arm passing. Cost: one more column on test day.
2. **Add Qwen as an optional second English engine now.** Real work (new
   engine adapter, transcript requirement in the upload flow, PerTh,
   10 GB RAM on CPU) before any evidence it sounds better for the owner.
3. **Switch the English engine to Qwen.** Not supported by this spike: on
   CPU it is ~7x slower than Nano per request here and needs ~10 GB RAM;
   quality for the owner's voice is unmeasured.

Reproduce: `pip install qwen-tts==0.1.1` (Python 3.12, CPU torch), then
`Qwen3TTSModel.from_pretrained(snapshot_download("Qwen/Qwen3-TTS-12Hz-1.7B-Base",
revision="fd4b254389122332181a7c3db7f27e918eec64e3"), device_map="cpu",
dtype=torch.float32)` and `generate_voice_clone(text, language="English",
ref_audio, ref_text)`.
