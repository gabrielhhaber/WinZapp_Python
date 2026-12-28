"""Building the settings window a piece at a time.

Ctrl+, took 4 to 5 seconds: every control of every page and of every window
behind a button was created, filled and given its device lists before the
window showed. Now none is: each page is a *unit*, built the first time it is
shown (right after the window for the one it opens on, then a category chosen,
a button pressed).

The search builds nothing: on a page not built yet it finds the options by
their names (settings_name_search.py), and the page is built when a result on
it is chosen.

What a unit that was never built means, everywhere:

* Its values cannot have changed, so `_validate()` and `_apply_values()` skip
  it: what is stored stays as it is, which is exactly what writing back an
  untouched control would have done.
* Its labels need no translating: it reads the language when it is built.

A unit built ahead of being shown (_build_ahead) counts as never opened when
saving: validating a page nobody saw could refuse OK over an unplugged device.
`to_save()` is the test for that, `ready()` the one for what exists and
`wanted()` the one for loading, where a unit loads only itself. All answer yes
on an object with no `_built_units`, which is every test stub that binds these
methods: there, everything exists, as it always did.

No control can be missing. A method that reaches one before its unit is built
gets here, through `__getattr__`, and the unit is built on the spot: the worst a
path nobody thought of can do is cost a moment, never raise. The attributes each
unit creates are read from the bytecode of its builder, so the map cannot fall
out of step with the code and also works in the frozen build, which has no
sources. `tests/test_settings_lazy.py` keeps that fallback a fallback: the
always-on paths go through `ready()`.
"""

import contextlib
import dis
import logging
import sys
import time
import types

import wx

from ui import radio_box_letters, system_accessible

#: unit -> the method that builds it.
UNITS = {
    "general": "_build_general_controls",
    "notifications": "_build_notifications_controls",
    "interface": "_build_interface_controls",
    "messages": "_build_messages_controls",
    "reactions": "_build_reactions_controls",
    "chats": "_build_chats_controls",
    "chat_lock": "_build_chat_lock_controls",
    "shortcuts": "_build_shortcuts_page",
    "accessibility": "_build_accessibility_controls",
    "audio": "_build_audio_devices_controls",
    "sounds": "_build_sound_events_controls",
    "storage": "_build_storage_controls",
    "calls": "_build_calls_controls",
    "ai": "_build_ai_controls",
    "transcription": "_build_transcription_controls",
    "whatsapp": "_build_whatsapp_controls",
    "connection": "_build_connection_controls",
    "advanced": "_build_advanced_page",
}

#: unit -> the units built before it: the typing sound choice on Sound events
#: drives the typing announcement box on the Spoken content page.
NEEDS = {
    "sounds": ("accessibility",),
}

#: unit -> the units whose controls a handler of it may change: opening it opens
#: them too, for saving. tests/test_settings_lazy.py reads them off the code.
CHANGES = {
    "sounds": ("accessibility",),
    "ai": ("transcription",),
    "transcription": ("ai",),
    "connection": ("advanced",),
    "shortcuts": ("general",),
}

#: The windows opened from a button, made when first asked for
#: (SettingsDialog._make_window), not with the dialog.
WINDOWS = frozenset((
    "_reactions_dialog", "_chat_lock_dialog", "_selection_dialog", "_shortcuts_dialog",
))

#: The unit of each category of the list, by the attribute of its page.
PAGE_UNITS = (
    ("_general_page", "general"),
    ("_ui_page", "interface"),
    ("_notifications_holder", "notifications"),
    ("_chats_holder", "chats"),
    ("_messages_holder", "messages"),
    ("_accessibility_page", "accessibility"),
    ("_audio_devices_page", "audio"),
    ("_sound_events_page", "sounds"),
    ("_storage_page", "storage"),
    ("_calls_page", "calls"),
    ("_ai_holder", "ai"),
    ("_transcription_holder", "transcription"),
    ("_whisper_holder", "transcription"),
    ("_whatsapp_page", "whatsapp"),
    ("_whatsapp_profile_holder", "whatsapp"),
    ("_conn_page", "connection"),
    ("_advanced_page", "advanced"),
)


