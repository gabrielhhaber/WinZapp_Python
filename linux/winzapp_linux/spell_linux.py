"""Spell checking on Linux via PyEnchant (Hunspell/Aspell) or hunspell CLI.

Replaces the Windows COM spell checker inside core.spell_checker.WindowsSpellChecker
while preserving the word-boundary logic, sound event, and setting semantics.
"""

import logging
import re
import shutil
import subprocess

_WORD_RE = re.compile(r"[^\W\d_]+(?:['\u2019][^\W\d_]+)*", re.UNICODE)


def _normalize_lang(tag):
    return (tag or "").replace("-", "_").strip()


def _find_enchant_dict(tag):
    import enchant
    candidates = []
    norm = _normalize_lang(tag)
    if norm:
        candidates.append(norm)
        if "_" in norm:
            candidates.append(norm.split("_", 1)[0])
    candidates.extend(("en_US", "en"))
    for cand in candidates:
        try:
            if enchant.dict_exists(cand):
                return enchant.Dict(cand), cand
        except Exception:
            continue
    return None, ""


def _get_checker(self):
    if self._initialized:
        return self._checker
    self._initialized = True
    try:
        d, lang = _find_enchant_dict(self.preferred_language)
        if d is not None:
            self._checker = ("enchant", d)
            self.language = lang
            return self._checker
    except Exception:
        logging.debug("[spell_linux] enchant unavailable", exc_info=True)
    exe = shutil.which("hunspell")
    if exe:
        lang = _normalize_lang(self.preferred_language)
        self._checker = ("hunspell", exe)
        self.language = lang
        return self._checker
    self._checker = None
    return None


def _hunspell_errors(exe, lang, text):
    cmd = [exe, "-l"]
    if lang:
        cmd.extend(["-d", lang])
    try:
        res = subprocess.run(
            cmd,
            input=text,
            capture_output=True,
            text=True,
            timeout=3,
        )
    except Exception:
        return []
    if res.returncode != 0:
        return []
    bad = {line.strip() for line in res.stdout.splitlines() if line.strip()}
    if not bad:
        return []
    return [(m.start(), m.end()) for m in _WORD_RE.finditer(text) if m.group(0) in bad]


def errors_for_text(self, text):
    text = text or ""
    if not text:
        return []
    checker = self._get_checker()
    if checker is None:
        return []
    kind, backend = checker
    if kind == "enchant":
        errors = []
        for match in _WORD_RE.finditer(text):
            word = match.group(0)
            try:
                if not backend.check(word):
                    errors.append((match.start(), match.end()))
            except Exception:
                continue
        return errors
    if kind == "hunspell":
        return _hunspell_errors(backend, self.language, text)
    return []


def install():
    from core import spell_checker
    cls = spell_checker.WindowsSpellChecker
    cls._get_checker = _get_checker
    cls.errors_for_text = errors_for_text
