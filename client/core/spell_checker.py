"""Small adapter around the Windows spell-checking service.

WinZapp's message editor remains an ordinary ``wx.TextCtrl``. This module
supplies spelling suggestions and reports detected errors through the
application's sound callback. It neither changes the message nor replaces
the editor's accessibility interfaces.

``comtypes`` is optional at import time so a missing Windows component can
never prevent WinZapp from starting. Spell checking is simply unavailable
when no suitable Windows dictionary can be opened.
"""

from __future__ import annotations

import os
import time
import unicodedata
import ctypes
from ctypes import POINTER, c_int, c_ulong, wintypes
from typing import Callable
from core.emoticons import caret_value_index


try:
    import winsound
except ImportError:  # pragma: no cover - only relevant off Windows
    winsound = None

try:
    import winreg
except ImportError:  # pragma: no cover - only relevant off Windows
    winreg = None


if os.name == "nt":
    try:
        import comtypes
        from comtypes import COMError, COMMETHOD, GUID, HRESULT, IUnknown
        from comtypes.automation import BSTR  # noqa: F401 - availability probe
        from comtypes.client import CreateObject
    except ImportError:  # pragma: no cover - exercised on minimal Windows venvs
        comtypes = None
else:
    comtypes = None


def is_windows_spellcheck_enabled() -> bool | None:
    """Whether Windows' own spelling setting ("Settings > Time & language >
    Typing > Spelling > Highlight misspelled words") is currently on.

    Not a documented Microsoft API — the Spell Checking API this module
    otherwise uses (spellcheck.h / ISpellCheckerFactory) covers *running* a
    spell checker, not reading this system preference, and no public API for
    it appears to exist. The value lives at HKCU\\Software\\Microsoft\\Input\\
    Settings\\EnableSpellchecking (DWORD), which is itself an undocumented
    implementation detail: a Windows Update has been reported to delete it
    outright (regression, March 2026). Treated accordingly — best-effort,
    never assumed to keep existing. Any failure to read it (key/value
    absent, wrong type, non-Windows, a permission error) returns None so the
    caller falls back to its own stored preference rather than guessing.
    """
    if winreg is None:
        return None
    try:
        with winreg.OpenKey(
            winreg.HKEY_CURRENT_USER, r"Software\Microsoft\Input\Settings"
        ) as key:
            value, value_type = winreg.QueryValueEx(key, "EnableSpellchecking")
    except OSError:
        return None
    if value_type != winreg.REG_DWORD:
        return None
    return bool(value)


#: The three answers Settings > Geral can give for message-field spell
#: checking, in the order the radio group offers them. "windows" defers to
#: Windows' own setting (and to on when it cannot be read); the other two are
#: explicit overrides that ignore Windows entirely.
#:
#: Three-valued rather than a checkbox because the honest answer is
#: three-valued. A checkbox that silently lost to Windows would announce a
#: state the app does not actually have, and this app is read out loud.
SPELL_CHECK_MODES = ("windows", "on", "off")

#: How long one reading of Windows' spelling setting is reused before the
#: registry is consulted again. _spell_check_enabled() is called on every
#: keystroke, and an OpenKey/QueryValueEx pair per typed character is pure
#: waste; short enough that changing the setting in Windows still takes
#: effect while the user watches, with no restart.
_WINDOWS_SETTING_TTL_SECONDS = 2.0

#: (monotonic timestamp, reading) of the last registry consultation, or None
#: when there has not been one yet.
_windows_setting_cache: "tuple[float, bool | None] | None" = None


def windows_spellcheck_enabled(
        max_age: float = _WINDOWS_SETTING_TTL_SECONDS) -> bool | None:
    """is_windows_spellcheck_enabled(), memoised for ``max_age`` seconds.

    Same three-valued answer, including None for "could not be read" — a
    failed reading is cached exactly like a successful one, so a machine
    where the value does not exist at all (see the note above about a
    Windows Update deleting it) does not pay for a doomed registry lookup
    on every keystroke either.
    """
    global _windows_setting_cache
    now = time.monotonic()
    cached = _windows_setting_cache
    if cached is not None and (now - cached[0]) < max_age:
        return cached[1]
    value = is_windows_spellcheck_enabled()
    _windows_setting_cache = (now, value)
    return value


