"""The three checklists of Settings > Messages.

Eleven independent switches that were check boxes of the Messages window,
now rows on the Messages page (same `user_interface` keys and defaults). The
list functions are those of `audio_playback_checklists`: a row is
(section, key, default, i18n key).
"""

#: What the message list shows.
DISPLAY = (
    ("user_interface", "show_typing_row", False, "ui_show_typing_row"),
    ("user_interface", "show_yesterday_label", True, "ui_show_yesterday_label"),
    ("user_interface", "show_link_previews", True, "ui_show_link_previews_label"),
    ("user_interface", "forwarded_prefix_enabled", False, "ui_forwarded_prefix_label"),
    ("user_interface", "starred_prefix_enabled", False, "ui_starred_prefix_label"),
)

#: How messages are read, sent and deleted.
BEHAVIOR = (
    ("user_interface", "read_on_arrival_when_focused", False,
     "ui_read_on_arrival_when_focused"),
    ("user_interface", "preserve_typed_text_as_attachment_caption", True,
     "ui_preserve_typed_text_as_caption"),
    ("user_interface", "delete_media_from_phone", True, "ui_delete_media_default_label"),
    ("user_interface", "forward_keep_link_preview", True,
     "ui_forward_keep_link_preview_label"),
)

#: Videos and statuses opened in a window of their own.
WINDOWS = (
    ("user_interface", "conversation_video_media_viewer_dialog", True,
     "ui_conversation_video_media_viewer_dialog_label"),
    ("user_interface", "status_media_viewer_dialog", True,
     "ui_status_media_viewer_dialog_label"),
)
