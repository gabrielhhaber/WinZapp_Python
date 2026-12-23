"""WhatsApp-like arrangement of the main window, used with a colour theme.

The controls themselves are untouched: same windows, same parents, same
creation order -- and creation order is what Tab and the screen reader
follow. Only the sizers that place them on screen change:

* the chat list and its search and filter controls become a column on the
  left, the open conversation fills the rest on the right;
* the chat's buttons go beside its name, the composer's beside the field, and
  other runs of buttons, one per line before, become one wrapping row;
* common buttons are drawn as icons, with their label as the tooltip;
* captions that repeat what the eye already sees take one pixel. They stay in
  the window, so they still name the control after them.

Which control goes where is worked out by plan_conversation(), without wx.
What the lists and the bubbles look like is ui/wa_views/.

apply() arranges each part once and brings sizes, texts and colours up to date
on every call (main_window/appearance.py). Unticking the option takes effect
when WinZapp restarts.
"""

from __future__ import annotations

import logging

import wx

from core import font_scale
from ui import theme
from ui.conversation_panel.composer import wrapped_field_width
from ui.list_column_fit import bind_single_column_fit
from ui.theme_colours import OUTLINE

#: attribute of ConversationsPanel -> (glyph, primary)
ICON_BUTTONS = {
    "_new_conv_btn": ("\uE710", True),
    "_wa_list_reload": ("\uE72C", False),
    "_wa_list_manage": ("\uE8FD", False),
    "_search_open_btn": ("\uE721", False),
    "_video_call_btn": ("\uE714", False),
    "_voice_call_btn": ("\uE717", False),
    "_pinned_messages_btn": ("\uE718", False),
    "_emoji_btn": ("\uE76E", False),
    "_add_attachment_btn": ("\uE723", False),
    "record_voice_message_btn": ("\uE720", False),
    "send_message_btn": ("\uE724", True),
    "_record_voice_system_btn": ("\uE7F4", False),
}
HEADER_ICONS = ("_video_call_btn", "_voice_call_btn", "_pinned_messages_btn", "_search_open_btn")
COMPOSER_LEFT = ("_emoji_btn", "_add_attachment_btn")
COMPOSER_RIGHT = ("send_message_btn", "record_voice_message_btn", "_record_voice_system_btn")

BODY_POINTS = 11
TITLE_POINTS = 17


# ── What goes where, without wx ──────────────────────────────────────────────

def plan_conversation(items, wraps=False):
    """Rows of the conversation, from *items*: its controls in their order, as
    (attribute name or "", is a push button). Nothing here depends on what is
    visible at the moment: controls come and go with each chat.

    Each row is a list of indexes with its kind:
    "header"    the chat's name and the icons beside it
    "composer"  icons, the message field, icons
    "buttons"   a wrapping row of buttons
    "one"       a control alone in its row, placed as it was

    With *wraps*, the field has a width of its own, in characters, so that a
    line read with the arrow keys has that length: it keeps a whole row."""
    where = {name: index for index, (name, _button) in enumerate(items) if name}

    def found(names):
        return [where[name] for name in names if name in where]

    beside = {}
    if "_conv_data_btn" in where:
        beside[where["_conv_data_btn"]] = ("header", [where["_conv_data_btn"]] + found(HEADER_ICONS))
    field = where.get("message_field")
    after_field = []
    if field is not None:
        left, right = found(COMPOSER_LEFT), found(COMPOSER_RIGHT)
        if wraps:
            beside[field] = ("one", [field])
            after_field = [("buttons", left + right)] if left + right else []
        else:
            beside[field] = ("composer", left + [field] + right)
    placed = {index for _kind, row in list(beside.values()) + after_field for index in row}

    rows, run = [], []
    for index, (_name, button) in enumerate(items):
        if index not in beside and index in placed:
            continue
        if button and index not in beside:
            run.append(index)
            continue
        if run:
            rows.append(("buttons", run))
            run = []
        rows.append(beside.get(index, ("one", [index])))
        if index == field:
            rows += after_field
    if run:
        rows.append(("buttons", run))
    return rows


def column_width(total, percent, unit, filters=0) -> int:
    """Width of the chat list's column in a window *total* wide: WhatsApp's
    400 pixels, more with a larger font, and never most of a narrow window.
    *filters* is the width of the filters in the chosen language, given more
    room when they need it."""
    wanted = 100 * unit * (100 + max(0, percent - 100) / 2) / 100
    usual = min(wanted, max(60 * unit, total * 0.38))
    return int(max(usual, min(filters, total * 0.45)))


