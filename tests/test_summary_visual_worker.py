"""The pictures and videos step of an AI summary (ui/conversation_panel/summary_visual.py):
the plan, the consent per kind, the worker, its failures and what the transcript reads.
No window and no request: stubs for the provider chain."""
import types

import pytest

from core.ai_media.errors import DescriptionError
from core.ai_media.summary_context import enrich_text
from core.ai_media.summary_visual import MAX_VISUAL_DESCRIPTIONS
import ui.conversation_panel.summary_visual as sv
from ui.conversation_panel.summary_voice import SummaryVoiceMixin, VoiceOutcome

JID = "5511999990000@s.whatsapp.net"


def media(mid, kind="imageMessage", caption=""):
    inner = {"mimetype": "image/jpeg" if kind == "imageMessage" else "video/mp4"}
    if caption:
        inner["caption"] = caption
    return {"key": {"id": mid, "fromMe": False}, "messageType": kind, "message": {kind: inner}}


class _Panel(sv.SummaryVisualMixin, SummaryVoiceMixin):
    def __init__(self, locked=False):
        self.outputs = []
        self.consents = []
        self.conversation = {"remoteJid": JID}
        self.main_window = types.SimpleNamespace(
            i18n=types.SimpleNamespace(t=lambda key: key, language="en"),
            key=b"k" * 32, output=lambda text, **_kw: self.outputs.append(text),
            is_chat_hidden_by_vault=lambda _jid: False, is_chat_locked=lambda _jid: locked,
            _shutting_down=False)

    def _ai_settings(self):
        return types.SimpleNamespace(), {"order": ["gemini"], "disabled": [], "profile": "balanced",
                                         "video_frames": "several", "enabled": True, "kinds": {}}

    def _ai_loader(self, snapshot, kind, path, key):
        return lambda operation: b"bytes"

    def _run_summary_voice(self, run):
        return run.worker(run, lambda *_a, **_kw: None)


@pytest.fixture
def chain(monkeypatch):
    """run_chain answering "desc <id>"; ``fail`` maps a message id to a category."""
    state = types.SimpleNamespace(calls=[], fail={})

    class _Store:
        def __init__(self, _dir):
            pass

        def saved(self):
            return {"gemini"}

        def get(self, provider):
            return "key"

    def fake_run_chain(operation, providers, models, key_for, prepared, history, question, instr, profile, **_kw):
        mid = prepared.mid
        state.calls.append((mid, list(providers), profile))
        if mid in state.fail:
            raise DescriptionError(state.fail[mid])
        return f"desc {mid}", providers[0]

    monkeypatch.setattr(sv, "CredentialStore", _Store)
    monkeypatch.setattr(sv.ai_config, "chain", lambda config, kind, has_key, prefer=None: ["gemini"])
    monkeypatch.setattr(sv.ai_config, "models_for", lambda config, kind: {"gemini": "model"})
    monkeypatch.setattr(sv.ai_config, "endpoints", lambda config: {})
    monkeypatch.setattr(sv.ai_config, "has_local", lambda providers: False)
    monkeypatch.setattr(sv, "run_chain", fake_run_chain)
    monkeypatch.setattr(sv, "cached_media_path", lambda t, i: f"/x/{i}")
    monkeypatch.setattr(sv, "prepare_media", lambda kind, data, mime, profile, frames: types.SimpleNamespace(mid=None))
    return state


def _prepare_by_id(monkeypatch):
    """prepare_media cannot see the message: the stub loader tells which id is next."""
    current = {}

    def loader_factory(self, snapshot, kind, path, key):
        mid = snapshot["key"]["id"]
        return lambda operation: current.__setitem__("mid", mid) or b"bytes"

    monkeypatch.setattr(_Panel, "_ai_loader", loader_factory)
    monkeypatch.setattr(sv, "prepare_media",
                        lambda kind, data, mime, profile, frames: types.SimpleNamespace(mid=current["mid"]))


def _run(panel, messages, outcome=None, granted=("image", "video"), plan=None):
    outcome = outcome or VoiceOutcome()
    plan = plan or (messages, 0, ["image", "video"])
    done = []
    panel._summary_visual_step(JID, outcome, plan, set(granted), True, done.append)
    return outcome, done


def test_pictures_and_videos_are_described_in_order_and_kept_for_the_session(chain, monkeypatch):
    _prepare_by_id(monkeypatch)
    panel = _Panel()
    outcome, done = _run(panel, [media("1"), media("2", "videoMessage")])
    assert outcome.visuals == {"1": "desc 1", "2": "desc 2"} and done == [outcome]
    assert [c[0] for c in chain.calls] == ["1", "2"] and {c[2] for c in chain.calls} == {"fast"}
    assert panel._summary_visual_cache() == {(JID, "1"): "desc 1", (JID, "2"): "desc 2"}
    assert outcome.visual_failed == 0


