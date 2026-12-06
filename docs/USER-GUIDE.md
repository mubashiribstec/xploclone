# User Guide — XploClone web UI

The web UI is a private tool, not a public service. There is no signup.
The owner logs in with the password set at install time (username empty or
`admin`); the people testing with the owner get a login from the owner on
the **Users** page. Each person sees and uses only their own voices.

## Record your voice (Record page)

1. **Voices → Add a voice — your own**: your name and the language
   (English US, English British, or Urdu). You go straight to Record.
2. Tick "I am …, recording my own voice". Use a headset or a quiet room.
   "Test the microphone level first" shows your level (green is good,
   red means too loud).
3. **Prompt 1 is the consent statement.** Read it; the voice cannot be
   used before it is saved.
4. Read each prompt: **Record** (or the Space key), read, **Stop**. The take
   is saved at once with plain warnings (too quiet, clipped, noisy, long
   pause) — record it again if there is one. After a clean take the page
   moves to the next prompt.
5. After 4–6 clean sentences press **Use my takes as the voice**: your
   cleanest takes (about 15–20 s; Urdu 12 s) become the recording the voice
   is copied from. Try it on Generate.
6. Carry on when you have time: the full set (about 20 minutes, every sound
   of the language, sustained vowels last) is the training set for
   fine-tuning later — **Download training set (.zip)** exports it
   (WAVs + `metadata.csv`). Fine-tuning needs a GPU and is not done here.

The microphone works only on `https://` (or on the server itself as
`http://localhost`). From another PC open `https://<server-ip>:3443`.

## Users (owner only)

**Users → Add a login**: a username and a password (Generate makes one).
Give it to the person privately; it is not shown again. Reset password or
Delete (deletes the login AND its voices, recordings and generated audio)
are on the same page.

## Log in

1. Install: `./install.sh` (prints the web password once — save it).
2. Open **http://localhost:3000/login**.
3. Enter the password. Show / Hide toggles the password visibility.
   Correct → you land on Generate; wrong → 401 with an error message.
   Unauthenticated visits to any page redirect to `/login`.
4. Sign out from the top nav (Sign out button, top right). Signing out
   ends the session on the server (the old cookie stops working
   everywhere, not only in this browser) and returns you to `/login`.
   Each login is its own session and expires after 12 hours. Restarting
   or recreating the web container may log you out.

If you lost the password: generate a new hash
(`python3 -c "import hashlib; print(hashlib.sha256(b'NEW_PASSWORD').hexdigest())"`),
put it in `.env` as `XPLOCLONE_WEB_PASSWORD_HASH`, restart the web
service. There is no password reset by email.

## Generate (home page)

1. Pick a voice: `mubashir-en-us` or `mubashir-en-gb`.
   `mubashir-ur` is shown as "in research" and is not selectable —
   the Urdu engine is gated (see `docs/URDU-SPIKE.md`).
2. Pick a style preset: Natural (recommended), Warm, Firm, or Default.
   Advanced prosody (exaggeration, CFG, temperature, top-p, repetition
   penalty) opens in a collapsible panel; a "Custom" badge appears if
   you move a slider away from the preset, and "Reset to preset"
   restores it.
3. Type or paste text (max 5,000 characters — the counter shows it),
   or load a sample (Greeting, Recruitment call, Long-form test).
   Copy text and Clear text both work.
4. Generate. You get an audio player, file size, latency, preset and
   watermark status, plus Download WAV, "Another take" (a new generation)
   and a rating.
5. History (last 50, in your browser only) is listed under the form.
   Each entry has Load (puts its full text, voice and preset back into
   the form) and Delete. Clear history asks you to click again to
   confirm. History is empty until your first generation.

If a voice shows "unavailable", no reference clip is installed for
it yet — place the clip in `api/reference/` and restart the API
(see `docs/INSTALL.md`). Generation is rate-limited to 60 req/min
per web session. If the API is down, Generate shows the error with a
Retry button instead of failing silently.

## How to get a human voice (not AI-sounding)

Robotic/flat delivery is a prosody failure, not a volume or
clarity problem. Three things decide whether the output sounds
human — in this order:

1. **The reference recording.** A monotone clean read produces a
   monotone clone. Record with natural range: neutral, warm, firm,
   questioning — conversational, not acted drama. Vary pace and
   emphasis; do not over-enunciate. See `docs/recording-scripts/`
   sections G and J. The engine reads only the clearest 15 s, so upload several
   short, clean recordings and let it pick (Voices page). The full
   20-minute set is for the future fine-tuning step.