def forget_windows_spellcheck_cache() -> None:
    """Drop the memoised reading so the next call consults the registry.

    Exists for the tests, which change what the fake registry returns
    between assertions and would otherwise be reading each other's cached
    answers.
    """
    global _windows_setting_cache
    _windows_setting_cache = None


def spell_check_mode(general: dict) -> str:
    """Canonicalize ``settings["general"]`` into one of SPELL_CHECK_MODES.

    Anything unrecognised — a missing key, a typo, a hand-edited file, a
    value from a newer version — reads as "windows", the mode that cannot
    surprise anyone: spell checking then behaves the way the rest of the
    system does.

    Migrates the legacy ``spell_check_enabled`` bool this option shipped as
    before Windows' own setting was consulted at all. Only an explicit False
    carries information worth migrating: True was the default everyone got
    without ever choosing it, so it reads as "expressed no preference" and
    lands on the new default rather than being frozen into an override that
    would then ignore Windows forever.
    """
    try:
        raw = general.get("spell_check_mode")
        mode = str(raw).strip().lower() if raw is not None else ""
        if mode in SPELL_CHECK_MODES:
            return mode
        return "windows" if general.get("spell_check_enabled", True) else "off"
    except Exception:
        return "windows"


def spell_check_active(general: dict, windows_setting: bool | None) -> bool:
    """Whether spell checking should actually run, given the stored mode and
    whatever Windows currently reports (None when it could not be read).

    Pure and wx-free on purpose: this is the whole decision, so it can be
    tested without a running wx.App — ConversationsPanel._spell_check_enabled()
    is a two-line caller that only supplies the two inputs.
    """
    mode = spell_check_mode(general)
    if mode == "on":
        return True
    if mode == "off":
        return False
    # "windows", with the historical default (on) standing in wherever
    # Windows has no readable answer to follow.
    return True if windows_setting is None else windows_setting


CLSID_SPELL_CHECKER_FACTORY = GUID(
    "{7AB36653-1796-484B-BDFA-E74F1DB7C1DC}"
) if comtypes is not None else None
IID_ISPELL_CHECKER_FACTORY = GUID(
    "{8E018A9D-2415-4677-BF08-794EA61F94BB}"
) if comtypes is not None else None
IID_ISPELL_CHECKER = GUID(
    "{B6FD0B71-E2BC-4653-8D05-F197E412770B}"
) if comtypes is not None else None
IID_IENUM_SPELLING_ERROR = GUID(
    "{803E3BD4-2828-4410-8290-418D1D73C762}"
) if comtypes is not None else None
IID_ISPELLING_ERROR = GUID(
    "{B7C82D61-FBE8-4B47-9B27-6C0D2E0DE0A3}"
) if comtypes is not None else None
IID_IENUM_STRING = GUID(
    "{00000101-0000-0000-C000-000000000046}"
) if comtypes is not None else None

S_FALSE = 1
CORRECTIVE_ACTION_DELETE = 3
LOCALE_NAME_MAX_LENGTH = 85

# WinZapp uses short codes for Polish, Romanian, Arabic, Italian and Czech while the Windows
# spell-checking API expects a BCP 47 language tag. The other currently
# bundled UI languages are already valid Windows tags, but keeping the whole
# mapping explicit makes the boundary between application locales and
# spell-checker locales clear.
_WINZAPP_LANGUAGE_TAGS = {
    "ar": "ar-SA",
    "cs": "cs-CZ",
    "en-US": "en-US",
    "es-ES": "es-ES",
    "it": "it-IT",
    "pl": "pl-PL",
    "pt-BR": "pt-BR",
    "pt-PT": "pt-PT",
    "ro": "ro-RO",
}


