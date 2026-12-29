# Overrides pyinstaller-hooks-contrib's hook, which bundles every file under
# sound_lib/lib — including Windows DLLs and macOS dylibs.
from PyInstaller.utils.hooks import collect_submodules

hiddenimports = collect_submodules("sound_lib")