def icons_fit(total, icons, side, unit) -> bool:
    """Whether a row *total* wide has room for its *icons*, *side* pixels
    each, and 40 units of the field or the name they stand beside."""
    return total - icons * (side + 6) - 28 >= 40 * unit


def grown(size, percent, most=150) -> int:
    """*size* in pixels at the chosen font size. Icons stop growing at *most*:
    past it they would leave no room for the field beside them."""
    return round(size * min(max(percent, 100), most) / 100)


# ── Applying ─────────────────────────────────────────────────────────────────

def apply_for_current_theme(main_window) -> None:
    """Arrange the window like WhatsApp; colours follow the theme in use
    ("system" keeps Windows' colours but the same arrangement). Raises only
    when the conversation itself could not be arranged, and then it is as it
    was; any other part that fails is logged and stays the plain one."""
    panel = main_window.conversations_panel
    if not getattr(panel, "_wa_left", None):
        undo = _arrange_conversation(panel)
        try:
            _arrange_chat_column(panel)
        except Exception:
            undo()
            raise
    for step in (_arrange_navigation, _arrange_side_panels, _dress_conversations, _install_views,
                 place_chat_panels):
        try:
            step(main_window)
        except Exception:
            logging.exception("[layout] %s failed", step.__name__)
    main_window.Layout()


def _install_views(main_window):
    from ui import wa_views
    wa_views.install(main_window)


def _percent(main_window) -> int:
    return font_scale.scale_of(getattr(main_window, "settings", None))


def _unit(window) -> int:
    return max(4, window.FromDIP(4))


# ── Rebuilding a sizer ───────────────────────────────────────────────────────

def _take_out(sizer):
    """[(window or sizer, proportion, flag, border)] of what *sizer* held."""
    specs = []
    while sizer.GetItemCount():
        item = sizer.GetItem(0)
        target = item.GetWindow() or item.GetSizer()
        if target is not None:
            specs.append((target, item.GetProportion(), item.GetFlag(), item.GetBorder()))
        sizer.Detach(0) if target is not None else sizer.Remove(0)
    return specs


def _let_go(sizer, kept):
    """Take everything out of a half-built sizer, down to the *kept* parts."""
    for target, *_rest in _take_out(sizer):
        if isinstance(target, wx.Sizer) and not any(target is part for part in kept):
            _let_go(target, kept)


def rebuild(window, orientation, build):
    """Give *window* a new sizer, filled by build(sizer, specs) with what the
    old one held. If that fails the old one gets everything back, in order.
    Returns what puts everything back later."""
    old = window.GetSizer()
    specs = _take_out(old)
    made = wx.BoxSizer(orientation)
    was = old.GetOrientation()

    def put_back(sizer):
        _let_go(made, [spec[0] for spec in specs])
        for spec in specs:
            sizer.Add(*spec)
        return sizer
    try:
        build(made, specs)
    except Exception:
        put_back(old)
        raise
    window.SetSizer(made)       # deletes the empty old one
    return lambda: window.SetSizer(put_back(wx.BoxSizer(was)))


def _is_push_button(target) -> bool:
    return isinstance(target, wx.Button) and type(target).__name__ != "CommandLinkButton"


def _holds(target, window) -> bool:
    return isinstance(target, wx.Sizer) and target.GetItem(window) is not None


def _arrange_conversation(panel):
    field = panel.message_field
    names = {name: getattr(panel, name, None)
             for name in ("_conv_data_btn",) + HEADER_ICONS + COMPOSER_LEFT + COMPOSER_RIGHT}

    def build(sizer, specs):
        wraps = any(_holds(spec[0], field) for spec in specs)
        items = []
        for target, *_rest in specs:
            name = next((name for name, window in names.items() if window is target), "")
            if target is field or _holds(target, field):
                name = "message_field"
            items.append((name, _is_push_button(target)))
        panel._wa_icon_rows = []
        for kind, row in plan_conversation(items, wraps):
            made = _add_row(sizer, kind, [specs[index] for index in row], field)
            if made is not None:
                panel._wa_icon_rows.append(made)

    return rebuild(panel.conversation_panel, wx.VERTICAL, build)