if comtypes is not None:

    class ISpellingError(IUnknown):
        _iid_ = IID_ISPELLING_ERROR
        _methods_ = [
            COMMETHOD([], HRESULT, "get_StartIndex", (['out'], POINTER(c_ulong), "value")),
            COMMETHOD([], HRESULT, "get_Length", (['out'], POINTER(c_ulong), "value")),
            COMMETHOD([], HRESULT, "get_CorrectiveAction", (['out'], POINTER(c_int), "value")),
            COMMETHOD([], HRESULT, "get_Replacement", (['out'], POINTER(wintypes.LPWSTR), "value")),
        ]


    class IEnumSpellingError(IUnknown):
        _iid_ = IID_IENUM_SPELLING_ERROR
        _methods_ = [
            COMMETHOD(
                [], HRESULT, "Next",
                (['out'], POINTER(POINTER(ISpellingError)), "value"),
            ),
        ]


    class IEnumString(IUnknown):
        """The COM string enumerator returned by ISpellChecker.Suggest."""

        _iid_ = IID_IENUM_STRING
        _methods_ = [
            COMMETHOD(
                [], HRESULT, "Next",
                (['in'], c_ulong, "count"),
                (['out'], POINTER(wintypes.LPWSTR), "value"),
                (['out'], POINTER(c_ulong), "fetched"),
            ),
            COMMETHOD([], HRESULT, "Skip", (['in'], c_ulong, "count")),
            COMMETHOD([], HRESULT, "Reset"),
            COMMETHOD([], HRESULT, "Clone", (['out'], POINTER(POINTER(IUnknown)), "value")),
        ]


    class ISpellChecker(IUnknown):
        _iid_ = IID_ISPELL_CHECKER
        _methods_ = [
            COMMETHOD([], HRESULT, "get_LanguageTag", (['out'], POINTER(wintypes.LPWSTR), "value")),
            COMMETHOD(
                [], HRESULT, "Check",
                (['in'], wintypes.LPCWSTR, "text"),
                (['out'], POINTER(POINTER(IEnumSpellingError)), "value"),
            ),
            COMMETHOD(
                [], HRESULT, "Suggest",
                (['in'], wintypes.LPCWSTR, "word"),
                (['out'], POINTER(POINTER(IEnumString)), "value"),
            ),
            COMMETHOD([], HRESULT, "Add", (['in'], wintypes.LPCWSTR, "word")),
            COMMETHOD([], HRESULT, "Ignore", (['in'], wintypes.LPCWSTR, "word")),
            COMMETHOD(
                [], HRESULT, "AutoCorrect",
                (['in'], wintypes.LPCWSTR, "fromWord"),
                (['in'], wintypes.LPCWSTR, "toWord"),
            ),
            COMMETHOD(
                [], HRESULT, "GetOptionValue",
                (['in'], wintypes.LPCWSTR, "optionId"),
                (['out'], POINTER(wintypes.BYTE), "value"),
            ),
            COMMETHOD([], HRESULT, "get_OptionIds", (['out'], POINTER(POINTER(IUnknown)), "value")),
            COMMETHOD([], HRESULT, "get_Id", (['out'], POINTER(wintypes.LPWSTR), "value")),
            COMMETHOD([], HRESULT, "get_LocalizedName", (['out'], POINTER(wintypes.LPWSTR), "value")),
            COMMETHOD(
                [], HRESULT, "add_SpellCheckerChanged",
                (['in'], POINTER(IUnknown), "handler"),
                (['out'], POINTER(wintypes.DWORD), "cookie"),
            ),
            COMMETHOD([], HRESULT, "remove_SpellCheckerChanged", (['in'], wintypes.DWORD, "cookie")),
            COMMETHOD(
                [], HRESULT, "GetOptionDescription",
                (['in'], wintypes.LPCWSTR, "optionId"),
                (['out'], POINTER(POINTER(IUnknown)), "value"),
            ),
            COMMETHOD(
                [], HRESULT, "ComprehensiveCheck",
                (['in'], wintypes.LPCWSTR, "text"),
                (['out'], POINTER(POINTER(IEnumSpellingError)), "value"),
            ),
        ]


    class ISpellCheckerFactory(IUnknown):
        _iid_ = IID_ISPELL_CHECKER_FACTORY
        _methods_ = [
            COMMETHOD(
                [], HRESULT, "get_SupportedLanguages",
                (['out'], POINTER(POINTER(IUnknown)), "value"),
            ),
            COMMETHOD(
                [], HRESULT, "IsSupported",
                (['in'], wintypes.LPCWSTR, "languageTag"),
                (['out'], POINTER(wintypes.BOOL), "value"),
            ),
            COMMETHOD(
                [], HRESULT, "CreateSpellChecker",
                (['in'], wintypes.LPCWSTR, "languageTag"),
                (['out'], POINTER(POINTER(ISpellChecker)), "value"),
            ),
        ]


