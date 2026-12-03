"""Build the Record page's prompt lists from the recording scripts (2026-12-03).

The Markdown scripts in ``docs/recording-scripts/`` stay the single source.
This script turns them into ``api/prompts/<variant>.json`` (en-us, en-gb, ur), which the API
serves to the Record page for every voice of that language variant. Run it after any
edit to a script:

    python scripts/record/build_prompts.py          # write the JSON files
    python scripts/record/build_prompts.py --check  # fail if they are stale

``tests/test_record_prompts.py`` runs the --check logic in CI.

Each prompt: id, section, kind (vowel | sentence | long), text (what to say,
as printed), transcript (what is said, Urdu vowel marks removed — the Urdu
engine wants plain text), roman (Urdu only), note (how to say it), and
max_seconds. Nothing is invented here: every sentence comes from a script.
"""

from __future__ import annotations

import argparse
import json
import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
SCRIPTS = ROOT / "docs" / "recording-scripts"
OUT = ROOT / "api" / "prompts"
VARIANTS = ("en-us", "en-gb", "ur")

ARABIC = re.compile("[؀-ۿ]")
HARAKAT = re.compile("[ً-ْٰ]")
SECTION = re.compile(r"^## (\w+)\. (.+)$")
ITEM = re.compile(r"^(\d+)\.\s+(.*)$")
TAKE = re.compile(r"Take (\d+):\s*")
LABEL = re.compile(r"^(Neutral|Warm|Firm|Questioning|Excited|Short|Long|Sentence):\s*(.*)$")
SCENARIO = re.compile(r"^-\s*(\w+)\s+—\s*(.*)$")

# Sections read as one long take (no sentence-by-sentence stops).
LONG_SECTIONS = {"en": {"H", "I"}, "ur": {"F"}}
# Sections built from quoted / indented sentences under an instruction.
PROSODY_SECTION = {"en": "J", "ur": "G"}

VOWELS = {
    "en": [("a", "ah", "as in father"), ("i", "ee", "as in see"), ("u", "oo", "as in food")],
    "ur": [("a", "آ", "ā, as in آب"), ("i", "اِی", "ī, as in see"), ("u", "اُو", "ū, as in food")],
}
STYLES = [
    ("modal", "your normal speaking voice"),
    ("breathy", "deliberately breathy: audible air, soft — not a whisper"),
    ("creaky", "vocal fry: very low and crackly; stop if it hurts"),
]


def _lang(variant: str) -> str:
    return "ur" if variant == "ur" else "en"


def _clean(text: str) -> str:
    return re.sub(r"\s+", " ", text).strip()


def _transcript(text: str, lang: str) -> str:
    text = text.replace("**", "")
    return _clean(HARAKAT.sub("", text) if lang == "ur" else text)


def parse_sections(md: str) -> list[tuple[str, str, list[tuple[int, list[str]]]]]:
    """[(section_key, title, [(item_number, lines)])] in script order."""
    sections: list[tuple[str, str, list[tuple[int, list[str]]]]] = []
    item: tuple[int, list[str]] | None = None
    for raw in md.split("\n"):
        line = raw.rstrip()
        m = SECTION.match(line)
        if m:
            sections.append((m.group(1), m.group(2), []))
            item = None
            continue
        if not sections:
            continue
        m = ITEM.match(line)
        if m:
            item = (int(m.group(1)), [m.group(2)])
            sections[-1][2].append(item)
            continue
        if item and line.startswith(" ") and line.strip():
            item[1].append(line.strip())
        elif not line.strip():
            item = None
    return sections


def _takes(lines: list[str]) -> list[str]:
    joined = " ".join(lines)
    if "Take 1:" not in joined:
        return []
    parts = TAKE.split(joined[joined.index("Take 1:") :])
    return [_clean(f"Take {parts[i]}: {parts[i + 1]}") for i in range(1, len(parts) - 1, 2)]