def _add_row(sizer, kind, specs, field):
    # Each row is in the sizer before anything is in the row: a failure takes
    # everything out again from there.
    if kind == "one":
        sizer.Add(*specs[0])
    elif kind == "buttons":
        row = wx.WrapSizer(wx.HORIZONTAL)
        sizer.Add(row, 0, wx.EXPAND | wx.LEFT | wx.RIGHT, 6)
        for target, *_rest in specs:
            row.Add(target, 0, wx.RIGHT | wx.BOTTOM, 6)
    else:
        targets = [spec[0] for spec in specs]
        return IconRow(sizer, targets, field if kind == "composer" else targets[0])
    return None


class IconRow:
    """The message field or the chat's name with icons beside it, or below it
    in a window with no room for both."""

    def __init__(self, sizer, targets, main):
        self.targets, self.main = targets, main
        self.under = False
        box = wx.BoxSizer(wx.VERTICAL)
        sizer.Add(box, 0, wx.EXPAND | wx.ALL, 6)
        self.beside, self.below = wx.BoxSizer(wx.HORIZONTAL), wx.WrapSizer(wx.HORIZONTAL)
        box.Add(self.beside, 0, wx.EXPAND)
        box.Add(self.below, 0, wx.EXPAND)
        self._fill()

    def _fill(self):
        for target in self.targets:
            if target is self.main:
                self.beside.Add(target, 1, wx.EXPAND | wx.LEFT | wx.RIGHT,
                                8 if isinstance(target, wx.TextCtrl) else 0)
            else:
                (self.below if self.under else self.beside).Add(
                    target, 0, wx.ALIGN_CENTER_VERTICAL | wx.LEFT | wx.RIGHT, 3)

    def fit(self, total, side, unit) -> bool:
        """True when the icons moved. All of them are counted, also the ones
        hidden now, or they would jump while someone types."""
        under = not icons_fit(total, len(self.targets) - 1, side, unit)
        if under == self.under:
            return False
        self.under = under
        _take_out(self.beside)
        _take_out(self.below)
        self._fill()
        return True


def _fit_icons(panel):
    inner = panel.conversation_panel
    unit = _unit(panel)
    side = grown(10 * unit, _percent(panel.main_window))
    return any([row.fit(inner.GetClientSize().width, side, unit) for row in panel._wa_icon_rows])


def _arrange_chat_column(panel):
    """The chat list and what is above it on the left, the chat on the right."""
    # Created last, so it comes after every other control for Tab and for the
    # name Windows gives a control from the text before it.
    title = wx.StaticText(panel, label="")
    left = wx.BoxSizer(wx.VERTICAL)

    def build(sizer, specs):
        top = wx.BoxSizer(wx.HORIZONTAL)
        top.Add(title, 1, wx.ALIGN_CENTER_VERTICAL | wx.LEFT, 12)
        left.Add(top, 0, wx.EXPAND | wx.TOP | wx.BOTTOM, 8)
        sizer.Add(left, 0, wx.EXPAND)
        for target, proportion, flag, border in specs:
            if target is panel.conversation_panel:
                sizer.Add(target, 1, wx.EXPAND | wx.LEFT, 9)
            elif target is panel._new_conv_btn:
                top.Add(target, 0, wx.ALIGN_CENTER_VERTICAL | wx.RIGHT, 8)
            else:
                left.Add(target, proportion, flag, border)
    try:
        rebuild(panel, wx.HORIZONTAL, build)
    except Exception:
        title.Destroy()
        raise
    panel._wa_title = title
    _follow_width(panel, left)


def _follow_width(panel, left):
    """Keep the left column's width right for the window's."""
    panel._wa_left = left

    def on_size(event):
        event.Skip()        # wx places the controls after this
        _set_column(panel)
    panel.Bind(wx.EVT_SIZE, on_size)
    if getattr(panel, "_wa_surface", None) is None:
        panel._wa_surface = Surface(panel)


def _set_column(panel):
    total = panel.GetParent().GetClientSize().width
    # Every panel's column has the chats' width: the list stays where it is.
    filters = panel.main_window.conversations_panel._filter_radio.GetBestSize().width + 2 * _unit(panel)
    panel._wa_left.SetMinSize((column_width(total, _percent(panel.main_window), _unit(panel), filters), -1))