def _unwrap_out(value):
    """comtypes returns [out] parameters either as a value or as a tuple."""
    if isinstance(value, (tuple, list)):
        return value[-1] if value else None
    return value


def _normalize_language_tag(language: str | None) -> str:
    """Return a Windows-friendly BCP 47 tag for a WinZapp locale."""
    language = (language or "").strip()
    if not language:
        return ""
    mapped = _WINZAPP_LANGUAGE_TAGS.get(language)
    if mapped:
        return mapped
    parts = language.replace("_", "-").split("-")
    normalized = [parts[0].lower()]
    for part in parts[1:]:
        normalized.append(part.upper() if len(part) in (2, 3) else part.title())
    return "-".join(normalized)


def _windows_language_names() -> list[str]:
    """Return the active input and user-default Windows locale names."""
    if os.name != "nt":
        return []

    names = []
    try:
        user32 = ctypes.WinDLL("user32", use_last_error=True)
        kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)

        user32.GetKeyboardLayout.argtypes = [wintypes.DWORD]
        user32.GetKeyboardLayout.restype = ctypes.c_void_p
        kernel32.LCIDToLocaleName.argtypes = [
            wintypes.DWORD,
            wintypes.LPWSTR,
            ctypes.c_int,
            wintypes.DWORD,
        ]
        kernel32.LCIDToLocaleName.restype = ctypes.c_int
        kernel32.GetUserDefaultLocaleName.argtypes = [
            wintypes.LPWSTR,
            ctypes.c_int,
        ]
        kernel32.GetUserDefaultLocaleName.restype = ctypes.c_int

        keyboard_layout = user32.GetKeyboardLayout(0)
        if keyboard_layout:
            buffer = ctypes.create_unicode_buffer(LOCALE_NAME_MAX_LENGTH)
            language_id = int(keyboard_layout) & 0xFFFF
            if kernel32.LCIDToLocaleName(
                language_id, buffer, len(buffer), 0
            ):
                names.append(buffer.value)

        buffer = ctypes.create_unicode_buffer(LOCALE_NAME_MAX_LENGTH)
        if kernel32.GetUserDefaultLocaleName(buffer, len(buffer)):
            names.append(buffer.value)
    except (AttributeError, OSError, TypeError, ValueError):
        pass

    result = []
    for name in names:
        normalized = _normalize_language_tag(name)
        if normalized and normalized not in result:
            result.append(normalized)
    return result


def _language_candidates(preferred_language: str | None) -> list[str]:
    """Return preferred-app then Windows-system languages, without repeats."""
    candidates = []
    preferred = _normalize_language_tag(preferred_language)
    if preferred:
        candidates.append(preferred)
    for language in _windows_language_names():
        if language not in candidates:
            candidates.append(language)
    return candidates


# Characters that sit inside a word rather than ending it: "don't", "co-op".
_WORD_JOINERS = "'\u2019-"


def _is_word_char(char: str) -> bool:
    return char.isalnum() or char in _WORD_JOINERS


def _is_boundary_char(char: str) -> bool:
    """Whitespace or punctuation/symbol that ends a word when typed."""
    if char in _WORD_JOINERS:
        return False
    return char.isspace() or unicodedata.category(char)[0] in ("P", "S")


