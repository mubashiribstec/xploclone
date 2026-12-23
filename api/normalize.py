"""English text normalisation for TTS (PLAN-v2 §6.3, Phase 1 scope).

Deterministic, no ML, no network. Runs *before* the engine so the model
hears words, not symbols.

What it does (English; rewritten 2026-12-23 after a listening-oriented audit —
"I said no." was read as "I said number", "$1,500" as "one dollars, five
hundred", "3.5" as "three.five", 2000 as "twenty hundred"):
- numbers of any size, grouped (``1,500``) or not, decimals ("three point
  five"), ordinals ("22nd"), negatives, ranges ("10-15" -> "ten to fifteen"),
  years and decades ("1990s");
- currency with the right plural and magnitude (``£1`` -> "one pound",
  ``$5 million`` / ``$5m`` -> "five million dollars", ``Rs. 1,200``);
- times (``5:05`` -> "five oh five", ``9am`` -> "nine a.m."), ISO and
  day/month/year dates, percentages, common units (kg, km/h, GB, ...);
- phone numbers and other long digit strings digit by digit;
- e-mail addresses and web addresses ("info at example dot com");
- abbreviations ("Dr." -> "Doctor"; "No. 5" -> "number five", but the word
  "no" at the end of a sentence stays "no");
- UK postcodes letter by letter; curly quotes / dashes to ASCII.

What it does NOT do in v1 (explicit non-goals):
- Urdu script, Roman Urdu transliteration, or code-switching — those belong
  to the gated Urdu work (docs/URDU-SPIKE.md). Urdu text reaching this
  module is passed through unchanged and will be rejected upstream by the
  voice router (``mubashir-ur`` has no engine in v1).

Pause preservation (human-voice work, 2026-10-30): normalisation keeps
the *meaning* (numbers, dates, postcodes) and *flattens* the *typography*
(dashes, quotes) into ASCII forms the model's text encoder handles —
but it must NOT flatten *pauses*: a comma, a full stop, an em-dash and
a line break are different pauses in human speech, so they map to
different ASCII forms (comma, full stop, hyphen) instead of all
becoming commas. See ``humanize_text`` below for the sentence-break step.

Tag policy (gap A4, skill: prosody/emotion tags): Chatterbox was
trained with vocalisation tags such as ``[laugh]``. They are allowed
in FILE GENERATION only (``POST /v1/tts``), and only from the
whitelist below. The live-call path (Phase 3) strips ALL tags, and
any tag not on the whitelist is stripped everywhere — user text must
never pass ``[scream]`` or an invented tag through to the model.
"""

from __future__ import annotations

import re

# Chatterbox trained tags, whitelisted for file generation only.
WHITELISTED_TAGS = frozenset({"laugh", "sigh", "chuckle", "gasp", "cough"})

_TAG_RE = re.compile(r"\[([A-Za-z][A-Za-z _\-]{0,30})\]")


def apply_tag_policy(text: str, allow_tags: bool = True) -> str:
    """Apply the vocalisation-tag policy to raw user text.

    ``allow_tags=True`` (file generation, ``POST /v1/tts``): keep
    whitelisted tags exactly as written, strip every other ``[tag]``.
    ``allow_tags=False`` (live-call / default path, Phase 3): strip
    ALL tags, whitelisted or not — a phone call must never laugh,
    sigh or cough on a caller's behalf because the text said so.
    Tag names are matched case-insensitively; kept tags are written
    lower-case. Stray brackets without a closing ``]`` are left alone.
    """
    if allow_tags:

        def _keep(match: re.Match[str]) -> str:
            name = match.group(1).strip().lower()
            return f"[{name}]" if name in WHITELISTED_TAGS else ""

        out = _TAG_RE.sub(_keep, text)
    else:
        out = _TAG_RE.sub("", text)
    return re.sub(r"[ \t]{2,}", " ", out).strip()


