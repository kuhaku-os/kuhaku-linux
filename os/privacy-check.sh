#!/bin/bash
# Refuses anything private before it leaves this computer: run by os/release.sh, and by the
# pre-push hook (dev/hooks/pre-push; dev/install sets it up) for every push.
#
#   os/privacy-check.sh DIR [RANGE]   DIR: the files that would be published (a git archive)
#                                     RANGE: commits whose messages are checked too (old..new)
#
# Besides secrets and the home folder, it looks for every line of
# ~/.config/kuhaku/release-private-words (never in git): addresses, employer, places, names of
# people, and anything kept on this computer only (private add-ons).
set -u
STAGE="$1"; RANGE="${2:-}"
bad=0
# 1. Secrets, by their shape.
if grep -rIlE '(gh[pousr]_[A-Za-z0-9]{30,}|sk-ant-[A-Za-z0-9_-]{20,}|sk-[A-Za-z0-9]{32,}|AIza[0-9A-Za-z_-]{30,}|GOCSPX-[A-Za-z0-9_-]{10,}|ya29\.[A-Za-z0-9_-]{20,}|xox[bpas]-[A-Za-z0-9-]{10,}|AKIA[0-9A-Z]{16}|-----BEGIN [A-Z ]*PRIVATE KEY-----)' "$STAGE"; then
  echo "^ these files look like they hold a key or token"; bad=1; fi
# 2. Things that must never be in the repository.
for p in browser-data mado-chromium system/home/.claude system/packages system/home/src mac; do
  [ -e "$STAGE/$p" ] && { echo "$p is in the repository"; bad=1; }
done
find "$STAGE/system/home/.config/kuhaku" -type f ! -name config.json 2>/dev/null | grep . && { echo "^ personal Kūhaku settings"; bad=1; }
# 3. Your own words, in the files and in the commit messages.
words=("$HOME" "/home/$(id -un)/")
list="$HOME/.config/kuhaku/release-private-words"
[ -f "$list" ] && while IFS= read -r w; do [ -n "$w" ] && [ "${w:0:1}" != "#" ] && words+=("$w"); done < "$list"
msgs=""
[ -n "$RANGE" ] && msgs="$(git log --format='%H %B' "$RANGE" 2>/dev/null)"
for w in "${words[@]}"; do
  hits=$(grep -rIilF -- "$w" "$STAGE" | grep -v -e "/LICENSE$" -e "/lib/" -e "/ide/vendor/" || true)
  [ -n "$hits" ] && { echo "\"$w\" appears in:"; echo "${hits//"$STAGE/"/  }"; bad=1; }
  if [ -n "$msgs" ] && grep -qiF -- "$w" <<<"$msgs"; then echo "\"$w\" appears in a commit message"; bad=1; fi
done
exit "$bad"
