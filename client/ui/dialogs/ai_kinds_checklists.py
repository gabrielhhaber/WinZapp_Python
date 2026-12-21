"""The two checklists of Settings > Online AI: which kinds of received media
the AI handles, and how it answers.

They were ten check boxes in a window behind the "AI types" button; the rows
are the same switches (same settings keys), now on the page itself. The
settings keep their shapes: ``kinds`` is {kind: on}, the other five are flat
keys of the AI configuration (core/ai_media/config.py).
"""

import wx

from core.ai_media.config import KINDS
from core.checklist_control import ChecklistCtrl

#: (kind, i18n key of its sentence), in listed order.
KIND_ROWS = (
    ("image", "ai_describe_images_label"),
    ("sticker", "ai_describe_stickers_label"),
    ("video", "ai_describe_videos_label"),
    ("audio", "ai_transcribe_audio_label"),
    ("pdf", "ai_pdf_accessible_label"),
)
assert [kind for kind, _key in KIND_ROWS] == list(KINDS)

#: (row key, i18n key of its sentence): how a video is sent, what a request
#: carries, how an answer reaches the result window, long chat summaries, whether
#: new answers are read aloud, the online AI button after the message list.
OPTION_ROWS = (
    ("several_frames", "ai_video_several_frames_label"),
    ("context_caption", "ai_context_caption_label"),
    ("context_quote", "ai_context_quote_label"),
    ("streaming", "ai_streaming_label"),
    ("hierarchy", "ai_summary_hierarchy_label"),
    ("read_answers", "ai_read_answers"),
    ("hide_action_button", "ai_hide_action_button"),
)


def row_label(i18n, key):
    """A row's text: the sentence without its Alt letter (a list row has none)."""
    return i18n.t(key).replace("&", "")


def checked_kinds(kinds):
    """The kinds that are on, from the configuration's {kind: on}."""
    return [kind for kind, _key in KIND_ROWS if kinds.get(kind)]


def checked_options(config):
    """The option rows that are on, from the AI configuration."""
    on = {
        "several_frames": config.get("video_frames") == "several",
        "context_caption": bool(config.get("context_caption")),
        "context_quote": bool(config.get("context_quote")),
        "streaming": bool(config.get("ai_streaming")),
        "hierarchy": bool(config.get("summary_hierarchy")),
        "read_answers": bool(config.get("read_answers")),
        "hide_action_button": bool(config.get("hide_action_button")),
    }
    return [key for key, _text in OPTION_ROWS if on[key]]


def chosen(kinds_checked, options_checked):
    """The configuration entries the two lists stand for."""
    kinds_checked, options_checked = set(kinds_checked), set(options_checked)
    return dict(
        kinds={kind: kind in kinds_checked for kind, _key in KIND_ROWS},
        video_frames="several" if "several_frames" in options_checked else "one",
        context_caption="context_caption" in options_checked,
        context_quote="context_quote" in options_checked,
        ai_streaming="streaming" in options_checked,
        summary_hierarchy="hierarchy" in options_checked,
        read_answers="read_answers" in options_checked,
        hide_action_button="hide_action_button" in options_checked,
    )


def build(parent, sizer, i18n, rows, on_change, height):
    checklist = ChecklistCtrl(
        parent, [(key, row_label(i18n, text)) for key, text in rows], size=(-1, height))
    checklist.on_changed(on_change)
    sizer.Add(checklist, 0, wx.EXPAND | wx.ALL, 8)
    return checklist


def relabel(checklist, rows, i18n):
    for index, (_key, text) in enumerate(rows):
        checklist.set_label(index, row_label(i18n, text))