# ── Around the conversations: rail, archived, locked, calls, status ──────────

def _arrange_navigation(main_window):
    nav = main_window.navigation_panel
    if not getattr(nav, "_wa_arranged", False):
        nav._wa_arranged = True
        for sizer, window in ((nav.GetSizer(), nav.nav_list), (nav.GetContainingSizer(), nav)):
            item = sizer.GetItem(window) if sizer is not None else None
            if item is not None:
                item.SetBorder(0)
        _flat_list(nav.nav_list)
        bind_single_column_fit(nav.nav_list)
        _hide_caption(nav.nav_label)
    width = grown(16 * _unit(nav), _percent(main_window))
    nav.SetMinSize((width, -1))
    nav.SetMaxSize((width, -1))


def _side_panels(main_window):
    """(panel, its title, captions, search field and its caption, what goes on
    the right, lists)."""
    found = []
    archived = getattr(main_window, "archived_conversations_panel", None)
    if archived is not None:
        found.append((archived, archived.conversations_label, [archived.search_label],
                      (archived.search_field, archived.search_label), None, [archived.conversations_list]))
    locked = getattr(main_window, "locked_conversations_panel", None)
    if locked is not None:
        found.append((locked, locked.heading, [locked.search_label],
                      (locked.search_field, locked.search_label), None, [locked.conversations_list]))
    calls = getattr(main_window, "calls_panel", None)
    if calls is not None:
        found.append((calls, None, list(calls._list_labels.values()), None, None, list(calls._lists.values())))
    status = getattr(main_window, "status_panel", None)
    if status is not None:
        found.append((status, None, [status._list_label], None, status._viewer_panel, [status._status_list]))
    return found


def _arrange_side_panels(main_window):
    for panel, title, captions, search, viewer, lists in _side_panels(main_window):
        try:
            if not getattr(panel, "_wa_left", None):
                _split_side_panel(panel, viewer)
                for caption in captions:
                    _hide_caption(caption)
                for lst in lists:
                    _flat_list(lst)
                    if title is None:       # the chat lists follow it already
                        bind_single_column_fit(lst)
            _set_column(panel)
            if title is not None:
                _set_title(title, _percent(main_window))
            if search is not None:
                _dress_field(panel, search[0], search[1])
            panel._wa_surface.refresh()
            panel.Layout()
        except Exception:
            logging.exception("[layout] %s not arranged", type(panel).__name__)


def _split_side_panel(panel, viewer):
    left = wx.BoxSizer(wx.VERTICAL)

    def build(sizer, specs):
        sizer.Add(left, 0, wx.EXPAND)
        for spec in specs:
            if viewer is not None and spec[0] is viewer:
                sizer.Add(viewer, 1, wx.EXPAND | wx.LEFT, 14)
            else:
                left.Add(*spec)
    rebuild(panel, wx.HORIZONTAL, build)
    _follow_width(panel, left)


def place_chat_panels(main_window):
    """A chat opened from the archived or locked list sits beside that list.
    The main column then has no list, only its search and filters, and goes
    above the chat instead of standing half empty beside it."""
    panel = main_window.conversations_panel
    others = [getattr(main_window, name, None)
              for name in ("archived_conversations_panel", "locked_conversations_panel")]
    others = [other for other in others if other is not None and getattr(other, "_wa_left", None)]
    if not getattr(panel, "_wa_follows_lists", False):
        panel._wa_follows_lists = True

        def on_show(event):
            event.Skip()
            _call_later(place_chat_panels, main_window)
        for window in [panel, panel.conversations_list] + others:
            window.Bind(wx.EVT_SHOW, on_show)
        _put_before(panel, others)
    if not panel:
        return
    own_list = panel.conversations_list.IsShown()
    row = panel.GetSizer()
    row.SetOrientation(wx.HORIZONTAL if own_list else wx.VERTICAL)
    panel._wa_title.Show(own_list)
    around = panel.GetContainingSizer()
    if around is not None:
        beside = panel.IsShown() and any(other.IsShown() for other in others)
        around.SetOrientation(wx.HORIZONTAL if beside else wx.VERTICAL)
        for other in others:
            around.GetItem(other).SetProportion(0 if beside else 1)
    _set_column(panel)
    panel._wa_surface.refresh()
    panel.GetParent().Layout()
    panel.Layout()


