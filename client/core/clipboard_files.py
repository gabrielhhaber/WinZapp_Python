"""The temporary copies WinZapp stages for the clipboard and for pasted images.

"Copy file" decrypts a media file into a private temporary folder and puts that
path on the clipboard, so the user can paste it into Explorer later; a pasted
image is saved to a temporary PNG so it can be attached. Both are plaintext in
%TEMP%. Neither can be deleted when the action ends (the clipboard or the
composer still points at it), so the startup sweep (core.transcription.temp_sweep)
removes them once they are old, and never while the clipboard still names one.
"""

from __future__ import annotations

import os
import tempfile

#: Folder holding one decrypted file copied to the clipboard.
COPY_PREFIX = "winzapp-copy-"
#: What the same folder was called before the prefix was WinZapp's own.
LEGACY_COPY_PREFIX = "wz_copy_"
#: A PNG saved from an image pasted into the composer.
PASTE_PREFIX = "winzapp-paste-"


def _normal(path) -> str:
    return os.path.normcase(os.path.abspath(path))


def files_on_clipboard(wx_module=None):
    """The files the clipboard names now, as normalised paths.

    None when it cannot be read (another program holds it): the caller must
    then treat every copy folder as possibly in use.
    """
    try:
        wx = wx_module
        if wx is None:
            import wx
        clipboard = wx.TheClipboard
        if not clipboard.Open():
            return None
        try:
            names = []
            if clipboard.IsSupported(wx.DataFormat(wx.DF_FILENAME)):
                data = wx.FileDataObject()
                if clipboard.GetData(data):
                    names = list(data.GetFilenames())
        finally:
            clipboard.Close()
        return {_normal(name) for name in names}
    except Exception:
        return None


def names_inside(folder: str, clipboard_paths) -> bool:
    """True if any clipboard path is *folder* or lies inside it."""
    base = _normal(folder)
    return any(p == base or p.startswith(base + os.sep) for p in clipboard_paths)


def is_pasted_image_file(path, temp_dir=None) -> bool:
    """True for a PNG this module's paste staging created (and nothing else)."""
    try:
        root = _normal(temp_dir or tempfile.gettempdir())
        full = _normal(path)
    except (TypeError, ValueError):
        return False
    return (os.path.dirname(full) == root
            and os.path.basename(full).startswith(PASTE_PREFIX)
            and full.endswith(".png"))


def make_copy_folder() -> str:
    """A new private folder for one decrypted file copied to the clipboard."""
    return tempfile.mkdtemp(prefix=COPY_PREFIX)


def save_pasted_image(bitmap, png_type):
    """Save *bitmap* (an image from the clipboard) to a staged PNG and return
    its path, or None when it could not be saved; nothing is left behind then."""
    tmp = tempfile.NamedTemporaryFile(prefix=PASTE_PREFIX, suffix=".png", delete=False)
    tmp.close()
    try:
        if bitmap.SaveFile(tmp.name, png_type):
            return tmp.name
    except BaseException:
        _discard(tmp.name)
        raise
    _discard(tmp.name)
    return None


def _discard(path) -> None:
    try:
        os.unlink(path)
    except OSError:
        pass
