#!/bin/bash
# What an Intel build needs on one of GitHub's Apple Silicon machines, where every
# step runs as an Intel process that Apple's Rosetta translates:
#
#     arch -arm64 bash macos/intel_on_apple_silicon.sh portaudio
#
# 1. The Homebrew libraries named, for Intel. The image's Homebrew installs Apple
#    Silicon's, which an Intel process cannot load, and a second Homebrew beside it
#    took 100 s. This takes Homebrew's own Intel package, fixed by its SHA-256 as
#    ffmpeg and Sparkle are in build_app.py, and puts it where an Intel Homebrew has
#    it (libmagic looks for its database there).
# 2. Apple's tools without the translation. Each holds an Intel and an Apple Silicon
#    program, and an Intel process gets the first: translating it, the first time a
#    machine uses it, took 35 s for clang and 18 s for the linker. The second does the
#    same work; the compiler has to be told that it is for Intel.
#
# For CI only: it writes to /usr/local and to the job's PATH and environment
# (PORTAUDIO_PREFIX is where build_app.py looks for the library). A pin is
# replaced by the "sonoma" entry of https://formulae.brew.sh/api/formula/<name>.json.
set -euo pipefail

for formula in "$@"; do
  case $formula in
    portaudio) version=19.7.0 sha=7e89c242dfe4a49421d45416ac28e5b00c9b434664e81fcafb0a192a6f83076e ;;
    libmagic) version=5.48 sha=5bc1a546f556add81790941a504fc0abaa83c08f2bec4a030e8528c3481152b2 ;;
    *) echo "::error::$formula has no Intel package pinned in $0"; exit 1 ;;
  esac
  package=$RUNNER_TEMP/$formula.tar.gz
  # The registry answers nobody without a token, and this is the one it gives anybody.
  curl --fail --silent --show-error --location --retry 3 --header "Authorization: Bearer QQ==" \
    --output "$package" "https://ghcr.io/v2/homebrew/core/$formula/blobs/sha256:$sha"
  echo "$sha  $package" | shasum --algorithm 256 --check -
  for folder in Cellar opt lib; do
    sudo mkdir -p "/usr/local/$folder"
    sudo chown "$USER" "/usr/local/$folder"
  done
  tar -xf "$package" -C /usr/local/Cellar
  ln -sfn "../Cellar/$formula/$version" "/usr/local/opt/$formula"
  for library in "/usr/local/opt/$formula/lib/"*.dylib; do
    ln -sf "../opt/$formula/lib/$(basename "$library")" /usr/local/lib/
    [ -L "$library" ] && continue
    # The package names itself by a placeholder that Homebrew fills in as it installs.
    install_name_tool -id "/usr/local/opt/$formula/lib/$(basename "$library")" "$library"
    codesign --force --sign - "$library"
  done
  echo "$formula $version (Intel) in /usr/local/opt/$formula"
  case $formula in portaudio) echo "PORTAUDIO_PREFIX=/usr/local/opt/portaudio" >> "$GITHUB_ENV" ;; esac
done

tools=$RUNNER_TEMP/native-tools
mkdir -p "$tools"
for name in cc clang codesign ditto iconutil install_name_tool lipo; do
  case $name in cc|clang) target=' -arch x86_64' ;; *) target= ;; esac
  printf '#!/bin/sh\nexec /usr/bin/arch -arm64 /usr/bin/%s%s "$@"\n' "$name" "$target" > "$tools/$name"
  chmod +x "$tools/$name"
done
echo "$tools" >> "$GITHUB_PATH"