2. **The preset.** Start with **Natural** (the recommended default).
   Warm is softer/friendlier, Firm is steadier/more formal. Higher
   exaggeration = more human variation, lower CFG = less anchored to
   the reference. Change ONE knob at a time (advanced sliders) and
   re-listen to the SAME script — never change two knobs at once.
   Honest note: Chatterbox Turbo 0.1.7 ignores exaggeration/CFG, so
   presets work through sampling variation (temperature/top-p) on
   this engine. The UI says so next to the sliders.
3. **The script.** Write short sentences, one idea per sentence.
   Use commas for short pauses, full stops for longer ones, line
   breaks for the longest. The API preserves those as different
   pauses and splits over-long sentences automatically. `[laugh]`,
   `[sigh]`, `[chuckle]`, `[gasp]`, `[cough]` are the only tags that
   pass through — anything else is stripped.

Then prove it with ears, not numbers: a blind listen (owner + ≥ 2
native listeners, randomised order, same script across presets) and
the long-form test (2+ minutes continuous, SIM at start vs end —
see `docs/BENCHMARK.md` and `scripts/benchmark/similarity.py`).
SIM ≥ 0.80 is a speaker check, not a quality check — a flat clone
can score high SIM and still sound wrong.

## Voices page

One card per voice (English US, English British, Urdu) with its status
(`Ready` / `Unavailable` / `Not installed` for Urdu without its engine) and
"Use this voice →". There is no way to add a NEW voice — only Mubashir
Ali's own voice, by design.

**Your recordings (several per voice).** Upload a recording of **your
own** voice (wav, mp3, m4a, opus — a WhatsApp note works; 5 s to 5 min,
25 MB), tick "This recording is my own voice", click Upload. Each voice
keeps up to 10 recordings. Every recording gets a quality score (clean
speech share, background noise, clipping, long pauses) and the voice
automatically uses **the clearest 15 seconds across all of them** — the
English engine only ever reads 15 s, so several short clean recordings beat
one long one. The green box plays exactly what is in use. "Use this one"
pins a recording; "Back to automatic" returns to the best one; Delete
removes it. No restart is needed.

Measured (synthetic test voice, 3 takes each): adding a clean recording to
a noisy one raised similarity from 0.46 to 0.56 on average. Tips: quiet
room, phone 30 cm away, your normal voice, start speaking right away.

**Urdu** (with the Urdu engine installed): each recording is 5–20 s and
needs the exact words you say in it (any language). The best whole
recording is used, because its words must match the audio.

The `AUD-20261023` recordings (other people) are always refused.

## Library page

Every new generation is kept on your server (a Docker volume, up to 1 GB by
default — oldest first, liked ones last). Each entry shows the text, voice,
preset, take number and date, with a player, **Download WAV**,
👍 "Sounds like me" / 👎 "Not like me" and Delete. "What you liked most so
far" shows the preset you rated best per voice. Nothing is lost when you
reload the page or restart the server.

## Takes: getting a better result

On **Generate**, after a result: **Another take (2)** makes the same text
again — the engines sample, so each take sounds a little different (also
measured for Urdu). Keep the take you like and rate it; every take is in the
Library. Clicking Generate again with the same text, voice and preset returns
the same audio from the cache (instantly) — use Another take for a new one.

## API keys page

Shows the API keys configured for the server-side proxy. Keys are
**env-managed**: values are never shown in the UI. Copy buttons copy
the API endpoint URL and a curl example (neither contains a secret).
To rotate a key, follow the numbered rotate instructions on the page
(generate a new key + hash, update `.env`
(`XPLOCLONE_API_KEY` / `XPLOCLONE_API_KEY_HASH`), restart the API
and web services). The key is for your own products (Xplogent,
xplosole) calling `POST /v1/tts` — see `docs/API.md` for the
curl examples. Never paste a key into a chat or a public repo.

## Health page

Shows API status (`ok` / readiness), device (`cuda` / `cpu`),
engine (`turbo` / `nano`), the pinned and resolved Chatterbox
revisions, and per-voice status, as status cards with a last-checked
time. Refresh re-fetches live from `GET /health` (via the web
`/api/health` proxy). Use it to confirm which engine
is actually running — CPU mode must say `engine: nano`,
`device: cpu`. If it says Turbo on a CPU-only machine, your
`.env` still says `XPLOCLONE_DEVICE=cuda` — fix it and restart.

## What the UI cannot do yet

- Urdu is experimental (optional engine, slow on CPU, not yet blind-tested).
- No fine-tuning on your voice yet (needs a GPU and the 20-minute set).
- No dubbing, no voice changer, no MP3 output (WAV / PCM16 only).
- No live calls from the UI. The phone-line WebSocket (`/v1/tts/stream`,
  8 kHz μ-law, English) exists in the API for integrations; a real phone
  line and Xplogent are Phase 3 and NOT tested.
- No user accounts, no billing, no public signup.
