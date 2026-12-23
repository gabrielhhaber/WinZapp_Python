import sys
import wx

from ui.shortcut_bindings import accessible_shortcut


def split_mnemonic(label):
    """Split a locale label such as "&Answer" into ("Answer", "A").

    The returned label has no `&`, so Windows creates no mnemonic for it: a
    mnemonic also fires on the BARE letter while a button has focus (Win32's
    IsDialogMessage), which is how a letter typed into the composer answered
    or rejected a ringing call. The letter is handed back so the caller can
    register it as an Alt+<letter> accelerator instead. `&&` is a literal `&`.
    """
    plain = []
    letter = None
    i = 0
    while i < len(label):
        char = label[i]
        if char == "&" and i + 1 < len(label):
            following = label[i + 1]
            if following == "&":
                plain.append("&")
            else:
                plain.append(following)
                if letter is None:
                    upper = following.upper()
                    letter = upper if len(upper) == 1 else following
            i += 2
            continue
        plain.append(char)
        i += 1
    return "".join(plain), letter


def accelerator_keycode(letter):
    """The key code to register for Alt+<letter>, or None if it cannot fire.

    An accelerator entry on Windows takes a virtual-key code, which equals the
    character only for ASCII letters and digits. Any other letter (Romanian
    "Î") is resolved through the active keyboard layout; None when the layout
    has no plain key for it.
    """
    if not letter or len(letter) != 1:
        return None
    if letter.isascii() and letter.isalnum():
        return ord(letter.upper())
    if sys.platform != "win32":
        return None
    import ctypes

    scan = ctypes.windll.user32.VkKeyScanW
    scan.restype = ctypes.c_short
    # Scan the lowercase form: an uppercase letter reports Shift in the high
    # byte, which would wrongly read as "needs a modifier".
    result = scan(ord(letter.lower()))
    if result == -1 or (result >> 8) & 0xFF:  # unmapped, or needs Shift/Ctrl/Alt
        return None
    return result & 0xFF


class AccessibleShortcutCapture(wx.Accessible):
    """A native text field that announces a captured key rather than editable text."""

    def __init__(self, control, name):
        super().__init__()
        self.control, self.name = control, name

    def GetName(self, childId):
        return wx.ACC_OK, self.name

    def GetRole(self, childId):
        return wx.ACC_OK, wx.ROLE_SYSTEM_HOTKEYFIELD

    def GetValue(self, childId):
        return wx.ACC_OK, self.control.GetValue()


class AccessibleAltShortcutButton(wx.Accessible):
    """Reports Alt+<letter> as the keyboard shortcut of a button whose
    shortcut is an accelerator-table entry rather than a `&` mnemonic."""

    def __init__(self, letter, shortcut=None):
        super().__init__()
        self._letter = letter
        self._shortcut = shortcut

    def GetKeyboardShortcut(self, childId):
        return (wx.ACC_OK, self._shortcut if self._shortcut is not None else f"Alt+{self._letter}")


class AccessibleReorderButton(wx.Accessible):
    """Reports the key that moves an item of a reorderable list (Alt+Up Arrow /
    Alt+Down Arrow by default) as the shortcut of its Move up / Move down
    button, as the user configured it and in the app's language.

    `shortcut` is the announced fallback (i18n "accessible_alt_up" /
    "accessible_alt_down"), used only when no main window can say: NVDA reads
    whatever GetKeyboardShortcut() returns verbatim.
    """

    def __init__(self, shortcut_id, shortcut):
        super().__init__()
        self.shortcut_id = shortcut_id
        self.shortcut = shortcut

    def GetKeyboardShortcut(self, childId):
        return (wx.ACC_OK, accessible_shortcut(self, self.shortcut, (self.shortcut_id,)))


class AccessibleSearchInConversation(wx.Accessible):
    """Reports Ctrl+Shift+F as the keyboard shortcut for the search-in-conversation button."""

    def GetKeyboardShortcut(self, childId):
        return (wx.ACC_OK, accessible_shortcut(self, "Ctrl+Shift+F", ('messages.ID_CTRL_SHIFT_F',)))


class AccessibleSearchNextResult(wx.Accessible):
    """Reports F3 as the keyboard shortcut for the next-result button."""

    def GetKeyboardShortcut(self, childId):
        return (wx.ACC_OK, accessible_shortcut(self, "F3", ('messages.ID_F3',)))


