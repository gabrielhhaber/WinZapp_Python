"""Actual PO/MO text in the three presence views, without accounts or windows."""
import datetime
import functools
import json
import polib
import pytest

from core import i18n, locale_format, translation_catalog
import core.contact_presence as presence
from core.locale_format import get_date_format, get_datetime_format, get_time_format
from main_window.chat_events import ChatEventsMixin
from tests.locales import CATALOGS_DIR, registered_locale_codes
from tests.test_contact_presence_freshness import Owner, PN
from tests.test_contact_presence_views import views
from ui.conversation_panel.conversation_info import ConversationInfoMixin
from ui.dialogs.conversation_data_dialog import ConversationDataDialog


@pytest.fixture
def clock(monkeypatch):
    real = datetime.datetime
    frozen = real(2026, 10, 7, 18, 42)

    class Clock(real):
        @classmethod
        def now(cls, tz=None):
            return frozen

    monkeypatch.setattr(datetime, "datetime", Clock)
    monkeypatch.setattr(presence.time, "monotonic", lambda: 100)
    return frozen


@pytest.fixture(params=("fallback", "24h", "12h"))
def region(request, monkeypatch):
    # Windows regional settings take precedence over the UI language. Never
    # let the developer's or CI runner's own settings choose test expectations.
    date, time = {"fallback": (None, None), "24h": ("%d/%m/%Y", "%H:%M"),
                  "12h": ("%m/%d/%Y", "%I:%M %p")}[request.param]
    monkeypatch.setattr(locale_format, "_windows_date_strftime", lambda: date)
    monkeypatch.setattr(locale_format, "_windows_time_strftime", lambda: time)
    return request.param


# A catalog takes about half a second to read and hundreds of cases share it:
# each is parsed once per test run of this file, and so is what I18n read from it.
_READ = {}


@functools.lru_cache(maxsize=None)
def _catalog(locale):
    return polib.pofile(str(CATALOGS_DIR / locale / "LC_MESSAGES/winzapp.po"))


@pytest.fixture(scope="module", autouse=True)
def _forget_catalogs():
    yield
    _READ.clear()
    _catalog.cache_clear()


@pytest.fixture(params=registered_locale_codes())
def catalog(request):
    return request.param, _catalog(request.param)


@pytest.fixture(params=("po", "mo"))
def runtime(request, catalog, tmp_path, monkeypatch):
    locale, po = catalog
    read = _READ.setdefault((locale, request.param), {})
    if request.param == "po":
        client = CATALOGS_DIR.parent / "client"
        monkeypatch.setattr(translation_catalog, "_is_frozen", lambda: False)
    else:
        # Compile only into pytest's synthetic resource directory. The installed
        # app and its translations are never inspected or modified.
        client = tmp_path / "client"
        if not read:
            folder = client / "languages" / locale / "LC_MESSAGES"
            folder.mkdir(parents=True)
            (folder / "winzapp.mo").write_bytes(po.to_binary())
            keys = {e.msgctxt: e.msgid for e in _catalog("en-US") if e.msgctxt and not e.obsolete}
            (client / "languages/winzapp.keys").write_text(json.dumps(keys), encoding="utf-8")
        monkeypatch.setattr(translation_catalog, "_is_frozen", lambda: True)
    monkeypatch.setattr(translation_catalog, "resource_path", lambda *parts: str(client.joinpath(*parts)))
    monkeypatch.setattr(i18n, "_TRANSLATIONS_CACHE", read)
    owner = Owner()
    panel, dialog, button, text, layouts = views(owner)
    owner.settings = {"general": {"language": locale}}
    owner.i18n = i18n.I18n(owner)
    dialog._i18n = owner.i18n
    for key in ("presence_online", "online_status", "presence_unavailable",
                "presence_last_seen", "last_seen_today", "last_seen_yesterday", "last_seen_date"):
        assert owner.i18n.t(key) != key, f"Missing or fuzzy presence text: {locale}/{key}"
    return owner, panel, dialog, button, text, layouts


@pytest.mark.parametrize("case", ("online", "today", "yesterday", "older", "withheld", "expired"))
def test_real_localized_presence_in_button_shortcut_and_dialog(runtime, clock, case, region):
    owner, panel, dialog, button, text, layouts = runtime
    days = {"today": 0, "yesterday": 1, "older": 7}.get(case, 0)
    seen = clock - datetime.timedelta(days=days)
    data = {"lastKnownPresence": "unavailable", "lastSeen": int(seen.timestamp())}
    if case == "online":
        data["lastKnownPresence"] = "available"
    elif case == "withheld":
        data["lastSeen"] = None
    presence.merge(owner, PN, data, now=0 if case == "expired" else 100)
    ConversationInfoMixin._refresh_presence_note(panel, PN)
    ConversationInfoMixin._refresh_presence_note(panel, PN)
    spoken = ChatEventsMixin._presence_announcement_for_chat(owner, panel.conversation)
    ConversationDataDialog._populate_personal_unsafe(dialog, {})

    if case in ("withheld", "expired"):
        expected_note = "Contact"
        expected_spoken = owner.i18n.t("presence_unavailable")
        assert owner.i18n.t("online_status") not in text.text.splitlines()
    elif case == "online":
        expected_note = owner.i18n.t("online_status")
        expected_spoken = owner.i18n.t("presence_online")
        assert expected_note in text.text.splitlines()
    else:
        key = {"today": "last_seen_today", "yesterday": "last_seen_yesterday", "older": "last_seen_date"}[case]
        # Use Windows formats when available, otherwise the catalog's formats.
        expected_note = owner.i18n.t(key).format(
            date=seen.strftime(get_date_format(owner.i18n.t("date_fmt"))),
            time=seen.strftime(get_time_format(owner.i18n.t("time_fmt"))))
        time_format = (get_time_format(owner.i18n.t("time_fmt")) if days == 0
                       else get_datetime_format(owner.i18n.t("datetime_fmt")))
        expected_spoken = owner.i18n.t("presence_last_seen").format(time=seen.strftime(time_format))
        assert expected_note in text.text.splitlines()

    expected_button = expected_note if case in ("withheld", "expired") else f"Contact, {expected_note}"
    assert button.text == expected_button
    assert spoken == expected_spoken and spoken != "presence_unavailable"
    assert "{time}" not in spoken and "{date}" not in button.text
    assert button.writes == len(layouts) == 1 and button.focuses == 0
    if owner.settings["general"]["language"] == "tr-TR":
        # Check the words actually rendered, independently of the catalog
        # lookup used above, including region overrides of Turkish defaults.
        time, old, yesterday = {
            "fallback": ("18:42", "30.09.2026", "06.10.2026"),
            "24h": ("18:42", "30/09/2026", "06/10/2026"),
            "12h": ("06:42 PM", "09/30/2026", "10/06/2026"),
        }[region]
        notes = {"online": "Çevrimiçi", "today": f"Son görülme bugün {time}",
                 "yesterday": f"Son görülme dün {time}",
                 "older": f"Son görülme {old} {time}",
                 "withheld": "Contact", "expired": "Contact"}
        announcements = {"online": "Çevrimiçi", "today": f"Son görülme {time}",
                         "yesterday": f"Son görülme {yesterday} {time}",
                         "older": f"Son görülme {old} {time}",
                         "withheld": "Şu anda durum bilgisi yok",
                         "expired": "Şu anda durum bilgisi yok"}
        assert button.text == (notes[case] if case in ("withheld", "expired") else f"Contact, {notes[case]}")
        assert spoken == announcements[case]
