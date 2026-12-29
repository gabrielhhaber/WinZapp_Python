# WinZapp Flatpak Packaging

Builds a sandboxed Flatpak package (`io.github.gabrielhhaber.WinZapp`) from the
self-contained Linux bundle produced by `linux/build_app.py`.

## Prerequisites

- `flatpak` and `flatpak-builder`
- GNOME runtime & SDK 48:

```bash
flatpak install -y flathub org.gnome.Platform//48 org.gnome.Sdk//48
```

## Build and install locally

1. Build the Linux bundle first:

```bash
python3 linux/build_app.py
```

2. Build and install the Flatpak into your user installation:

```bash
flatpak-builder --user --install --force-clean \
  linux/flatpak/build-dir \
  linux/flatpak/io.github.gabrielhhaber.WinZapp.yml
```

3. Run WinZapp:

```bash
flatpak run io.github.gabrielhhaber.WinZapp
```

## Notes

- Account data, paired sessions, and the copied WPPConnect runtime live under
  `$XDG_DATA_HOME/WinZapp` (which Flatpak maps to
  `~/.var/app/io.github.gabrielhhaber.WinZapp/data/WinZapp`).
- Logs live under `$XDG_STATE_HOME/WinZapp` and account `logs/` folders.
- For Flathub submission, switch the `dir` source in
  `io.github.gabrielhhaber.WinZapp.yml` to a versioned release tarball
  (`archive` with `sha256`), add an icon at
  `/app/share/icons/hicolor/scalable/apps/io.github.gabrielhhaber.WinZapp.svg`
  (or PNG sizes), and add `<releases>` entries to the metainfo XML.
