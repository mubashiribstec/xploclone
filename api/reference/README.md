# Reference recordings — PRIVATE, never committed (git ignores everything here
# except this README and .gitkeep).
#
# Managed from the web UI (Voices page): upload recordings of YOUR OWN voice;
# each voice keeps up to 10. Layout (api/reference_library.py):
#   <voice>/clips/<id>.wav + <id>.json   your uploaded recordings (48 kHz mono) + scores
#   <voice>/selection.json               automatic (best) or the one you pinned
#   <voice>.wav                          the ACTIVE reference the engine reads —
#                                        English: the clearest 15 s window across
#                                        all recordings (Chatterbox only reads 15 s)
#   mubashir-ur.txt                      Urdu: what is said in the active Urdu clip
#
# Voices: mubashir-en-us, mubashir-en-gb, mubashir-ur (Urdu needs the optional
# engine: install.sh --urdu, docs/URDU-ENGINE.md). Never upload other people's
# recordings (the AUD-20261023 files are refused). See docs/CONSENT.md.