def _word_ended(previous_text: str, current_text: str) -> bool:
    """Return whether one word-ending character was just appended.

    The character is whitespace or punctuation (space, comma, full stop,
    question mark...). Requiring an exact one-character append is important:
    Backspace can expose a boundary that was already present before the
    deleted word. Treating that as a newly typed boundary would replay the
    error sound while deleting text. The character before it must belong to a
    word, so a run of spaces or "?!" cues once.
    """
    return bool(
        current_text
        and len(current_text) == len(previous_text) + 1
        and current_text.startswith(previous_text)
        and _is_boundary_char(current_text[-1])
        and (len(current_text) == 1 or _is_word_char(current_text[-2]))
    )


def word_span_at(text: str, index: int) -> tuple[int, int] | None:
    """Return the (start, end) of the word the caret at `index` touches.

    The word after the caret wins, so a caret at the start of a word is on
    that word; a caret at its end is still on it.
    """
    if not text:
        return None
    index = max(0, min(index, len(text)))
    if index < len(text) and _is_word_char(text[index]):
        anchor = index
    elif index > 0 and _is_word_char(text[index - 1]):
        anchor = index - 1
    else:
        return None
    start = anchor
    while start > 0 and _is_word_char(text[start - 1]):
        start -= 1
    end = anchor + 1
    while end < len(text) and _is_word_char(text[end]):
        end += 1
    return start, end


