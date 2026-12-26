"""Editing one column must not silently replace the other ones."""
from src.review import review_values


def test_add_manual_translation_to_a_plain_transcript():
    item = dict(text="Hello", language="en", start=1, end=2, recognition_index=87,
                words=[{"start": 1, "end": 2, "word": "Hello"}])
    edited = review_values(item, "Hello", "Bonjour", "en", target_language="fr")
    assert edited["text"] == "Bonjour" and edited["source_text"] == "Hello"
    assert edited["source_language"] == "en" and edited["target_language"] == "fr"
    assert edited["translation_edited"] and not edited["translation_pending"]
    assert edited["recognition_index"] == 87 and edited["source_words"] == item["words"]
    assert "source_text" not in item


def test_third_track_does_not_erase_an_unchanged_translation_score():
    item = dict(source_text="salut", text="hi", source_language="fr", target_language="en",
                third_language="es", third_text="Hola", third_translation_index=90,
                translation_index=84, recognition_index=93)
    edited = review_values(item, "salut", "hi", "fr", target_language="en", third_text="¡Hola!")
    assert edited["third_edited"] and edited["third_translation_index"] is None
    assert edited["translation_index"] == 84 and edited["recognition_index"] == 93
    assert edited["revisions"][-1]["before"]["third_text"] == "Hola"
    assert edited["revisions"][-1]["after"]["third_text"] == "¡Hola!"
    assert "translation_edited" not in edited


def test_stale_translations_are_cleared_on_source_edit():
    item = dict(source_text="salut", text="hi", source_language="fr", target_language="en",
                third_language="es", third_text="Hola", third_translation_index=90)
    changed = review_values(item, "au revoir", "hi", "fr", target_language="en", third_text="Hola")
    assert changed["translation_pending"] and not changed["text"] and not changed["third_text"]
    changed = review_values(item, "au revoir", "goodbye", "fr", target_language="en", third_text="adiós")
    assert not changed["translation_pending"] and changed["third_text"] == "adiós"
