"""Gemini rollover, call audio routing, and microphone privacy."""
import asyncio
import base64
from contextlib import asynccontextmanager, suppress
import json
from types import SimpleNamespace
from unittest.mock import Mock

import pytest

from core import call_audio as audio_module, live_translation as translation_module
from core.call_audio import CALL_SAMPLE_RATE, CallAudioConfig, CallAudioSession
from core.live_translation import (
    DUCK_HOLD_SECONDS, INPUT_BYTES, LiveTranslationDirection, MICROPHONE_DUCKED_GAIN, MODEL,
    OUTPUT_RATE, RESUME_SECONDS, mix_translation)
from core.live_translation_languages import language_defaults
from main_window.call_translation import CallTranslationMixin, _is_group_call


class Socket:
    def __init__(self, first_message=None):
        self.messages = asyncio.Queue()
        self.sent = asyncio.Queue()
        self.messages.put_nowait(first_message if first_message is not None else {"setupComplete": {}})

    async def recv(self):
        return json.dumps(await self.messages.get())

    async def send(self, message):
        self.sent.put_nowait(json.loads(message))


class Worker:
    """A direction that opens no connection."""

    def __init__(self, key, language, rate, callback, play=None, room=None, duck=False):
        self.language, self.play = language, play
        self.feed, self.stop, self.set_muted = Mock(return_value=True), Mock(), Mock()
        self.take = Mock(side_effect=lambda size: b"\x00\x08" * (size // 2))
        self.start = Mock()


def message(pcm):
    return {"serverContent": {"modelTurn": {"parts": [{"inlineData": {
        "mimeType": "audio/pcm;rate=24000", "data": base64.b64encode(pcm).decode("ascii")}}]}}}


class Speaker:
    """A device that has room for a frame each time it is asked."""

    def __init__(self):
        self.frames, self.rates = [], set()

    def play(self, _, pcm, rate):
        self.frames.append(pcm)
        self.rates.add(rate)

    def room(self):
        return 0.02

    def heard(self):
        return b"".join(self.frames).replace(b"\0\0", b"")


async def until(condition, seconds=5):
    async with asyncio.timeout(seconds):
        while not condition():
            await asyncio.sleep(0.005)


async def setup_as_seen_by_google(socket):
    return (await asyncio.wait_for(socket.sent.get(), 1))["setup"]


async def test_goaway_reuses_latest_resumable_handle_with_the_same_language():
    sockets = asyncio.Queue()
    speaker = Speaker()

    @asynccontextmanager
    async def connect(uri, **kwargs):
        socket = Socket()
        sockets.put_nowait(socket)
        yield socket

    published = asyncio.Queue()
    direction = LiveTranslationDirection(
        "fake", "ar", OUTPUT_RATE, lambda _, state: published.put_nowait(state),
        play=speaker.play, room=speaker.room, connector=connect)
    task = asyncio.create_task(direction._reconnect())
    try:
        first = await asyncio.wait_for(sockets.get(), 1)
        setup = await setup_as_seen_by_google(first)
        assert setup["model"] == f"models/{MODEL}"
        assert setup["generationConfig"]["translationConfig"]["targetLanguageCode"] == "ar"
        assert setup["sessionResumption"] == {}
        assert setup["contextWindowCompression"] == {"slidingWindow": {}}
        assert await asyncio.wait_for(published.get(), 1) == "connecting"
        assert await asyncio.wait_for(published.get(), 1) == "ready"

        pcm = b"\x22\x00" * (INPUT_BYTES // 2)
        assert direction.feed(pcm, 16000)
        sent = (await asyncio.wait_for(first.sent.get(), 1))["realtimeInput"]["audio"]
        assert sent["mimeType"] == "audio/pcm;rate=16000"
        assert base64.b64decode(sent["data"]) == pcm

        translated = b"\x33\x33" * (OUTPUT_RATE // 50)
        first.messages.put_nowait(message(translated))
        await until(lambda: translated[-2:] in speaker.heard())
        assert speaker.rates == {OUTPUT_RATE}

        for handle, resumable in [("old", True), ("latest", True), ("unusable", False)]:
            first.messages.put_nowait({"sessionResumptionUpdate": {
                "resumable": resumable, "newHandle": handle}})
        first.messages.put_nowait({"goAway": {"timeLeft": "20s"}})
        second = await asyncio.wait_for(sockets.get(), 1)
        resumed = await setup_as_seen_by_google(second)
        assert resumed["sessionResumption"] == {"handle": "latest"}
        assert resumed["generationConfig"] == setup["generationConfig"]
    finally:
        direction.stop()
        with suppress(asyncio.CancelledError):
            await asyncio.wait_for(task, 1)


async def test_rejected_resume_reconnects_once_without_the_old_handle():
    sockets = asyncio.Queue()
    attempt = 0

    @asynccontextmanager
    async def connect(uri, **kwargs):
        nonlocal attempt
        attempt += 1
        socket = Socket({"error": "invalid resumption token"} if attempt == 2 else None)
        sockets.put_nowait(socket)
        yield socket

    direction = LiveTranslationDirection("fake", "en", OUTPUT_RATE, Mock(), connector=connect)
    task = asyncio.create_task(direction._reconnect())
    try:
        first = await asyncio.wait_for(sockets.get(), 1)
        await setup_as_seen_by_google(first)
        first.messages.put_nowait({"sessionResumptionUpdate": {
            "resumable": True, "newHandle": "expired"}})
        first.messages.put_nowait({"goAway": {}})
        second = await asyncio.wait_for(sockets.get(), 1)
        assert (await setup_as_seen_by_google(second))["sessionResumption"] == {"handle": "expired"}
        third = await asyncio.wait_for(sockets.get(), 2)
        assert (await setup_as_seen_by_google(third))["sessionResumption"] == {}
    finally:
        direction.stop()
        with suppress(asyncio.CancelledError):
            await asyncio.wait_for(task, 1)


async def test_local_translation_plays_while_the_socket_upload_is_waiting():
    sending = asyncio.Event()
    speaker = Speaker()
    never_sent = asyncio.Event()

    class SlowSocket(Socket):
        async def send(self, payload):
            if "realtimeInput" in json.loads(payload):
                sending.set()
                await never_sent.wait()
            await super().send(payload)

    socket = SlowSocket()
    ready = asyncio.Event()
    direction = LiveTranslationDirection(
        "fake", "ar", OUTPUT_RATE,
        lambda _, state: ready.set() if state == "ready" else None,
        play=speaker.play, room=speaker.room)
    direction._player = asyncio.create_task(direction._play_audio())
    task = asyncio.create_task(direction._run_socket(socket, 0))
    try:
        await asyncio.wait_for(ready.wait(), 1)
        direction.feed(bytes(INPUT_BYTES), 16000)
        await asyncio.wait_for(sending.wait(), 1)
        sample = b"\x42\x42"
        socket.messages.put_nowait(message(sample * (OUTPUT_RATE // 4)))
        await until(lambda: sample in speaker.heard())
    finally:
        direction.stop()
        task.cancel()
        with suppress(asyncio.CancelledError):
            await task


@pytest.mark.parametrize("both", [False, True])
def test_routes_are_independent_and_desktop_audio_never_reaches_gemini(monkeypatch, both):
    monkeypatch.setattr(audio_module, "LiveTranslationDirection", Worker)
    sio = Mock()
    audio = CallAudioSession(sio, CallAudioConfig(session="test"), sounddevice_module=object())
    audio._input_stream = object()
    peer_audio, local_mic = b"\x11\x00" * 960, b"\x00\x04" * 960
    assert audio.start_live_translation("fake", "ar", "en" if both else "", Mock())
    incoming, *outgoing = audio.live_translation
    assert incoming.language == "ar"
    audio.enqueue_remote_audio(peer_audio, 16000)
    incoming.feed.assert_called_once_with(peer_audio, 16000)
    assert audio._output_queue.empty()

    incoming.play(incoming, b"\x33\x00", OUTPUT_RATE)
    assert audio._output_queue.get_nowait().pcm == b"\x33\x00"
    audio._desktop_audio = SimpleNamespace(take=lambda size: bytes(size), volume=100)
    audio._emit_microphone_frame(local_mic, "")
    emitted = sio.emit.call_args.args[1]
    if both:
        (sender,) = outgoing
        assert sender.language == "en"
        sender.feed.assert_called_once_with(local_mic, CALL_SAMPLE_RATE)
        # Interpreted at once, while the user is still talking, over their
        # lowered voice.
        sender.take.assert_called_once_with(len(local_mic))
        voice, interpreter = 0x400, 0x800
        for _ in range(20):
            audio._emit_microphone_frame(local_mic, "")
        mixed = base64.b64decode(sio.emit.call_args.args[1]["pcm"])
        assert int.from_bytes(mixed[-2:], "little") == pytest.approx(
            interpreter + voice * MICROPHONE_DUCKED_GAIN, abs=2)
        # With nothing to interpret the voice comes back untouched.
        sender.take.side_effect, sender.take.return_value = None, None
        for _ in range(150):
            audio._emit_microphone_frame(local_mic, "")
        assert base64.b64decode(sio.emit.call_args.args[1]["pcm"]) == local_mic
        count = sender.feed.call_count
        audio.set_microphone_muted(True)
        audio._emit_microphone_frame(local_mic, "")
        assert sender.feed.call_count == count
        assert base64.b64decode(sio.emit.call_args.args[1]["pcm"]) == bytes(len(local_mic))
    else:
        assert not outgoing
        assert base64.b64decode(emitted["pcm"]) == local_mic

    assert audio.stop_live_translation()
    incoming.play(incoming, peer_audio, OUTPUT_RATE)
    assert audio._output_queue.empty()
    audio.enqueue_remote_audio(peer_audio, 16000)
    assert audio._output_queue.get_nowait().pcm == peer_audio


def test_mute_clears_pending_pcm_and_retires_the_socket_generation():
    direction = LiveTranslationDirection("fake", "ar", OUTPUT_RATE, Mock())
    direction._ready = True
    assert direction.feed(b"\x10\x00", 16000)
    direction._output.push(b"\x20\x00" * 960, 0)
    assert direction.take(960)[-2:] == b"\x20\x00"
    direction.set_muted(True)
    assert not direction._input and direction._output.take(2, 1.0) is None
    assert direction.take(2) is None
    assert not direction.feed(b"\x40\x00", 16000)
    direction.set_muted(False)
    assert direction._generation == 2
    assert not direction.feed(b"\x40\x00", 16000)


async def test_the_speaker_gets_what_it_has_played_after_a_late_wakeup(monkeypatch):
    """The device sets the pace, however late or early this thread wakes up."""
    rooms = iter((0.24, 0.0, 0.02, 0.13))
    played = []
    direction = LiveTranslationDirection(
        "fake", "ar", OUTPUT_RATE, Mock(), play=lambda _, pcm, rate: played.append(pcm),
        room=lambda: next(rooms))
    direction._ready = True
    counts = []

    async def sleep(_):
        counts.append(len(played))
        if len(counts) == 4:
            direction.stop()

    monkeypatch.setattr(translation_module, "asyncio", SimpleNamespace(sleep=sleep))
    await direction._play_audio()
    # Silence as well, or the reservoir would run dry between two phrases.
    assert counts == [12, 12, 13, 19]
    assert set(played) == {bytes(OUTPUT_RATE // 50 * 2)}


async def test_the_lowered_original_voice_starts_with_a_reserve(monkeypatch):
    size = OUTPUT_RATE // 50 * 2
    played, now = [], 1.0
    direction = LiveTranslationDirection(
        "fake", "ar", OUTPUT_RATE, Mock(), duck=True,
        play=lambda _, pcm, rate: played.append(pcm), room=lambda: 0.02)
    direction._ready = True
    voice = b"\x00\x04" * (size // 2)

    async def sleep(_):
        nonlocal now
        now += 0.02
        tick = len(played)
        # 60 ms packets, the third of them 40 ms late.
        if tick in (0, 3, 8, 9):
            direction.feed(voice * 3, OUTPUT_RATE)
        if tick == 13:
            direction.stop()

    monkeypatch.setattr(translation_module, "asyncio", SimpleNamespace(sleep=sleep))
    monkeypatch.setattr(translation_module, "time", SimpleNamespace(monotonic=lambda: now))
    direction.feed(voice * 3, OUTPUT_RATE)
    await direction._play_audio()
    heard = [pcm == voice for pcm in played]
    assert heard.index(True) == heard.count(False)


def fill_reserve(audio, frame):
    """Push what the call asks for; bounded, so that no bug can hang the suite."""
    for _ in range(100):
        if audio._translated_audio_room() < 0.02:
            return
        audio._output_buffer.push(frame)
    pytest.fail("the reserve never fills")


@pytest.mark.parametrize("neonize", [False, True])
def test_a_translated_call_keeps_a_deep_reserve_that_nothing_drops(monkeypatch, neonize):
    import numpy as np

    monkeypatch.setattr(audio_module, "LiveTranslationDirection", Worker)
    audio = CallAudioSession(Mock(), CallAudioConfig(session="test", neonize_audio=neonize),
                             sounddevice_module=object())
    audio._input_stream = audio._output_stream = object()
    reservoir, reserve = audio._output_buffer, audio_module.CALL_OUTPUT_TRANSLATION_RESERVE_MS
    assert audio.start_live_translation("fake", "ar", "", Mock())
    try:
        frame = np.ones(CALL_SAMPLE_RATE // 50, dtype=np.float32)
        fill_reserve(audio, frame)
        assert reservoir.buffered_samples == CALL_SAMPLE_RATE * reserve // 1000
        # A busy window can hold the player this long before a word is cut.
        out = np.zeros(CALL_SAMPLE_RATE * (reserve - 20) // 1000, dtype=np.float32)
        assert reservoir.fill(out) and out[-1] == 1 and reservoir.underruns == 0
        # The refill target can grow past the reserve; it must stay reachable.
        inner = getattr(reservoir, "_legacy", reservoir)
        inner._target_samples = inner._max_target_samples
        reservoir.reset()
        fill_reserve(audio, frame)
        assert reservoir.fill(np.zeros(480, dtype=np.float32)) and inner._priming is False
        assert reservoir.dropped_samples == 0
        # Frames on their way to the reservoir count as already there.
        reservoir.reset()
        empty = audio._translated_audio_room()
        audio._output_queue.put_nowait(object())
        assert audio._translated_audio_room() == pytest.approx(
            empty - audio_module.CALL_FRAME_MS / 1000)
        audio._output_queue.get_nowait()
        # Opening the device again keeps the capacity, or the reserve would be
        # dropped as fast as it is filled.
        reservoir.configure(CALL_SAMPLE_RATE)
        fill_reserve(audio, frame)
        assert reservoir.dropped_samples == 0
        audio._output_stream = None
        assert audio._translated_audio_room() == 0
    finally:
        audio.stop_live_translation()
    for _ in range(40):
        reservoir.push(frame)
    cap = audio_module.output_buffer_profile(neonize)[2]
    assert reservoir.buffered_samples == CALL_SAMPLE_RATE * cap // 1000


@pytest.mark.parametrize("neonize", [False, True])
def test_stopping_the_translation_leaves_no_delay_in_the_call(monkeypatch, neonize):
    """Audio comes in as fast as it is played, so a reserve left behind would
    delay the other person's voice for the rest of the call."""
    import numpy as np

    monkeypatch.setattr(audio_module, "LiveTranslationDirection", Worker)
    audio = CallAudioSession(Mock(), CallAudioConfig(session="test", neonize_audio=neonize),
                             sounddevice_module=object())
    audio._input_stream = audio._output_stream = object()
    frame, out = np.ones((2, CALL_SAMPLE_RATE // 50), dtype=np.float32)

    def standing_delay():
        for _ in range(100):
            audio._output_buffer.push(frame)
            audio._output_buffer.fill(out)
        return audio._output_buffer.buffered_samples

    untranslated = standing_delay()
    assert audio.start_live_translation("fake", "ar", "", Mock())
    fill_reserve(audio, frame)
    assert audio._output_buffer.buffered_samples > untranslated
    audio.live_translation[0].play(audio.live_translation[0], b"\x33\x00", OUTPUT_RATE)
    assert audio.stop_live_translation()
    assert audio._output_queue.empty()
    assert standing_delay() == untranslated


async def test_a_reconnect_neither_cuts_the_translation_nor_loses_new_speech():
    sockets, speaker, states = asyncio.Queue(), Speaker(), []
    reconnect = asyncio.Event()

    @asynccontextmanager
    async def connect(uri, **kwargs):
        if not sockets.empty() or states:
            await reconnect.wait()
        socket = Socket()
        sockets.put_nowait(socket)
        yield socket

    direction = LiveTranslationDirection(
        "fake", "ar", OUTPUT_RATE, lambda _, state: states.append(state),
        play=speaker.play, room=speaker.room, connector=connect)
    reconnect.set()
    task = asyncio.create_task(direction._reconnect())
    try:
        first = await asyncio.wait_for(sockets.get(), 1)
        await setup_as_seen_by_google(first)
        await until(lambda: direction._ready)
        reconnect.clear()
        speech = b"\x00\x10" * (OUTPUT_RATE // 2)
        first.messages.put_nowait(message(speech))
        first.messages.put_nowait({"goAway": {}})
        await until(lambda: not direction._ready)
        # Still ours: the call's untranslated audio must not come in now.
        said = b"\x55\x05" * (INPUT_BYTES // 2)
        assert direction.feed(said, 16000)
        await until(lambda: speaker.heard().count(b"\x00\x10") >= OUTPUT_RATE // 2 - 2 * OUTPUT_RATE // 200)
        reconnect.set()
        second = await asyncio.wait_for(sockets.get(), 1)
        await setup_as_seen_by_google(second)
        sent = (await asyncio.wait_for(second.sent.get(), 1))["realtimeInput"]["audio"]
        assert base64.b64decode(sent["data"]) == said
        assert states == ["connecting", "ready"]
    finally:
        direction.stop()
        with suppress(asyncio.CancelledError):
            await asyncio.wait_for(task, 1)


def test_a_reconnect_that_takes_too_long_gives_the_original_audio_back(monkeypatch):
    now = 100.0
    monkeypatch.setattr(translation_module, "time", SimpleNamespace(monotonic=lambda: now))
    published = Mock()
    direction = LiveTranslationDirection("fake", "ar", OUTPUT_RATE, published, play=Mock())
    direction._state = "ready"
    direction._resume_until = now + RESUME_SECONDS
    direction._resume_expired()
    published.assert_not_called()
    assert direction.feed(b"\x40\x00", 16000)
    now += RESUME_SECONDS
    assert not direction.feed(b"\x40\x00", 16000)
    assert direction.take(2) is None
    direction._resume_expired()
    published.assert_called_once_with(direction, "reconnecting")


async def test_a_session_that_is_not_replaced_in_time_is_announced(monkeypatch):
    """By the timer the lost socket leaves behind, without anybody asking."""
    monkeypatch.setattr(translation_module, "RESUME_SECONDS", 0.05)
    states = []
    direction = LiveTranslationDirection(
        "fake", "ar", OUTPUT_RATE, lambda _, state: states.append(state))
    socket = Socket()
    socket.messages.put_nowait({"goAway": {}})
    await direction._run_socket(socket, 0)
    assert states == ["ready"]
    await until(lambda: len(states) > 1)
    assert states == ["ready", "reconnecting"]


@pytest.mark.parametrize("error", [RuntimeError, ValueError])
async def test_a_player_that_fails_ends_the_translation_instead_of_going_silent(error):
    states = []

    @asynccontextmanager
    async def connect(uri, **kwargs):
        yield Socket()

    def broken_speaker(*_):
        raise error("speaker")

    direction = LiveTranslationDirection(
        "fake", "ar", OUTPUT_RATE, lambda _, state: states.append(state),
        play=broken_speaker, room=lambda: 0.02, connector=connect)
    direction.start()
    try:
        await until(lambda: "failed" in states)
    finally:
        direction.stop()
        await asyncio.to_thread(direction._thread.join, 5)
    assert not direction._thread.is_alive()


async def test_speech_older_than_the_resume_time_is_not_sent():
    socket = Socket()
    direction = LiveTranslationDirection("fake", "ar", OUTPUT_RATE, Mock())
    old, new = b"\x11\x01" * (INPUT_BYTES // 2), b"\x22\x02" * (INPUT_BYTES // 2)
    now = translation_module.time.monotonic()
    direction._input.extend([(now - RESUME_SECONDS - 1, old, 16000), (now, new, 16000)])
    task = asyncio.create_task(direction._send_audio(socket, 0))
    try:
        sent = (await asyncio.wait_for(socket.sent.get(), 5))["realtimeInput"]["audio"]
        assert base64.b64decode(sent["data"]) == new
    finally:
        direction.stop()
        await asyncio.wait_for(task, 5)


async def test_translation_left_over_from_a_lost_session_is_not_played_later(monkeypatch):
    direction = LiveTranslationDirection(
        "fake", "ar", OUTPUT_RATE, Mock(), play=Mock(), room=lambda: 0.02)
    direction._output.push(b"\x20\x20" * OUTPUT_RATE, 0)

    async def sleep(_):
        direction._stopped.set()

    monkeypatch.setattr(translation_module, "asyncio", SimpleNamespace(sleep=sleep))
    await direction._play_audio()
    direction._play.assert_not_called()
    assert direction._output.buffered_seconds == 0


async def test_statistics_are_logged_and_hold_no_speech_language_or_key(monkeypatch, caplog):
    monkeypatch.setattr(translation_module, "STATS_SECONDS", 0.0)
    direction = LiveTranslationDirection("secret-key", "ar", OUTPUT_RATE, Mock(), play=Mock())
    direction._output.push(b"\x20\x20" * OUTPUT_RATE, 0)
    with caplog.at_level("INFO"):
        task = asyncio.create_task(direction._send_audio(Socket(), 0))
        try:
            await until(lambda: caplog.records)
        finally:
            direction.stop()
            await asyncio.wait_for(task, 5)
    assert caplog.messages[0] == ("[call translation] incoming: buffered=1.00s peak=1.00s gaps=0 "
                                  "hurried=0.00s dropped=0.00s")


async def test_silence_follows_a_phrase_when_the_call_delivers_nothing(monkeypatch):
    monkeypatch.setattr(translation_module, "SILENCE_AFTER_SECONDS", 0.05)
    socket = Socket()
    direction = LiveTranslationDirection("fake", "ar", OUTPUT_RATE, Mock(), play=Mock())
    direction._ready = True
    phrase = b"\x55\x05" * (INPUT_BYTES // 2)
    direction.feed(phrase, 16000)
    task = asyncio.create_task(direction._send_audio(socket, 0))
    try:
        sent = [(await asyncio.wait_for(socket.sent.get(), 1))["realtimeInput"]["audio"]["data"]
                for _ in range(3)]
        assert [base64.b64decode(data) for data in sent] == [phrase, bytes(INPUT_BYTES), bytes(INPUT_BYTES)]
    finally:
        direction.stop()
        await asyncio.wait_for(task, 1)


@pytest.mark.parametrize("room", ["quiet", "noisy"])
def test_the_other_person_hears_the_interpreter_while_the_user_keeps_talking(room):
    """No pause is needed, and background noise can't hold the interpreter back."""
    import numpy as np

    audio = CallAudioSession(Mock(), CallAudioConfig(session="test"), sounddevice_module=object())
    outgoing = LiveTranslationDirection("fake", "en", CALL_SAMPLE_RATE, Mock())
    outgoing._ready = True
    audio._live_translation = (Mock(), outgoing)
    size = CALL_SAMPLE_RATE // 50
    microphone = np.full(size, 1000 if room == "quiet" else 200, dtype="<i2").tobytes()
    sent = audio._transport.send_microphone = Mock()

    def peer_hears():
        audio._emit_microphone_frame(microphone, "")
        # Mid-frame: the interpreter's last 5 ms are faded out.
        return int(np.frombuffer(sent.call_args.args[0], dtype="<i2")[size // 2])

    assert peer_hears() == np.frombuffer(microphone, dtype="<i2")[0]
    outgoing._output.push(np.full(size * 50, 8000, dtype="<i2").tobytes(), 0)
    assert min(peer_hears() for _ in range(50)) >= 8000
    assert outgoing._input[-1][1] == microphone
    # The voice stays down over a short pause of the interpreter, then returns.
    voice = int(np.frombuffer(microphone, dtype="<i2")[0])
    assert max(peer_hears() for _ in range(round(DUCK_HOLD_SECONDS / 0.02) - 1)) <= voice * 0.2
    assert [peer_hears() for _ in range(80)][-1] == voice


def test_language_preferences_reuse_both_codes_and_validate_older_settings():
    assert language_defaults({}, "ar") == ("ar", "", False)
    assert language_defaults({}, "en-US") == ("en", "", False)
    saved = {"mine": "pt-PT", "peer": "zh-Hant", "duck": True}
    assert language_defaults(saved, "ar") == ("pt-PT", "zh-Hant", True)
    assert language_defaults({"mine": [], "peer": {}}, "tr-TR") == ("tr", "", False)


def test_ducking_keeps_original_audio_and_restores_it_when_translation_pauses():
    import numpy as np

    original = np.full(480, 1000, dtype="<i2").tobytes()
    translation = np.full(480, 2000, dtype="<i2").tobytes()
    untouched, gain = mix_translation(original, None, 1)
    assert untouched == original
    mixed, lower = mix_translation(original, translation, gain)
    result = np.frombuffer(mixed, dtype="<i2")
    assert result[0] == 3000
    assert 2000 < result[-1] < 3000
    recovering, higher = mix_translation(original, None, lower)
    samples = np.frombuffer(recovering, dtype="<i2")
    assert lower < higher < 1
    assert 0 < samples[0] < samples[-1] < 1000


@pytest.mark.parametrize("flag", ["is_group", "translation_group"])
def test_a_call_that_becomes_a_group_stops_translating_and_hides_the_button(flag):
    audio = SimpleNamespace(running=True, live_translation=(object(),), stop_live_translation=Mock())
    button = Mock()
    owner = SimpleNamespace(
        voice_call_window_translation_button=button, voice_call_window_mute_button=Mock(),
        _call_audio_session=audio, _voice_call_last_announced_state="ACTIVE",
        output=Mock(), i18n=SimpleNamespace(t=lambda key: key),
    )
    CallTranslationMixin._sync_live_translation_button(owner, {})
    button.Show.assert_called_with(False)
    CallTranslationMixin._sync_live_translation_button(owner, {"call_id": "single"})
    button.Show.assert_called_with(True)
    CallTranslationMixin._sync_live_translation_button(owner, {flag: True})
    audio.stop_live_translation.assert_called_once_with()
    button.Show.assert_called_with(False)


def test_group_detection_handles_a_roster_received_before_the_call_connected():
    active = {"call_id": "call"}
    owner = SimpleNamespace(_call_rosters={"call": ["p@s.whatsapp.net", "p@lid"]},
                            _chat_jids_equivalent=lambda a, b: a.partition("@")[0] == b.partition("@")[0])
    assert not _is_group_call(owner, active)
    owner._call_rosters["call"].append("q@s.whatsapp.net")
    assert _is_group_call(owner, active)
    owner._call_rosters.clear()
    assert _is_group_call(owner, active)
