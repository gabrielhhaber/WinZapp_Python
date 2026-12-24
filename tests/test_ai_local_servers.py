"""The servers a person can run besides Ollama and LM Studio (llama.cpp, Jan,
KoboldCpp...): the shared table, free model names, the optional key and the
address it belongs to. Synthetic data, fake transports, no window.
"""
import json

import pytest

from core import message_translation as mt
from core.ai_credentials import (
    CredentialError, CredentialStore, LocalCredentialStore, TranslationCredentialStore,
    apply_with_translation, local_credential,
)
from core.ai_media import config, local_llm, local_servers, service
from core.ai_media.errors import DescriptionError
from core.ai_media.local_url import normalize_url
from tests.test_ai_media_core import FakeResponse
from tests.test_ai_media_local import IMAGE, TEXT, Recorder, build, chat, prefs, run

LLAMA, JAN, OTHER = "local_llama_cpp", "local_jan", "local_openai_compatible"
JAN_URL = "http://localhost:1337/v1"


# ── the table ────────────────────────────────────────────────────────────

def test_every_server_is_offered_by_both_features_under_its_name():
    from ui.dialogs.translation_settings import ORDER
    for server in local_servers.available():
        spec = config.PROVIDERS[f"local_{server.id}"]
        assert spec.local and spec.name == server.name and spec.default_url == server.url
        assert ORDER.count(server.id) == 1 and mt.PROVIDER_NAMES[server.id] == server.name
        assert mt.default_url(server.id) == server.url and not mt.needs_key(server.id)
    assert config.PROVIDERS[OTHER].local and "custom_openai" in ORDER


def test_the_usual_addresses_are_on_this_computer_and_already_normalized():
    for server in local_servers.SERVERS:
        if server.url:
            assert normalize_url(server.url) == server.url
            assert server.url.startswith("http://localhost:")


def test_apple_only_servers_are_listed_only_on_a_mac():
    windows = {server.id for server in local_servers.available("win32")}
    mac = {server.id for server in local_servers.available("darwin")}
    assert mac - windows == {"mlx", "omlx"} and windows < mac
    assert {"ollama", "lm_studio", "llama_cpp", "jan", "koboldcpp"} <= windows


def test_a_text_only_server_is_not_asked_about_pictures():
    ready = prefs(models={"local_gpt4all": "Llama 3 8B Instruct"})
    assert config.chain(ready, "text", lambda p: False) == ["local_gpt4all"]
    assert config.chain(ready, "image", lambda p: False) == []


def test_a_server_without_a_usual_address_waits_for_one():
    from ui.dialogs.ai_local_provider_dialog import describe
    blank = prefs(models={OTHER: "m"})
    assert config.local_status(blank, OTHER) == "no_url"
    assert config.chain(blank, "image", lambda p: False) == []
    assert describe(lambda key: key, blank, OTHER) == "ai_error_local_no_url"
    # Half typed or wrong is not "none typed".
    assert describe(lambda key: key, blank, OTHER, "http://local host") == "ai_error_local_url"
    typed = prefs(models={OTHER: "m"}, local_urls={OTHER: "http://localhost:8000/v1"})
    assert config.local_status(typed, OTHER) == "ready"
    assert config.chain(typed, "image", lambda p: False) == [OTHER]


# ── model names ──────────────────────────────────────────────────────────

@pytest.mark.parametrize("name", [
    "Llama 3 8B Instruct", r"C:\models\qwen2.5-vl.gguf", "/Users/x/models/qwen.gguf",
    "docker.io/ai/smollm2:latest", "koboldcpp/Qwen2.5-VL",
])
def test_a_local_server_names_its_models_freely(name):
    assert prefs(models={LLAMA: name})["models"][LLAMA] == name
    assert [o.id for o in local_llm.installed_models({"data": [{"id": name}]})] == [name]
    settings = mt.TranslationSettings("llama_cpp", name, "Portuguese", "http://localhost:8080/v1")
    assert mt.translation_request(settings, "", "hi")[1].json["model"] == name


@pytest.mark.parametrize("name", ["", " x", "x\n", "a\x00b", "x" * 301, None, 5])
def test_an_unusable_model_name_is_refused(name):
    assert not config.valid_local_model(name)