def _prosody_prompts(lines: list[str], lang: str) -> list[dict[str, str]]:
    """Sentences under one systematic-prosody item, with their notes."""
    title = _clean(lines[0].split("—")[0]) if "—" in lines[0] else _clean(lines[0])
    title = title.rstrip(".")
    out: list[dict[str, str]] = []
    label = ""
    if lang == "en":
        joined = " ".join(lines[1:]) if not re.search(r'"', lines[0]) else " ".join(lines)
        token = re.compile(r'-\s*(\w+)\s+—\s*([^:"]+):|\b(Short|Long):|"([^"]+)"')
        for m in token.finditer(joined):
            if m.group(1):
                label = f"{m.group(1)} — {m.group(2).strip()}"
            elif m.group(3):
                label = m.group(3)
            else:
                out.append(
                    {"text": _clean(m.group(4)), "note": _clean(f"{title}. {label}".rstrip(". "))}
                )
    else:
        first = lines[0]
        tail = first.split("—", 1)[1] if "—" in first else ""
        if ARABIC.search(tail) and "(" not in tail:
            lines = [first.split("—", 1)[0], first.split("—", 1)[1].strip(), *lines[1:]]
        for i, line in enumerate(lines):
            sm = SCENARIO.match(line)
            if sm:
                label = f"{sm.group(1)} — {sm.group(2).rstrip(':')}"
                continue
            text = line
            lm = LABEL.match(line)
            if lm:
                label = lm.group(1) if lm.group(1) != "Sentence" else label
                text = lm.group(2)
            latin_words = len(re.findall(r"[A-Za-z]{3,}", text))
            if len(ARABIC.findall(text)) < 4 or text.startswith("Take") or latin_words >= 2:
                continue
            roman = lines[i + 1] if i + 1 < len(lines) and lines[i + 1].startswith("(") else ""
            note = _clean(f"{title}. {label}".rstrip(". "))
            out.append({"text": _clean(text), "roman": roman.strip("()"), "note": note})
    takes = _takes(lines)
    if takes and len(out) == 1:
        return [{**out[0], "note": f"{out[0]['note']}. {t}"} for t in takes]
    if takes:  # several sentences, several takes (breath groups): note on each
        return [{**p, "note": f"{p['note']}. {' '.join(takes)}"} for p in out]
    return out


def build(variant: str) -> list[dict[str, object]]:
    lang = _lang(variant)
    md = (SCRIPTS / f"{variant}.md").read_text(encoding="utf-8")
    prompts: list[dict[str, object]] = []

    def add(pid: str, section: str, kind: str, text: str, note: str, roman: str = "") -> None:
        p: dict[str, object] = {
            "id": pid,
            "section": section,
            "kind": kind,
            "text": text,
            "transcript": _transcript(text, lang),
            "note": note,
            "max_seconds": {"vowel": 15, "sentence": 45, "long": 300}[kind],
        }
        if lang == "ur":
            p["roman"] = roman
        prompts.append(p)

    for key, title, items in parse_sections(md):
        section = f"{key}. {title}"
        if key == "0":
            for v, sound, hint in VOWELS[lang]:
                for style, how in STYLES:
                    note = f"Hold {sound} ({hint}) 3–5 s, steady pitch — {style}: {how}."
                    add(f"{variant}-0-{v}-{style}", section, "vowel", sound, note)
            continue
        for num, lines in items:
            pid = f"{variant}-{key}{num:02d}"
            if key == PROSODY_SECTION[lang]:
                for j, p in enumerate(_prosody_prompts(lines, lang), start=1):
                    add(f"{pid}-{j}", section, "sentence", p["text"], p["note"], p.get("roman", ""))
                continue
            kind = "long" if key in LONG_SECTIONS[lang] else "sentence"
            first = lines[0]
            note = ""
            lm = LABEL.match(first)
            if lm:
                note, first = lm.group(1), lm.group(2)
            if lang == "ur":
                roman = ""
                if ":" in first and not ARABIC.search(first.split(":")[0]):
                    note, first = first.split(":", 1)[0], first.split(":", 1)[1]
                if "(" in first and ARABIC.search(first.split("(")[0]):  # pairs: text (gloss)
                    first, roman = first.split("(", 1)[0], first.split("(", 1)[1].rstrip(")")
                    note = note or "Read as A, B, A, B with a short pause between words."
                if len(lines) > 1 and lines[1].startswith("("):
                    roman = lines[1].strip("()")
                add(pid, section, kind, _clean(first), note, roman)
            else:
                extra = [ln.strip("()") for ln in lines[1:] if ln.startswith("(")]
                text = _clean(
                    " ".join([first, *[ln for ln in lines[1:] if not ln.startswith("(")]])
                )
                add(pid, section, kind, text, _clean(" ".join([note, *extra])))
    return prompts


def render(variant: str) -> str:
    doc = {
        "variant": variant,
        "source": f"docs/recording-scripts/{variant}.md",
        "generated_by": "scripts/record/build_prompts.py",
        "prompts": build(variant),
    }
    return json.dumps(doc, ensure_ascii=False, indent=1) + "\n"


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--check", action="store_true", help="fail if api/prompts/*.json is stale")
    args = ap.parse_args()
    OUT.mkdir(parents=True, exist_ok=True)
    stale = []
    for variant in VARIANTS:
        path = OUT / f"{variant}.json"
        text = render(variant)
        if args.check:
            if not path.exists() or path.read_text(encoding="utf-8") != text:
                stale.append(path.name)
        else:
            path.write_text(text, encoding="utf-8")
            print(f"wrote {path.relative_to(ROOT)} ({len(json.loads(text)['prompts'])} prompts)")
    if stale:
        print("stale: " + ", ".join(stale) + " — run scripts/record/build_prompts.py")
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
