"""Per-account visibility preferences for optional controls.

The initial catalogue makes even unopened dialogs discoverable. OptionalButton
also registers the actions of lazy or newly added views at construction.
Keys are stable translation identifiers, never captions or user content.
"""

import json

from app_paths import resource_path


def _buttons(*keys):
    return {key: key for key in keys}


SCREENS = {
    "navigation": ("main_nav", {
        "archived": "archived_chats_nav",
        "locked": "locked_chats_nav",
        "status": "status_nav",
        "calls": "calls_nav",
        "communities": "communities_nav",
        "channels": "channels_nav",
        "contacts": "contacts_nav",
        "starred": "starred_nav",
    }),
    "chat_list": ("tab_chats", _buttons(
        "new_conversation", "wa_lists_filter", "wa_lists_reload", "wa_lists_manage",
    )),
    "list_manager": ("wa_lists_manage", _buttons(
        "wa_lists_reload", "wa_lists_create", "wa_lists_rename", "wa_lists_delete",
        "wa_lists_add", "wa_lists_remove",
    )),
    "chat": ("visible_buttons_chat", _buttons(
        "video_call_button", "voice_call_button", "search_in_conv",
        "pinned_messages_title", "group_call_join_button",
        "search_prev_result", "search_next_result",
    )),
    "message": ("ui_messages_button", _buttons(
        "return_call_button", "ai_summary_button", "reactions_label",
        "open", "save_as", "ai_describe_image_menu",
        "show_in_folder", "download", "converse", "save_contact",
    )),
    "composer": ("visible_buttons_composer", _buttons(
        "emoji_button", "add_attachment", "record_voice_message",
        "record_voice_message_system_audio", "add_more_files", "writing_menu",
    )),
    "active_call": ("visible_buttons_active_call", _buttons(
        "voice_call_settings_button", "call_participants_button", "call_captions_button",
        "call_translation_start", "call_desktop_share", "call_link_waiting_room_button",
    )),
    "calls": ("tab_calls", _buttons(
        "return_call_button", "calls_create_call_link_button", "group_call_join_button",
        "call_participants_button",
    )),
    "captions": ("call_captions_title", _buttons(
        "transcription_result_copy", "transcription_result_save",
    )),
    "status": ("status", _buttons(
        "status_refresh", "status_like", "status_copy_text",
        "status_save_media", "ai_describe_image_menu", "emoji_button",
        "add_more_files",
    )),
    "media": ("media_viewer_title", _buttons(
        "save_as", "status_like", "ai_describe_image_menu",
    )),
    "contacts": ("contacts_nav", _buttons(
        "contacts_tab_open_chat", "contacts_tab_voice_call", "contacts_tab_video_call",
        "contacts_tab_info", "contacts_tab_delete", "contacts_tab_new_contact",
    )),
    "channels": ("channels_title", _buttons(
        "channels_open", "channels_follow", "channels_mute",
        "channels_copy_link", "channels_follow_by_link", "channels_create",
        "channels_edit", "channels_delete", "channels_people",
        "channels_insights", "channels_search_button",
    )),
    "communities": ("communities_title", _buttons(
        "communities_open_group", "communities_join_group", "communities_add_groups",
        "communities_remove_group", "communities_promote", "communities_demote",
        "communities_deactivate", "communities_new", "communities_refresh",
        "communities_open_recent_group",
    )),
    "starred": ("starred_title", _buttons(
        "starred_open", "starred_unstar", "starred_play_or_open", "starred_open_file", "save_as",
    )),
    "chat_starred": ("visible_buttons_chat_starred", _buttons(
        "starred_open", "starred_unstar", "starred_play_or_open", "starred_open_file", "save_as",
    )),
    "history": ("history_search_title", _buttons("starred_open")),
    "chat_info": ("visible_buttons_chat_info", _buttons(
        "edit_group_name", "edit_group_description", "group_media_open_btn",
        "group_media_save_as_btn", "media_jump_original", "profile_picture_btn",
        "contact_data_add_to_group_btn", "edit_alerts_button", "group_invitation_title",
        "group_requests_button",
    )),
    "storage": ("storage_manager_open", _buttons(
        "storage_refresh_history", "storage_reverse_order", "storage_select_suggested",
        "storage_open_models", "storage_open_backups", "storage_details",
        "storage_refresh_held", "storage_clear_history", "storage_select_visible",
        "storage_protect", "storage_unprotect", "storage_protect_chats", "storage_unprotect_chats",
        "storage_retire_tokens",
    )),
    "call_link": ("call_link_title", _buttons(
        "call_link_copy_button", "call_link_send_button", "call_link_join_button",
    )),
    "participants": ("call_participants_button", _buttons("call_participants_add")),
    "pinned": ("pinned_messages_title", _buttons("pinned_go_to_message")),
    "transcription": ("visible_buttons_transcription_result", _buttons(
        "transcription_result_copy", "transcription_result_save",
    )),
    "new_chat": ("new_conversation_title", _buttons(
        "new_group", "new_contact", "new_conversation_join_by_link",
        "communities_button",
    )),
    "chat_alerts": ("edit_alerts_button", _buttons("conversation_sound_preview_play")),
    "own_status": ("my_status", _buttons(
        "status_view_reactions", "status_view_viewers",
    )),
    "transcription_segments": ("transcription_segments_label", _buttons(
        "transcription_segments_listen", "transcription_segments_copy",
    )),
    "picture": ("profile_picture_title", _buttons("profile_picture_open_external")),
    "group_invitation": ("group_invitation_title", _buttons(
        "group_invitation_copy_link", "group_invitation_save_qr", "group_invitation_refresh",
        "group_invitation_reset",
    )),
    "poll": ("poll_dialog_title", _buttons("poll_voters_button")),
    "poll_create": ("new_poll_title", _buttons(
        "new_poll_move_up", "new_poll_move_down",
    )),
    "event": ("event_label", _buttons("event_menu_edit")),
    "scheduled_messages": ("schedule_list_title", _buttons("schedule_edit_button")),
    "schedule": ("schedule_title", _buttons("schedule_chats_button", "schedule_attach_button")),
    "group_member": ("add_member_title", _buttons("add_member_custom_number_button")),
    "channel_people": ("channels_people", _buttons(
        "channel_admin_invite", "channel_admin_make", "channel_admin_revoke",
        "channel_admin_demote", "channel_owner_make", "channel_admin_leave",
    )),
    "sound_events": ("tab_event_sounds", _buttons(
        "sound_event_browse", "sound_event_reset",
    )),
    "whatsapp_profile": ("wa_settings_tab_profile", _buttons("profile_choose_photo_button")),
    "transcription_settings": ("tab_transcription", _buttons(
        "transcription_advanced_button", "transcription_saved_button", "transcription_statuses_button",
        "transcription_folders_button", "transcription_cuda_button", "transcription_whisper_cpp_button",
    )),
    "media_answer": ("ai_result_description_title", _buttons(
        "ai_ask", "ai_mode_run", "ai_copy_answer",
        "ai_regenerate", "ai_read_text_offline", "ai_put_in_line",
        "ai_put_description_in_line", "ai_full_video",
    )),
    "text_answer": ("visible_buttons_text_answer", _buttons(
        "ai_copy_answer", "ai_regenerate", "writing_replace",
    )),
    "ai_settings": ("tab_ai_accessibility", _buttons(
        "ai_usage_button", "ai_routes_button", "ai_technical_info", "ai_kinds_button",
        "ai_auto_button", "translation_settings", "ai_provider_move_up_button",
        "ai_provider_move_down_button",
    )),
    "ai_provider": ("visible_buttons_ai_provider", _buttons(
        "ai_get_key", "ai_billing", "ai_privacy_link", "ai_test_connection", "ai_get_models",
    )),
}


