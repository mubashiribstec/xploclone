# Voice consent — Mubashir Ali (TEMPLATE — private copy only)

**Do not commit a signed copy of this file to the public repo.**

**Team members' voices (added 2026-12-03).** Each person who tests
XploClone with their own voice gives consent in the app itself: the first
Record-page prompt is a spoken consent statement in their name ("My name is
… I am recording my own voice for XploClone, and I agree that it can be
cloned for testing in this project. On my request it will be deleted at any
time."). The voice cannot be used until that take is saved; it is kept with
the voice as the record, and deleting the voice or the login deletes it.
Only that person can use their voice (`api/access.py`). Use this template as
well if a voice is ever used beyond testing.
Keep the signed original in a private, encrypted store with the
recordings. This template records the scope the owner agreed to.

---

## Spoken consent (record at the start of every session)

> "My name is Mubashir Ali. Today is [DATE]. I consent to my voice
> being recorded and cloned for use in my own products, including
> Xplogent, xplosole, and future products I own. I understand the
> recordings will be stored privately and will not be shared with
> third parties."

## Written consent

- **Voice owner:** Mubashir Ali
- **Scope:** Cloning of my own voice, in English (US and British
  accents) and Urdu, for use in products I own. No other person's voice
  may be cloned with this system.
- **Storage:** Recordings and voice embeddings stored privately and
  encrypted. Never in a public repository, never in a public bucket.
- **Retention / deletion:** Generated audio is kept in the server-side
  Library (capped at 1 GB, oldest removed first; `XPLOCLONE_LIBRARY_MAX_MB=0`
  turns it off) so I can compare takes; I can delete any item on the
  Library page. My recordings and embeddings will be deleted
  within 7 days of my written request.
- **Disclosure:** Synthetic audio generated in my voice will be marked
  as AI-generated (watermark / metadata) and, on calls, the caller will
  be told they are speaking to AI.
- **Revocation:** I may revoke this consent in writing at any time;
  revocation stops future use but does not retroactively un-publish
  audio already lawfully released.

Signed: ______________________ Date: ______________

## Recording sessions

| Date | Variant | Duration | File manifest | Spoken consent recorded? |
|---|---|---|---|---|
| — | en-us | — | — | ☐ |
| — | en-gb | — | — | ☐ |
| — | ur | — | — | ☐ |
