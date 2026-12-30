# Shared code: look here before writing a helper

The small rules that several modules need, and the one place each lives. The
list is not complete: search as well
([reuse standard](reuse-and-single-source-of-truth.md), section 1). Add a row when
you centralise something others will look for, and keep the row and the module's
docstring in step. `tests/test_shared_code_index.py` fails when a module or name
listed here no longer exists.

## Client rules (no window)

| You need | Use |
| --- | --- |
| Seconds from a WhatsApp timestamp (it may be in milliseconds), or a message record's time | `client/core/message_time.py`: `in_seconds`, `timestamp_seconds`, `message_timestamp`, `message_seconds` |
| The bare id inside `true_<chat>_<id>` | `client/core/message_ids.py`: `bare_id` |
| A mention's `@<digits>` shown as a name | `client/core/mention_text.py`: `replace_mention` |
| What a quoted WPPConnect message fills in | `client/core/quoted_fields.py`: `fill_quote` |
| The name on a contact card | `client/core/vcard_payload.py`: `card_name` |
| A JID without its `:device` part | `client/core/jid_device.py`: `strip_device_suffix` |
| The digits of a group participant, and whether it is the user | `client/main_window/identity_rules.py`: `participant_digits`, `group_participant_is_me` |
| Any date or clock time the user reads (follows the Regional format of Windows or macOS, not the app language; on Linux the locale WinZapp started with) | `client/core/locale_format.py`: `moment_text` for a Unix time, `written` for a datetime object (parts "date", "time", "datetime" or "month"); `regional_pattern` when one pattern serves a whole batch. A media or call length is a duration, not a clock time |
| A date or an hour the user types in a field | `client/core/locale_format.py`: `typed_pattern`, read once when the window opens, so the example shown and what is read back stay the same format |
| Writing the rows on screen again when the Regional format changes | `client/main_window/regional_format.py`: `follow_regional_format`. A new list that shows dates and stays open is added to `repaint_dates` |
| Time as the chat list says it (hour today, date and hour before), playback speed | `client/core/locale_format.py`: `preview_time_text`, `speed_text` |
| The title, description and address of a link preview in a raw message, the composer's or a stored record, and how a preview is joined to the text | `client/core/link_preview.py`: `preview_fields`; `client/core/link_preview_reading.py`: `format_link_preview`, `reading_options`, `preview_options_changed` |
| The link preview and the quote a later copy of a message lacks (sync, redelivery, edit) | `client/core/kept_context.py`: `fill_missing_context`, `fill_missing_quote`, `carry_over_known_context`; `may_lack_context` says which copies the database reads the stored row of |
| Where a message record keeps the context of its reply (the row and kept_context read the same one; quote_recovery needs a stanza id and has its own) | `client/core/reply_context.py`: `reply_context` |
| The clock a time is picked in from lists (12 hours with AM/PM, or 24), and the format that reads it back | `client/core/time_choices.py`: `uses_12_hour`, `time_format`, `moment_from` |
| Writing the texts of many rows of the message list in steps, and running a step when the window is idle | `client/ui/conversation_panel/selection_steps.py`: `write_row_markers`, `repaint_rows`, `run_when_idle` |
| A file or storage size the user reads (decimal MB or GB, "<0.01 MB" for a small one, "" for unknown; sums in bytes) | `client/core/size_format.py`: `format_size`; the Storage manager reads Settings > Storage through `client/ui/dialogs/storage_presentation.py`: `size_text`. The Storage manager's warning, target and minimum fields are typed in the same unit and stored as bytes: `client/core/storage_manager/size_fields.py`: `field_text` (reasoning in docs/reference/storage-size-fields.md). The Media cleanup window uses both. Other windows keep their own binary size text on purpose (the size of a document in a message, the automatic download limit, model downloads in call_neteq_component_text, cuda_components/text and noise_model_text; restore points in profile_backup; import backups in local_history_import/ui_helpers): they are download and backup sizes outside the Storage option, so they are not unified here |
| Moving a row of a list the user orders | `client/core/list_order.py`: `moved` |
| What happens to a call that comes in during another one | `client/main_window/call_waiting.py`: `can_wait`, `hang_up_and_answer`, `button_label_key` |
| Whether the others see this microphone as muted in a call | `client/core/call_mute_state.py`: `tell_mute_state`, `shown_as_muted` |
| What is said when a call ends or stops ringing, and why | `client/core/call_end_words.py`: `call_end_message`, `ring_end_message` |
| Stopping every sound and call at a confirmed exit, and asking whether one was confirmed | `client/main_window/exit_silence.py`: `silence_for_exit`, `exit_requested`, `calls_closed` |
| Asking the other accounts to quit, within one budget | `client/core/quit_peers.py`: `ask_peers_to_quit` |
| The questions before an exit the person asked for, about this account and the others | `client/main_window/close_action.py`: `confirm_exit_with_unsent`, `ask_exit_question`; `client/main_window/exit_other_accounts.py` |
| Whether a voice message or status is being recorded, and in which panel | `client/core/recording_state.py`: `recording_panels`, `panel_is_recording` |
| What the settings silence while recording | `client/core/recording_silence.py`: `silences_all_speech`, `suppresses_button_focus` |
| Address and header of an account's route on the local server | `client/core/api_client.py`: `account_endpoint` |
| What group and channel invitations share | `client/core/invite_fields.py`: `wid_text`, `expiration_field`, `content_of`, `with_caption` |
| Comparing account folders, reading their JSON | `client/core/account_folders.py`: `same_dir`, `read_json` |
| The cross-process JSON records of the Node and update locks | `client/core/atomic_json.py`: `replace_json` |
| Search-and-replace patches of installed code | `client/core/source_patches.py`: `apply_pairs` |
| A patch of the wa-js bundle | `client/core/wppconnect_wa_js_patch.py`: `apply_to_bundle` |
| The read-only databases of the history import | `client/core/local_history_import/source_db.py`: `open_readonly`, `source_stats`, `any_match` |

