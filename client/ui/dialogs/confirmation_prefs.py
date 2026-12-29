"""The "don't ask again" switches of the chat and exit confirmations.

Each one is a `user_interface` setting that starts True. The confirmation's own
"don't show again" box clears it, only together with Yes; Settings > User
Interface mirrors the same key and is the way back.
"""

CONFIRM_CLEAR_CHAT = "confirm_clear_chat"
CONFIRM_DELETE_CHAT = "confirm_delete_chat"
CONFIRM_ARCHIVE_CHAT = "confirm_archive_chat"
CONFIRM_DELETE_MESSAGE = "confirm_delete_message"
#: Exiting while a voice message is being recorded, here and in another account.
CONFIRM_EXIT_RECORDING = "confirm_exit_recording"
CONFIRM_EXIT_OTHER_RECORDING = "confirm_exit_other_recording"


def confirmation_enabled(main_window, key: str) -> bool:
    settings = getattr(main_window, "settings", None) or {}
    return bool(settings.get("user_interface", {}).get(key, True))


def disable_confirmation(main_window, key: str) -> None:
    main_window.settings.setdefault("user_interface", {})[key] = False
    main_window.save_settings()