class AccessibleSearchPrevResult(wx.Accessible):
    """Reports Shift+F3 as the keyboard shortcut for the previous-result button."""

    def GetKeyboardShortcut(self, childId):
        return (wx.ACC_OK, accessible_shortcut(self, "Shift+F3", ('messages.ID_SHIFT_F3',)))


class AccessibleStatusPrev(wx.Accessible):
    """Reports the keyboard shortcut for the previous-status button.

    Takes the announced string as a constructor argument (i18n's
    "accessible_ctrl_left") instead of a hardcoded "Ctrl+Left" — NVDA reads
    whatever GetKeyboardShortcut() returns completely verbatim, with no
    localization of its own, so a literal English string here was announced
    to every user regardless of the app's configured language.
    """

    def __init__(self, shortcut="Ctrl+Left"):
        super().__init__()
        self.shortcut = shortcut

    def GetKeyboardShortcut(self, childId):
        return (wx.ACC_OK, accessible_shortcut(self, self.shortcut, ('status.ID_CTRL_LEFT',)))


class AccessibleStatusDelete(wx.Accessible):
    """Reports the keyboard shortcut for My status's "Delete status" button,
    as it is configured (Delete by default). See AccessibleStatusPrev."""

    def __init__(self, shortcut="Delete"):
        super().__init__()
        self.shortcut = shortcut

    def GetKeyboardShortcut(self, childId):
        return (wx.ACC_OK, accessible_shortcut(self, self.shortcut, ('status.ID_DELETE',)))


class AccessibleStatusNext(wx.Accessible):
    """Reports the keyboard shortcut for the next-status button.

    See AccessibleStatusPrev's docstring — same reasoning.
    """

    def __init__(self, shortcut="Ctrl+Right"):
        super().__init__()
        self.shortcut = shortcut

    def GetKeyboardShortcut(self, childId):
        return (wx.ACC_OK, accessible_shortcut(self, self.shortcut, ('status.ID_CTRL_RIGHT',)))


class AccessibleSearchConversations(wx.Accessible):
    def __init__(self, shortcut):
        super().__init__()
        self.shortcut = shortcut

    def GetKeyboardShortcut(self, childId):
        return (wx.ACC_OK, accessible_shortcut(self, self.shortcut, ('chats.ID_CTRL_F', 'archived.ID_CTRL_F')))


class AccessibleRecordVoiceMessage(wx.Accessible):
    """A recording button. `candidates` are the ids of ITS shortcut: the one
    the user configured is what is announced, and `shortcut` only when no
    main window can say. The alternate-mode and computer-audio buttons each
    pass their own; with the Ctrl+R ids for all three, every one of them
    announced Ctrl+R while its real key went unsaid."""

    def __init__(self, shortcut, candidates=('messages.ID_CTRL_R', 'status.ID_CTRL_R')):
        super().__init__()
        self.shortcut = shortcut
        self.candidates = tuple(candidates)

    def GetKeyboardShortcut(self, childId):
        return (wx.ACC_OK, accessible_shortcut(self, self.shortcut, self.candidates))


class AccessibleSaveAs(wx.Accessible):
    """Reports Ctrl+S as the keyboard shortcut for the Save-As button."""

    def GetKeyboardShortcut(self, childId):
        return (wx.ACC_OK, accessible_shortcut(self, "Ctrl+S", ('messages.ID_CTRL_SHIFT_S', 'status.ID_CTRL_SHIFT_S', 'media.ID_CTRL_SHIFT_S')))


class AccessibleStarredActivate(wx.Accessible):
    """Reports Ctrl+Enter (whatever the person set under Shortcuts) as the
    shortcut of the starred messages windows' "Play audio or open the file"
    button."""

    def GetKeyboardShortcut(self, childId):
        return (wx.ACC_OK, accessible_shortcut(self, "Ctrl+Enter", ('starred.activate',)))


class AccessibleDescribeButton(wx.Accessible):
    """Reports Ctrl+Shift+I as the shortcut for the AI action button."""

    def GetKeyboardShortcut(self, childId):
        return (wx.ACC_OK, accessible_shortcut(self, "Ctrl+Shift+I", ('messages.ID_AI_ACTION', 'status.ID_CTRL_SHIFT_I', 'media.ID_CTRL_SHIFT_I')))


class AccessibleSummarizeUnread(wx.Accessible):
    """Reports the shortcut of the summarize-unread button (Ctrl+Shift+U by
    default, whatever the person set under Shortcuts)."""

    def GetKeyboardShortcut(self, childId):
        return (wx.ACC_OK, accessible_shortcut(self, "Ctrl+Shift+U", ('messages.ID_SUMMARIZE_UNREAD',)))