def humanize_text(text: str) -> str:
    """Make normalised text read like a human speaking, not a list.

    - Line breaks become sentence breaks: a line that does not end
      with terminal punctuation gets a full stop, so the pause the
      writer intended survives chunking (comma < full stop < line
      break in pause length).
    - Long sentences (> 180 chars) are split at the first comma past
      60 chars into two short sentences — one idea per sentence.
      Over-long chunks force flat, rushed delivery; short sentences
      let the model breathe.
    - No fake breath sounds, no background noise, no added words:
      this step only inserts punctuation breaks. It never
      over-articulates — the words stay exactly as written.
    """
    lines: list[str] = []
    for line in text.splitlines():
        line = line.strip()
        if not line:
            continue
        if line[-1].isalnum() or line[-1] in ")\"'":
            line += "."
        lines.append(line)
    joined = " ".join(lines)
    sentences = re.split(r"(?<=[.!?])\s+", joined)
    out: list[str] = []
    for sentence in sentences:
        sentence = sentence.strip()
        if sentence:
            out.extend(_split_long_sentence(sentence))
    return " ".join(out)


def _split_long_sentence(sentence: str) -> list[str]:
    """Split one over-long sentence at a comma into two sentences."""
    if len(sentence) <= 180:
        return [sentence]
    comma = sentence.find(",", 60)
    if comma == -1 or comma > len(sentence) - 40:
        return [sentence]
    first = sentence[:comma].rstrip()
    rest = sentence[comma + 1 :].strip()
    if not first or not rest:
        return [sentence]
    if not first.endswith((".", "!", "?")):
        first += "."
    rest = rest[0].upper() + rest[1:]
    return [first, rest]


_ONES = [
    "zero",
    "one",
    "two",
    "three",
    "four",
    "five",
    "six",
    "seven",
    "eight",
    "nine",
    "ten",
    "eleven",
    "twelve",
    "thirteen",
    "fourteen",
    "fifteen",
    "sixteen",
    "seventeen",
    "eighteen",
    "nineteen",
]
_TENS = [
    "",
    "",
    "twenty",
    "thirty",
    "forty",
    "fifty",
    "sixty",
    "seventy",
    "eighty",
    "ninety",
]

# Titles are expanded anywhere; the rest needs context (see normalize_text).
_TITLES = {
    "dr": "Doctor",
    "mr": "Mister",
    "mrs": "Missus",
    "prof": "Professor",
}
_ABBREVIATIONS = {
    "ave.": "Avenue",
    "rd.": "Road",
    "vs.": "versus",
    "e.g.": "for example",
    "i.e.": "that is",
    "approx.": "approximately",
    "dept.": "department",
    "ltd.": "limited",
}
_MONTHS = [
    "January", "February", "March", "April", "May", "June", "July",
    "August", "September", "October", "November", "December",
]  # fmt: skip
_ORDINAL_ONES = {
    "one": "first", "two": "second", "three": "third", "five": "fifth",
    "eight": "eighth", "nine": "ninth", "twelve": "twelfth",
}  # fmt: skip
_SCALES = ((10**12, "trillion"), (10**9, "billion"), (10**6, "million"), (10**3, "thousand"))
# symbol / code -> (singular, plural, minor singular, minor plural)
_CURRENCIES = {
    "£": ("pound", "pounds", "penny", "pence"),
    "$": ("dollar", "dollars", "cent", "cents"),
    "€": ("euro", "euros", "cent", "cents"),
    "rs": ("rupee", "rupees", "paisa", "paisa"),
}
_MAGNITUDES = {
    "k": "thousand", "m": "million", "mn": "million", "bn": "billion", "b": "billion",
    "thousand": "thousand", "million": "million", "billion": "billion", "trillion": "trillion",
    "lakh": "lakh", "crore": "crore",
}  # fmt: skip
_UNITS = {
    "kg": ("kilogram", "kilograms"), "km": ("kilometre", "kilometres"),
    "cm": ("centimetre", "centimetres"), "mm": ("millimetre", "millimetres"),
    "km/h": ("kilometre per hour", "kilometres per hour"),
    "kmh": ("kilometre per hour", "kilometres per hour"),
    "mph": ("mile per hour", "miles per hour"),
    "ml": ("millilitre", "millilitres"), "mg": ("milligram", "milligrams"),
    "kb": ("kilobyte", "kilobytes"), "mb": ("megabyte", "megabytes"),
    "gb": ("gigabyte", "gigabytes"), "tb": ("terabyte", "terabytes"),
    "°c": ("degree Celsius", "degrees Celsius"),
    "°f": ("degree Fahrenheit", "degrees Fahrenheit"),
    "°": ("degree", "degrees"),
}  # fmt: skip

