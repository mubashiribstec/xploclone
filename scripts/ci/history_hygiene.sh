#!/usr/bin/env bash
# History hygiene check (audit P1-9, 2026-12-03). Fails if ANY commit on any
# ref ever added a voice recording, an audio file, or a file under
# api/reference/ other than .gitkeep / README.md.
#
# Allowlisted (already in history, owner decision pending on a purge):
#   api/reference/mubashir-ur.txt — a SYNTHETIC test transcript committed by
#   mistake and removed in 2026-12; not a recording, not the owner's words.
# A history rewrite needs the owner's explicit yes (never done by CI).
set -euo pipefail

if [ "$(git rev-parse --is-shallow-repository)" = "true" ]; then
  echo "history_hygiene: shallow clone — use actions/checkout with fetch-depth: 0" >&2
  exit 2
fi

ALLOW='^(api/reference/\.gitkeep|api/reference/README\.md|api/reference/mubashir-ur\.txt)$'
BAD=$(git log --all --name-only --format= | sort -u | grep -v '^$' |
  grep -E -i '\.(wav|mp3|opus|m4a|ogg|oga|flac|aac|webm|amr|3gp|wma)$|^api/reference/|(^|/)(AUD|PTT)-[0-9]' |
  grep -E -v "$ALLOW" || true)
if [ -n "$BAD" ]; then
  echo "history_hygiene: audio / reference files found in git history:" >&2
  echo "$BAD" >&2
  exit 1
fi
echo "history_hygiene: ok ($(git rev-list --all --count) commits checked)"
