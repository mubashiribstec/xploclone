"""Urdu text pipeline (2026-12-02). Measured problem it fixes: digits in Urdu
were turned into English words, and the Urdu engine misreads bare digits."""

from __future__ import annotations

import pytest

from api.chunking import chunk_text, split_sentences
from api.text_pipeline import prepare_text
from api.urdu_text import URDU_0_99, normalize_urdu, number_to_urdu


@pytest.mark.parametrize(
    ("n", "words"),
    [
        (0, "صفر"),
        (23, "تئیس"),
        (99, "ننانوے"),
        (100, "ایک سو"),
        (123, "ایک سو تئیس"),
        (1500, "ایک ہزار پانچ سو"),
        (2026, "دو ہزار چھبیس"),
        (250000, "دو لاکھ پچاس ہزار"),
        (1234567, "بارہ لاکھ چونتیس ہزار پانچ سو سڑسٹھ"),
        (30000000, "تین کروڑ"),
        (2000000000, "دو ارب"),
    ],
)
def test_number_to_urdu(n: int, words: str) -> None:
    assert number_to_urdu(n) == words


def test_table_has_100_distinct_words() -> None:
    assert len(URDU_0_99) == 100 and len(set(URDU_0_99)) == 100


def test_normalize_urdu_numbers_currency_percent_time() -> None:
    out = normalize_urdu("قیمت Rs. 1,500 ہے، رعایت 12.5% ہے۔ ملاقات ۵:۳۰ پر، یا 6:00 بجے۔")
    assert "ایک ہزار پانچ سو روپے" in out
    assert "بارہ اعشاریہ پانچ فیصد" in out
    assert "پانچ بج کر تیس منٹ" in out
    assert "چھ بجے" in out
    assert not any(ch.isdigit() for ch in out)


def test_urdu_never_goes_through_the_english_normaliser() -> None:
    out = prepare_text("میرا نمبر 123 ہے [laugh]", "ur")
    assert "one" not in out and "hundred" not in out
    assert "ایک سو تئیس" in out
    assert "[laugh]" not in out  # Chatterbox tags are stripped for Urdu


def test_english_pipeline_unchanged() -> None:
    assert "one hundred twenty three" in prepare_text("My number is 123.", "en-US")


def test_urdu_sentences_split_on_urdu_punctuation() -> None:
    assert split_sentences("السلام علیکم۔ آج موسم اچھا ہے؟ ہاں! بالکل۔") == [
        "السلام علیکم۔",
        "آج موسم اچھا ہے؟",
        "ہاں!",
        "بالکل۔",
    ]
    long = " ".join(["یہ ایک لمبا جملہ ہے جس میں بہت سارے الفاظ ہیں۔"] * 20)
    chunks = chunk_text(long)
    assert all(c.endswith("۔") for c in chunks)  # split at sentence ends, not mid-sentence
