"""The entries of a call device box: "Default", the devices found, and a saved
device that is not plugged in now (kept listed, so opening the box never
silently drops it). Pure, so the box can be filled again when the camera
scan finishes (main_window/calls.py: open_call_audio_settings)."""


def _fold(text) -> str:
    """Without parentheses and case, as the call compares names: a name saved
    from an older list must not show up twice."""
    return " ".join(str(text).replace("(", "").replace(")", "").lower().split())


def device_choices(names, selected, default_name) -> "tuple[list, int]":
    """(entries of the box, index to select); index 0 is "Default"."""
    names = list(names)
    if selected and _fold(selected) not in {_fold(name) for name in names}:
        names.append(selected)
    elif selected and selected not in names:
        selected = next(name for name in names if _fold(name) == _fold(selected))
    index = 1 + names.index(selected) if selected in names else 0
    return [default_name] + names, index