def _put_before(panel, others):
    """The locked list comes after the chat in the window; on its left here."""
    sizer = panel.GetContainingSizer()
    if sizer is None:
        return
    for other in others:
        item = sizer.GetItem(other)
        spec = (other, item.GetProportion(), item.GetFlag(), item.GetBorder())
        sizer.Detach(other)
        place = next(index for index, held in enumerate(sizer.GetChildren()) if held.GetWindow() is panel)
        sizer.Insert(place, *spec)


def _call_later(function, *args):
    if wx.GetApp() is not None:     # windows still report while the app ends
        wx.CallAfter(lambda: args[0] and function(*args))


# ── Sizes, texts and icons ───────────────────────────────────────────────────

def _dress_conversations(main_window):
    panel = main_window.conversations_panel
    percent = _percent(main_window)
    if not getattr(panel, "_wa_dressed", False):
        panel._wa_dressed = True
        for name in ("search_label", "_wa_list_label", "conversations_label", "messages_label"):
            _hide_caption(getattr(panel, name))

        def on_size(event):
            event.Skip()        # wx places the controls after this
            _fit_icons(panel)
        panel.conversation_panel.Bind(wx.EVT_SIZE, on_size)
        for lst in [panel.conversations_list] + list(panel._message_list_controls.values()):
            _flat_list(lst)
    panel._wa_title.SetLabel(main_window.i18n.t("conversations").replace("&", ""))
    _set_title(panel._wa_title, percent)
    side = grown(10 * _unit(panel), percent)
    for name, (glyph, primary) in ICON_BUTTONS.items():
        button = getattr(panel, name, None)
        if button is not None:
            _dress_icon(button, glyph, primary, side)
    panel._pinned_messages_btn.winzapp_badge = lambda: (
        len(panel._pinned_messages) if panel._pinned_snapshot_known else 0)
    _dress_field(panel, panel.search_field, panel.search_label)
    _dress_message_field(panel, percent)
    if _fit_icons(panel):
        panel.conversation_panel.Layout()
    for owner in (panel, main_window.archived_conversations_panel):
        if theme.current_theme() != theme.THEME_SYSTEM:
            radio = owner._filter_radio
            theme._win32.paint_as_chips(radio.GetHandle(), radio.GetCount())


def _set_title(label, percent):
    """Large and bold; cut with an ellipsis rather than widening its column."""
    font_scale.set_base_size(label, TITLE_POINTS, percent, bold=True)
    label.SetWindowStyleFlag(label.GetWindowStyleFlag() | wx.ST_ELLIPSIZE_END)
    label.SetMinSize((40, _line_height(label)))
    row = label.GetContainingSizer()
    if row.GetOrientation() == wx.VERTICAL:
        row.GetItem(label).SetFlag(wx.EXPAND | wx.LEFT | wx.RIGHT | wx.TOP)


def _dress_icon(button, glyph, primary, side):
    if not getattr(button, "winzapp_icon", None):
        button.winzapp_icon = glyph
        button.winzapp_icon_primary = primary
        theme.install_flat_button(button)

        def on_enter(event):
            event.Skip()
            _set_tip(button)        # the label may have changed: "Pinned messages (3)"
        button.Bind(wx.EVT_ENTER_WINDOW, on_enter)
    _set_tip(button)
    button.SetMinSize((side, side))
    button.Refresh()


def _set_tip(button):
    """The label a screen reader reads shows as the tooltip."""
    label = theme.strip_mnemonic(button.GetLabel())
    if button.GetToolTipText() != label:
        button.SetToolTip(label)


def _hide_caption(label):
    """One pixel, but still shown: Windows names the next control after it.
    The font is left alone, or a change of font size would bring it back."""
    label.SetWindowStyleFlag(label.GetWindowStyleFlag() | wx.ST_NO_AUTORESIZE)
    label.SetMinSize((1, 1))
    label.SetMaxSize((1, 1))
    label.SetSize((1, 1))


def _flat(window):
    window.SetWindowStyleFlag((window.GetWindowStyleFlag() & ~wx.BORDER_MASK) | wx.BORDER_NONE)


