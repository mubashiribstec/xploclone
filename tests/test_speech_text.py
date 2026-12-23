"""What is SAID for what is typed (audit 2026-12-23: "I said no." was read as
"I said number", "$1,500" as "one dollars, five hundred", line breaks vanished)."""

from __future__ import annotations

import pytest

from api import lexicon
from api.chunking import split_pause, spoken_len
from api.text_pipeline import prepare_text, speech_plan


@pytest.mark.parametrize(
    ("typed", "said"),
    [
        ("I said no. Then I left.", "I said no. Then I left."),
        ("See No. 5 and no. 12.", "See number five and number twelve."),
        ("It costs $1,500 today.", "It costs one thousand five hundred dollars today."),
        ("You owe £1.", "You owe one pound."),
        ("£0.50 each, $1.01", "fifty pence each, one dollar one cent."),
        ("We have $5 million.", "We have five million dollars."),
        ("Pay Rs. 1,200 now", "Pay one thousand two hundred rupees now."),
        ("It weighs 3.5 kg.", "It weighs three point five kilograms."),
        ("Rates rose 3.5%.", "Rates rose three point five percent."),
        ("The meeting is at 5:05.", "The meeting is at five oh five."),
        ("Open 9am-5pm.", "Open nine a.m. to five p.m."),
        ("At 10:30am or 5:00 pm.", "At ten thirty a.m. or five p.m."),
        ("Since 2000 we grew.", "Since two thousand we grew."),
        ("Born in 1905 and 2015.", "Born in nineteen oh five and twenty fifteen."),
        ("The 1990s were good", "The nineteen nineties were good."),
        ("He came 1st and I came 22nd.", "He came first and I came twenty second."),
        ("Room for 10-15 people", "Room for ten to fifteen people."),
        ("It is -5 degrees", "It is minus five degrees."),
        ("Version 2.0.1", "Version two point zero point one."),
        ("Order #42 is late", "Order number forty two is late."),
        ("Won 3:2, open 24/7", "Won three to two, open twenty four seven."),
        ("Add 1 1/2 cups", "Add one and a half cups."),
        ("Tea, milk, etc. Then we go.", "Tea, milk, etcetera. Then we go."),
        ("Latency 5 ms. Good", "Latency five ms. Good."),
        ("Code 007", "Code zero zero seven."),
        ("The total is 12,345,678.", None),
        (
            "Call 0300 1234567.",
            "Call zero three zero zero, one two three four five six seven.",
        ),
        (
            "Email me at info@example.com or visit https://example.com/help.",
            "Email me at info at example dot com or visit example dot com slash help.",
        ),
        ("First point\nSecond point", "First point. Second point."),
    ],
)
def test_english_is_read_as_a_person_would(typed: str, said: str | None) -> None:
    out = prepare_text(typed, "en-US")
    if said is None:
        assert "million" in out and "," not in out and not any(c.isdigit() for c in out)
    else:
        assert out == said


def test_slash_dates_follow_the_accent() -> None:
    assert prepare_text("On 3/4/2026", "en-US") == "On March four, twenty twenty six."
    assert prepare_text("On 3/4/2026", "en-GB") == "On April three, twenty twenty six."
    assert "December twenty five" in prepare_text("On 25/12/2026", "en-US")  # only one reading


@pytest.mark.parametrize(
    ("typed", "said"),
    [
        ("فون 0300 123456", "فون صفر تین صفر صفر، ایک دو تین چار پانچ چھ"),
        ("15-20 لوگ", "پندرہ سے بیس لوگ"),
        ("-5 ڈگری", "منفی پانچ ڈگری"),
        ("سلام\nدوسری سطر", "سلام۔ دوسری سطر"),
    ],
)
def test_urdu_numbers_and_lines(typed: str, said: str) -> None:
    assert prepare_text(typed, "ur") == said


def test_pauses_travel_with_the_chunk_before_them() -> None:
    plan = speech_plan("Hello [pause] there. [pause 1.5s] Bye [pause 300ms]", "en-US")
    assert [split_pause(c) for c in plan] == [("Hello.", 0.6), ("there.", 1.5), ("Bye.", 0.3)]
    assert sum(spoken_len(c) for c in plan) == len("Hello.there.Bye.")
    assert split_pause(speech_plan("[pause 99] Hi", "en-US")[0]) == ("", 10.0)  # capped
    assert speech_plan("[pause] [pause 2]", "en-US") == []  # nothing to say


def test_pm_does_not_end_a_sentence_before_a_small_letter() -> None:
    plan = speech_plan("Come at 7 p.m. on Monday. Bye.", "en-US", first_sentence_alone=True)
    assert plan == ["Come at seven p.m. on Monday.", "Bye."]


def test_pronunciations_are_whole_words_in_one_pass() -> None:
    entries = [{"word": "CV", "say": "see vee"}, {"word": "vee", "say": "WRONG"}]
    assert lexicon.apply("My cv, not CVS.", entries) == "My see vee, not CVS."


def test_pronunciation_list_is_validated(tmp_path) -> None:
    ok = lexicon.put(tmp_path, "admin", {"en": [{"word": " Xplogent ", "say": "Explo jent"}]})
    assert ok["en"] == [{"word": "Xplogent", "say": "Explo jent"}]
    assert lexicon.get(tmp_path, "someone")["en"] == []  # each login has its own
    for bad in ([{"word": "a", "say": ""}], [{"word": "a", "say": "b"}, {"word": "A", "say": "c"}]):
        with pytest.raises(lexicon.LexiconError):
            lexicon.put(tmp_path, "admin", {"en": bad})
    assert lexicon.get(tmp_path, "admin") == ok  # a refused list changes nothing
