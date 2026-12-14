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

1. **Pick a voice.** Your English (US / British) voices and Urdu (when its
   engine is installed). A voice that cannot be used says why: "No
   recording yet", "Needs consent" or "Not ready".
2. **Pick the engine** (2026-12-07): the default (Chatterbox for English,
   OmniVoice for Urdu) or another installed engine, such as Qwen3-TTS.
   - One generation uses one engine. If it fails you see why, and **Try
     with …** runs the same text on another engine, only when you press it.
   - **Compare two engines** makes the same text on two engines, one after
     the other, and shows both players side by side.
3. **Pick a style preset:** Natural (recommended), Warm, Firm or Default.
   - Advanced prosody opens in a panel.
   - Presets are Chatterbox settings, so they are not sent to other engines
     (the page says so).
4. **Type or paste text** (max 5,000 characters), or load a sample. The
   **Test English** / **Test Urdu** buttons make one short sentence to
   check that an engine works.
5. **Generate.**
   - You see the stages and a **real progress bar**: finished sentences plus
     the engine's own decoding progress (marked "estimate" for Qwen), with
     the time left once this server's speed is known.
   - **Cancel** stops the generation inside the model within seconds; the
     next generation can start at once.
   - A reload while it runs picks the job up again.
   - If a sentence takes far longer than expected, the page warns you.
6. **Play while it generates** (English, on by default): each sentence
   plays as soon as it is ready, so the first audio comes in about 5 s
   instead of waiting for the whole text. A reload stops a generation
   started this way; untick it for long texts you may leave.
7. **The result:** player, Download WAV, watermark label, **Another take**,
   and 👍 / 👎. Every result is saved in the Library.
8. **History** (last 50, this browser only) is under the form: Load,
   Delete, Clear. Cancelled and failed generations are listed as such.

Generation is rate-limited to 60 req/min per web session. If the API is
down, the page shows the error with a Retry button.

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

- **One card per voice**, with its status and the reason when it cannot be
  used.
- **Add a voice** for yourself (English US / British / Urdu). A new voice
  is usable after you record its consent statement on the Record page.
- **Members (friends) and their voices.** The admin sees everyone's voices
  here and can delete them. Only the owner of a voice can use it to
  generate — not even the admin can generate in a friend's voice.

**Your recordings (several per voice).**
- Upload a recording of **your own** voice: wav, mp3, m4a or opus (a
  WhatsApp note works), 5 s to 5 min, 25 MB. Tick "This recording is my own
  voice" and click Upload. You can also record on the Record page and press
  "Use my takes as the voice".
- Each recording gets a quality score.
- The first recording becomes the voice.
- **Later, cleaner recordings never replace it by themselves.** You see "A
  cleaner recording is available — Use it", and only your click switches.
  Every change is logged.
- "Use this one" pins a recording; Delete removes it.

**From a call recording** (2026-12-14):
1. Upload a recorded phone call between you and someone who agreed to it
   being processed, and tick both boxes.
2. The server finds the parts where you speak (matched against this
   voice's recording) and offers them as candidates.
3. The call and the other person's speech are deleted at once. Listen, then
   **Add as a recording** or **Discard**. See `docs/DIARISATION.md`.

**Urdu** (with the Urdu engine installed): each recording is 5–20 s and
needs the exact words you say in it (any language).

**Which engine can speak which voice:** the table at the bottom of the page.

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

Refreshes every 10 s.

- **Ready per language**, with the reason when it is not: for example "Urdu
  engine loading", or "the last Urdu generation failed: …".
- **Urdu engine banner:** started at, loaded in, workers (always 1),
  decoding steps, RAM and the running job. The admin can **Restart Urdu
  engine**. This is the safe way: it cancels the Urdu job and the engine
  reloads; nothing is killed on the server.
- **Engine cards:** every engine, installed or not, with its licence,
  watermark and **measured cost** (speed, RAM, load time, and on which host
  that was measured). For Qwen3-TTS the admin can **Free its memory now**.
- Synthesis slots (English / Urdu: busy, running, waiting), revisions and
  per-voice status.

## Logs page (admin)

The last lines of each service (API, Urdu, Qwen, web), newest first.
- **Filters:** level, job id, search text; `/health` lines hidden unless
  you ask.
- Pause, and download a day's file.
- Kept 7 days.
- Lines never contain the spoken text, passwords, keys or audio.

## What the UI cannot do yet

- Urdu is experimental (optional engine, minutes per sentence on a small
  CPU, not yet blind-tested). Qwen3-TTS needs ~9 GB of free RAM while it
  works; on a 12 GB server it cannot run while the Urdu engine holds its
  memory, and it says so.
- No fine-tuning on your voice yet (needs a GPU and the 20-minute set).
- No dubbing, no voice changer, no MP3 output (WAV / PCM16 only).
- No live calls from the UI. The phone-line WebSocket (`/v1/tts/stream`,
  8 kHz μ-law, English) exists in the API for integrations; a real phone
  line and Xplogent are Phase 3 and NOT tested.
- No billing and no public signup: logins are added by the admin.
