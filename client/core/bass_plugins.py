"""Make WinZapp's own Opus plugin the one BASS decodes with.

Importing anything from sound_lib runs sound_lib/external/__init__.py, which
imports pybassopus, which registers sound_lib's bundled bassopus.dll (2.4.2,
libOpus 1.3.1) with BASS. SoundSystem.start() then registers client/lib's
bassopus.dll (2.4.3, libOpus 1.6.1, the one that keeps a voice note's comfort
noise continuous through DTX pauses). BASS asks plugins in the order they were
registered, so sound_lib's copy kept decoding every voice note -- measured with
a decode-only stream: BASS_ChannelGetInfo().plugin was sound_lib's handle --
and the update did nothing. BASS will not hand that handle back
(BASS_PluginLoad answers BASS_ERROR_ALREADY), so the registered plugins are
looked up by the format they declare.
"""

import logging

BASS_CTYPE_STREAM_OPUS = 0x11200
BASS_CTYPE_STREAM_AAC = 0x10b00
BASS_ERROR_ALREADY = 14

# Plugin handles are small sequential numbers (sound_lib registers about six
# before ours). A handle that is not a plugin is answered with NULL.
MIN_HANDLES_SCANNED = 64


def loaded_plugin_handle(handle, error, ctype, get_info, up_to=MIN_HANDLES_SCANNED):
    """What a BASS_PluginLoad answer means, as (loaded, handle).

    A non-zero `handle` is the plugin BASS just registered. BASS_ERROR_ALREADY
    means the same file is registered already: in the installed app sound_lib
    is pointed at the shipped lib/ folder and its own import loads the plugin
    from there. BASS does not hand that handle back, so it is the one plugin
    declaring `ctype`; with none or several, the plugin is loaded but its
    handle unknown (0). Any other error means it did not load."""
    if handle:
        return True, int(handle)
    if error != BASS_ERROR_ALREADY:
        return False, 0
    if ctype is None:
        return True, 0
    found = handles_declaring(ctype, get_info, up_to)
    return True, (found[0] if len(found) == 1 else 0)


def handles_declaring(ctype, get_info, up_to):
    """The plugin handles in 1..up_to whose format list declares `ctype`.
    `get_info(handle)` is BASS_PluginGetInfo: a pointer to BASS_PLUGININFO,
    falsy for a handle that is not a plugin."""
    found = []
    for handle in range(1, up_to + 1):
        info = get_info(handle)
        if not info:
            continue
        info = info.contents
        if any(info.formats[i].ctype == ctype for i in range(info.formatc)):
            found.append(handle)
    return found


def retire_other_opus_plugins(keep, get_info=None, free=None):
    """Free every Opus plugin but `keep` (the handle WinZapp just loaded).

    Run before any stream exists: freeing a plugin also frees the streams it
    opened. Returns the handles freed."""
    if not keep:
        return []
    if get_info is None or free is None:
        from sound_lib.external import pybass
        get_info = get_info or pybass.BASS_PluginGetInfo
        free = free or pybass.BASS_PluginFree
    freed = []
    for handle in handles_declaring(BASS_CTYPE_STREAM_OPUS, get_info,
                                    max(int(keep), MIN_HANDLES_SCANNED)):
        if handle == keep:
            continue
        if free(handle):
            freed.append(handle)
            logging.info("[sound_system] another Opus plugin (handle=%s) freed; "
                         "WinZapp's bassopus.dll (handle=%s) decodes", handle, keep)
        else:
            logging.warning("[sound_system] could not free the other Opus plugin "
                            "(handle=%s); it may still decode before ours", handle)
    return freed
