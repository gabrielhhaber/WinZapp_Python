# Overrides the contrib hook: accessible_output2's bundled libraries are
# Windows DLLs. On Linux speech goes through winzapp_linux.speech_linux instead.
from PyInstaller.utils.hooks import collect_submodules

hiddenimports = collect_submodules("accessible_output2")
