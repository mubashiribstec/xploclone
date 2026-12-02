"""Urdu text normalisation for synthesis (2026-12-02).

Why: the English pipeline (api/normalize.py) turned digits inside Urdu
text into ENGLISH words ("میرا نمبر 123" -> "... one hundred twenty three"),
and OmniVoice itself misreads bare digits in Urdu — measured: "میرا نمبر 123
ہے" was heard by Whisper as "... 53 ...", "5 بجے" as nonsense. So numbers
are spelled out in Urdu words here, in the South Asian system used in
Pakistan (سو, ہزار, لاکھ, کروڑ, ارب).

Spellings of 1-99 are the common standard forms; a few have accepted
variants (e.g. 51 اکیاون / اکاون). The speech model reads either; a native
speaker should still review this table (owner).
"""

from __future__ import annotations

import re

URDU_0_99: tuple[str, ...] = (
    "صفر", "ایک", "دو", "تین", "چار", "پانچ", "چھ", "سات", "آٹھ", "نو",
    "دس", "گیارہ", "بارہ", "تیرہ", "چودہ", "پندرہ", "سولہ", "سترہ", "اٹھارہ", "انیس",
    "بیس", "اکیس", "بائیس", "تئیس", "چوبیس", "پچیس", "چھبیس", "ستائیس", "اٹھائیس", "انتیس",
    "تیس", "اکتیس", "بتیس", "تینتیس", "چونتیس", "پینتیس", "چھتیس", "سینتیس", "اڑتیس", "انتالیس",
    "چالیس", "اکتالیس", "بیالیس", "تینتالیس", "چوالیس", "پینتالیس", "چھیالیس", "سینتالیس",
    "اڑتالیس", "انچاس",
    "پچاس", "اکیاون", "باون", "ترپن", "چوون", "پچپن", "چھپن", "ستاون", "اٹھاون", "انسٹھ",
    "ساٹھ", "اکسٹھ", "باسٹھ", "تریسٹھ", "چونسٹھ", "پینسٹھ", "چھیاسٹھ", "سڑسٹھ", "اڑسٹھ", "انہتر",
    "ستر", "اکہتر", "بہتر", "تہتر", "چوہتر", "پچہتر", "چھہتر", "ستتر", "اٹھہتر", "اناسی",
    "اسی", "اکیاسی", "بیاسی", "تراسی", "چوراسی", "پچاسی", "چھیاسی", "ستاسی", "اٹھاسی", "نواسی",
    "نوے", "اکانوے", "بانوے", "ترانوے", "چورانوے", "پچانوے", "چھیانوے", "ستانوے",
    "اٹھانوے", "ننانوے",
)  # fmt: skip
assert len(URDU_0_99) == 100

# South Asian scale, largest first.
_SCALES: tuple[tuple[int, str], ...] = (
    (1_000_000_000, "ارب"),
    (10_000_000, "کروڑ"),
    (100_000, "لاکھ"),
    (1_000, "ہزار"),
    (100, "سو"),
)


def number_to_urdu(n: int) -> str:
    """Non-negative integer -> Urdu words. 123 -> "ایک سو تئیس"."""
    if n < 0:
        return "منفی " + number_to_urdu(-n)
    if n < 100:
        return URDU_0_99[n]
    words: list[str] = []
    for value, name in _SCALES:
        if n >= value:
            count, n = divmod(n, value)
            words.append(f"{number_to_urdu(count)} {name}")
    if n:
        words.append(URDU_0_99[n])
    return " ".join(words)


# Eastern Arabic-Indic (Urdu/Persian) and Arabic-Indic digits -> ASCII.
_DIGIT_MAP = str.maketrans("۰۱۲۳۴۵۶۷۸۹٠١٢٣٤٥٦٧٨٩", "01234567890123456789")
_GROUPED_RE = re.compile(r"(?<=\d)[,٬](?=\d)")  # 1,000 / 1,00,000 / Urdu thousands sep
_CURRENCY_RE = re.compile(r"(?:Rs\.?|PKR|₨)\s*(\d+(?:\.\d+)?)", re.IGNORECASE)
_PERCENT_RE = re.compile(r"(\d+(?:\.\d+)?)\s*[%٪]")
_TIME_RE = re.compile(r"\b(\d{1,2}):(\d{2})\b")
_DECIMAL_RE = re.compile(r"(\d+)[.٫](\d+)")
_INT_RE = re.compile(r"\d+")


def _decimal_words(whole: str, frac: str) -> str:
    # 3.75 -> "تین اعشاریہ سات پانچ" (digits after the point one by one)
    return f"{number_to_urdu(int(whole))} اعشاریہ " + " ".join(URDU_0_99[int(d)] for d in frac)


def _number_words(token: str) -> str:
    if "." in token:
        whole, frac = token.split(".", 1)
        return _decimal_words(whole, frac)
    return number_to_urdu(int(token))


def normalize_urdu(text: str) -> str:
    """Spell out numbers, currency, percentages and times in Urdu words."""
    text = text.translate(_DIGIT_MAP)
    text = _GROUPED_RE.sub("", text)
    text = _CURRENCY_RE.sub(lambda m: f"{_number_words(m.group(1))} روپے", text)
    text = _PERCENT_RE.sub(lambda m: f"{_number_words(m.group(1))} فیصد", text)
    text = _TIME_RE.sub(
        lambda m: (
            f"{number_to_urdu(int(m.group(1)))} بجے"
            if int(m.group(2)) == 0
            else f"{number_to_urdu(int(m.group(1)))} بج کر {number_to_urdu(int(m.group(2)))} منٹ"
        ),
        text,
    )
    text = _DECIMAL_RE.sub(lambda m: _decimal_words(m.group(1), m.group(2)), text)
    text = _INT_RE.sub(lambda m: number_to_urdu(int(m.group(0))), text)
    return re.sub(r"\s+", " ", text).strip()