_NUM = r"\d+(?:\.\d+)?"
_GROUPED_RE = re.compile(r"\b\d{1,3}(?:,\d{2,3})+\b")
_EMAIL_RE = re.compile(r"\b([\w.+-]+)@([\w-]+(?:\.[\w-]+)+)\b")
_URL_RE = re.compile(
    r"\b(?:https?://)?((?:www\.)?[a-z0-9-]+(?:\.[a-z0-9-]+)*"
    r"\.(?:com|org|net|io|ai|co|uk|pk|dev|app|edu|gov|info|me)\b(?:/[\w\-./]*[\w/])?)",
    re.IGNORECASE,
)
_POSTCODE_RE = re.compile(r"\b([A-Z]{1,2}\d[A-Z\d]?)\s*(\d[A-Z]{2})\b")
_ISO_DATE_RE = re.compile(r"\b(\d{4})-(\d{2})-(\d{2})\b")
_DMY_DATE_RE = re.compile(r"\b(\d{1,2})/(\d{1,2})/((?:19|20)\d{2})\b")
_STREET_ST_RE = re.compile(r"(\b[A-Z][A-Za-z]*)\s+St\.")
_REMAINING_ST_RE = re.compile(r"\bSt\.", re.IGNORECASE)
_MONEY_RE = re.compile(
    rf"(?:([£$€₨₹])|\b(Rs\.?|PKR|INR)(?=\s*\d))\s*({_NUM})"
    r"(?:\s*(k|m|mn|bn|b|thousand|million|billion|trillion|lakh|crore)\b)?",
    re.IGNORECASE,
)
_PERCENT_RE = re.compile(rf"({_NUM})\s*%")
_TIME_RE = re.compile(r"\b(\d{1,2}):(\d{2})(?:\s*([ap])\.?m\b\.?)?", re.IGNORECASE)
_HOUR_RE = re.compile(r"\b(1[0-2]|0?[1-9])\s*([ap])\.?m\b\.?", re.IGNORECASE)
# +92 300 1234567 / 0300-1234567 / 020 7946 0958: a leading + or 0, 9+ digits.
_PHONE_RE = re.compile(r"(?<![\w.])(?:\+\d|0)\d*(?:[ \-]?\d{2,}){1,5}(?![\w.]*\d)")
_VERSION_RE = re.compile(r"\b\d+(?:\.\d+){2,}\b")
_ORDINAL_RE = re.compile(r"\b(\d{1,6})(?:st|nd|rd|th)\b", re.IGNORECASE)
_DECADE_RE = re.compile(r"\b((?:19|20)\d0)s\b")
_RANGE_RE = re.compile(rf"(?<![\w\-/.])({_NUM})\s?-\s?({_NUM})(?![\w\-/])")
_NEGATIVE_RE = re.compile(r"(?:(?<=\s)|(?<=^)|(?<=\())-(?=\d)")
_UNIT_RE = re.compile(
    rf"\b({_NUM})\s*(km/h|kmh|mph|kg|km|cm|mm|ml|mg|kb|mb|gb|tb|°c|°f|°)(?![A-Za-z])",
    re.IGNORECASE,
)
_FRACTIONS = {
    "1/2": "a half", "1/3": "a third", "2/3": "two thirds", "1/4": "a quarter",
    "3/4": "three quarters", "½": "a half", "¼": "a quarter", "¾": "three quarters",
}  # fmt: skip
_FRACTION_RE = re.compile(r"(?<![\w/.])(?:(\d+)\s?)?(1/2|1/3|2/3|1/4|3/4|½|¼|¾)(?![\w/])")
_RATIO_RE = re.compile(r"\b(\d{1,3}):(\d{1,3})\b")
_YEAR_RE = re.compile(r"\b(?:19|20)\d{2}\b")
_NUMBER_RE = re.compile(rf"\b{_NUM}\b")


