"""What an automatic transcription does when the graphics card is busy.

A game or another program holding the video memory makes a model load fail, or
land in shared memory and slow both down. Settings > Local transcription chooses:
wait (default), use the processor, or use the card anyway. Decided from the free
video memory, not from guessing which program is running. Only the automatic
queue asks; a transcription the user starts by hand never waits.

The need is estimated from the model file plus working memory, not from the
catalogue's minimums: those are safe figures for choosing a download, and
large-v3 (listed far above 4 GB) does run on a 4 GB card.
"""

import dataclasses
import sys
import time

from core.transcription import preferences

GO = "go"
WAIT = preferences.GPU_BUSY_WAIT
CPU = preferences.GPU_BUSY_CPU
GPU = preferences.GPU_BUSY_USE
POLICIES = preferences.GPU_BUSY_CHOICES
SETTING = preferences.SETTING_AUTO_GPU_BUSY

_WORKING_MB = 300
_UNKNOWN_MODEL_MB = 2048
#: Never ask for more than this share of the card: a model that barely fits
#: must not wait for memory an idle desktop never gives back.
_MAX_SHARE = 0.85
#: Time another WinZapp process gets to drop its idle model before a second look.
_SETTLE_SECONDS = 2.5


def policy(settings) -> str:
    section = settings.get("transcription") if isinstance(settings, dict) else None
    value = section.get(SETTING) if isinstance(section, dict) else None
    return value if value in POLICIES else WAIT


def needed_mb(model_id, total_mb=None) -> int:
    entry = preferences.catalogue_entry(model_id)
    size = getattr(entry, "model_bin_bytes", None) or getattr(entry, "size_bytes", None)
    need = size // (1024 * 1024) + _WORKING_MB if size else _UNKNOWN_MODEL_MB
    if total_mb:
        need = min(need, int(total_mb * _MAX_SHARE))
    return need


def busy(model_id, probe, ours_mb=0) -> bool:
    """Whether the free video memory is short for `model_id`, `ours_mb` of it
    being this process's own to give back. Unknown (not an NVIDIA card, a probe
    that failed) is not busy."""
    free = probe.free_vram_mb
    return free is not None and free + ours_mb < needed_mb(model_id, probe.total_vram_mb)


def idle_probe(probe):
    """`probe` as it would be with nothing else on the card, or None when that
    is how it is, or nobody measured. For the automatic model: it is chosen by
    the free memory, so a busy card had already changed the choice (a smaller
    model, or the processor) before anybody asked whether the card was busy."""
    free, total = probe.free_vram_mb, probe.total_vram_mb
    if free is None or not total or free >= total:
        return None
    # All of it, not a likely share: large-v3 is chosen from 7.5 GB up, so on
    # an 8 GB card any share less than that never asked about it. Only the
    # choice is made with this figure; the wait is decided by needed_mb().
    return dataclasses.replace(probe, free_vram_mb=total)


def fresh_probe():
    """A measurement taken now, not one remembered from a minute ago."""
    from core.transcription import device, probe_worker
    if not sys.platform.startswith("win"):
        return device.measure_hardware()
    return probe_worker.probe(fresh=True)


#: The last model a run of this process loaded on the card (job.py).
_last_on_card = None


def loaded_on_card(model_id) -> None:
    global _last_on_card
    _last_on_card = model_id


def held_model(backend):
    """The id of this process's own model still on the card, or None. One loaded
    on the processor is not: counted, it sent the second audio of a queue told
    to use the processor to the busy card."""
    from core.transcription import whisper_cpp_server
    if whisper_cpp_server.running_on_card() or backend.holds_card_memory():
        return _last_on_card
    return None


def release_held(backend) -> None:
    """Let go of this process's model on the card, whichever engine loaded it:
    the engine may have been changed in Settings since."""
    from core.transcription import whisper_cpp_server
    if whisper_cpp_server.running_on_card():
        whisper_cpp_server.stop()
    backend.release()


def decide(chosen, model_id, backend, probe_now=None, held=None, sleep=time.sleep) -> str:
    """GO, WAIT or CPU for a run about to load `model_id` on the card."""
    if chosen == GPU:
        return GO
    ours = (held or held_model)(backend)
    if ours is not None and ours == model_id:
        return GO
    # Another model of ours makes room for this one: it is not a busy card.
    ours_mb = needed_mb(ours) if ours is not None else 0
    probe_now = probe_now or fresh_probe
    if not busy(model_id, probe_now(), ours_mb):
        return GO
    # The caller holds the machine-wide slot, which asks other WinZapp
    # processes to let their idle models go.
    sleep(_SETTLE_SECONDS)
    if not busy(model_id, probe_now(), ours_mb):
        return GO
    return chosen