class AccessibleWritingHelp(wx.Accessible):
    """Reports the shortcut of the writing-help button (Alt+Shift+H by
    default, whatever the person set under Shortcuts)."""

    def GetKeyboardShortcut(self, childId):
        return (wx.ACC_OK, accessible_shortcut(self, "Alt+Shift+H", ('messages.ID_WRITING_HELP',)))


class AccessibleShowInFolder(wx.Accessible):
    """Reports Ctrl+Enter as the shortcut for the Show-in-folder button."""

    def GetKeyboardShortcut(self, childId):
        return (wx.ACC_OK, accessible_shortcut(self, "Ctrl+Enter", ('message_list.show_folder',)))


class AccessibleStatusCopyText(wx.Accessible):
    """Reports Ctrl+C as the keyboard shortcut for the status copy-text button."""

    def GetKeyboardShortcut(self, childId):
        return (wx.ACC_OK, accessible_shortcut(self, "Ctrl+C", ('status.ID_CTRL_C',)))


class AccessibleAskQuestion(wx.Accessible):
    """Reports Ctrl+Enter as the shortcut that sends the question in the AI
    result window. Enter itself stays a newline in the question field, so the
    shortcut is announced here and not written into the field's label."""

    def GetKeyboardShortcut(self, childId):
        return (wx.ACC_OK, accessible_shortcut(self, "Ctrl+Enter", ('ai_result.ask',)))


class AccessibleReadMoreButton(wx.Accessible):
    """Reports Alt+L as the keyboard shortcut for the Read-more button."""

    def GetKeyboardShortcut(self, childId):
        return (wx.ACC_OK, accessible_shortcut(self, "Alt+L", ('messages.ID_ALT_L',)))


class AccessibleReturnCallButton(wx.Accessible):
    """Reports Ctrl+Shift+R as the shortcut for the Return-call button.

    Shared with "react to message": the button only exists while a missed
    call is focused, and a call record cannot be reacted to, so the two
    never compete for the same row."""

    def GetKeyboardShortcut(self, childId):
        return (wx.ACC_OK, accessible_shortcut(self, "Ctrl+Shift+R", ('messages.ID_CTRL_SHIFT_R', 'calls.ID_CTRL_SHIFT_R')))


class AccessibleConversationDataButton(wx.Accessible):
    """Reports Ctrl+Shift+D as the keyboard shortcut for the conversation-data button."""

    def GetKeyboardShortcut(self, childId):
        return (wx.ACC_OK, accessible_shortcut(self, "Ctrl+Shift+D", ('messages.ID_CTRL_SHIFT_D',)))


class AccessibleVoiceCallButton(wx.Accessible):
    """Reports Ctrl+Shift+V as the keyboard shortcut for the Voice call button."""

    def GetKeyboardShortcut(self, childId):
        return (wx.ACC_OK, accessible_shortcut(self, "Ctrl+Shift+V", ('messages.ID_CTRL_SHIFT_V',)))


class AccessibleVideoCallButton(wx.Accessible):
    """Reports Ctrl+Alt+Shift+V as the keyboard shortcut for the Video call button."""

    def GetKeyboardShortcut(self, childId):
        return (wx.ACC_OK, accessible_shortcut(self, "Ctrl+Alt+Shift+V", ('messages.ID_CTRL_ALT_SHIFT_V',)))


class AccessibleCallEndButton(wx.Accessible):
    """Reports Ctrl+Shift+Q as the keyboard shortcut for the active-call
    window's end-call button."""

    def GetKeyboardShortcut(self, childId):
        return (wx.ACC_OK, accessible_shortcut(self, "Ctrl+Shift+Q", ('call.ID_CALL_END',)))


class AccessibleCallMuteButton(wx.Accessible):
    """Reports Ctrl+M as the keyboard shortcut for the active-call window's
    mute/unmute microphone button — same shortcut whether the button is
    currently offering to mute or unmute, so it stays accurate across the
    label swap."""

    def GetKeyboardShortcut(self, childId):
        return (wx.ACC_OK, accessible_shortcut(self, "Ctrl+M", ('call.ID_CALL_MUTE',)))


class AccessibleCallPromoteVideoButton(wx.Accessible):
    """Reports Ctrl+P as the keyboard shortcut for the active-call window's
    "switch to video" button, shown only while the call is voice."""

    def GetKeyboardShortcut(self, childId):
        return (wx.ACC_OK, accessible_shortcut(self, "Ctrl+P", ('call.ID_CALL_PROMOTE',)))


