# Your voice from a call recording (Step 3b)

Status: **built and measured on test data** (2026-12-14). Not yet tried on a
real call of the owner. That needs a call where the other person agreed to it
being processed; the AUD-20261023 files are refused.

## What it does

Voices page → a voice → **From a call recording**:

1. Upload a recorded call and tick two boxes: *one of the voices is mine*, and
   *the other person agreed to this call being processed*. The API refuses
   without both (`X-Own-Voice-Confirmed`, `X-Other-Party-Consent`).
2. The server finds the parts where **you** speak and keeps them as
   **candidates** (5–20 s each, up to 6). They are stored in a separate slot,
   `api/reference/<voice>/call-candidates/`.
3. You listen and press **Add as a recording** (or **Discard**). An added
   candidate is then an ordinary recording: it is scored, and the voice changes
   only if you accept it (the ND-P1 rule). Urdu also needs the words said in it.

## What is never kept

- **The call itself.** It is decoded inside a temporary folder that is deleted
  when the request ends.
- **The other person's speech.** It is never cut out, never written, and never
  a reference.

A new call replaces candidates you did not add. Deleting the voice deletes
its candidates. Logs contain numbers only: call length, seconds found and
candidate count. They never contain audio or the file name.

## How it tells you apart (and why not pyannote)

pyannote 3.1, the usual diarisation model, is **gated** on Hugging Face: it
needs an account token and accepting its terms. So the first version uses
what is already installed: the **voice encoder of the English engine**
(Chatterbox `ve.safetensors`, MIT). That means no new model, no new licence
and no download.

The method is **verification, not guessing**:
- **Enrolment:** the voice's existing recording is turned into a "this is
  you" embedding. A voice without a recording gets a clear `409
  needs_reference`.
- **Windows:** every 2 s window of speech is embedded (energy-based speech
  detection, 0.5 s steps). The windows form two groups, so the other voice is
  known too.
- **Decision:** a window counts as yours only if both hold:
  - similarity to your recording ≥ **0.75**, and
  - it is at least **0.05** closer to you than to the other voice.

  Only its middle second is used, because speaker turns fall inside windows.
  Anything unsure is dropped.
- **Stereo calls** with one person per side: the side that sounds like you is
  used, and the other side is never read further.
- **Grouping:** your stretches of 1.5 s or more are joined into 5–20 s
  candidates.

Code: `api/call_extract.py` (method), `api/call_candidates.py` (files and
rules). Tests: `tests/test_call_extract.py`.

## Spike: what was measured (2026-12-14)

**Test data:** synthetic two-person calls built from LibriSpeech dev-clean
(CC-BY-4.0).
- Three real speakers, none of them the owner: 84 (F), 174 (M) and 251 (M).
- Four owner/other pairs, including male+male; 2 calls each, 95–130 s long.
- Turns of 2.5–8 s.
- Enrolment came from utterances that are not in the call.

**Variants:**
- *clean*: the call as recorded.
- *phone*: 8 kHz G.711 μ-law and back.
- *stereo*: one person per channel, with −25 dB crosstalk.

**Scoring:** sample-exact against the ground truth.
- *Precision* = share of the kept audio that really is the owner. This is the
  number that matters: the other person must not end up in your voice.
- *Recall* = share of the owner's speech that was found.

Final settings (0.75 / 0.05 / middle 1.0 s / min 1.5 s), real encoder:

| Variant | Calls | Precision (worst / mean) | Recall (mean, range) |
|---|---|---|---|
| clean | 8 | 0.979 / 0.996 | 0.67 (0.61–0.85) |
| phone (8 kHz μ-law) | 8 | 0.997 / 0.999 | 0.40 (0.14–0.60) |
| stereo | 8 | 0.998 / 0.999 | 0.67 (0.61–0.85) |

**Speed:** about 0.5 s per 100 s of call with AVX2; about 1 s on 2 CPUs with
AVX2 off (sandbox).

**Settings sweep** (18 combinations):
- Stricter (similarity 0.80): worst-case precision ≥ 0.996, but recall falls
  to 13–44 % and some phone calls give nothing at all.
- Looser (0.70, wider middle): recall rises to 68 %, but precision falls to
  0.966.

The chosen point keeps worst-case precision near 0.98 on clean calls, and
you always listen before anything is used.

**Bug found by the spike:** on audio that is nearly all speech, the speech
detector put its noise floor on speech and found nothing. It now caps the
threshold 20 dB under the loud end.

## Limits (honest)

- Recall on phone-quality calls is about 40 %, so a call gives fewer seconds
  of you than recording on the Record page. Candidates from a narrow-band
  phone line also sound like a phone line. Use them as extra material; the
  Record page stays the best source.
- **Overlapping speech** (both people talking at once) is dropped when unsure,
  but a short overlap inside one of your stretches can remain. That is why
  nothing is added without listening.
- **Not tested:** real phone calls, background noise, more than two people,
  very similar voices (siblings), and Urdu calls. The encoder was trained on
  English speech; similarity on Urdu speech is not measured.
- If these limits matter, the next step is pyannote 3.1. It needs the owner's
  Hugging Face token (saved as a secret, never in git) and acceptance of its
  terms. It would replace only the grouping; the "verify against your
  recording" rule and the deletion rules stay.