def ready(owner, unit) -> bool:
    """Whether `unit` has controls to read. Yes on a stub (see the module's docstring)."""
    built = getattr(owner, "_built_units", None)
    return built is None or unit in built


def to_save(owner, unit) -> bool:
    """Whether what `unit` shows may differ from what is stored: it was built,
    and the user has been to it or to one that changes it. A page only built
    ahead is left as it is stored."""
    if not ready(owner, unit):
        return False
    seen = getattr(owner, "_seen_units", None)
    return seen is None or unit in seen or any(unit in CHANGES.get(other, ()) for other in seen)


def wanted(loading, unit) -> bool:
    """Whether a load for `loading` covers `unit`; None loads everything."""
    return loading is None or loading == unit


def _names_stored(code) -> set:
    names = {i.argval for i in dis.get_instructions(code) if i.opname == "STORE_ATTR"}
    for const in code.co_consts:
        if isinstance(const, types.CodeType):
            names |= _names_stored(const)
    return names


def _names_called(code) -> set:
    names = set(code.co_names)
    for const in code.co_consts:
        if isinstance(const, types.CodeType):
            names |= _names_called(const)
    return names


def attributes_created(cls, method) -> set:
    """Everything `method` of `cls` stores on an object, following the helpers
    of `cls` it mentions."""
    seen = set()
    created = set()
    pending = [method]
    while pending:
        name = pending.pop()
        if name in seen:
            continue
        seen.add(name)
        function = getattr(cls, name, None)
        code = getattr(function, "__code__", None)
        if code is None:
            continue
        created |= _names_stored(code)
        # Not the handlers: what they store is state, not controls.
        pending += [n for n in _names_called(code)
                    if n.startswith("_") and not n.startswith("_on_") and hasattr(cls, n)]
    return created


_owners_of_class = {}

#: How long after the start the settings window is made ready to open.
WARM_UP_DELAY_MS = 20000


def schedule_warm_up():
    """Ctrl+, sooner, the first time: what only has to be done once per run,
    done while nobody waits for it. Call on the main thread, once the main
    window exists."""
    wx.CallLater(WARM_UP_DELAY_MS, warm_up)


def warm_up():
    """The settings modules imported (on the main thread: they define wx
    classes), then the map of what each unit creates, which costs some 150 ms
    the first time a missing attribute is asked for, in a thread: it is only
    reading bytecode."""
    import threading
    try:
        from ui.dialogs.settings_dialog import SettingsDialog
    except Exception:
        logging.exception("[settings] warm-up import failed")
        return
    threading.Thread(target=_map_units, args=(SettingsDialog,), daemon=True,
                     name="settings_warm_up").start()


def _map_units(cls):
    try:
        started = time.perf_counter()
        unit_of_attribute(cls, "")
        logging.info("[settings] ready to open (%.0f ms).", (time.perf_counter() - started) * 1000)
    except Exception:
        logging.exception("[settings] warm-up failed")


def unit_of_attribute(cls, name):
    """The unit whose builder creates attribute `name`; None for any other name."""
    owners = _owners_of_class.get(cls)
    if owners is None:
        owners = {}
        # Reversed, so a name two units store (a shared helper's) goes to the
        # first, which is the one that does not depend on the other.
        for unit, method in reversed(UNITS.items()):
            for attribute in attributes_created(cls, method):
                owners[attribute] = unit
        _owners_of_class[cls] = owners
    return owners.get(name)


# How long the category list must rest before the next page is built ahead.
BUILD_AHEAD_DELAY_MS = 400

# While a page is built, how soon another thread must hand the GIL back.
UI_SWITCH_INTERVAL = 0.0005


@contextlib.contextmanager
def ui_thread_first():
    """Builds controls without queueing behind another thread for the GIL.

    wxPython releases the GIL in every native call, and every event the wx
    filter (main_window/away.py) or a handler sees comes back into Python.
    With a sync running in another thread, each return waits for that thread
    to give the GIL up, which CPython asks for only after the switch interval
    (5 ms): a page of a few dozen controls took 300-900 ms, single
    SetScrollRate() calls 22 ms. A shorter interval while building cuts every
    such wait to a fraction of a millisecond."""
    previous = sys.getswitchinterval()
    if previous <= UI_SWITCH_INTERVAL:
        yield
        return
    sys.setswitchinterval(UI_SWITCH_INTERVAL)
    try:
        yield
    finally:
        sys.setswitchinterval(previous)