class AccessibleCallParticipantsButton(wx.Accessible):
    """Reports Ctrl+Shift+P as the keyboard shortcut for the active-call
    window's "Call participants" button (Ctrl+P is the switch to video)."""

    def GetKeyboardShortcut(self, childId):
        return (wx.ACC_OK, accessible_shortcut(self, "Ctrl+Shift+P", ('call.ID_CALL_PARTICIPANTS',)))


class AccessibleCallSettingsButton(wx.Accessible):
    """Reports Ctrl+C as the keyboard shortcut for the active-call window's
    settings button."""

    def GetKeyboardShortcut(self, childId):
        return (wx.ACC_OK, accessible_shortcut(self, "Ctrl+C", ('call.ID_CALL_SETTINGS',)))


class AccessibleCallVideoToggleButton(wx.Accessible):
    """Reports Ctrl+V as the keyboard shortcut for the active-call window's
    video on/off toggle button — same shortcut regardless of which state
    it's in."""

    def GetKeyboardShortcut(self, childId):
        return (wx.ACC_OK, accessible_shortcut(self, "Ctrl+V", ('call.ID_CALL_VIDEO',)))


class AccessibleAddAttachmentButton(wx.Accessible):
    """Reports Ctrl+Shift+A as the keyboard shortcut for the Add Attachment button."""

    def GetKeyboardShortcut(self, childId):
        return (wx.ACC_OK, accessible_shortcut(self, "Ctrl+Shift+A", ('messages.ID_CTRL_SHIFT_A',)))


class AccessibleEmojiButton(wx.Accessible):
    """Reports Ctrl+. as the keyboard shortcut for the Emoji button.

    The label used to bake the shortcut into its own text ("Emoji (Ctrl+.)"),
    which NVDA's "report shortcut key" (Shift+Numpad2) cannot separate from
    the name the way it can for Add Attachment/Record Voice Message above —
    both expose their shortcut through this same MSAA property instead of
    their label.

    Like every class here that only answers GetKeyboardShortcut(), it is
    handed to ui.shortcut_annotation.annotate_shortcut() rather than to
    SetAccessible(): the screen reader hears the same shortcut, sooner.
    """

    def GetKeyboardShortcut(self, childId):
        return (wx.ACC_OK, accessible_shortcut(self, "Ctrl+.", ('messages.ID_CTRL_PERIOD', 'status.ID_CTRL_PERIOD')))


class _VoiceButtonAccessible(wx.Accessible):
    """Base for voice-recording buttons with custom keyboard shortcuts.

    It can also host the reusable MSAA focus-cloak state for callers that
    genuinely must move focus. Voice-recording start no longer relies on that
    cloak: silent recording mode avoids the Send/Discard focus move entirely.
    Keeping the state here preserves keyboard-shortcut metadata if another
    caller arms the generic cloak helper.
    """

    def __init__(self, main_window, window=None):
        super().__init__()
        self._mw = main_window
        self.cloaked = False
        if window is not None:
            setattr(window, "_winzapp_focus_cloak", self)

    def GetName(self, childId):
        return (wx.ACC_NOT_IMPLEMENTED, "")

    def GetState(self, childId):
        if self.cloaked and childId == 0:
            return (wx.ACC_OK, wx.ACC_STATE_SYSTEM_FOCUSABLE)
        return (wx.ACC_NOT_IMPLEMENTED, 0)


class AccessibleDiscardVoiceMessage(_VoiceButtonAccessible):
    """Reports Ctrl+Shift+D as the keyboard shortcut for the Discard button."""

    def GetKeyboardShortcut(self, childId):
        return (wx.ACC_OK, accessible_shortcut(self, "Ctrl+Shift+D", ('messages.ID_CTRL_SHIFT_D', 'status.ID_CTRL_SHIFT_D')))


class AccessiblePauseResumeRecording(_VoiceButtonAccessible):
    """Reports Ctrl+Shift+P as the keyboard shortcut for the Pause/Resume button."""

    def __init__(self, main_window=None, window=None):
        super().__init__(main_window, window)

    def GetKeyboardShortcut(self, childId):
        return (wx.ACC_OK, accessible_shortcut(self, "Ctrl+Shift+P", ('messages.ID_CTRL_SHIFT_P', 'status.ID_CTRL_SHIFT_P')))


