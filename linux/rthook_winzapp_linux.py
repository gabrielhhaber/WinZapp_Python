# PyInstaller runtime hook: install the Linux layer before WinZapp's main.py runs.
import winzapp_linux

winzapp_linux.install()
