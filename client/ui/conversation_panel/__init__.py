"""The pieces ConversationsPanel (client/ui/conversations.py) is assembled from.

conversations.py used to hold all of ConversationsPanel (and the archived
list) in one 18,000-line file. It now keeps only ``__init__``, ``init_UI``,
the message-list control setup and ``refresh_labels``; every other method
lives in one mixin per responsibility below, and
``class ConversationsPanel(<every mixin>, wx.Panel)`` puts them back
together. The methods were moved verbatim, so ``self`` is still the panel and
every attribute ``__init__``/``init_UI`` set is available in every mixin.

Where to look (and where new code goes):

  Mixins (methods of ConversationsPanel)
    accelerators             accelerator tables (list and open conversation)
    conversation_navigation  open/close/restore a conversation, chat-list filter
    contact_presence         active-contact timer and visit cancellation
    chat_lists               native WhatsApp custom-list filter and manager entry
    panel_visibility         which panel an open conversation belongs to, and showing it only there
    composer                 message field: spell check, link preview, keys, paste
    group_calls              visible-group call discovery and ongoing-call join button
    message_drafts           the field's text kept per conversation, like WhatsApp Web
    draft_persistence        those drafts kept on disk, encrypted, across restarts (a base of message_drafts)
    emoticon_conversion      ":)" -> emoji while typing and at send, Backspace undo
    text_sending             sending/editing text, pending rows, cancelled sends
    voice_recording          recording and sending voice messages
    system_audio_recording   mixed microphone + system-audio (WASAPI loopback) recording
    list_refresh             populate_messages, repaints, incoming messages
    message_list             moving in the message list: select, activate, jump
    message_rendering        a message record -> its row text
    message_rows             writing rows into the list one by one, never clearing it
    list_bulk                deleting many rows at once, for either list control
    head_release             the oldest rows of a very long open conversation go without a rebuild
    prepend_steps            a big page of older messages goes in as steps, keys answered between them
    selection_steps          the markers of a big selection are written in steps, keys answered between them
    unread_separator         the unread-messages separator row
    typing_row               the temporary "X is typing..." last row (not a message)
    history_loading          loading older history into the open conversation
    message_menu             message context menu and read-only actions
    message_actions          star, pin, edit, resend, removing rows by id
    delete_flow              deleting one or many messages: ask, check again, carry out, report
    delete_dialog            the one delete dialog
    pending_cancel           cancelling a message that is still being sent
    message_stars            sequential star jobs, explicit old-star migration
    message_labels           the user's own label on a message (set, edit, remove)
    message_accels           accelerator handlers for messages
    semantic_jump            next/previous unplayed voice, media, document, poll or link
    row_reading              configurable reading order and concise repeats for message rows
    dictation                dictating into the message field with the local Whisper (ACC-03)
    bulk_messages            bulk actions on selected messages
    bulk_copy_files          copying the selected files (and text) to the clipboard as files
    bulk_transcription       transcribing the selected messages in one go (#469)
    transcription_delete     deleting saved transcriptions from the keyboard, one or selected
    forwarding               forwarding messages
    reactions                sending/applying/backfilling reactions
    attachments              attaching files and contacts
    poll_messages            attaching a poll and opening a received one
    sticker_sending          the sticker picker, sending a sticker again, favourite stickers, shared packs
    event_messages           WhatsApp events: creating, opening, answering
    scheduled_messages       WhatsApp scheduled messages: scheduling, listing, unscheduling
    poll_inline              options list that follows a focused single-answer poll
    contact_messages         contact (vCard) and location messages
    media_files              opening/saving/downloading media, transfer progress
    message_data             the Message data window (local history, live receipts, group breakdown)
    ai_actions               transcribe/describe a message's media with the person's AI providers
    ai_full_video            "Understand full video": the video's saved or local transcription for the AI window
    chat_export              "Export chat…" of a chat's menu: its messages as a text file (core/chat_export.py)
    summary_actions          AI summary of unread / from here / selected messages (Online AI), button, menus
    summary_voice            transcribes a summary's voice messages (local Whisper) before it is sent
    summary_voice_choice     asks how: local, online (own provider and consent) or not at all
    summary_voice_online     the online transcription worker of that step
    summary_visual           describes a summary's pictures and videos (online AI, after consent) before it is sent
    translation_actions      translating a message and the chats that translate on arrival
    voice_translation        translating foreign voice messages (transcribe, then translate the text)
    translation_backlog      translating what a chat already holds (on turning it on, selected messages)
    translation_to_end       translating from a message to the end of the chat; cancelling a run
    ai_writing               writing help on the draft
    audio_playback           voice/audio playback, chaining, speed, seek
    links                    links panel of the focused message
    mentions                 @mentions panel and suggestions
    bookmarks                message bookmarks
    message_locate           a message's row by its id (bookmarks, notifications): resident, or read from the database
    reading_position         "continue where you left off": the row each conversation was left on
    pinned_messages          pinned-message overview and history navigation
    message_list_proxy       the message list's menu and shortcuts run on a message from a window over it
    channel_conversation     a channel's role (who posts and pins) and its pinned updates
    message_search           search inside the conversation
    status_bar_context       what the open conversation tells the main window's status bar
    chat_menu                conversations-list context menu and chat actions
    commerce                 a business's catalog and cart, an order's window, a business account's tools
    business_buttons         the buttons of a business's message: reply, link, copy code, phone number
    chat_list_selection      chat multi-selection shared by every chat list (main, archived, locked)
    chat_selection           the conversations list's keys and bulk chat actions
    conversation_info        conversation data, profile, presence note
    formatting               timestamps, dates, durations, file sizes

  Plain modules
    call_capabilities        call controls follow the dispatch policy and refresh after a verdict
    archived_panel           ArchivedConversationsPanel (default Alt+4)
    media_paths              media cache/saved paths, reveal in folder, probing
    own_sender               the sender prefix of a row and the setting that hides it on my own messages
    text_helpers             small text helpers (_URL_RE, captions, last seen)
    selection_rules          pure chat multi-selection rules
    bulk_copy_plan           which selected messages copy as text, which as files; staged names
    transfer_gauge           the focus-keeping transfer gauge control
    send_notice              the composer's label as a focusable "cannot send here" notice
    audio_seek               play a voice message from a second (the transcription's [mm:ss] list)

Rules for this package:

* A new ConversationsPanel feature goes into the mixin that owns its
  responsibility, or into a NEW module here when none does — never back into
  conversations.py.
* A module global a method uses is looked up in the module that method is
  defined in. Tests patch it with
  ``tests.god_modules.patch_conversations_global()``.
* Pure logic (no ``self``, no wx) belongs in a plain module with a direct
  test, not on a mixin. UI rules still apply everywhere: speech only through
  ``main_window.output()``, list mutations inside Freeze()/Thaw().
"""
