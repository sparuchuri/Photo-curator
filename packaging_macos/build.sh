#!/bin/bash
# Run from a clean checkout on a native Mac. GitHub-hosted macOS runners
# install the PSF's universal2 build, which includes matching Tcl/Tk.
set -euo pipefail
cd "$(dirname "$0")/.."
arch=${1:-}
[[ $(uname -s) == Darwin && $(uname -m) == "$arch" && "$arch" =~ ^(arm64|x86_64)$ ]] ||
    { echo "Use bash packaging_macos/build.sh arm64 or x86_64 on a matching Mac." >&2; exit 2; }
version=$(cat VERSION)
[[ "$version" =~ ^[0-9]+\.[0-9]+\.[0-9]+$ ]] || exit 2
mkdir -p dist
dmg="$PWD/dist/Photo-Curator-$version-$arch.dmg"
[[ ! -e "$dmg" && ! -L "$dmg" ]] ||
    { echo "Refusing to overwrite $dmg" >&2; exit 1; }
work=$(mktemp -d)
trap 'rm -rf "$work"' EXIT
export PYINSTALLER_CONFIG_DIR="$work/pyi"
export PYTHONDONTWRITEBYTECODE=1
unset PYTHONHOME PYTHONPATH TCL_LIBRARY TK_LIBRARY

# https://www.python.org/downloads/release/python-31411/
python_version=3.14.11
python_bin="/Library/Frameworks/Python.framework/Versions/3.14/bin/python3.14"
if [[ ${GITHUB_ACTIONS:-} == true && ${RUNNER_ENVIRONMENT:-} == github-hosted ]]; then
    pkg="$work/python.pkg"
    curl -fLsS --proto '=https' --retry 3 --max-time 240 -o "$pkg" \
        "https://www.python.org/ftp/python/$python_version/python-$python_version-macos11.pkg"
    hash=ce89b7aaf6567e80fb08ff2e99626c5779ebf40cba81bcae477060a4b7eefbf9
    printf '%s  %s\n' "$hash" "$pkg" | shasum -a 256 -c -
    pkgutil --check-signature "$pkg" >"$work/signature.txt"
    grep -F 'Developer ID Installer: Python Software Foundation' "$work/signature.txt"
    sudo -n /usr/sbin/installer -pkg "$pkg" -target /
fi
[[ -x "$python_bin" ]] || { echo "Install Python $python_version from python.org first." >&2; exit 1; }
"$python_bin" -c 'import platform,sys; assert platform.python_version()==sys.argv[1] and platform.machine()==sys.argv[2]' "$python_version" "$arch"
"$python_bin" -m venv "$work/venv"
py="$work/venv/bin/python"
"$py" -m pip --isolated --disable-pip-version-check install --no-cache-dir \
    --only-binary=:all: --index-url https://pypi.org/simple -r packaging_macos/requirements.txt
"$py" -m pip check
"$py" -m unittest -v
"$py" packaging_macos/icon.py "$work/Curator.iconset"
iconutil -c icns -o "$work/Curator.icns" "$work/Curator.iconset"

# Ship the project's three notices and the runtime licenses.
"$py" - "$work/licenses" <<'PY'
import importlib.metadata
import shutil
import sys
import sysconfig
import tkinter
from pathlib import Path

out = Path(sys.argv[1])
out.mkdir()
shutil.copyfile(Path(sysconfig.get_path("stdlib")) / "LICENSE.txt", out / "Python.txt")
pillow = importlib.metadata.distribution("Pillow")
license_file = next(p for p in pillow.files if p.name == "LICENSE" and ".dist-info" in str(p))
shutil.copyfile(pillow.locate_file(license_file), out / "Pillow.txt")
root = tkinter.Tk()
root.withdraw()
print("Tcl/Tk", root.tk.call("info", "patchlevel"))
for lib in ("tk", "tcl"):
    terms = Path(str(root.getvar(f"{lib}_library"))) / "license.terms"
    if terms.is_file():
        shutil.copyfile(terms, out / f"{lib}.txt")
root.destroy()
PY

"$py" -m PyInstaller --noconfirm --clean --onedir --windowed \
    --target-architecture "$arch" --name "Photo Curator" \
    --osx-bundle-identifier io.github.sparuchuri.PhotoCurator \
    --icon "$work/Curator.icns" --specpath "$work" --distpath "$work/frozen" \
    --workpath "$work/build" --paths "$PWD" \
    --add-data "$PWD/board.html:." --add-data "$PWD/policy.json:." \
    --add-data "$PWD/VERSION:." --add-data "$PWD/LICENSE:." \
    --add-data "$PWD/editorial/LICENSE:editorial" \
    --add-data "$PWD/editorial/prompt.md:editorial" \
    --add-data "$PWD/rawtherapee_mcp/LICENSE:rawtherapee_mcp" \
    --add-data "$work/licenses:licenses" "$PWD/desktop.py"

stage="$work/staging"
mkdir "$stage"
app="$stage/Photo Curator.app"
mv "$work/frozen/Photo Curator.app" "$app"
helper="$app/Contents/MacOS/RawDevelop"
xcrun swiftc -O -target "$arch-apple-macosx15.0" packaging_macos/RawDevelop.swift -o "$helper"
codesign --force --sign - --timestamp=none "$helper"
"$py" - "$app/Contents/Info.plist" "$version" <<'PY'
import plistlib
import sys
from pathlib import Path
p = Path(sys.argv[1])
data = plistlib.loads(p.read_bytes())
data.update(CFBundleShortVersionString=sys.argv[2], CFBundleVersion=sys.argv[2],
            NSHighResolutionCapable=True, LSMinimumSystemVersion="15.0",
            LSApplicationCategoryType="public.app-category.photography")
p.write_bytes(plistlib.dumps(data))
PY
# PyInstaller signs the nested code ad hoc. Seal the updated app bundle.
codesign --force --sign - --timestamp=none "$app"
codesign --verify --deep --strict --verbose=2 "$app"
ln -s /Applications "$stage/Applications"
hdiutil create -quiet -volname "Photo Curator" -format UDZO -fs HFS+ \
    -srcfolder "$stage" "$work/candidate.dmg"
bash packaging_macos/verify.sh "$arch" "$work/candidate.dmg"
mv "$work/candidate.dmg" "$dmg"
shasum -a 256 "$dmg"