def test_online_providers_keep_the_strict_model_names():
    assert not config.valid_model_for("openai", "a b") and not config.valid_model_for("groq", "/x")
    assert config.valid_model_for(LLAMA, "a b")
    with pytest.raises(DescriptionError):
        mt.translation_request(mt.TranslationSettings("openai", "a b", "Portuguese"), "k", "hi")


# ── the optional key ─────────────────────────────────────────────────────

def test_a_key_is_sent_only_when_there_is_one():
    assert build(JAN, IMAGE, key="secret", url=JAN_URL).headers == {"Authorization": "Bearer secret"}
    assert build(JAN, TEXT, key="", url=JAN_URL).headers == {}
    assert service.probe_request(JAN, "", "secret", JAN_URL) == (
        f"{JAN_URL}/models", {"Authorization": "Bearer secret"})
    http = Recorder(FakeResponse(data=b'{"data": [{"id": "m"}]}'))
    local_llm.fetch_models(JAN_URL, service.RequestToken(), session_factory=lambda: http, key="secret")
    assert http.calls[0][1]["headers"] == {"Authorization": "Bearer secret"}


def test_the_chain_finds_the_key_of_this_server_at_this_address(tmp_path):
    store = CredentialStore(tmp_path)
    store.set("openai", "online-key")
    apply_with_translation(store, {local_credential(JAN, JAN_URL): "jan-key"})

    def headers(url):
        http = Recorder(FakeResponse(data=json.dumps(chat("ok")).encode()))
        run(http, [JAN], key_for=store.get, endpoints={JAN: url})
        return http.calls[0][1]["headers"]

    assert headers(JAN_URL) == {"Authorization": "Bearer jan-key"}
    # Another address, another server: the key does not follow.
    assert headers("http://localhost:9999/v1") == {}
    assert headers("https://llm.example.org/v1") == {}


def test_an_unreadable_store_counts_as_no_key():
    def broken(name):
        raise CredentialError()
    assert service.local_key(broken, JAN, JAN_URL) == ""


def test_local_keys_stay_out_of_the_vaults_older_builds_read(tmp_path):
    store, name = CredentialStore(tmp_path), local_credential(JAN, JAN_URL)
    apply_with_translation(store, {"openai": "a", "grok": "b", name: "c"})
    assert store.saved() == {"openai"}
    assert TranslationCredentialStore(tmp_path).saved() == {"grok"}
    assert LocalCredentialStore(tmp_path).saved() == {name} and store.get(name) == "c"
    with pytest.raises(CredentialError):
        store.set(name, "x")
    apply_with_translation(store, {}, reset=True)
    assert store.get(name) == "" and store.saved() == frozenset()


# ── the settings window ──────────────────────────────────────────────────

def staged(opened, draft):
    from ui.dialogs.ai_local_settings import stage_key
    drafts, deleted = {}, set()
    stage_key(drafts, deleted, set(), JAN, opened, draft)
    return drafts, deleted


def test_what_the_window_did_to_the_key_is_staged():
    here, there = local_credential(JAN, JAN_URL), local_credential(JAN, "http://localhost:2/v1")
    none, old = {"url": JAN_URL, "key": ""}, {"url": JAN_URL, "key": "old"}
    assert staged(none, none) == ({}, set())
    assert staged(old, old) == ({}, set())
    assert staged(none, {"url": JAN_URL, "key": "new"}) == ({here: "new"}, set())
    assert staged(old, {"url": JAN_URL, "key": "new"}) == ({here: "new"}, set())
    assert staged(old, none) == ({}, {here})
    assert staged(old, {"url": "http://localhost:2/v1", "key": ""}) == ({}, {here})
    assert staged(old, {"url": "http://localhost:2/v1", "key": "new"}) == ({there: "new"}, {here})


@pytest.mark.parametrize("cleared_by_hand", [False, True])
def test_an_address_put_back_keeps_the_key_unless_the_user_cleared_it(cleared_by_hand):
    from ui.dialogs.ai_local_settings import stage_key
    here = local_credential(JAN, JAN_URL)
    away = {"url": "http://localhost:2/v1", "key": ""}
    none, old = {"url": JAN_URL, "key": ""}, {"url": JAN_URL, "key": "old"}
    drafts, deleted, moved = {}, set(), set()
    stage_key(drafts, deleted, moved, JAN, old, none if cleared_by_hand else away)
    if cleared_by_hand:
        stage_key(drafts, deleted, moved, JAN, none, away)
    stage_key(drafts, deleted, moved, JAN, away, none)
    assert deleted == ({here} if cleared_by_hand else set())