def call_profiled(function, what, lines=20):
    """`function()`; with the log at DEBUG (Settings > Advanced), also where
    its time went, so a slow page can be told apart from a slow machine.
    On Python 3.12+ the profile counts every thread while it runs: what the
    UI thread itself spent is the top of the "own time" list."""
    if not logging.getLogger().isEnabledFor(logging.DEBUG):
        return function()
    import cProfile
    import io
    import pstats
    profile = cProfile.Profile()
    try:
        profile.enable()
    except ValueError:      # inside another profiled call: that one counts it
        return function()
    try:
        return function()
    finally:
        profile.disable()
        out = io.StringIO()
        stats = pstats.Stats(profile, stream=out)
        stats.sort_stats("cumulative").print_stats(lines)
        stats.sort_stats("tottime").print_stats(lines)
        logging.debug("[settings] where building %s went:\n%s", what, out.getvalue())


class LazyUnitsMixin:
    """`SettingsDialog`'s units: which are built, and building them."""

    def __getattr__(self, name):
        # Only for names Python did not find, so a built control never gets
        # here. `__dict__` directly: asking `self` would land here again.
        built = self.__dict__.get("_built_units")
        if name in WINDOWS and built is not None:
            # A window opened from a button: made the first time it is needed.
            self._make_window(name)
            return self.__dict__[name]
        unit = unit_of_attribute(type(self), name) if built is not None else None
        if unit is None or unit in built or unit in self.__dict__["_building_units"]:
            raise AttributeError(name)
        logging.info("[settings] %s needed before its page was opened: building %s.", name, unit)
        self._ensure_unit(unit)
        if name not in self.__dict__:       # the unit failed to build
            raise AttributeError(name)
        return self.__dict__[name]

    def _ensure_unit(self, unit):
        """Build `unit` and show the current settings in it, once. Anything but
        _build_ahead() asks because the unit is being used."""
        if not self.__dict__.get("_building_ahead"):
            self._seen_units.add(unit)
        if (unit in self._built_units or unit in self._building_units
                or unit in self._failed_units_so_far()):
            return
        for needed in NEEDS.get(unit, ()):
            self._ensure_unit(needed)
        self._building_units.add(unit)
        started = time.perf_counter()
        worked = time.thread_time()
        loading = self._loading_values
        self._loading_values = True
        try:
            # Profiled whole: the values cost as much as the controls.
            with ui_thread_first():
                call_profiled(lambda: self._build_and_load(unit), unit)
        except Exception:
            # Not raised: this runs under a key press in the category list,
            # and the rest of the window still works. Not built again either:
            # a second run would put a second set of controls on the page.
            logging.exception("[settings] could not build %s.", unit)
            self._built_units.discard(unit)
            self._failed_units = getattr(self, "_failed_units", set()) | {unit}
        finally:
            self._loading_values = loading
            self._building_units.discard(unit)
        # The UI thread's own CPU time next to the clock's: the rest is waiting
        # (for the GIL, mostly).
        logging.info("[settings] %s built in %.0f ms (%.0f ms of it working).", unit,
                     (time.perf_counter() - started) * 1000,
                     (time.thread_time() - worked) * 1000)

    def _build_and_load(self, unit):
        getattr(self, UNITS[unit])()
        self._built_units.add(unit)
        self._load_values(unit)
        if unit == "shortcuts":
            self._refresh_shortcut_rows()
        self._finish_controls(unit)

    def _finish_controls(self, unit):
        """What the application gives a window when it is shown, for a page
        built after that. A window of its own gets it when it is shown."""
        paint = getattr(self.__dict__.get("main_window"), "paint_built_controls", None)
        for attribute, page_unit in PAGE_UNITS:
            page = self.__dict__.get(attribute) if page_unit == unit else None
            if page is None:
                continue
            if paint is not None:
                paint(page)
            system_accessible.update_new_controls(page)
            radio_box_letters.announce_letters(page)

    def _ensure_page_of_index(self, index):
        """Called before a category is shown."""
        if self.__dict__.get("_opening"):
            # The window is being made: the page it opens on is built once it
            # is on screen (_build_shown_page), so Ctrl+, does not wait for it.
            return
        page = self._notebook.GetPage(index)
        for attribute, unit in PAGE_UNITS:
            if self.__dict__.get(attribute) is page:
                self._ensure_unit(unit)
                # Once for each page, whenever it was built: one the search
                # built has not been fitted yet.
                if attribute not in self._fitted_pages:
                    self._fitted_pages.add(attribute)
                    self._fit_page(page)
                return

    def _build_shown_page(self):
        """The page the window opened on, built right after the window shows.
        The focus starts on the search field, so nobody waits for this page:
        the window comes up some 170 ms sooner, and keys typed meanwhile are
        handled once it is built."""
        if not self:        # closed before the event loop came round
            return
        index = self._notebook.GetSelection()
        if index == wx.NOT_FOUND:
            return
        page = self._notebook.GetPage(index)
        page.Freeze()
        try:
            self._ensure_page_of_index(index)
        finally:
            page.Thaw()
        # The window was centred while empty, and grows from its top-left
        # corner: without this its bottom can end up off the screen.
        self.Centre()

    def _build_ahead_later(self, index, previous):
        """Once the category list rests, build the next page the way the user
        is going (down, unless they just went up), so the arrow key that
        reaches it does not wait for it. One page at a time, and only while
        the focus is on the list: a Tab into the page cancels it, and in the
        search field it would hold up typing for a page nobody asked for.

        A page costs 20-800 ms of the UI thread, nearly all of it inside the
        native controls themselves (what accessibility asks of each one)."""
        timer = self.__dict__.get("_ahead_timer")
        if timer is not None:
            timer.Stop()
        step = -1 if previous != wx.NOT_FOUND and index < previous else 1
        self._ahead_timer = wx.CallLater(BUILD_AHEAD_DELAY_MS, self._build_ahead, index + step)

    def _on_category_list_focus(self, event):
        """Tab from the search field to the list: the arrow key comes next."""
        event.Skip()
        if self.__dict__.get("_ahead_timer") is None:
            index = self._notebook.GetSelection()
            if index != wx.NOT_FOUND:
                self._build_ahead_later(index, wx.NOT_FOUND)

    def _build_ahead(self, index):
        self._ahead_timer = None
        if not self or not 0 <= index < self._notebook.GetPageCount():
            return
        if wx.Window.FindFocus() is not self._notebook.category_list:
            # Gone to a page, to the search field or out of the window: the
            # next key would wait for a page the user is not heading for.
            return
        page = self._notebook.GetPage(index)
        for attribute, unit in PAGE_UNITS:
            if self.__dict__.get(attribute) is page:
                # Only the controls: the page is fitted when it is shown, and
                # saved only once it has been (to_save).
                self._building_ahead = True
                try:
                    self._ensure_unit(unit)
                finally:
                    self._building_ahead = False
                return

    def _size_like_last_time(self):
        """The size the window grew to the last time, so a page built after it
        shows does not make it jump. Per run of the program."""
        last = getattr(type(self), "_last_size", None)
        if last is not None:
            current = self.GetSize()
            self.SetSize(wx.Size(max(current.x, last.x), max(current.y, last.y)))

    def _failed_units_so_far(self):
        return getattr(self, "_failed_units", ())

    def _fit_page(self, page):
        """A page built now was not there when the window took its size: lay it
        out and let the window grow for it, up to the screen. Never smaller: a
        window that changes size at every arrow key in the list is no use."""
        page.Layout()
        current = self.GetSize()
        best = self.GetBestSize()
        # A hidden window is on no display: NOT_FOUND, and the first one answers.
        area = wx.Display(max(wx.Display.GetFromWindow(self), 0)).GetClientArea()
        wanted_size = wx.Size(min(max(current.x, best.x), area.width),
                              min(max(current.y, best.y), area.height))
        if wanted_size != current:
            self.SetSize(wanted_size)
        self.Layout()
        type(self)._last_size = self.GetSize()

    def _page_index_built(self, index):
        """Whether category `index` has its controls (failed counts as not)."""
        page = self._notebook.GetPage(index)
        for attribute, unit in PAGE_UNITS:
            if self.__dict__.get(attribute) is page:
                return unit in self._built_units
        return True
