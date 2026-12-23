# User Guide — XploClone web UI

Your private voice studio. There is no public signup: the owner signs in with
the install password (username empty), and gives friends their own login on the
**People** page. The menu is on the left; on a phone it is behind the button at
the top right. The moon / sun button switches between light and dark.

The dots at the bottom of the menu show whether English and Urdu can speak
right now.

## 1. Make your voice

**Voices → Add my voice**: your name and the language. You go straight to
**Record**.

1. Tick "I am …, recording my own voice". Use a quiet room.
   "Test my microphone first" shows your level: green is good, red is too loud.
2. **Line 1 is your consent.** The voice stays locked until it is recorded.
3. Press **Record** (or the space bar), read the line, press **Stop**. Each take
   is saved at once. If it was too quiet, too loud or noisy, the page says so.
4. After 4–6 clean lines press **Use my takes as the voice**. The best 15–20
   seconds (12 for Urdu) become your voice.

The full set (100 lines, about 20 minutes) is only needed to train a model
elsewhere later: **Download all takes**.

The microphone works only on `https://`. From another computer or phone open
`https://<server-ip>:3443`.

**Other ways to add a recording** (Voices page, on each voice):
- **Upload a recording**: wav, mp3, m4a or opus; a WhatsApp note is fine.
  English: 5 s to 5 min. Urdu: 5–20 s, with the exact words said in it.
- **Take my voice from a phone call**: only the parts where you speak are
  offered to you. The call and the other person's voice are deleted at once.
  Up to 60 minutes and 200 MB. See `docs/DIARISATION.md`.

**Recordings** lists what a voice has and which one is **In use**. A cleaner
one is only offered; your voice never changes by itself.

## 2. Generate

1. Choose the voice, type or paste a text (5,000 characters at most).
2. **+ Pause**, **+ Laugh**, **+ Sigh** insert at the cursor. `[pause]` is
   0.6 s; write `[pause 2s]` for a longer one (10 s at most).
3. **How it will be read** shows the exact words: "£850" becomes "eight
   hundred and fifty pounds". It costs nothing, so check long texts first.
4. **Generate.** English starts playing after the first sentence
   (**Play while it generates**). The bar is real progress; **Cancel** stops
   within seconds.

You can reload or leave the page while Urdu runs: the result goes to your
Library. An English generation that is playing stops when you leave; untick
"Play while it generates" for long texts.

**The result**: play it, click the waveform to jump, download **WAV** or
**MP3**, make **Another take** (each sounds a little different), and say whether
it sounds like you.

**Style**: Natural, Warm, Firm or Balanced. **Speed**: 0.8× to 1.3×, same
pitch. Fine-tuning is for when a word gets lost or stuck. Styles belong to
Chatterbox; other engines have one style.

**Engine**: one engine speaks each generation, and it is never changed without
you. If it fails you see why and can try another. **Compare two engines** says
the same text with both.

## 3. Studio: long scripts

For lessons, talks and audiobook chapters.

1. **New script**: a name, a voice and the text. An empty line starts a new
   paragraph.
2. **Generate all.** Keep the tab open; every finished paragraph is saved at
   once, so nothing is lost if you stop.
3. Change a word and only that paragraph is marked **Text changed**. Generate
   just that one again.
4. Move, add or delete paragraphs, and set the pause between them.
5. Download the whole script as **WAV**, **MP3** or **Captions** (.srt, for
   video). The download opens when every paragraph is ready.

## 4. Pronunciation

Names and brands that come out wrong: write the word and how it sounds
("Kingsbury" → "Kingz-bree"), press play to hear it, then **Save**. The list is
yours alone and works in every generation. English and Urdu have separate
lists.

## 5. Library

Everything you generated. Search the text, filter by voice or rating, play,
download, or **Use this text** to make it again. It holds 1 GB by default; when
full, the oldest go first and the ones you liked go last.

## Getting a human voice

1. **The recording matters most.** Read like you talk to a friend: warm,
   changing pace. A flat recording makes a flat voice.
2. **Short sentences.** One idea each. Commas make short pauses, full stops
   longer ones, new lines the longest.
3. **Try two or three takes** and keep the best.
4. Change one setting at a time and listen to the same text again.

## For the owner

- **Voices → Other people's voices** shows every friend's voice, its state and
  who it belongs to. You can delete one. Nobody but its owner can speak with
  it, not even you.
- **People**: add a login, set a new password, or delete a person with all
  their voices and audio. Members can change their own password (the lock at
  the bottom of the menu).
- **Status**: whether each language works, a test button, what every engine
  costs in time and memory, and the safe restart of the Urdu engine.
- **Logs**: what the server did in the last 7 days. Click a job id to see only
  that job. Texts, audio and passwords are never logged.
- **API**: examples to use your voice from your own programs, and how to change
  the key.

**Forgot your password?** On the server: `bash install.sh --reset-password`.
Members ask the owner. After 10 wrong passwords in a minute that name has to
wait; other people are not affected.

## What it cannot do yet

- Urdu is experimental and slow without a GPU: minutes per sentence.
- Qwen3-TTS needs about 9 GB of free memory while it works.
- No training on your full recordings (needs a GPU), no dubbing, no
  speech-to-speech.
- No live phone calls from this page. The phone-line connection exists in the
  API but has not been tested on a real line.

The `AUD-20261023` recordings (other people) are always refused.