def _int_to_words(n: int) -> str:
    """English words for any integer (years handled separately by the caller)."""
    if n < 0:
        return "minus " + _int_to_words(-n)
    if n < 20:
        return _ONES[n]
    if n < 100:
        tens, ones = divmod(n, 10)
        return _TENS[tens] + (" " + _ONES[ones] if ones else "")
    if n < 1000:
        hundreds, rest = divmod(n, 100)
        return _ONES[hundreds] + " hundred" + (" " + _int_to_words(rest) if rest else "")
    for value, name in _SCALES:
        if n >= value:
            count, rest = divmod(n, value)
            return f"{_int_to_words(count)} {name}" + (" " + _int_to_words(rest) if rest else "")
    return str(n)  # pragma: no cover — every n >= 1000 matches a scale


def _digits_to_words(digits: str) -> str:
    return " ".join(_ONES[int(d)] for d in digits)


def _number_to_words(token: str) -> str:
    """ "12" -> twelve, "3.5" -> three point five. Codes with a leading zero and
    numbers of 10+ digits (order / account numbers) are read digit by digit."""
    if "." in token:
        whole, frac = token.split(".", 1)
        return f"{_int_to_words(int(whole))} point {_digits_to_words(frac)}"
    if (len(token) > 1 and token[0] == "0") or len(token) >= 10:
        return _digits_to_words(token)
    return _int_to_words(int(token))


def _ordinal_to_words(n: int) -> str:
    words = _int_to_words(n).split(" ")
    last = words[-1]
    if last in _ORDINAL_ONES:
        words[-1] = _ORDINAL_ONES[last]
    elif last.endswith("y"):
        words[-1] = last[:-1] + "ieth"
    else:
        words[-1] = last + "th"
    return " ".join(words)


def _year_words(year: int) -> str:
    first, second = divmod(year, 100)
    if year % 1000 < 10:  # 2000-2009: "two thousand five"
        return _int_to_words(year)
    if second == 0:
        return _int_to_words(first) + " hundred"
    if second < 10:
        return _int_to_words(first) + " oh " + _ONES[second]
    return _int_to_words(first) + " " + _int_to_words(second)


def _decade_words(match: re.Match[str]) -> str:
    words = _year_words(int(match.group(1))).split(" ")
    last = words[-1]
    words[-1] = last[:-1] + "ies" if last.endswith("y") else last + "s"
    return " ".join(words)


def _money_to_words(match: re.Match[str]) -> str:
    symbol, amount, magnitude = match.group(1), match.group(3), match.group(4)
    one, many, minor_one, minor_many = _CURRENCIES.get(symbol or "rs", _CURRENCIES["rs"])
    if magnitude:
        return f"{_number_to_words(amount)} {_MAGNITUDES[magnitude.lower()]} {many}"
    whole, _, frac = amount.partition(".")
    major = f"{_int_to_words(int(whole))} {one if int(whole) == 1 else many}"
    if not frac or int(frac) == 0:
        return major
    if len(frac) > 2:  # $1.2345 is a rate, not cents
        return f"{_number_to_words(amount)} {many}"
    minor = int(frac.ljust(2, "0"))
    minor_words = f"{_int_to_words(minor)} {minor_one if minor == 1 else minor_many}"
    return minor_words if int(whole) == 0 else f"{major} {minor_words}"