class AccessibleSendVoiceMessage(_VoiceButtonAccessible):
    """Reports Ctrl+R as the keyboard shortcut for the Send Voice Message button."""

    def GetKeyboardShortcut(self, childId):
        return (wx.ACC_OK, accessible_shortcut(self, "Ctrl+R", ('messages.ID_CTRL_R', 'status.ID_CTRL_R')))


class AccessibleMediaViewerSeekBack(wx.Accessible):
    """Reports Alt+V as the keyboard shortcut for the media viewer's
    "voltar 10 segundos" button (ui/media_viewer.py) — shared by both the
    conversation video player and the status player, both being the same
    MediaViewerDialog."""

    def GetKeyboardShortcut(self, childId):
        return (wx.ACC_OK, accessible_shortcut(self, "Alt+V", ('media.ID_ALT_V',)))


class AccessibleMediaViewerSeekForward(wx.Accessible):
    """Reports Alt+A as the keyboard shortcut for the media viewer's
    "avançar 10 segundos" button (ui/media_viewer.py) — shared by both the
    conversation video player and the status player, both being the same
    MediaViewerDialog."""

    def GetKeyboardShortcut(self, childId):
        return (wx.ACC_OK, accessible_shortcut(self, "Alt+A", ('media.ID_ALT_A',)))


class AccessibleMediaBitmapPanel(wx.Accessible):
    """Reports the current media type (e.g. "Foto", "Vídeo", "Áudio") as the accessible
    name for the MediaViewerDialog's display panel (ui/media_viewer.py)."""

    def __init__(self, get_label_cb=None):
        super().__init__()
        self._get_label_cb = get_label_cb

    def GetName(self, childId):
        if childId == 0 and callable(self._get_label_cb):
            try:
                lbl = self._get_label_cb()
                if lbl:
                    return (wx.ACC_OK, str(lbl))
            except Exception:
                pass
        return (wx.ACC_NOT_IMPLEMENTED, "")


class AccessiblePlayRecordedAudio(wx.Accessible):
    """Reports Ctrl+P as the keyboard shortcut for the Play/Stop
    recorded-audio-preview button — same shortcut whether the button is
    currently offering to play or to stop, so it stays accurate across the
    label swap."""

    def GetKeyboardShortcut(self, childId):
        return (wx.ACC_OK, accessible_shortcut(self, "Ctrl+P", ('chats.ID_PIN_LIST', 'status.ID_CTRL_P')))


class AccessibleNewConversationButton(wx.Accessible):
    """Reports Ctrl+N as the keyboard shortcut for the New Conversation button."""

    def GetKeyboardShortcut(self, childId):
        return (wx.ACC_OK, accessible_shortcut(self, "Ctrl+N", ('chats.ID_CTRL_N',)))


class AccessibleConversationFilter(wx.Accessible):
    """Reports Alt+Shift+F as the keyboard shortcut for the chat filter radio buttons."""

    def GetKeyboardShortcut(self, childId):
        return (wx.ACC_OK, accessible_shortcut(self, "Alt+Shift+F", ('chats.ID_FILTER_FOCUS',)))


class AccessibleMessagesListControl(wx.Accessible):
    """
    Reports a simple, fixed name (e.g. "Mensagens") for the conversation
    messages list control itself (childId 0) when it receives focus via
    Tab/Shift+Tab.

    Without this, NVDA falls back to a generic, redundant description built
    from the native control's window class and item count — e.g. "List Box
    200 itens" — instead of announcing just the field label. Applies to both
    the classic wx.ListCtrl and CompatListBoxMessagesCtrl so the announcement
    is identical regardless of which one is configured.

    Per-row announcements (childId > 0) are left untouched (ACC_NOT_IMPLEMENTED)
    so the screen reader keeps reading each message's content normally.

    The conversation's messages list is not given this object: it gets the
    name alone through ui.shortcut_annotation.annotate_name(), because a
    screen reader asks a list its role and name again for every row.
    """

    def __init__(self, label):
        super().__init__()
        self._label = label

    def GetName(self, childId):
        if childId == 0:
            return (wx.ACC_OK, self._label)
        return (wx.ACC_NOT_IMPLEMENTED, "")

    def GetRole(self, childId):
        if childId == 0:
            return (wx.ACC_OK, wx.ROLE_SYSTEM_LIST)
        return (wx.ACC_NOT_IMPLEMENTED, 0)


