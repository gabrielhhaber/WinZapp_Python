"""The settings search by the options' names, for pages not built yet.

Typing in the search field used to build every page of the settings, one per
turn of the event loop, because the search walked the controls themselves:
seconds of work for a few letters. The names are known without the controls:
settings_search_names.py holds the i18n key of each option's label, by the
page or window it is on (generated from the sources). A page is built only
when a result on it is chosen; a page already built is still searched through
its controls, which also know what is hidden or relabelled now.

Pure functions; SettingsPages (settings_pages.py) puts them together.
"""

import re

#: Characters a caption ends with that are not part of its name.
CAPTION_TRAILING = " :\u00a0\uff1a"

_PLACEHOLDER = re.compile(r"\{[^{}]*\}")
#: "(0 for no limit; {used} made today)": what it says now, not a name.
_STATE = re.compile(r"\([^()]*\{[^{}]*\}[^()]*\)")


def clean_caption(text):
    """A caption as the search shows it: no trailing colon or space, so a
    result reads "Language", not "Language:"."""
    return text.strip().rstrip(CAPTION_TRAILING)


def label_text(text):
    """What a control labelled `text` (as i18n gives it) is called in the
    search: no Alt letter ("&&" stays one "&", as wx shows it), no
    "{placeholder}" the code fills in nor the parenthesis around one, no
    trailing colon."""
    text = (text or "").replace("&&", "\0").replace("&", "").replace("\0", "&")
    text = _PLACEHOLDER.sub("", _STATE.sub("", text))
    return clean_caption(" ".join(text.split()))


def option_labels(keys, translate):
    """The labels of `keys`, in order, without blanks or repeats."""
    labels = []
    for key in keys:
        label = label_text(translate(key))
        if label and label not in labels:
            labels.append(label)
    return labels


def options_not_offered(*, windows, vault_button, profile_backup, all_sounds):
    """The i18n keys of the options this window does not offer at all, whatever
    the user chooses in it: the page hides their controls and the search does
    not find them by name. The vault's button matters most: a vault the user
    chose to hide must not be found by typing "locked"."""
    keys = {"connection_custom_api_label"}     # set by the engine picker, never shown
    if not windows:
        keys |= {"whatsapp_links_label", "ui_visual_layout"}
    if not vault_button:
        keys.add("chat_lock_settings_button")
    if not profile_backup:
        keys |= {"profile_backup_disabled_label", "profile_backup_close_hours_label",
                 "profile_backup_live_label", "profile_backup_live_hours_label",
                 "profile_backup_live_confirm_label"}
    if not all_sounds:
        keys.add("sound_classic_2016_label")
    return frozenset(keys)


def same_label(a, b, fold):
    """Whether two labels name the same option, as the search compares text."""
    return fold(clean_caption(a)) == fold(clean_caption(b))
