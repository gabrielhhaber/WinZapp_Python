"""The pieces MainWindow (client/main.py) is assembled from.

main.py used to hold all of MainWindow in one 35,000-line file. It now keeps
only ``__init__``, ``init_UI``, startup/crash handling and the ``__main__``
block; every other method lives in one mixin per responsibility below, and
``class MainWindow(<every mixin>, wx.Frame)`` puts them back together. The
methods were moved verbatim, so ``self`` is still the MainWindow instance and
every attribute ``__init__`` sets is available in every mixin.

Where to look (and where new code goes):

  Mixins (methods of MainWindow)
    call_desktop_audio  desktop audio sharing during calls
    window_chrome       menu bar, title, accounts menu, IPC, bookmark/global hotkeys
    window_lifecycle    activation, tray, close/hide/restore, focus, shutdown
    exit_helpers        (functions) the processes WinZapp started for itself, ended at exit
    exit_silence        (functions) a confirmed exit: sound and call off, nothing new starts
    exit_other_accounts (functions) Exit asks first when another account is recording
    regional_format     (functions) Windows' date or time format changed: rows on screen written again
    status_bar          the status bar: customisable items, live values, no speech (#1162)
    shortcuts           accelerator table, Alt+N navigation, output() speech funnel
    settings            first run, settings load/save/migrate/export, sounds
    shortcut_sharing    keyboard shortcuts: the install's or this account's own, per command
    connection          connection state, suspend/resume, WebSocket, reachability
    manual_reconnect    Sync > Reconnect now (#765): channel, check, session restart
    account_link        periodic health check, "another number linked" wipe
    session_tokens      WA_token vault, session store, abandoned sessions
    session_lifecycle   Windows end-session teardown, profile recovery/snapshots
    wpp_server          local WPPConnect Server: install, version, ports, start/stop
    api_start_behind_window  a paired launch: window first, Node started behind it (#407)
    updates             app and WPPConnect Server update checks
    wpp_background_update  WPPConnect Server update built in the background, then swapped in
    sync                prepare_sync, _run_sync, per-chat sync planning
    backfill            background history backfill, history-sync status
    history             on-demand older history (fetch_older_messages)
    conversation_sync   sync_chat_messages, remote windows, deletion reconcile
    message_events      on_new_message / on_historical_message, edits, revokes
    meta_ai_replies     Meta AI's streamed reply re-read until its text is whole (#1122)
    sent_stamp          a sent message takes the server's time on Neonize (no echo)
    edit_alerts         sounds, speech and notifications of edited messages (#824)
    chat_events         acks, presence, unread counters, archive/pin events
    group_activity      group typing/recording sentence: chat-list preview and spoken announcement
    contact_presence    bounded open-contact refresh and connection invalidation
    presence_work       UI ownership of bounded private-presence workers
    presence_visibility active current-chat readers and missing-data wakeups
    profile_presence    bounded profile last-seen reads and UI delivery guards
    poll_sending        sending a poll
    sending             text/audio/media/contact/reaction sends, queue callbacks
    message_actions     edit, delete, forward, resend, mark played
    message_stars       verified WhatsApp star writes, remote star persistence
    message_pins        read the linked device pinned-message overview
    old_sticker_packs   sticker packs stored as text by older versions, read again
    sticker_api         the /stickers/ routes: favourite and recent stickers, sending one
    commerce            business account and business chats, read in the background; cart setting
    media               media download, failed ids, base64 fetch, durations
    transcription_store saved voice-message transcriptions: store, delete
    transcription_background  model, CUDA and whisper.cpp downloads without a window
    auto_transcription  received voice messages transcribed on arrival into the line
    auto_transcription_queue  its queue: resume, old audio on request, batches, busy card (base of the above)
    read_state          mark read/unread, local-read anchor
    away                away mode: no interaction for N minutes -> offline, nothing marked read
    chat_actions        block, mute, archive, delete, clear, typing, pin
    chat_list           computing and rendering the chat list and previews
    chat_lists          WhatsApp custom lists, membership and account-scoped jobs
    chats_store         local chat storage, remote chats, dedup, saving
    contacts            local/remote contacts, self reference
    identity            JID normalization, @lid <-> phone, name resolution
    groups              group metadata, permissions, group management
    group_membership    whether this account is still in each group (left groups refuse sends)
    group_invitation_links  invitation, chat and call links handed over by Windows, whatsapp: association
    status_transcription    saved transcriptions of statuses, their media and automatic runs
    calls               voice/video calls, call bar, call-log watcher
    call_captions       live captions of a call (ACC-04): command, window, engine glue
    call_participants   explicit connected-participant views for active/joinable calls
    call_links          call links: create, join (also from a message or Windows), the link call's waiting room
    call_waiting        a call that comes in during another: beep, "hang up and answer" (functions, not a mixin)
    call_late_group     a ringing call that turns out to be a group's (function, not a mixin)
    call_hotkeys        answer/decline a ringing call from any window (global keys, only while it rings)
    virtual_buffer      walk the chat and message lists from any program with global keys (Settings > Accessibility)
    virtual_buffer_accounts  the virtual buffer with several accounts: the Accounts buffer, which account holds its keys, passing them over
    virtual_buffer_chats  the virtual buffer's Previous / Next chat keys: choose a chat in the background, open it on the first key on its messages or when the window returns
    virtual_buffer_compose  the virtual buffer's quick composer and voice-message keys
    virtual_buffer_links  the virtual buffer's Open link key (one link at once, several in a list)
    virtual_buffer_speech  the virtual buffer speaks incoming messages in the background; its speech mode
    vb_chat_text        the chat keys' custom announcement of a chat (functions, no mixin)
    default_audio_devices  calls and program sounds on "system default" follow Windows' default (headset plugged in)
    chat_lock           locked-chats vault
    phone_chat_lock     chats locked with WhatsApp Chat Lock on the phone
    quick_audio_devices Ctrl+Alt+Shift+H/G quick output/recording device switch
    quick_chats         account-local numbered chat shortcuts
    font_scale          Settings > Interface > Font size and Ctrl+=/Ctrl+-/Ctrl+Shift+Z (low vision)
    appearance          Settings > Interface > Appearance: follow Windows, light or dark mode
    message_ack         live delivered/read/played times of our own sent messages
    whatsapp_privacy    the paired account's privacy and Status audience (File > WhatsApp settings)
    whatsapp_profile    the paired account's display name, About text and photo (File > WhatsApp settings)
    whats_new_since     Help > "What's new since you last looked" (changelog compared, install-wide)

  Plain functions (import and test them directly — no wx, no stub)
    message_rules       unread/history-gap/countable-message rules
    backlog_flood       old messages still arriving after the sync: status, chat list held still
    history_boundary    older history that is only on the phone (API verdict, probe)
    contact_details     conversation data: username, verified badge, business profile, advanced privacy (requests)
    contact_safety      conversation data: the security code and reporting a contact (requests); docs/reference/contact-information.md
    account_merge_ui    merging the messages of another copy of the account (#984)
    local_history_import_ui  queued local backup import and safety-backup undo at startup
    history_transfer    spoken progress of the phone's history transfer (Neonize)
    identity_rules      linked phone number, group participant identity
    runtime_setup       legacy API state, npm health marker, restore choice
    wpp_update_validation  HTTP validation and recovery of the previous API after an update
    win32_helpers       elevation, hotkeys
    log_files           early log-file plumbing
    http_pool           the pooled requests session
    core.sync_lifecycle   generation/session ownership, backfill handoff, phone budget

Rules for this package:

* A new MainWindow feature goes into the mixin that owns its responsibility,
  or into a NEW module here when none does — never back into main.py, and
  never into a mixin just because it is the file you have open.
* A mixin must not import ``main`` (running as ``__main__`` it would execute
  main.py a second time). To reach a static/class member defined in another
  mixin, import that mixin class, or call it through ``self``.
* Logic that does not need ``self`` belongs in a plain-function module (here
  or under client/core/) with a direct test, not on a mixin.
* A module global a method uses is looked up in the module that method is
  defined in. Tests patch it with ``tests.god_modules.patch_main_global()``.
"""