class AccessibleRecordingVolumeSlider(wx.Accessible):
    """Name the trackbar explicitly; leave native role/value/state unchanged.

    wx.SetName alone may not replace the native trackbar's inferred numeric
    label. Read the current name so language and capture-mode changes survive.
    """
    def __init__(self, slider):
        super().__init__()
        self._slider = slider

    def GetName(self, childId):
        if childId == 0:
            return (wx.ACC_OK, self._slider.GetName())
        return (wx.ACC_NOT_IMPLEMENTED, "")


class AccessibleAudioSlider(wx.Accessible):
    """The playback slider: named "Audio progress", its value the full spoken
    position, e.g. "1 minute and 40 seconds of 2 minutes and 29 seconds".

    NVDA reads the value from GetValue() verbatim (the native trackbar would
    say a bare percentage), so the sentence is built in the app's language by
    core.spoken_duration. Asked on demand, it is always current; seeks send a
    value-change event (ConversationPanel's _notify_audio_progress_changed).
    """

    def __init__(self, conversations_panel):
        super().__init__()
        self._panel = conversations_panel

    def GetName(self, childId):
        return (wx.ACC_OK, self._panel.main_window.i18n.t("audio_progress_label"))

    def GetValue(self, childId):
        try:
            return (wx.ACC_OK, self._panel.audio_progress_spoken())
        except Exception:
            return (wx.ACC_OK, "")


class MockListEvent:
    def __init__(self, index):
        self._index = index
    def GetIndex(self):
        return self._index
    def Skip(self):
        pass


