#!/bin/sh
# m.sh eval 'js' | m.sh click X Y | m.sh type 'text' | m.sh shot    (TAB: a part of the page's address)
T=${TAB:-tagmanager}; D=$(dirname "$0")
cdp() { timeout 15 python3 "$D/../browser_line.py" call "$T" "$@"; }
case "$1" in
  eval) cdp Runtime.evaluate "$(python3 -c 'import json,sys; print(json.dumps({"expression": sys.argv[1], "returnByValue": True, "awaitPromise": True}))' "$2")" | python3 -c 'import json,sys; r=json.load(sys.stdin); print(r.get("result",{}).get("value", r))' ;;
  click) for t in mousePressed mouseReleased; do cdp Input.dispatchMouseEvent "{\"type\":\"$t\",\"x\":$2,\"y\":$3,\"button\":\"left\",\"clickCount\":1}" >/dev/null; done ;;
  type) cdp Input.insertText "$(python3 -c 'import json,sys; print(json.dumps({"text": sys.argv[1]}))' "$2")" >/dev/null ;;
  shot) cdp Page.captureScreenshot | python3 -c 'import base64,json,sys; open("/tmp/cdp.png","wb").write(base64.b64decode(json.load(sys.stdin)["data"])); print("/tmp/cdp.png")' ;;
esac
