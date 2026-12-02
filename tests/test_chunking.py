"""Unit tests for sentence chunking (api/chunking.py)."""

from api.chunking import chunk_text, split_sentences


def test_split_sentences() -> None:
    assert split_sentences("Hello world. How are you? Fine!") == [
        "Hello world.",
        "How are you?",
        "Fine!",
    ]


def test_split_lowercase_sentences() -> None:
    # Lowercase sentence starts still split (m4).
    assert split_sentences("hello world. this is lowercase. Another One.") == [
        "hello world.",
        "this is lowercase.",
        "Another One.",
    ]


def test_split_blank() -> None:
    assert split_sentences("   ") == []


def test_short_text_is_one_chunk() -> None:
    assert chunk_text("Hello world. Short text.") == ["Hello world. Short text."]


def test_long_text_splits_at_sentences() -> None:
    text = " ".join(f"Sentence number {i} is here." for i in range(30))
    chunks = chunk_text(text, max_chunk_chars=100)
    assert len(chunks) > 1
    assert all(len(c) <= 100 for c in chunks)
    assert " ".join(chunks).replace("  ", " ") == text


def test_no_chunk_is_silently_truncated() -> None:
    text = "First sentence here. Second sentence here. Third sentence here."
    chunks = chunk_text(text, max_chunk_chars=1000)
    assert "".join(chunks) == text


def test_very_long_sentence_splits() -> None:
    text = "word " * 200
    chunks = chunk_text(text.strip() + ".", max_chunk_chars=100)
    assert all(len(c) <= 100 for c in chunks)
    assert len(chunks) > 1


def test_first_sentence_alone_for_streaming() -> None:
    """2026-12-02: streaming paths make the first sentence its own chunk, so
    the first audio is ready after one sentence, not after the whole text."""
    from api.chunking import chunk_text

    text = "Hello there. This is the second sentence. And a third one."
    assert chunk_text(text) == [text]  # file generation: one natural chunk
    assert chunk_text(text, first_sentence_alone=True) == [
        "Hello there.",
        "This is the second sentence. And a third one.",
    ]
    assert chunk_text("Only one sentence.", first_sentence_alone=True) == ["Only one sentence."]
    urdu = "السلام علیکم۔ آج موسم اچھا ہے۔ شکریہ۔"
    assert chunk_text(urdu, first_sentence_alone=True)[0] == "السلام علیکم۔"
    long_first = "word " * 120 + "end. Second."
    chunks = chunk_text(long_first, max_chunk_chars=100, first_sentence_alone=True)
    assert all(len(c) <= 100 for c in chunks) and chunks[-1] == "Second."