def test_a_saved_key_leaves_the_field_when_the_address_changes_and_a_typed_one_stays():
    from ui.dialogs.ai_local_provider_dialog import key_after_address_change
    assert key_after_address_change("saved", "saved", False) == ""
    assert key_after_address_change("typed", "saved", False) == "typed"
    assert key_after_address_change("typed", "", False) == "typed"


def test_undoing_an_edit_of_the_address_brings_the_saved_key_back():
    from ui.dialogs.ai_local_provider_dialog import key_after_address_change
    assert key_after_address_change("", "saved", True) == "saved"
    assert key_after_address_change("typed", "saved", True) == "typed"
    assert key_after_address_change("", "", True) == ""


# ── the settings window without a window ─────────────────────────────────

class Field:
    def __init__(self, value=""):
        self.value = value

    def GetValue(self):
        return self.value

    def ChangeValue(self, value):
        self.value = value

    def Enable(self, on=True):
        pass


def local_window(provider, url="", key="", saved=None):
    """AILocalProviderDialog's own methods on plain fields: (window, spoken)."""
    from types import SimpleNamespace
    from ui.dialogs.ai_local_provider_dialog import AILocalProviderDialog
    spoken = []

    class Stub:
        def __getattr__(self, name):
            return getattr(AILocalProviderDialog, name).__get__(self)

    window = Stub()
    window.__dict__.update(
        _provider=provider, _alive=True, _probe=None, _probe_generation=0, _result=None,
        _models_empty_key="ai_local_models_empty", _t=lambda name: name,
        main_window=SimpleNamespace(output=spoken.append),
        url=Field(url), key=Field(key), model=Field("m"), enabled=Field(True), status=Field(),
        get_models=Field(), _saved_key=(saved or {}).get("key", ""),
        _opened=saved or {"url": "", "key": ""},
        _initial={"models": {provider: "m"}, "local_urls": {provider: (saved or {}).get("url", "")}},
        _hide_key=lambda: None, _refresh_model_choices=lambda: None)
    window._init_model_catalog()
    return window, spoken


@pytest.mark.parametrize("action", ["_test", "_fetch_models"])
@pytest.mark.parametrize("url, key, sentence", [
    ("", "", "ai_error_local_no_url"), ("http://x y", "", "ai_error_local_url"),
    ("http://localhost:8000/v1", "two words", "ai_error_credentials")])
def test_what_stops_a_request_is_spoken_and_says_which_problem_it_is(action, url, key, sentence):
    window, spoken = local_window(OTHER, url, key)
    getattr(window, action)(None)
    assert spoken == [sentence] and window.status.value == sentence


def moved_window(url, key=""):
    from types import SimpleNamespace
    window, spoken = local_window(JAN, JAN_URL, "old", {"url": JAN_URL, "key": "old"})
    event = SimpleNamespace(Skip=lambda: None)
    window.url.value = url
    window._url_changed(event)
    window.key.value = key or window.key.value
    window._describe()
    return window, spoken, event


def test_a_key_that_leaves_with_its_address_is_shown_and_spoken_on_ok():
    window, spoken, event = moved_window("http://localhost:2/v1")
    assert window.key.value == "" and window.status.value == "ai_local_key_removed"
    assert spoken == []         # not over what is being typed
    window._ok(event)
    assert spoken == ["ai_local_key_removed"] and window.values()["key"] == ""


@pytest.mark.parametrize("url, key", [(JAN_URL, ""), ("http://localhost:2/v1", "new")])
def test_nothing_is_said_when_the_address_came_back_or_a_new_key_was_typed(url, key):
    window, spoken, event = moved_window(url, key)
    window._ok(event)
    assert spoken == [] and window.values()["key"] == (key or "old")


def test_a_key_saved_before_any_address_stays_when_the_address_is_typed():
    from types import SimpleNamespace
    window, spoken = local_window(OTHER, "", "mine", {"url": "", "key": "mine"})
    window.url.value = "http://localhost:8000/v1"
    window._url_changed(SimpleNamespace(Skip=lambda: None))
    window._ok(SimpleNamespace(Skip=lambda: None))
    assert window.values()["key"] == "mine" and spoken == []


