#!/bin/bash
# Rehearses what a Kūhaku computer goes through, in a throwaway Debian (GitHub runs it on every push,
# in a container). Never run it on a computer you use.
#
#   os/rehearse.sh update NEW.deb    the released Kūhaku from its real source, a login, the update, a login
#   os/rehearse.sh fresh NEW.deb     NEW.deb on a bare Debian, a login
#
# A login is the package's own kuhaku-start on a hidden screen. It counts only if the home screen's
# sign of life is fresh at the end. Both end with an update that cannot start, which must give way
# to the version before it by itself.
set -euo pipefail
WAY="$1"; NEW="$(readlink -f "$2")"
HERE="$(cd "$(dirname "$0")" && pwd)"
[ "${GITHUB_ACTIONS:-}" = true ] && [ "$(id -u)" = 0 ] || { echo "Only in GitHub's throwaway container."; exit 2; }
export DEBIAN_FRONTEND=noninteractive
WHO=person; H=/home/$WHO; K=$H/.local/share/kuhaku; S=$H/.local/state/kuhaku; R=/tmp/run-$WHO
APP=/usr/share/kuhaku/app
UP=9999
say() { printf '\n== %s\n' "$*"; }
fail() {
  echo "FAILED: $*"
  for f in /tmp/session.log "$S"/logs/*.log; do [ -f "$f" ] && { echo "--- $f"; tail -n 40 "$f"; }; done
  exit 1
}
as() { runuser -u $WHO -- env -i HOME=$H USER=$WHO LOGNAME=$WHO LANG=C.UTF-8 PATH=/usr/local/bin:/usr/bin:/bin "$@"; }

login() { # login SECONDS: a session that long, then out again; UP = seconds since its last sign of life
  rm -f "$S/alive"
  install -d -m 700 -o $WHO -g $WHO "$R"
  as XDG_RUNTIME_DIR=$R xvfb-run -a -s "-screen 0 1440x900x24" dbus-run-session -- /usr/bin/kuhaku-start \
    >/tmp/session.log 2>&1 &
  sleep "$1"
  UP=$(( $(date +%s) - $(stat -c %Y "$S/alive" 2>/dev/null || echo 0) ))
  pkill -u $WHO || true; sleep 2; pkill -9 -u $WHO || true
  wait || true
  rm -rf "$R"
}
good() { # the home screen was up until the end, and the copy in use is the package's version
  [ "$UP" -le 10 ] || fail "$1: the home screen is not running (last sign of life $UP s ago)"
  [ "$(cat "$K/VERSION")" = "$(cat $APP/VERSION)" ] || fail "$1: the copy is $(cat "$K/VERSION"), the package $(cat $APP/VERSION)"
  echo "ok: $1"
}

say "A bare Debian and a person"
apt-get update -q >/dev/null
apt-get install -y -q --no-install-recommends ca-certificates xvfb xauth procps >/dev/null
useradd -m -s /bin/bash $WHO

if [ "$WAY" = update ]; then
  say "The released Kūhaku, from its own signed source"
  mkdir -p /usr/share/keyrings
  cp "$HERE"/package/usr/share/keyrings/kuhaku-archive-keyring.gpg /usr/share/keyrings/
  cp "$HERE"/package/etc/apt/sources.list.d/kuhaku.sources /etc/apt/sources.list.d/rehearse.sources
  apt-get update -q >/dev/null
  apt-get install -y -q kuhaku >/tmp/apt.log 2>&1 || { tail -n 40 /tmp/apt.log; fail "the released package does not install"; }
  rm /etc/apt/sources.list.d/rehearse.sources
  dpkg-query -W kuhaku
  login 45; good "the first login"
  echo '# mine' >> "$K/README.md"
fi

say "The new package"
apt-get install -y -q --allow-downgrades "$NEW" >/tmp/apt.log 2>&1 || { tail -n 40 /tmp/apt.log; fail "the new package does not install"; }
dpkg-query -W kuhaku
[ -z "$(dpkg --audit)" ] || fail "dpkg is not content: $(dpkg --audit)"
login 90; good "a login with the new version"
cmp -s "$K/kuhaku.py" $APP/kuhaku.py || fail "the copy did not take the package's files"
[ -s "$K/.versions/ran-well" ] || fail "the new version was not noted as good"
if [ "$WAY" = update ]; then
  grep -qs '^# mine' "$K/README.md" "$K"/.versions/2*/README.md || fail "the person's own change is gone"
  echo "ok: the person's own change is kept"
fi

say "An update that cannot start"
echo 'raise SystemExit("broken on purpose")' > $APP/kuhaku.py
python3 - $APP <<'PY'
import hashlib, json, sys
from pathlib import Path
app = Path(sys.argv[1])
files = json.loads((app / ".installed.json").read_text())
files["kuhaku.py"] = hashlib.sha256((app / "kuhaku.py").read_bytes()).hexdigest()
(app / ".installed.json").write_text(json.dumps(files))
PY
login 60; good "a login after a broken update"
[ -d "$K/.versions/undone" ] || fail "the broken version was never tried"
if grep -q "broken on purpose" "$K/kuhaku.py"; then fail "the broken version is still in use"; fi
echo "ok: it gave way to the version before"
say "All good"