def _time_to_words(match: re.Match[str]) -> str:
    hour, minute, half = int(match.group(1)), int(match.group(2)), match.group(3)
    if hour > 23 or minute > 59:  # a score or a ratio, not a time
        return f"{_int_to_words(hour)} to {_int_to_words(minute)}"
    suffix = f" {half.lower()}.m." if half else ""
    if minute == 0:
        return _int_to_words(hour) + (suffix or " o'clock")
    minutes = ("oh " + _ONES[minute]) if minute < 10 else _int_to_words(minute)
    return f"{_int_to_words(hour)} {minutes}{suffix}"


def _spoken_date(year: int, month: int, day: int) -> str | None:
    if not (1 <= month <= 12 and 1 <= day <= 31):
        return None
    return f"{_MONTHS[month - 1]} {_int_to_words(day)}, {_year_words(year)}"


def _iso_date_to_words(match: re.Match[str]) -> str:
    """ISO YYYY-MM-DD -> spoken date, e.g. 'January five, twenty twenty six' (m2)."""
    year, month, day = (int(g) for g in match.groups())
    return _spoken_date(year, month, day) or match.group(0)


def _slash_date_to_words(match: re.Match[str], american: bool) -> str:
    a, b, year = (int(g) for g in match.groups())
    # A part over 12 can only be the day; otherwise the voice's accent decides.
    month, day = (a, b) if (american and a <= 12) or b > 12 else (b, a)
    return _spoken_date(year, month, day) or match.group(0)


def _spell_address(text: str) -> str:
    text = re.sub(r"[\-]", " dash ", text)
    text = text.replace("_", " underscore ").replace("+", " plus ")
    text = text.rstrip("/").replace("/", " slash ").replace(".", " dot ")
    return re.sub(r"\bwww\b", "w w w", text, flags=re.IGNORECASE)


def _unit_to_words(match: re.Match[str]) -> str:
    number, (one, many) = match.group(1), _UNITS[match.group(2).lower()]
    return f"{_number_to_words(number)} {one if number == '1' else many}"


def _postcode_to_words(match: re.Match[str]) -> str:
    # Keep digits as digits inside the spelled form; the engine reads them.
    return " ".join(match.group(1) + match.group(2))


