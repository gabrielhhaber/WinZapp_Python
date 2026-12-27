"""MainWindow._am_group_admin: group admins may delete anyone's message for everyone."""
import time
from types import SimpleNamespace

import inspect, main_window.groups as g

_cls = next(c for _, c in inspect.getmembers(g, inspect.isclass) if hasattr(c, "_am_group_admin"))


def _mw(perms=None):
    return SimpleNamespace(
        my_jid="5511999990000@s.whatsapp.net", my_lid="123456@lid",
        _phone_digits_equivalent=lambda a, b: a == b,
        _group_send_perms=perms or {},
        _GROUP_SEND_PERMS_MAX_AGE_SECONDS=24 * 3600,
    )


def _call(mw, chat):
    return _cls._am_group_admin(mw, chat)


def test_admin_from_participants():
    chat = {"remoteJid": "1@g.us", "groupMetadata": {"participants": [
        {"id": "5511999990000@s.whatsapp.net", "isAdmin": True}]}}
    assert _call(_mw(), chat) is True


def test_super_admin_flag_counts():
    chat = {"remoteJid": "1@g.us", "groupMetadata": {"participants": [
        {"id": "123456@lid", "isSuperAdmin": True}]}}
    assert _call(_mw(), chat) is True


def test_plain_member_is_not_admin():
    chat = {"remoteJid": "1@g.us", "groupMetadata": {"participants": [
        {"id": "5511999990000@s.whatsapp.net", "isAdmin": False}]}}
    assert _call(_mw({"1@g.us": {"announce": False, "am_admin": True, "t": int(time.time())}}), chat) is False


def test_recorded_verdict_when_chat_has_no_participants():
    chat = {"remoteJid": "1@g.us", "groupMetadata": {"announce": False}}
    mw = _mw({"1@g.us": {"announce": False, "am_admin": True, "t": int(time.time())}})
    assert _call(mw, chat) is True
    assert _call(_mw(), chat) is False
