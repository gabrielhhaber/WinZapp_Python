from main_window.chat_actions import sends_chat_delete


def test_a_group_is_deleted_only_locally_on_wppconnect():
    assert sends_chat_delete("1@g.us", False) is False


def test_a_group_delete_reaches_the_phone_on_neonize():
    assert sends_chat_delete("1@g.us", True) is True


def test_a_person_chat_is_always_sent():
    assert sends_chat_delete("1@s.whatsapp.net", False) is True
    assert sends_chat_delete("1@lid", True) is True