def normalize_text(text: str, american: bool = True) -> str:
    """Normalise English text for synthesis. Idempotent on plain prose.
    ``american``: 3/4/2026 is March 4 (US voice) or 3 April (British voice)."""
    if not text or not text.strip():
        return ""
    out = text.strip()
    # ASCII-ify punctuation the engine was not trained on.
    out = (
        out.replace("“", '"')
        .replace("”", '"')
        .replace("‘", "'")
        .replace("’", "'")
        .replace("—", " - ")  # em-dash: hyphen pause, NOT a comma
        .replace("–", "-" if re.search(r"\d\s?–\s?\d", out) else " - ")  # en-dash
        .replace("…", ". ")  # ellipsis: full-stop pause, NOT a comma
    )
    # Addresses first: their dots and digits are not sentences or numbers.
    out = _EMAIL_RE.sub(
        lambda m: f"{_spell_address(m.group(1))} at {_spell_address(m.group(2))}", out
    )
    out = _URL_RE.sub(lambda m: _spell_address(m.group(1)), out)
    # "St." — street vs saint (m2): "123 Main St." -> "Main Street";
    # a leading "St. John" -> "Saint John". Do the street case first.
    out = _STREET_ST_RE.sub(r"\1 Street", out)
    out = _REMAINING_ST_RE.sub("Saint", out)
    # Abbreviations (they contain periods that look like sentence ends).
    for abbr, full in _TITLES.items():
        out = re.sub(rf"\b{abbr}\.", full, out, flags=re.IGNORECASE)
    out = re.sub(r"\bMs\.", "Miss", out)  # not "5 ms."
    out = re.sub(r"\bno\.\s*(?=\d)", "number ", out, flags=re.IGNORECASE)  # not "I said no."
    out = re.sub(r"#\s?(?=\d)", "number ", out)
    # "etc." keeps its full stop when it also ends the sentence.
    out = re.sub(r"\betc\.(?=\s+[A-Z\"'(]|\s*$)", "etcetera.", out)
    out = re.sub(r"\betc\.", "etcetera", out)
    for abbr, full in _ABBREVIATIONS.items():
        out = re.sub(rf"\b{re.escape(abbr)}", full, out, flags=re.IGNORECASE)
    out = re.sub(r"\s&\s", " and ", out)
    out = re.sub(r"\b24/7\b", "twenty four seven", out)
    # Postcodes are set aside: their digits must stay digits (m3).
    codes: list[str] = []

    def _hold(match: re.Match[str]) -> str:
        codes.append(_postcode_to_words(match))
        return f"\x00{chr(0xE000 + len(codes) - 1)}\x00"

    out = _POSTCODE_RE.sub(_hold, out)
    out = _GROUPED_RE.sub(lambda m: m.group(0).replace(",", ""), out)
    out = _MONEY_RE.sub(_money_to_words, out)
    # Dates and times before plain numbers (m2): "2026-01-05" must not
    # become "twenty twenty six-one-five".
    out = _ISO_DATE_RE.sub(_iso_date_to_words, out)
    out = _DMY_DATE_RE.sub(lambda m: _slash_date_to_words(m, american), out)
    out = _TIME_RE.sub(_time_to_words, out)
    out = _RATIO_RE.sub(r"\1 to \2", out)  # a score: 3:2
    out = _RATIO_RE.sub(r"\1 to \2", out)  # a score: 3:2
    out = _HOUR_RE.sub(lambda m: f"{_int_to_words(int(m.group(1)))} {m.group(2).lower()}.m.", out)
    out = re.sub(r"(?<=\.m\.)\s?-\s?(?=\w)", " to ", out)  # 9am-5pm
    out = _PHONE_RE.sub(_phone_to_words, out)
    out = _VERSION_RE.sub(
        lambda m: " point ".join(_int_to_words(int(p)) for p in m.group(0).split(".")), out
    )
    out = _FRACTION_RE.sub(
        lambda m: (f"{m.group(1)} and " if m.group(1) else "") + _FRACTIONS[m.group(2)], out
    )
    out = _PERCENT_RE.sub(lambda m: f"{_number_to_words(m.group(1))} percent", out)
    out = _RANGE_RE.sub(r"\1 to \2", out)
    out = _NEGATIVE_RE.sub("minus ", out)
    out = _UNIT_RE.sub(_unit_to_words, out)
    out = _ORDINAL_RE.sub(lambda m: _ordinal_to_words(int(m.group(1))), out)
    out = _DECADE_RE.sub(_decade_words, out)
    out = _YEAR_RE.sub(lambda m: _year_words(int(m.group(0))), out)
    out = _NUMBER_RE.sub(lambda m: _number_to_words(m.group(0)), out)
    for i, code in enumerate(codes):
        out = out.replace(f"\x00{chr(0xE000 + i)}\x00", code)
    out = re.sub(r"\s+", " ", out).strip()
    return re.sub(r"\s+([,.!?;:])", r"\1", out)


def _phone_to_words(match: re.Match[str]) -> str:
    """Digit by digit, a comma (short pause) between the written groups."""
    raw = match.group(0)
    if sum(c.isdigit() for c in raw) < 9:
        return raw  # too short for a phone number: leave it to the number rules
    groups = [g for g in re.split(r"[ \-]", raw.lstrip("+")) if g]
    spoken = ", ".join(_digits_to_words(g) for g in groups)
    return ("plus " if raw.startswith("+") else "") + spoken
