#!/bin/bash
# Only trusted pushes to the public default branch can publish. No paid
# artifact stores, actions/cache or code signing services are involved.
set -euo pipefail
cd "$(dirname "$0")/.."
[[ ${GITHUB_ACTIONS:-} == true && ${GITHUB_REF:-} == refs/heads/main ]]
[[ ${GITHUB_SHA:-} =~ ^[a-f0-9]{40}$ ]]
repo="repos/${GITHUB_REPOSITORY:?}"
version=$(cat VERSION)
[[ $version =~ ^[0-9]+\.[0-9]+\.[0-9]+$ ]]
tag="v$version"
stem="Photo-Curator-$version"
id=${DRAFT_ID:-}
arch=${2:-}
public="https://github.com/$GITHUB_REPOSITORY/releases/download/$tag"

assert_current() {
    gh api "$repo" --jq '.visibility' | grep -Fx public
    test "$(gh api "$repo/commits/main" --jq .sha)" = "$GITHUB_SHA"
}

draft() {
    [[ "$id" =~ ^[0-9]+$ ]]
    gh api "$repo/releases/$id" | jq -e --arg tag "$tag" --arg sha "$GITHUB_SHA" \
        'select(.tag_name==$tag and .draft==true and .target_commitish==$sha)'
}

upload() {
    local asset=$1 file=$2
    [[ $asset == "$stem-arm64.dmg" || $asset == "$stem-x86_64.dmg" || $asset == SHA256SUMS ]]
    draft >/dev/null
    curl --silent --show-error --fail -H "Authorization: Bearer $GH_TOKEN" \
        -H 'Content-Type: application/octet-stream' --data-binary "@$file" \
        "https://uploads.github.com/$repo/releases/$id/assets?name=$asset" |
        jq -e --arg sha "sha256:$(shasum -a 256 "$file" | cut -d' ' -f1)" \
              --arg name "$asset" 'select(.name==$name and .digest==$sha and .state=="uploaded") | {name,size,digest}'
}

case ${1:-} in
    prepare)
        [[ -s packaging_macos/RELEASE.md ]]
        assert_current
        # Tag exists on later pushes. Rebuild for CI but never replace a public asset.
        git_tag=$(gh api "$repo/git/matching-refs/tags/$tag" |
            jq -r --arg tag "refs/tags/$tag" '.[] | select(.ref==$tag) | .ref')
        if [[ -n "$git_tag" ]]; then
            echo "$tag exists. Test only."
            exit 0
        fi
        id=$(gh api "$repo/releases" --method POST \
             -f tag_name="$tag" -f name="Photo Curator $version for Mac" \
             -f target_commitish="$GITHUB_SHA" -F draft=true \
             -f body="$(cat packaging_macos/RELEASE.md)" --jq .id)
        draft >/dev/null
        echo "id=$id" >> "$GITHUB_OUTPUT"
        ;;
    upload)
        [[ "$arch" == arm64 || "$arch" == x86_64 ]]
        upload "$stem-$arch.dmg" "dist/$stem-$arch.dmg"
        ;;
    download)
        [[ "$arch" == arm64 || "$arch" == x86_64 ]]
        file="$stem-$arch.dmg"
        metadata=$(draft | jq -e --arg file "$file" '.assets[] | select(.name==$file and .state=="uploaded")')
        asset=$(jq -r .id <<< "$metadata")
        [[ $asset =~ ^[0-9]+$ ]]
        gh api "$repo/releases/assets/$asset" -H 'Accept: application/octet-stream' > "$RUNNER_TEMP/$file"
        digest=$(shasum -a 256 "$RUNNER_TEMP/$file" | cut -d' ' -f1)
        test "sha256:$digest" = "$(jq -r .digest <<< "$metadata")"
        echo "digest=$digest" >> "$GITHUB_OUTPUT"
        echo "Downloaded and confirmed $digest  $file"
        ;;
    publish)
        assert_current
        sum_file="$RUNNER_TEMP/SHA256SUMS"
        [[ $ARM_DIGEST =~ ^[0-9a-f]{64}$ && $INTEL_DIGEST =~ ^[0-9a-f]{64}$ ]]
        printf '%s  %s\n' "$ARM_DIGEST" "$stem-arm64.dmg" "$INTEL_DIGEST" "$stem-x86_64.dmg" > "$sum_file"
        verify_assets() {
            draft | jq -e --arg arm "$stem-arm64.dmg" --arg intel "$stem-x86_64.dmg" \
                --arg a "sha256:$ARM_DIGEST" --arg i "sha256:$INTEL_DIGEST" \
                --arg sum "sha256:$(sha256sum "$sum_file" | cut -d' ' -f1)" \
                --argjson count "$1" '
                (.assets | length) == $count and
                all(.assets[]; .state=="uploaded") and
                any(.assets[]; .name==$arm and .digest==$a) and
                any(.assets[]; .name==$intel and .digest==$i) and
                ($count==2 or any(.assets[]; .name=="SHA256SUMS" and .digest==$sum))'
        }
        verify_assets 2
        upload SHA256SUMS "$sum_file"
        verify_assets 3
        assert_current
        gh api "$repo/releases/$id" --method PATCH -F draft=false \
            -f target_commitish="$GITHUB_SHA" |
            jq -e --arg tag "$tag" 'select(.draft==false and .tag_name==$tag) | .html_url'
        ;;
    check-public)
        cd "$RUNNER_TEMP"
        for name in SHA256SUMS "$stem-arm64.dmg" "$stem-x86_64.dmg"; do
            curl --proto '=https' -fsSL --retry-all-errors --retry 5 --max-time 150 -o "$name" "$public/$name"
        done
        printf '%s  %s\n' "$ARM_DIGEST" "$stem-arm64.dmg" "$INTEL_DIGEST" "$stem-x86_64.dmg" | cmp - SHA256SUMS
        sha256sum --check SHA256SUMS
        echo "Verified public assets at $public/"
        ;;
    *) exit 2 ;;
esac