class CompatListBoxMessagesCtrl(wx.ListBox):  # no type-ahead: rows are message text
    """
    Subclass of wx.ListBox that mimics the wx.ListCtrl API used elsewhere in
    the messages list code.

    wx.dataview.DataViewListCtrl (the previous alternative to the classic
    wx.ListCtrl) turned out to be a compound control whose generic backend
    is not natively screen-reader accessible on Windows — NVDA read only the
    raw "wxdataviewctrlmainwindow" window class, announced no label, and
    arrow-key navigation produced nothing at all. Plain wx.ListBox wraps a
    single native Win32 LISTBOX control (not the SysListView32 used by
    wx.ListCtrl), which is fully MSAA-accessible out of the box and — unlike
    SysListView32 — does not truncate item text at ~512 characters.
    """
    # From this many deleted rows the content is replaced in one call.
    # Measured on a list of 5718 rows: deleting 4794 of them one by
    # one took 649 ms (the Windows list box costs about 120 microseconds per
    # LB_DELETESTRING, wx or raw), replacing the content with the 924 that stay
    # took 13 ms. The screen reader also gets one reset instead of one event per
    # row. Below the limit the per-row path costs less than copying the list.
    BULK_REPLACE_ROWS = 200

    def __init__(self, parent, style=0):
        super().__init__(parent, style=wx.LB_SINGLE)
        self._activated_handler = None
        self._key_down_handler = None
        self._shortcut_handler = None
        # wx.ListBox has no built-in "activate" notification for Enter (only
        # EVT_LISTBOX_DCLICK, which is mouse-double-click only). A plain
        # EVT_KEY_DOWN binding is not reliable for Enter specifically:
        # Windows' dialog/panel keyboard navigation can claim WXK_RETURN
        # before it ever becomes a normal key event for a control that,
        # unlike wx.ListCtrl, has no native "activate" concept of its own —
        # this is exactly why Enter did nothing here. EVT_CHAR_HOOK
        # intercepts before that navigation processing, so bind it here
        # unconditionally instead of trying to fold Enter into EVT_KEY_DOWN.
        self.Bind(wx.EVT_CHAR_HOOK, self._on_char_hook)
        self.Bind(wx.EVT_SET_FOCUS, self._on_set_focus)

    def _on_set_focus(self, event):
        # Before Windows says which row has the focus: it says the caret's.
        self.settle_row()
        event.Skip()

    def set_key_down_handler(self, handler):
        self._key_down_handler = handler

    def set_shortcut_handler(self, handler):
        self._shortcut_handler = handler

    def _on_char_hook(self, event):
        if self.HasFocus():
            self.settle_row()
            shortcut = getattr(self, "_shortcut_handler", None)
            if shortcut is not None and shortcut(event):
                return
            if (event.GetKeyCode() in (wx.WXK_RETURN, wx.WXK_NUMPAD_ENTER)
                    and event.ControlDown()
                    and self._key_down_handler is not None):
                # Modified Enter belongs to the panel's shortcut handler.
                # Sending it through the plain activation path made
                # Ctrl+Enter play videos instead of handling issue #94.
                self._key_down_handler(event)
                if not event.GetSkipped():
                    return
            elif event.GetKeyCode() in (wx.WXK_RETURN, wx.WXK_NUMPAD_ENTER):
                row = self.GetSelection()
                if row != wx.NOT_FOUND and self._activated_handler is not None:
                    self._activated_handler(MockListEvent(row))
                    return
            elif self._key_down_handler is not None:
                self._key_down_handler(event)
                if not event.GetSkipped():
                    return
        event.Skip()

    def InsertColumn(self, col, heading, format=0, width=-1):
        pass  # wx.ListBox has no columns — single text per row.

    def SetColumn(self, col, listItem):
        pass  # wx.ListBox has no columns.

    def GetItemCount(self):
        return self.GetCount()

    def DeleteAllItems(self):
        self.Clear()

    def Focus(self, row):
        if 0 <= row < self.GetCount() and self.GetSelection() != row:
            self.SetSelection(row)

    def Select(self, row, select=True):
        if select:
            if 0 <= row < self.GetCount() and self.GetSelection() != row:
                self.SetSelection(row)
        else:
            self.Deselect(row)

    def EnsureVisible(self, row):
        if 0 <= row < self.GetCount():
            super().EnsureVisible(row)

    def SetItemText(self, row, col_or_text, text=None):
        if text is None:
            self.SetString(row, col_or_text)
        else:
            self.SetString(row, text)

    def GetItemText(self, row, col=0):
        return self.GetString(row)

    def RefreshItem(self, row):
        """Repaint one row — wx.ListCtrl's per-row repaint, mapped onto the
        whole-control Refresh() a native LISTBOX offers instead.

        Callers use this after SetItemText() because Windows otherwise defers
        the visual update to the next paint cycle, which shows up as a
        delivery-status icon or an upload percentage that stays frozen until
        the user leaves and re-enters the conversation. wx.ListBox has no
        per-row equivalent, so the honest mapping is a full Refresh(): a
        message list holds one screenful of rows, and this runs on single
        status/progress updates, not in a loop.

        Defined here rather than guarded at each call site because there are
        three of them in ui/conversations.py and they behaved differently
        without it — two are wrapped in `try/except Exception: pass` and so
        silently skipped the repaint under this control (the exact frozen-icon
        symptom refresh_message_status()'s own comment says the call exists to
        prevent), while the third raised AttributeError out of a wx.CallAfter
        callback and broke upload progress. One method fixes all three, and
        keeps the next caller from having to know.
        """
        if 0 <= row < self.GetCount():
            self.Refresh()

    def Append(self, entry_tuple):
        super().Append(entry_tuple[0])

    def InsertItem(self, pos, text):
        """Insert at pos, preserving the selected row and OS-level focus so
        a live message arriving mid-navigation doesn't jump the cursor."""
        selected  = self.GetSelection()
        had_focus = self.HasFocus()
        self.Insert(text, pos)
        if selected != wx.NOT_FOUND:
            restored = selected + 1 if pos <= selected else selected
            self.SetSelection(restored)
        if had_focus:
            self.SetFocus()
        return pos

    def DeleteItem(self, row):
        """Delete row, preserving the selected row and OS-level focus so
        dismissing the unread separator doesn't jump the cursor."""
        count = self.GetCount()
        if row < 0 or row >= count:
            return
        selected  = self.GetSelection()
        had_focus = self.HasFocus()
        self.Delete(row)
        if selected != wx.NOT_FOUND and self.GetCount() > 0:
            if selected > row:
                restored = selected - 1
            elif selected == row:
                restored = max(0, row - 1)
            else:
                restored = selected
            self.SetSelection(restored)
        if had_focus:
            self.SetFocus()

    def insert_rows(self, pos, texts, quiet=False):
        """Insert *texts* as one block at *pos*. Same result as calling
        InsertItem() for each, but the selected row and the focus are restored
        once: per row, SetSelection() and SetFocus() each raised an event for
        the screen reader, and a block of 900 older messages stalled the window
        for seconds.

        *quiet* raises no event when the control moved its selected row by
        itself, as the Windows list box does, and keeps the same rows on screen.
        Two things are then behind until settle_row(): the native caret, which
        the arrow keys start from (a key or the focus coming back settles it first), and the index the
        screen reader has for the row."""
        texts = list(texts)
        if not texts:
            return
        selected = self.GetSelection()
        had_focus = self.HasFocus()
        top = self.GetTopItem() if quiet else wx.NOT_FOUND
        try:
            self.InsertItems(texts, pos)
            if top != wx.NOT_FOUND and pos <= top:
                self.SetFirstItem(top + len(texts))
        finally:
            if selected != wx.NOT_FOUND:
                wanted = selected + len(texts) if pos <= selected else selected
                if not quiet or self.GetSelection() != wanted:
                    self.SetSelection(wanted)
            if had_focus and not (quiet and self.HasFocus()):
                self.SetFocus()

    def settle_row(self):
        """Bring the native caret to the selected row after quiet inserts. The
        Windows list box moves its selection with the row and leaves the caret
        on the old index (measured), so Down would go to another message.
        Selecting the row again is what moves it: LB_SETCARETINDEX does nothing
        in a single selection list box. It raises the events of a move, once."""
        if sys.platform != "win32":
            return
        import ctypes
        lb_getcaretindex, row = 0x019F, self.GetSelection()
        if row != wx.NOT_FOUND and ctypes.windll.user32.SendMessageW(
                self.GetHandle(), lb_getcaretindex, 0, 0) != row:
            self.SetSelection(row)

    def delete_rows(self, rows):
        """Delete *rows* (indexes, highest first, as plan_row_diff() gives
        them) with the same result as calling DeleteItem() for each, restoring
        the selected row and the focus once."""
        rows = list(rows)
        if not rows:
            return
        count = self.GetCount()
        selected = self.GetSelection()
        had_focus = self.HasFocus()
        restore = selected
        bulk = len(rows) >= self.BULK_REPLACE_ROWS
        strings = self.GetStrings() if bulk else None
        for row in rows:
            if row < 0 or row >= count:
                continue
            if bulk:
                del strings[row]
            else:
                self.Delete(row)
            count -= 1
            if restore != wx.NOT_FOUND:
                if count <= 0:
                    restore = wx.NOT_FOUND
                elif restore > row:
                    restore -= 1
                elif restore == row:
                    restore = max(0, row - 1)
        if bulk:
            self.Freeze()       # 1000 rows: 92 ms with redraws, 17 ms frozen
            try:
                self.SetItems(strings)
            finally:
                self.Thaw()
        if restore != wx.NOT_FOUND and count > 0:
            self.SetSelection(restore)
        if had_focus:
            self.SetFocus()

    def replace_rows(self, texts):
        """Make the rows exactly *texts* (as many as there are now, or any
        number) in one call, with the selected row and the focus put back once:
        the same result as SetString() on each, without the delete and insert
        of a row per call."""
        selected = self.GetSelection()
        had_focus = self.HasFocus()
        self.Freeze()       # 1000 rows: 92 ms with redraws, 17 ms frozen
        try:
            self.SetItems(list(texts))
        finally:
            self.Thaw()
        if selected != wx.NOT_FOUND and selected < len(texts):
            self.SetSelection(selected)
        if had_focus:
            self.SetFocus()

    def get_row_texts(self):
        """The text of every row in one call."""
        return self.GetStrings()

    def GetFocusedItem(self):
        return self.GetSelection()

    def GetFirstSelected(self):
        return self.GetSelection()

    def GetSelectedItemCount(self):
        """One row is selected at a time on this single-selection control."""
        return 0 if self.GetSelection() == wx.NOT_FOUND else 1

    def Bind(self, event_type, handler, *args, **kwargs):
        if event_type == wx.EVT_LIST_ITEM_ACTIVATED:
            # wx.ListBox has no Enter-to-activate notification of its own
            # (EVT_LISTBOX_DCLICK is mouse-double-click only) — _on_char_hook
            # invokes this same handler on Enter (see __init__).
            self._activated_handler = handler
            def _on_dclick(evt):
                row = self.GetSelection()
                if row != wx.NOT_FOUND:
                    handler(MockListEvent(row))
            super().Bind(wx.EVT_LISTBOX_DCLICK, _on_dclick, *args, **kwargs)

        elif event_type in (wx.EVT_LIST_ITEM_SELECTED, wx.EVT_LIST_ITEM_FOCUSED):
            def _on_selected(evt):
                row = self.GetSelection()
                if row != wx.NOT_FOUND:
                    handler(MockListEvent(row))
                evt.Skip()
            super().Bind(wx.EVT_LISTBOX, _on_selected, *args, **kwargs)

        else:
            super().Bind(event_type, handler, *args, **kwargs)
