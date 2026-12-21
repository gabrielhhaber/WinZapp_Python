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


def clean_caption(text):
    """A caption as the search shows it: no trailing colon or space, so a
    result reads "Language", not "Language:"."""
    return text.strip().rstrip(CAPTION_TRAILING)


def label_text(text):
    """What a control labelled `text` (as i18n gives it) is called in the
    search: no Alt letter ("&&" stays one "&", as wx shows it), no
    "{placeholder}" the code fills in, no trailing colon."""
    text = (text or "").replace("&&", "\0").replace("&", "").replace("\0", "&")
    text = _PLACEHOLDER.sub("", text)
    return clean_caption(" ".join(text.split()))


def option_labels(keys, translate):
    """The labels of `keys`, in order, without blanks or repeats."""
    labels = []
    for key in keys:
        label = label_text(translate(key))
        if label and label not in labels:
            labels.append(label)
    return labels


def same_label(a, b, fold):
    """Whether two labels name the same option, as the search compares text."""
    return fold(clean_caption(a)) == fold(clean_caption(b))