class WindowsSpellChecker:
    """Lightweight checker invoked by the message editor after whitespace."""

    def __init__(
        self,
        language: str | None = None,
        on_error: Callable[[], None] | None = None,
    ):
        self.preferred_language = _normalize_language_tag(language)
        self.language = ""
        self._on_error = on_error
        self._checker = None
        self._initialized = False
        self._last_text = ""
        self._caret_word = None

    def reset(self, text: str = "") -> None:
        """Re-baseline the last-seen text without checking anything.

        The word-boundary test in _word_ended() is a comparison against the
        previous value of the field, so a checker that stopped being called
        (the user unticked Settings > Geral > spell checking) still has to be
        told what the field holds now. Otherwise the first keystroke after
        re-enabling it compares against text from minutes ago, fails the
        one-character-append test, and — worse, when it happens to pass —
        cues an error for a word the user typed long before.
        """
        self._last_text = text or ""
        self._caret_word = None

    def set_language(self, language: str | None) -> None:
        """Change the preferred language and reopen Windows' checker lazily."""
        language = _normalize_language_tag(language)
        if language == self.preferred_language:
            return
        self.preferred_language = language
        self.language = ""
        self._checker = None
        self._initialized = False

    def _play_error_sound(self) -> None:
        """Notify the host, falling back to the old Windows system cue."""
        if self._on_error is not None:
            try:
                self._on_error()
                return
            except Exception:
                # Spell checking is optional feedback; a broken output device
                # must never interrupt typing or message sending.
                pass
        if winsound is not None:
            try:
                winsound.MessageBeep(winsound.MB_OK)
            except (RuntimeError, OSError):
                pass

    def _get_checker(self):
        if self._initialized:
            return self._checker
        self._initialized = True
        if comtypes is None:
            return None
        try:
            try:
                comtypes.CoInitialize()
            except (AttributeError, OSError):
                pass
            factory = CreateObject(
                CLSID_SPELL_CHECKER_FACTORY,
                interface=ISpellCheckerFactory,
            )
            for language in _language_candidates(self.preferred_language):
                if not bool(_unwrap_out(factory.IsSupported(language))):
                    continue
                self._checker = _unwrap_out(
                    factory.CreateSpellChecker(language)
                )
                if self._checker is not None:
                    self.language = language
                    break
        except (COMError, OSError, RuntimeError, TypeError):
            self._checker = None
        return self._checker

    def errors_for_text(self, text: str) -> list[tuple[int, int]]:
        """Return spelling-error ranges as start/end text offsets."""
        text = text or ""
        if not text:
            return []
        checker = self._get_checker()
        if checker is None:
            return []
        try:
            enumeration = _unwrap_out(checker.Check(text))
        except (COMError, OSError, RuntimeError, TypeError):
            return []

        errors = []
        while enumeration:
            try:
                item = _unwrap_out(enumeration.Next())
            except COMError as error:
                if getattr(error, "hresult", None) == S_FALSE:
                    break
                break
            except (OSError, RuntimeError, TypeError):
                break
            if not item:
                break
            try:
                start = int(_unwrap_out(item.get_StartIndex()))
                length = int(_unwrap_out(item.get_Length()))
                action = int(_unwrap_out(item.get_CorrectiveAction()))
            except (COMError, OSError, RuntimeError, TypeError, AttributeError):
                break
            # A repeated but correctly spelled word comes back as a "delete"
            # suggestion; that is a grammar hint, not a spelling error, so it
            # must not fire the cue.
            if action == CORRECTIVE_ACTION_DELETE:
                continue
            if length > 0:
                # The Windows API reports UTF-16 units, not Python indices.
                errors.append((
                    caret_value_index(text, start, utf16=True),
                    caret_value_index(text, start + length, utf16=True),
                ))
        return errors

    @staticmethod
    def _suggestion_value(value) -> str:
        """Unwrap the string value returned by comtypes' IEnumString."""
        if isinstance(value, (tuple, list)):
            for item in value:
                item = _unwrap_out(item)
                if isinstance(item, str):
                    return item
                if hasattr(item, "value") and isinstance(item.value, str):
                    return item.value
            return ""
        value = _unwrap_out(value)
        if isinstance(value, str):
            return value
        if hasattr(value, "value") and isinstance(value.value, str):
            return value.value
        return ""

    def suggestions_for_word(self, word: str, limit: int = 5) -> list[str]:
        """Return Windows' replacement suggestions for *word*.

        The checker is optional, so a missing dictionary or a COM failure
        simply produces an empty list.  ``IEnumString.Next(1)`` returns
        ``(value, fetched)``; S_FALSE is a success code, so the end of the
        enumeration arrives as ``(None, 0)`` rather than as an exception.
        """
        word = str(word or "")
        if not word or limit <= 0:
            return []
        checker = self._get_checker()
        if checker is None:
            return []
        try:
            enumeration = _unwrap_out(checker.Suggest(word))
        except (COMError, OSError, RuntimeError, TypeError, AttributeError):
            return []
        suggestions = []
        while enumeration and len(suggestions) < limit:
            try:
                result = enumeration.Next(1)
            except (COMError, OSError, RuntimeError, TypeError, AttributeError, ValueError):
                break
            value = self._suggestion_value(result)
            if not value:
                break
            if value != word and value not in suggestions:
                suggestions.append(value)
        return suggestions

    def suggestions_at(self, text: str, index: int, limit: int = 5):
        """Return ``(start, end, suggestions)`` when the caret touches an error."""
        text = text or ""
        span = word_span_at(text, index)
        if span is None:
            return None
        start, end = span
        if not any(s < end and start < e for s, e in self.errors_for_text(text)):
            return None
        suggestions = self.suggestions_for_word(text[start:end], limit=limit)
        return (start, end, suggestions) if suggestions else None

    def text_changed(self, text: str) -> list[tuple[int, int]]:
        """Check after appended whitespace and cue a just-completed error."""
        text = text or ""
        previous_text = self._last_text
        self._last_text = text
        self._caret_word = None
        if not _word_ended(previous_text, text):
            return []

        errors = self.errors_for_text(text)
        previous_character = len(text) - 2
        if any(start <= previous_character < end for start, end in errors):
            self._play_error_sound()
        return errors

    def caret_moved(self, text: str, index: int) -> bool:
        """Cue an error when the caret has just arrived at a misspelled word.

        Called after a navigation key or a click. Moving within the same word
        does not repeat the cue; leaving it and coming back does.
        """
        text = text or ""
        span = word_span_at(text, index)
        if span == self._caret_word:
            return False
        self._caret_word = span
        if span is None:
            return False
        start, end = span
        if any(s < end and start < e for s, e in self.errors_for_text(text)):
            self._play_error_sound()
            return True
        return False
