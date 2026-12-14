# Model licences

Every model XploClone downloads, and what its licence allows. The machine-
readable source is `api/model_licenses.json`. `tests/test_model_licenses.py`
fails if the code can download a model that is not listed there, or if a
pinned revision drifts. Checked on 2 Dec 2026 against the Hugging Face model
cards and the upstream LICENSE files.

| Model | Used for | Code | Weights | Commercial use |
|---|---|---|---|---|
| `ResembleAI/chatterbox-turbo` @ `749d1c1` | English voices, GPU | MIT | MIT | Yes |
| `ResembleAI/chatterbox-nano` @ `71ccd1d` | English voices, CPU | MIT | MIT | Yes |
| `k2-fsa/OmniVoice` @ `3fc979d` | Urdu voice (optional `--urdu`) | Apache-2.0 | **CC-BY-NC-4.0**; audio tokenizer: Boson Higgs Audio 2 Community License | **No** |
| `Qwen/Qwen3-TTS-12Hz-1.7B-Base` @ `fd4b254` | English voices, optional second engine (`--engines qwen3-tts`), chosen per job | Apache-2.0 (`qwen-tts` 0.1.1) | Apache-2.0 (re-checked 2026-12-07, not gated) | Yes |

Libraries pulled from GitHub at pinned commits (LICENSE re-read at these
commits 2026-12-03; Turbo and Nano model cards re-read at their pinned
revisions the same day: `license: mit`): `resemble-ai/chatterbox`
(`5de7a54`, MIT) and `resemble-ai/Perth` (`ff1c8ac`, MIT, the PerTh
watermark).

## What "non-commercial" means here

XploClone is a private, personal learning project (owner-confirmed, Nov
2026). Non-commercial weights are fine for that. **Before any commercial use,
public offering or distribution, stop and re-check this table.** The Urdu
engine would then have to be replaced or licensed. No weights are stored in
this repo; they download at runtime into Docker volumes.