def control_id(screen, key):
    return f"{screen}.{key}"


KNOWN_CONTROLS = {
    control_id(screen, key) for screen, (_, labels) in SCREENS.items() for key in labels
}


def register_button(screen, key):
    """Register a new action once. A new screen uses its title key as its ID."""
    identity = control_id(screen, key)
    if identity in KNOWN_CONTROLS:
        return
    if not (screen.isidentifier() and key.isidentifier()):
        raise ValueError("Expected stable screen and action keys")
    SCREENS.setdefault(screen, (screen, {}))[1][key] = key
    KNOWN_CONTROLS.add(identity)


def _load_compiled_buttons():
    """Expose newly declared buttons before their window has ever been opened."""
    try:
        with open(resource_path("languages", "optional_buttons.json"), encoding="utf-8") as stream:
            index = json.load(stream)
    except (OSError, ValueError):
        return  # Source checkout without compiled resources: register on creation.
    if not isinstance(index, dict):
        return
    for screen, keys in index.items():
        if not isinstance(keys, list):
            continue
        for key in keys:
            if isinstance(key, str) and screen.isidentifier() and key.isidentifier():
                register_button(screen, key)


_load_compiled_buttons()


def merge_hidden_buttons(settings, choices):
    """Keep preferences for optional views that have not been built this run."""
    ui = settings.get("user_interface")
    previous = ui.get("hidden_buttons") if isinstance(ui, dict) else None
    pending = set(choices)
    if isinstance(previous, list):
        pending.update(item for item in previous if isinstance(item, str)
                       and item not in KNOWN_CONTROLS and item.count(".") == 1)
    return sorted(pending)


def hidden_buttons(settings):
    ui = settings.get("user_interface")
    value = ui.get("hidden_buttons") if isinstance(ui, dict) else None
    if not isinstance(value, list):
        return set()
    return {key for key in value if isinstance(key, str) and key in KNOWN_CONTROLS}


def button_is_visible(settings, screen, key):
    ui = settings.get("user_interface")
    hidden = ui.get("hidden_buttons") if isinstance(ui, dict) else None
    identity = control_id(screen, key)
    return identity not in KNOWN_CONTROLS or not isinstance(hidden, list) or identity not in hidden