def test_a_model_with_no_other_name_is_listed_once():
    from core.ai_media.model_catalog import ModelOption
    assert ModelOption("llama3.2:3b", "llama3.2:3b").label == "llama3.2:3b"
    assert ModelOption("gpt-4.1", "GPT-4.1").label == "GPT-4.1 (gpt-4.1)"


# ── message translation through the same servers ─────────────────────────

@pytest.mark.parametrize("url, direct", [
    ("http://localhost:11434/v1", True), ("http://127.0.0.1:11434/v1", True),
    ("https://llm.example.org/v1", False)])
def test_translation_reaches_a_server_on_this_computer_without_a_proxy(monkeypatch, url, direct):
    """The proxy would see the message and the key."""
    settings = mt.TranslationSettings("ollama", "m", "Portuguese", url)
    assert mt.translation_request(settings, "key", "hi")[1].loopback is direct
    anthropic = mt.TranslationSettings("custom_anthropic", "m", "Portuguese", url)
    assert mt.translation_request(anthropic, "key", "hi")[1].loopback is direct
    http = Recorder(FakeResponse(data=b'{"data": [{"id": "m"}]}'))
    monkeypatch.setattr(local_llm.tls_trust, "create_session", lambda: http)
    mt.list_models(settings, "key", service.RequestToken())
    assert http.trust_env is not direct


@pytest.mark.parametrize("url, direct", [
    ("http://localhost:5000", True), ("http://[::1]:5000", True),
    ("http://192.168.0.9:5000", False), ("https://translate.example.org", False)])
def test_libretranslate_on_this_computer_is_reached_without_a_proxy_too(url, direct):
    from core.text_translation import services
    request, _ = services.build_request("libretranslate", "key", "hi", "pt", base_url=url)
    assert request.loopback is direct


def test_a_saved_address_no_longer_accepted_can_still_be_corrected():
    """The window compares with it: raising there left it unable to open."""
    saved = mt.TranslationSettings("custom_openai", "m", "Portuguese", "https://a.test/x%20y")
    usable = mt.TranslationSettings("custom_openai", "m", "Portuguese", "https://a.test/v1")
    assert mt.saved_identity(saved) == (None, "m")
    assert mt.saved_identity(usable) == mt.model_test_identity(usable) != mt.saved_identity(saved)


def translation_window(url, provider="custom_openai"):
    """TranslationSettingsDialog's own request on plain fields: what it said."""
    from types import SimpleNamespace
    from ui.dialogs.translation_settings import TranslationSettingsDialog
    spoken = []

    class Stub:
        def __getattr__(self, name):
            return getattr(TranslationSettingsDialog, name).__get__(self)

    window = Stub()
    window.__dict__.update(
        _token=None, _alive=True, _t=lambda name: name, status=Field(), url=Field(url), key=Field(),
        model=Field("m"), language=Field("Portuguese"), region=Field(), automatic=Field(False),
        limit=Field(0), scope=SimpleNamespace(GetSelection=lambda: 0),
        age=SimpleNamespace(GetSelection=lambda: 0), display=SimpleNamespace(GetSelection=lambda: 0),
        _provider=lambda: provider, _local_device=lambda: "", _get_key=lambda name: "",
        _speak_output=SimpleNamespace(output=spoken.append))
    return window, spoken


@pytest.mark.parametrize("url, sentence", [
    ("", "ai_error_local_no_url"), ("http://example.test/v1", "ai_error_local_url")])
def test_the_translation_window_says_which_problem_the_address_has(url, sentence):
    window, spoken = translation_window(url)
    window._get_models(None)
    assert spoken == [sentence] and window.status.value == sentence


def test_the_translation_window_reads_a_blank_address_as_the_usual_one_and_speaks_the_result(monkeypatch):
    from ui.dialogs import translation_settings as module
    jobs = []
    monkeypatch.setattr(module, "submit", lambda work, done: jobs.append(done))
    monkeypatch.setattr(module.wx, "CallAfter", lambda f, *args: f(*args))
    window, spoken = translation_window("", "ollama")
    assert window._values()[0].base_url == "http://localhost:11434/v1"
    window._test(None)
    jobs[0]("Olá!", None)
    assert spoken == ["Olá!"] and window.status.value == "Olá!"


def test_a_name_no_vault_takes_is_refused_before_anything_is_written(tmp_path):
    store = CredentialStore(tmp_path)
    with pytest.raises(CredentialError):
        apply_with_translation(store, {"openai": "a", "nobody": "b"})
    assert store.saved() == frozenset()