Several modules keep a similar function that differs on purpose: calls carry
microseconds, presence and the edit window keep the fraction of a second, the
other atomic writers differ in what they do on failure, and the chat info
window's `_participant_is_me` is stricter than `group_participant_is_me` (it
decides who gets the admin buttons). Read the docstring
before merging one of those into a module above.

## Windows

| You need | Use |
| --- | --- |
| Text on the clipboard | `client/ui/clipboard_text.py`: `copy_text`. The text outlives WinZapp, as with pyperclip, which the message menus use; wx's own clipboard without a flush loses it |
| The shortcut a screen reader reads on a control | `client/ui/shortcut_annotation.py`: `annotate_shortcut`, `set_spoken_shortcut`. For a group of options it is written as its description too |
| A yes/no question where No is the default | `client/ui/dialogs/confirm_dialog.py`: `confirm` |
| A question with a "do not ask again" box | `client/ui/dialogs/checkbox_confirm.py` |
| A list with ticked rows the user orders | `client/ui/dialogs/checked_order_list.py`: `CheckedOrderListMixin` |
| A panel whose choices are kept on WhatsApp | `client/ui/dialogs/whatsapp_panel.py`: `WhatsAppPanelMixin` |
| An AI answer window | `client/ui/dialogs/ai_result_window.py`: `AIResultWindowMixin`, `client/ui/dialogs/ai_result_dialog.py`: `attempts_text` |
| An AI provider window: models, probe | `client/ui/dialogs/ai_provider_models.py`: `ModelSelectionMixin` |
| Refusing a second background download | `client/ui/dialogs/noise_model_section.py`: `refused_while_downloading` |
| The selected chat of any chat list | `client/ui/conversation_panel/chat_list_selection.py`: `ChatListSelectionMixin` |

## Neonize bridge

| You need | Use |
| --- | --- |
| A protobuf JID as text, or whether a field is set | `neonize_bridge/proto_access.py`: `jid_text`, `has_field` |
| Running a blocking call off the event loop | `neonize_bridge/loop_threads.py`: `in_thread` |
| The name in a contact record | `neonize_bridge/contact_names.py`: `known_name` |
| A request's body | `neonize_bridge/inputs.py`: `body_of`, `json_object` (only the second lets a body over the limit answer 413) |
| An error answer, or whether the session is connected | `neonize_bridge/responses.py`: `error`, `connected` |
| Whether the DLL has a raw query, and whether it can run now | `neonize_bridge/raw_queries.py`: `build_has`, `ready` |
| The account's own addresses | `neonize_bridge/groups.py`: `account_users` |
| Whether the commerce queries can run | `neonize_bridge/commerce_common.py`: `require_ready` |