def _flat_list(lst):
    """No border and no column heading. The small minimum matters: a report
    list asks for the width of its columns, and they follow its own."""
    _flat(lst)
    lst.SetMinSize((40, 40))
    if isinstance(lst, wx.ListCtrl):
        lst.SetWindowStyleFlag(lst.GetWindowStyleFlag() | wx.LC_NO_HEADER)
        theme._win32.no_label_tips(lst.GetHandle())


def _line_height(window) -> int:
    return window.GetTextExtent("Ág")[1]


def _dress_field(panel, field, caption):
    """A rounded search box, with its hidden caption as the hint."""
    unit = _unit(field)
    if panel._wa_surface.follow(field, 2 * unit):
        _flat(field)
        theme._win32.drop_scrollbars(field.GetHandle())
        field.winzapp_margin = 3 * unit
        # Windows writes at the top of a field: the room above and below the
        # text is outside it, inside the outline.
        item = field.GetContainingSizer().GetItem(field)
        item.SetFlag(wx.EXPAND | wx.ALL)
        item.SetBorder(2 * unit + 2)
    font_scale.set_base_size(field, BODY_POINTS, _percent(panel.main_window))
    theme._win32.set_margins(field.GetHandle(), 3 * unit)
    field.SetMinSize((-1, _line_height(field) + 2))
    hint = theme.strip_mnemonic(caption.GetLabel())
    if field.GetHint() != hint:
        field.SetHint(hint)


def _dress_message_field(panel, percent):
    field, unit = panel.message_field, _unit(panel)
    parent = panel.conversation_panel
    surface = getattr(parent, "_wa_surface", None)
    wraps = not field.HasFlag(wx.TE_DONTWRAP)
    if surface is None:
        surface = parent._wa_surface = Surface(parent)
        surface.follow(field, unit)
        _flat(field)
        if not wraps:
            theme._win32.drop_scrollbars(field.GetHandle())
    font_scale.set_base_size(field, BODY_POINTS, percent)
    theme._win32.set_margins(field.GetHandle(), 3 * unit)
    # When it wraps at a number of characters, its width is that setting's.
    width = wrapped_field_width(field, panel.main_window.settings) + 6 * unit if wraps else 40 * unit
    field.SetMinSize((width, 2 * _line_height(field) + 2 * unit))
    surface.refresh()


class Surface:
    """What a panel paints behind its controls: the rounded outline of its
    fields, and the line beside the left column."""

    def __init__(self, window):
        self.window = window
        self.fields = []        # (field, room between it and its outline)
        window.Bind(wx.EVT_PAINT, self._on_paint)

    def refresh(self):
        self.window.Refresh()

    def follow(self, field, room) -> bool:
        """Draw around *field* from now on; False when it already was."""
        if any(field is followed for followed, _room in self.fields):
            return False
        self.fields.append((field, room))

        def on_change(event):
            event.Skip()
            if field and self.window:       # not while the window is destroyed
                self.window.RefreshRect(self._around(field, room))
        for event in (wx.EVT_SET_FOCUS, wx.EVT_KILL_FOCUS, wx.EVT_SIZE, wx.EVT_MOVE, wx.EVT_SHOW):
            field.Bind(event, on_change)
        return True

    @staticmethod
    def _around(field, room):
        rect = field.GetRect()
        rect.Inflate(room, room)
        return rect

    def _on_paint(self, _event):
        dc = wx.PaintDC(self.window)
        try:
            self.paint(dc)
        except Exception:
            logging.debug("[layout] a panel's outlines were not drawn", exc_info=True)

    def paint(self, dc):
        from ui.wa_views import drawing
        c = drawing.current_colours()
        pen = drawing.Pen(dc, _unit(self.window))
        for field, room in self.fields:
            if field and field.IsShown():
                focused, rect = field.HasFocus(), self._around(field, room)
                pen.box(rect.x + 1, rect.y + 1, rect.width - 3, rect.height - 3,
                        min(20, rect.height / 2),
                        fill=field.GetBackgroundColour().GetAsString(wx.C2S_HTML_SYNTAX),
                        line=c.accent if focused else c.text if c.dark is None else OUTLINE[c.dark],
                        thick=2 if focused else 1)
        left = getattr(self.window, "_wa_left", None)
        if left is not None and self.window.GetSizer().GetOrientation() == wx.HORIZONTAL:
            x = left.GetPosition().x + left.GetSize().width + 4
            pen.line((x, 0), (x, self.window.GetClientSize().height), colour=c.divider)
        pen.flush()
