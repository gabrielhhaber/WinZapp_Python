"""Linux wording for WinZapp's user-facing strings without altering upstream
locale catalogs.

Supports optional ``<key>_linux`` variants if present; otherwise substitutes
``Windows`` -> ``Linux`` and ``NVDA`` -> ``Orca`` at load time.
"""

import re

LINUX_SUFFIX = "_linux"
_WINDOWS = re.compile(r"\bWindows\b")
_NVDA = re.compile(r"\bNVDA\b")


def linux_wording(data):
    variants = {k[:-len(LINUX_SUFFIX)]: v for k, v in data.items() if k.endswith(LINUX_SUFFIX)}
    for k, v in list(data.items()):
        if k in variants:
            data[k] = variants[k]
        elif isinstance(v, str) and not k.endswith(LINUX_SUFFIX):
            data[k] = _NVDA.sub("Orca", _WINDOWS.sub("Linux", v))
    return data


def install():
    from core import i18n
    orig = i18n._load_translations

    def load(lang_code):
        return linux_wording(orig(lang_code))

    i18n._load_translations = load
