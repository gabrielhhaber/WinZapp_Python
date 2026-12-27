"""Integration checks for the configurable spelling-error sound event."""

import hashlib
import json
from pathlib import Path
from tests.locales import load_strings, registered_locale_codes

from core.sound_system import SOUND_EVENTS


ROOT = Path(__file__).resolve().parents[1]
SOUNDS = ROOT / "client" / "sounds" / "default"

# What this event used to play: NVDA's waves/textError.wav — the sound NVDA
# itself plays for a spelling error — transcoded to Ogg Vorbis. With NVDA's
# spelling error alert on, the reader and the app produced the same buzz at the
# same moment and the two ran over each other. The digest is kept here so that
# putting that file back is caught by a test instead of by a user running both.
NVDA_TEXT_ERROR_OGG_SHA256 = "5f937b9705b24bc686d630d7d3e20da06adc34455ef0e8922fab640f8d1cb4a9"


def test_spelling_error_event_has_a_bundled_default_sound():
    assert ("spelling_error", "spelling_error.ogg") in SOUND_EVENTS

    manifest_path = SOUNDS / "default.pack.json"
    manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    relative_sound = manifest["events"]["spelling_error"]

    assert relative_sound == "spelling_error.ogg"
    assert (manifest_path.parent / relative_sound).is_file()


def test_the_default_cue_is_not_nvdas_text_error_sound():
    bundled = SOUNDS / "spelling_error.ogg"

    assert hashlib.sha256(bundled.read_bytes()).hexdigest() != NVDA_TEXT_ERROR_OGG_SHA256


def test_every_supported_language_names_the_spelling_error_event():
    for locale in registered_locale_codes():
        assert load_strings(locale).get("sound_event_spelling_error"), locale
