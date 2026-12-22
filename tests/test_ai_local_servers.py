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
            assert normalize_url(server.url) == server.url == mt.normalized_base(server.url)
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
    assert describe(lambda key: key, blank, OTHER) == "ai_local_no_url"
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
    stage_key(drafts, deleted, JAN, opened, draft)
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