def test_a_locked_chat_keeps_nothing_between_summaries(chain, monkeypatch):
    _prepare_by_id(monkeypatch)
    panel = _Panel(locked=True)
    outcome, _done = _run(panel, [media("1")])
    assert outcome.visuals == {"1": "desc 1"} and panel._summary_visual_cache() == {}


def test_a_declined_kind_is_not_sent_and_stays_a_marker(chain, monkeypatch):
    _prepare_by_id(monkeypatch)
    panel = _Panel()
    outcome, done = _run(panel, [media("1"), media("2", "videoMessage")], granted=("image",))
    assert [c[0] for c in chain.calls] == ["1"] and outcome.visuals == {"1": "desc 1"}
    assert outcome.visual_failed == 1 and done == [outcome]


def test_when_nothing_is_described_the_limit_is_not_announced_but_counted(chain):
    panel = _Panel()
    outcome, done = _run(panel, [media("1")], granted=(), plan=([media("1")], 2, ["image"]))
    assert outcome.visual_failed == 3 and outcome.visual_over_limit == 0 and done == [outcome]


def test_nothing_granted_runs_nothing_and_goes_on(chain):
    panel = _Panel()
    outcome, done = _run(panel, [media("1")], granted=())
    assert chain.calls == [] and done == [outcome] and outcome.visual_failed == 1


def test_a_failing_one_is_counted_and_the_next_still_runs(chain, monkeypatch):
    _prepare_by_id(monkeypatch)
    chain.fail["1"] = "server"
    panel = _Panel()
    outcome, _done = _run(panel, [media("1"), media("2")])
    assert outcome.visuals == {"2": "desc 2"} and outcome.visual_failed == 1


def test_a_failure_the_next_would_repeat_ends_the_run_and_says_why(chain, monkeypatch):
    _prepare_by_id(monkeypatch)
    chain.fail["1"] = "quota"
    panel = _Panel()
    outcome, _done = _run(panel, [media("1"), media("2")])
    assert [c[0] for c in chain.calls] == ["1"] and outcome.visuals == {}
    assert panel.outputs == ["ai_error_quota"]


def test_the_over_limit_count_travels_with_the_outcome(chain, monkeypatch):
    _prepare_by_id(monkeypatch)
    panel = _Panel()
    outcome, done = _run(panel, [media("1")], plan=([media("1")], 4, ["image"]))
    assert outcome.visual_over_limit == 4 and outcome.visuals == {"1": "desc 1"} and done == [outcome]


def test_a_description_saved_with_the_message_or_kept_is_not_asked_again(chain, monkeypatch):
    panel = _Panel()
    panel._summary_visual_cache()[(JID, "7")] = "kept"
    monkeypatch.setattr(sv, "saved_description", lambda msg, kind: "saved" if msg["key"]["id"] == "8" else "")
    assert panel._summary_visual_known(JID, media("7")) == "kept"
    assert panel._summary_visual_known(JID, media("8")) == "saved"
    assert panel._summary_visual_known(JID, media("9")) == ""
    assert panel._summary_visual_known(JID, {"key": {"id": "1"}, "messageType": "conversation"}) == ""


def test_the_transcript_reads_the_description_with_the_caption():
    assert enrich_text(media("1"), "[Image]", "a cat on a sofa") == "[Image: a cat on a sofa]"
    assert enrich_text(media("1", caption="look"), "look", "a cat") == "[Image: a cat] look"
    assert enrich_text(media("1"), "[Image]") == "[Image]"          # nothing known: the marker stays
    assert enrich_text(media("2", "videoMessage"), "[Video]", "a dog runs") == "[Video: a dog runs]"


def test_plan_asks_only_for_pictures_and_videos_a_provider_takes(chain, monkeypatch):
    panel = _Panel()
    monkeypatch.setattr(sv.ai_config, "offered_kind", lambda msg, config, saved: "image" if msg["messageType"] == "imageMessage" else None)
    rows = [media(str(n)) for n in range(MAX_VISUAL_DESCRIPTIONS + 2)] + [media("v", "videoMessage")]
    to_run, over, kinds = panel._summary_visual_plan(rows, JID, panel._ai_settings()[1])
    assert len(to_run) == MAX_VISUAL_DESCRIPTIONS and over == 2 and kinds == ["image"]
    assert to_run[-1]["key"]["id"] == str(MAX_VISUAL_DESCRIPTIONS + 1)
