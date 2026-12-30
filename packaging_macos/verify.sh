#!/bin/bash
# Native macOS tools only. Verify the final disk image in a read-only mount.
set -euo pipefail
arch=${1:-}
dmg=${2:-}
[[ $(uname -s) == Darwin && $(uname -m) == "$arch" && "$arch" =~ ^(arm64|x86_64)$ && -f "$dmg" ]] ||
    { echo 'Use bash packaging_macos/verify.sh <native architecture> <file.dmg> on macOS.' >&2; exit 2; }
version=$(cat "$(dirname "$0")/../VERSION")
tmp=$(mktemp -d)
mount="$tmp/mounted"
attached=no
cleanup() {
    if [[ $attached == yes ]]; then
        hdiutil detach -quiet "$mount" || { echo "Could not detach $mount." >&2; exit 1; }
    fi
    rm -rf "$tmp"
}
trap cleanup EXIT
hdiutil verify "$dmg"
mkdir "$mount"
hdiutil attach -quiet -nobrowse -readonly -mountpoint "$mount" "$dmg"
attached=yes

app="$mount/Photo Curator.app"
exe="$app/Contents/MacOS/Photo Curator"
[[ -d "$app" && ! -L "$app" && -x "$exe" && ! -L "$exe" ]]
[[ $(readlink "$mount/Applications") == /Applications ]]
[[ $(plutil -extract CFBundleShortVersionString raw "$app/Contents/Info.plist") == "$version" ]]
[[ $(plutil -extract LSMinimumSystemVersion raw "$app/Contents/Info.plist") == 15.0 ]]
[[ $(plutil -extract CFBundleIdentifier raw "$app/Contents/Info.plist") == io.github.sparuchuri.PhotoCurator ]]
[[ $(lipo -archs "$exe") == "$arch" ]]
helper="$app/Contents/MacOS/RawDevelop"
[[ -x "$helper" && ! -L "$helper" && $(lipo -archs "$helper") == "$arch" ]]
codesign --verify --strict --verbose=2 "$helper"
codesign --verify --deep --strict --verbose=2 "$app"

# Force resource and dependency discovery from the bundle rather than checkout.
(
    cd "$tmp"
    unset PYTHONHOME PYTHONPATH PYTHONUSERBASE VIRTUAL_ENV TCL_LIBRARY TK_LIBRARY
    export PATH=/usr/bin:/bin:/usr/sbin:/sbin
    tests=("$tmp/result.txt")
    if [[ -n "${3:-}" ]]; then tests+=("$3"); fi
    "$exe" --self-test "${tests[@]}" || { cat "$tmp/result.txt" >&2; exit 1; }
)
cat "$tmp/result.txt"
if [[ -n "${3:-}" ]]; then
    test "$(grep -c '^Camera .* OK,' "$tmp/result.txt")" -eq 5
    grep -Fx 'LOCAL CAMERA CURATION PASSED' "$tmp/result.txt"
    grep -Fx 'OFFLINE CODEX FIXTURE CURATION PASSED' "$tmp/result.txt"
    # Mirror the Finder install step without modifying /Applications.
    mkdir "$tmp/Applications"
    copy="$tmp/Applications/Photo Curator.app"
    ditto "$app" "$copy"
    codesign --verify --deep --strict "$copy"
    hdiutil detach -quiet "$mount"
    attached=no
    (
        cd "$tmp"
        unset PYTHONHOME PYTHONPATH PYTHONUSERBASE VIRTUAL_ENV TCL_LIBRARY TK_LIBRARY
        export PATH=/usr/bin:/bin:/usr/sbin:/sbin
        open -n -W "$copy" --args --self-test "$tmp/copied.txt"
    )
    cat "$tmp/copied.txt"
    grep -Fx 'SELF-TEST PASSED' "$tmp/copied.txt"
    echo "LaunchServices test passed after copying the app and detaching the DMG."
fi
grep -Fx 'SELF-TEST PASSED' "$tmp/result.txt"
echo "Verified Photo Curator $version for $arch on $(sw_vers -productVersion)."
