#!/bin/bash
# Publishes a Kūhaku release, from this repository:
#
#   os/release.sh             check, build, tag, GitHub release, signed package source
#   os/release.sh --dry-run   check and build only; nothing leaves this computer
#   os/release.sh --early     the same, as an early version (0.7.2~early1): only for people who
#                             switched on early versions in Settings; notes come from "Not released yet"
#   KUHAKU_ISO=path/to.iso os/release.sh   also attach an install image
#
# Before: raise VERSION, and move CHANGELOG.md's "Unreleased" notes under "## <version> — <date>".
# The release is the commit at HEAD, tagged v<version>. Its package goes to the GitHub release and
# into Kūhaku's signed apt repository (os/apt-repo.sh) at https://www.kuhaku.space/apt/, from where
# every Kūhaku computer installs it with its other updates.
set -euo pipefail
cd "$(dirname "$0")/.."
DEV="$(pwd)"
REPO="${KUHAKU_REPO:-kuhaku-os/kuhaku-linux}"
SITE="${KUHAKU_SITE_DIR:-$HOME/Projects/kuhaku-site}"
VERSION="$(cat VERSION)"
DRY=; [ "${1:-}" = "--dry-run" ] && DRY=1
EARLY=
if [ "${1:-}" = "--early" ]; then
  EARLY=1; while git rev-parse -q --verify "refs/tags/v$VERSION-early$EARLY" >/dev/null; do EARLY=$((EARLY + 1)); done
fi
TAG="v$VERSION${EARLY:+-early$EARLY}"
DEBVERSION="$VERSION${EARLY:+~early$EARLY}"
say() { printf '\n\033[1m%s\033[0m\n' "$*"; }
stop() { echo "$*"; echo "Nothing was published."; exit 1; }

say "Kūhaku $DEBVERSION"
[ -z "$(git status --porcelain --untracked-files=no)" ] || { git status --short --untracked-files=no; [ -n "$DRY" ] || stop "Commit first: a release is the commit at HEAD."; }
git rev-parse -q --verify "refs/tags/v$VERSION" >/dev/null && [ -z "$DRY" ] && stop "v$VERSION is already tagged; raise the number in VERSION."
HEADING="$VERSION"; [ -z "$EARLY" ] || HEADING="Not released yet"
NOTES="$(awk -v v="$HEADING" '$0 ~ "^## "v"( |$)" {on=1; next} on && /^## / {exit} on' CHANGELOG.md)"
if [ -z "$NOTES" ]; then
  [ -n "$DRY" ] || stop "CHANGELOG.md needs a \"## $VERSION — $(date +%F)\" section."
  echo "(CHANGELOG.md has no \"## $VERSION\" section yet)"
fi

if [ -z "$DRY" ]; then
  say "GitHub's check of this commit (tests, package, rehearsed update)"
  ok="$(gh run list -R "$REPO" --workflow check --commit "$(git rev-parse HEAD)" --json conclusion -q '.[].conclusion')"
  grep -qx success <<<"$ok" || stop "Not passed (yet): push this commit and wait until its check is green."
fi

say "Privacy check"
STAGE="$(mktemp -d)"; trap 'rm -rf "$STAGE"' EXIT
git archive HEAD | tar -x -C "$STAGE"
os/privacy-check.sh "$STAGE" || stop ""
echo "clean"

say "Package"
rm -f "$DEV"/os/out/kuhaku_*.deb
KUHAKU_RELEASE=1 KUHAKU_EARLY="$EARLY" KUHAKU_SRC="$STAGE" bash os/build-deb.sh >/dev/null
DEB="$(ls "$DEV"/os/out/kuhaku_*.deb)"; ls -la "$DEB"
[ "$(dpkg-deb -f "$DEB" Version)" = "$DEBVERSION" ] || stop "The package is not version $DEBVERSION."

say "Signed package source (a trial copy)"
TRY="$(mktemp -d)"
[ -d "$SITE/apt/pool" ] && cp -a "$SITE/apt/." "$TRY/"
os/apt-repo.sh "$TRY" "$DEB"
[ -n "$DRY" ] && { rm -rf "$TRY"; echo; echo "Dry run: nothing published."; exit 0; }

say "Tag and GitHub release"
git tag -a "$TAG" -m "Kūhaku $DEBVERSION"
git push -q origin "$TAG"
cp "$DEB" "$STAGE/kuhaku_all.deb"   # a stable name too, so "latest/download/kuhaku_all.deb" always works
files=("$DEB" "$STAGE/kuhaku_all.deb")
if [ -n "${KUHAKU_ISO:-}" ]; then
  cp "$KUHAKU_ISO" "$STAGE/kuhaku-amd64.iso"; files+=("$STAGE/kuhaku-amd64.iso")
fi
# shellcheck disable=SC2046  # the image only when there is one
(cd "$STAGE" && sha256sum kuhaku_all.deb $([ -n "${KUHAKU_ISO:-}" ] && echo kuhaku-amd64.iso) > SHA256SUMS); files+=("$STAGE/SHA256SUMS")
gh release create "$TAG" -R "$REPO" ${EARLY:+--prerelease} --title "Kūhaku $DEBVERSION" --notes "$NOTES

Install: https://github.com/$REPO/blob/main/INSTALL.md · Kūhaku computers update themselves from https://www.kuhaku.space/apt/
Licenses and source code of everything in the install image: https://github.com/$REPO/blob/main/THIRD_PARTY_NOTICES.md#the-install-image" "${files[@]}"

say "Package source on kuhaku.space"
rm -rf "$SITE/apt"; mkdir -p "$SITE/apt"; cp -a "$TRY/." "$SITE/apt/"; rm -rf "$TRY"
git -C "$SITE" add apt
git -C "$SITE" commit -q -m "Kūhaku $DEBVERSION in the package source"
git -C "$SITE" push -q
(cd "$SITE" && railway up --detach >/dev/null)
echo; echo "Released: https://github.com/$REPO/releases/tag/$TAG (the package source updates within minutes)"
