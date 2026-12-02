# Urdu engine (experimental)

Urdu uses **OmniVoice** (k2-fsa, 0.6B parameters, 600+ languages including
Urdu). It runs in its own optional container next to the English API. The
English voices are unaffected, and `mubashir-ur` is never served by an
English model: if the Urdu engine is off, loading or broken, Urdu requests
fail with a clear 503.

## Turn it on

```bash
cd /var/www/xploclone && git pull
bash install.sh --lan --urdu
```

The first start downloads about 2.5 GB of model weights (once; they are kept
in a Docker volume). Then, in the web UI:

1. **Voices → Urdu card.** Upload a 5–20 s clip of **your own** clear speech.
   It can be English: the engine copies the voice across languages.
2. **Type the exact words** you say in that clip, in its language. The
   engine needs the transcript; without it, it would load another 1.6 GB
   speech-recognition model.
3. **Generate →** pick "Urdu (experimental)", then type or paste Urdu text.

Turn it off again with `bash install.sh --no-urdu`.

## What was measured (2 Dec 2026)

Measured on a CPU with 4 cores and AVX2, using a **synthetic** English
reference voice (no real person's voice was used).

| Check | Result |
|---|---|
| Intelligibility (Whisper medium, Urdu) | character error rate **0.02–0.03** |
| Speaker similarity (ECAPA-TDNN, project metric) | **0.72–0.73** (no-reference control: 0.13; October spike: 0.06–0.16; target: 0.80) |
| Speed, 16 decoding steps (default) | 6.3 s of audio in 61 s, **RTF 9.7** |
| Speed, 32 steps | RTF 18; same quality within noise |
| Peak RAM | **4.2 GB** |

**The reference clip's length sets the speed more than the text does.**
The engine re-reads the whole clip at every decoding step:

| Reference clip | 1.9 s sentence | 3.6 s sentence | Similarity | Whisper transcript |
|---|---|---|---|---|
| 14 s | 53 s | 48 s | 0.76 | correct |
| 4 s | 17 s | 22 s | 0.55 | correct (identical) |

A shorter clip is 2.5–3× faster but sounds less like you. Around 8–12 s is
a sensible start (not measured). Replace the clip any time on the Voices
page.

### Reproduce (added 2026-12-03)

`scripts/benchmark/urdu_measure.py` fixes the inputs of the speed table
above: the same two sentences (`السلام علیکم۔` and
`آج موسم بہت اچھا ہے اور ہم سب خوش ہیں۔`), 16 decoding steps, the pinned
weights, fp32 on CPU. It runs inside the Urdu image (command in the
script) and writes `urdu-measure.json` plus the WAVs. The 14 s reference
was a flite voice made with the API image's ffmpeg
(`-f lavfi -i "flite=text='This is a synthetic test voice for the XploClone
installer. It belongs to no real person. The quick brown fox jumps over the
lazy dog, and the upload page checks that cloning works on a computer
without a graphics card.'"`, 24 kHz mono); the 4 s one used
`'This is a short synthetic test voice. It belongs to no one.'`.

Re-run with the script on 2026-12-03 (same 4-core sandbox, 14 s reference,
4 threads, the Urdu service idle in the background):

| | Sentence 1 | Sentence 2 |
|---|---|---|
| Audio / generation time | 1.5 s in 41.5 s | 3.4 s in 45.1 s |
| Similarity (`similarity.py`, 16 kHz) | 0.62 | 0.76 |
| Peak RAM of the measuring process | 5.5 GB (the method behind the 4.2 GB above was not recorded; do not compare the two) | |

Generation is not seeded, so times and similarity move between runs
(the first run measured 53 s / 48 s). Compare like with like: same CPU,
same reference, several `--repeats`. Similarity is a speaker check only.

Streaming (WebSocket) sends the first sentence on its own. Measured with a
three-sentence Urdu text and the 14 s clip: first audio after 43 s, whole
reply after 96 s.

On the owner's VM (2 vCPUs, no AVX2) Urdu will be several times slower than
this. That speed has not been measured. More vCPUs, plus AVX2 (ESXi EVC
setting), help the most.

**Not done yet: the blind test with your real voice.** Similarity against
your own recording, judged by you and at least two native listeners, is still
the gate in `docs/BENCHMARK.md`. Until then Urdu is labelled experimental.

## Text handling

- Numbers, money (Rs/PKR), percentages, times and decimals are spelled out in
  Urdu words (South Asian system: سو, ہزار, لاکھ, کروڑ, ارب). The engine
  misreads bare digits; measured: "123" was heard as "53".
- Sentences split on `۔` and `؟`; `،` and `؛` are clause breaks.
- Emotion tags such as `[laugh]` are removed for Urdu.
- Style presets apply to English only.

## Limits

- **Slow on CPU.** One Urdu request holds the single synthesis slot, so
  English requests made at the same time get "busy, retry".
- **Memory.** It needs about 4.5 GB more RAM; with 8 GB in total it is tight.
- **Licence.** The weights are **CC-BY-NC (non-commercial)**. That is fine for
  this private project, but not for any commercial or public use. See
  `docs/MODEL-LICENSES.md`.
