#!/bin/sh
# Install Tetragon: curl -fsSL https://tetragon.sh/install.sh | sh
#
# Puts the latest release in ~/.tetragon/app, a `tetragon` command in ~/.local/bin, and the
# Tetragon workbench in FreeCAD if FreeCAD is installed. Installs uv first if it is missing.
# Rerun it to update. Nothing needs sudo; nothing outside those folders and FreeCAD's add-on
# folder is changed. To remove Tetragon, delete ~/.tetragon, ~/.local/bin/tetragon and the
# Tetragon link in FreeCAD's Mod folder.
#
# Settings (environment variables):
#   TETRAGON_HOME      where the release goes (default ~/.tetragon/app)
#   TETRAGON_BIN       where the tetragon command goes (default ~/.local/bin)
#   TETRAGON_VERSION   a release tag such as v0.8.0 (default: the latest release)
#   TETRAGON_NO_WORKBENCH=1   don't add the workbench to FreeCAD

set -eu

REPO="https://github.com/amiriteorg/tetragon"
DIR="${TETRAGON_HOME:-$HOME/.tetragon/app}"
BIN="${TETRAGON_BIN:-$HOME/.local/bin}"

say() { printf '%s\n' "$*"; }
step() { printf '\n==> %s\n' "$*"; }
fail() { printf 'tetragon install: %s\n' "$*" >&2; exit 1; }
sq() { printf "'%s'" "$(printf '%s' "$1" | sed "s/'/'\\\\''/g")"; }

case "$(uname -s)" in
  Darwin | Linux) ;;
  *) fail "Tetragon runs on macOS (and, untested, Linux); this is $(uname -s)." ;;
esac
command -v git >/dev/null 2>&1 || fail "git is needed. On macOS: xcode-select --install"
command -v curl >/dev/null 2>&1 || fail "curl is needed."

step "uv"
if ! command -v uv >/dev/null 2>&1; then
  for candidate in "$HOME/.local/bin/uv" "$HOME/.cargo/bin/uv" /opt/homebrew/bin/uv; do
    if [ -x "$candidate" ]; then PATH="$(dirname "$candidate"):$PATH"; break; fi
  done
fi
if ! command -v uv >/dev/null 2>&1; then
  say "Installing uv, Astral's Python package manager (https://docs.astral.sh/uv/)."
  curl --proto '=https' --tlsv1.2 -LsSf https://astral.sh/uv/install.sh | sh
  PATH="$HOME/.local/bin:$PATH"
fi
command -v uv >/dev/null 2>&1 || fail "uv did not install; see https://docs.astral.sh/uv/"
UV_BIN="$(command -v uv)"
say "$("$UV_BIN" --version)"

step "Tetragon"
if [ -d "$DIR/.git" ]; then
  git -C "$DIR" fetch --quiet --tags --force origin
else
  mkdir -p "$(dirname "$DIR")"
  git clone --quiet "$REPO" "$DIR"
fi
TAG="${TETRAGON_VERSION:-$(git -C "$DIR" -c versionsort.suffix=- tag --list 'v*' --sort=-v:refname | head -n 1)}"
[ -n "$TAG" ] || fail "no release found in $REPO"
git -C "$DIR" -c advice.detachedHead=false checkout --quiet "$TAG"
(cd "$DIR" && uv sync --locked --python 3.11 --quiet)
say "Tetragon $TAG in $DIR"

mkdir -p "$BIN"
TMP_SHIM="$BIN/.tetragon.tmp.$$"
trap 'rm -f "$TMP_SHIM"' EXIT INT TERM
{
  printf '%s\n' '#!/bin/sh'
  printf '%s\n' "# Tetragon's command line, installed by https://tetragon.sh/install.sh"
  printf 'exec %s run --project %s --quiet tetragon "$@"\n' "$(sq "$UV_BIN")" "$(sq "$DIR")"
} > "$TMP_SHIM"
chmod +x "$TMP_SHIM"
mv -f "$TMP_SHIM" "$BIN/tetragon"
trap - EXIT INT TERM
say "The tetragon command: $BIN/tetragon"

step "FreeCAD"
FREECAD_PYTHON=""
for candidate in \
  "${TETRAGON_FREECAD_PYTHON:-}" \
  /Applications/FreeCAD.app/Contents/Resources/bin/python \
  "$HOME/Applications/FreeCAD.app/Contents/Resources/bin/python" \
  "$HOME/Library/Application Support/Tetragon/runtime/freecad-python"; do
  if [ -n "$candidate" ] && [ -x "$candidate" ]; then FREECAD_PYTHON="$candidate"; break; fi
done
if [ -z "$FREECAD_PYTHON" ]; then
  say "FreeCAD not found. Install FreeCAD 26.3 from https://www.freecad.org/downloads.php"
  if [ "$(uname -s)" = "Darwin" ]; then
    say "into /Applications, then rerun this installer to add the Tetragon workbench."
  else
    say "and set TETRAGON_FREECAD_PYTHON to its Python binary, then rerun this installer."
  fi
elif [ "${TETRAGON_NO_WORKBENCH:-}" = "1" ]; then
  say "Found $FREECAD_PYTHON; the workbench is left out (TETRAGON_NO_WORKBENCH=1)."
else
  if (cd "$DIR" && uv run --quiet python scripts/install_workbench.py --freecad-python "$FREECAD_PYTHON"); then
    :
  else
    say "The workbench was not linked (see above). Tetragon itself is installed."
  fi
fi

step "Blender"
if [ -x /Applications/Blender.app/Contents/MacOS/Blender ] \
  || [ -x "$HOME/Applications/Blender.app/Contents/MacOS/Blender" ] \
  || { [ -n "${TETRAGON_BLENDER:-}" ] && [ -x "${TETRAGON_BLENDER}" ]; } \
  || command -v blender >/dev/null 2>&1; then
  say "Found Blender: renders will work."
else
  say "Blender not found. For renders, install Blender 5.2 from https://www.blender.org/download/"
fi

step "Done"
case ":$PATH:" in
  *":$BIN:"*) ;;
  *) say "Add $BIN to your PATH, for example:  echo 'export PATH=\"$BIN:\$PATH\"' >> ~/.zprofile" ;;
esac
say "Check your setup:   tetragon doctor"
say "Photoreal renders:  uv run --project \"$DIR\" python \"$DIR/scripts/fetch_render_assets.py\""
say "                    (the CC0 render packs, a few hundred MB, checked file by file)"
say "Try an example:     tetragon load \"$DIR/examples/courtyard-house.json\""
say "                    tetragon build demo --formats fcstd ifc pdf dxf"
say "In FreeCAD, restart and choose the Tetragon workbench."
