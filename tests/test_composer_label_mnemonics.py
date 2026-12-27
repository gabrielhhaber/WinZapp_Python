from tests.locales import load_strings, registered_locale_codes

COMPOSER_LABELS = ("type_message", "type_message_group")


def _locales():
    for locale in registered_locale_codes():
        yield locale, load_strings(locale)


def _mnemonic(text):
    i = text.find("&")
    if i < 0 or i == len(text) - 1:
        return None
    return text[i + 1].upper()


class TestTheComposerKeyDoesNotMoveWithGroupState:
    def test_every_composer_label_offers_the_same_key(self):
        for name, translations in _locales():
            found = {k: _mnemonic(translations[k]) for k in COMPOSER_LABELS}
            assert len(set(found.values())) == 1, (name, found)

    def test_no_composer_label_drops_its_key(self):
        for name, translations in _locales():
            for key in COMPOSER_LABELS:
                assert _mnemonic(translations[key]) is not None, (name, key)


class TestTheDisabledChannelLabelHasNoKey:
    def test_a_key_on_a_disabled_field_would_do_nothing(self):
        for name, translations in _locales():
            assert _mnemonic(translations["channel_read_only"]) is None, name


class TestTheNoticeLabelsHaveNoKey:
    """When a group takes no message the label is the notice, shown where the
    hidden field was: an Alt key on it would only jump to the next control."""

    def test_the_notices_carry_no_mnemonic(self):
        for name, translations in _locales():
            for key in ("group_admins_only", "group_send_blocked_left"):
                assert _mnemonic(translations[key]) is None, (name, key)


class TestTheAttachButtonHasNoAltKey:
    def test_alt_a_does_not_open_the_attach_menu(self):
        """Reported: Alt+A opened the attach menu, whose shortcut is
        Ctrl+Shift+A. "Adicionar &anexo" made Alt+A press the button; like
        its siblings (Enviar, Gravar, Emoji) it carries no mnemonic."""
        for name, translations in _locales():
            assert _mnemonic(translations["add_attachment"]) is None, name
