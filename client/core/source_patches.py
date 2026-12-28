"""Applying (original text, patched text) pairs to a vendored source file.

setup_api.py and ApiSetupDialog both patch @wppconnect-team/wppconnect's
compiled layers after `npm install`; this is the one loop they share, so the
two cannot come to disagree about what counts as patched.
"""

from typing import NamedTuple


class Outcome(NamedTuple):
    """The new content and how many pairs were applied, were there already, or
    matched nothing (the installed version changed that text)."""
    content: str
    applied: int
    already: int
    missing: int


def apply_pairs(content: str, pairs, alternatives=None) -> Outcome:
    """Apply each pair once and on its own, whatever happened to the others.

    *alternatives* gives, pair by pair, the other upstream texts that are to
    become the same patched one.
    """
    if alternatives is None:
        alternatives = ((),) * len(pairs)
    applied = already = missing = 0
    for (original, patched), others in zip(pairs, alternatives):
        if patched in content:
            already += 1
            continue
        source = next((text for text in (original, *others) if text in content), None)
        if source is None:
            missing += 1
        else:
            content = content.replace(source, patched, 1)
            applied += 1
    return Outcome(content, applied, already, missing)
