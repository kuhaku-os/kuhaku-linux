#!/usr/bin/env python3
"""Eiga's YouTube upload: YouTube Studio in Mado, driven over the DevTools protocol.

No API project and no key: Studio is opened in Mado, where the owner is already signed in, and
filled in as a person would (the film, title, description, tags, thumbnail, audience, visibility).
Uploads made through the YouTube API from an unaudited project stay locked as private; through
Studio the owner's choice stands. Nothing is public unless the owner chose Public in Eiga.

    eiga_youtube.py FILM_DIR      reads edit/youtube.json, writes edit/youtube.status.json

The job file: {"video", "title", "description", "tags": [...], "thumbnail"?, "visibility":
"PRIVATE"|"UNLISTED"|"PUBLIC", "kids": false, "language"?}
"""

import base64
import json
import os
import socket
import subprocess
import sys
import time
import urllib.request
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from eiga_media import Status, read_json

PORT = 9222
STUDIO = "https://studio.youtube.com"


class Page:
    """One tab's DevTools socket, used synchronously (one command at a time)."""

    def __init__(self, ws_url):
        from browser_cdp import Reader, frame

        self.frame = frame
        rest = ws_url.split("://", 1)[1]
        hostport, _, path = rest.partition("/")
        host, _, port = hostport.rpartition(":")
        self.sock = socket.create_connection((host, int(port)), timeout=10)
        key = base64.b64encode(os.urandom(16)).decode()
        self.sock.sendall(
            (
                f"GET /{path} HTTP/1.1\r\nHost: {hostport}\r\nUpgrade: websocket\r\nConnection: Upgrade\r\n"
                f"Sec-WebSocket-Key: {key}\r\nSec-WebSocket-Version: 13\r\n\r\n"
            ).encode()
        )
        head = b""
        while b"\r\n\r\n" not in head:
            head += self.sock.recv(4096)
        if b" 101 " not in head.split(b"\r\n", 1)[0]:
            raise ConnectionError("Mado refused the connection")
        self.sock.settimeout(120)
        self.reader = Reader(self.sock.recv)
        self.reader.buf = head.split(b"\r\n\r\n", 1)[1]
        self.n = 0

    def call(self, method, **params):
        self.n += 1
        self.sock.sendall(self.frame(json.dumps({"id": self.n, "method": method, "params": params}).encode()))
        while True:
            op, data = self.reader.message()
            if op != 0x1:
                continue
            m = json.loads(data)
            if m.get("id") == self.n:
                if "error" in m:
                    raise RuntimeError(m["error"].get("message", "DevTools error"))
                return m.get("result", {})

    def ev(self, expr):
        r = self.call("Runtime.evaluate", expression=expr, returnByValue=True, awaitPromise=True)
        return (r.get("result") or {}).get("value")

    def wait(self, expr, seconds=60, what="Studio"):
        end = time.time() + seconds
        while time.time() < end:
            if self.ev(expr):
                return True
            time.sleep(0.5)
        raise RuntimeError(f"{what} did not answer in time")

    def files(self, selector, index, paths):
        doc = self.call("DOM.getDocument", depth=-1, pierce=True)
        ids = self.call("DOM.querySelectorAll", nodeId=doc["root"]["nodeId"], selector=selector)["nodeIds"]
        if len(ids) <= index:
            raise RuntimeError("Studio's file box is not there")
        self.call("DOM.setFileInputFiles", nodeId=ids[index], files=[str(p) for p in paths])

    def put(self, selector, text):
        """Replace a Studio text box's words, typed as a person would (insertText keeps Studio's own events)."""
        self.ev(
            f"(()=>{{const b=document.querySelector({json.dumps(selector)}); b.focus(); document.execCommand('selectAll',false,null); document.execCommand('delete',false,null)}})()"
        )
        self.call("Input.insertText", text=text)


def targets():
    with urllib.request.urlopen(f"http://127.0.0.1:{PORT}/json", timeout=3) as r:
        return json.loads(r.read())


def mado_ready(status):
    """Mado's DevTools port, starting Mado when it is not running."""
    try:
        targets()
        return
    except OSError:
        pass
    status.set("Opening Mado", 0.03, force=True)
    subprocess.Popen(["mado", STUDIO], start_new_session=True, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    for _ in range(60):
        time.sleep(0.5)
        try:
            targets()
            return
        except OSError:
            continue
    raise RuntimeError("Mado did not start")


def studio_tab():
    """A Studio tab of Eiga's own, so the owner's open tabs are left as they are."""
    with urllib.request.urlopen(f"http://127.0.0.1:{PORT}/json/version", timeout=3) as r:
        browser = json.loads(r.read())["webSocketDebuggerUrl"]
    tid = Page(browser).call("Target.createTarget", url=STUDIO).get("targetId")
    for _ in range(40):
        time.sleep(0.5)
        for t in targets():
            if t.get("id") == tid:
                return t
    raise RuntimeError("YouTube Studio did not open")


def click_text(p, words):
    return p.ev(
        f"(()=>{{const b=[...document.querySelectorAll('button,ytcp-button,tp-yt-paper-item')].find(e=>e.offsetParent&&e.innerText.trim()=={json.dumps(words)}); if(b){{b.click();return 1}} return 0}})()"
    )


def upload(film):
    film = Path(film)
    st = Status(film / "edit" / "youtube.status.json")
    job = read_json(film / "edit" / "youtube.json") or {}
    try:
        mado_ready(st)
        st.set("Opening YouTube Studio", 0.06, force=True)
        tab = studio_tab()
        p = Page(tab["webSocketDebuggerUrl"])
        p.call("Page.bringToFront")
        subprocess.run(["wmctrl", "-x", "-a", "browser.py"], capture_output=True)
        p.wait("document.readyState=='complete'", 40, "YouTube Studio")
        time.sleep(2)
        if "accounts.google.com" in (p.ev("location.href") or ""):
            raise RuntimeError("Sign in to YouTube in Mado first, then upload again.")
        if "/channel/" not in (p.ev("location.href") or ""):
            p.wait("location.href.includes('/channel/')", 30, "YouTube Studio")

        st.set("Choosing the film", 0.1, force=True)
        p.ev(
            "(()=>{const b=document.querySelector('#upload-icon, ytcp-button#create-icon, button[aria-label=Create]'); if(b) b.click()})()"
        )
        time.sleep(1.2)
        p.ev(
            "(()=>{const i=[...document.querySelectorAll('tp-yt-paper-item, #text-item-0')].find(e=>/Upload videos/.test(e.innerText||'')); if(i) i.click()})()"
        )
        p.wait("!!document.querySelector('input[type=file][name=Filedata]')", 30, "The upload box")
        p.files("input[type=file][name=Filedata]", 0, [job["video"]])
        p.wait("!!document.querySelector('#title-textarea #textbox')", 60, "The details page")
        time.sleep(2.5)

        st.set("Writing the title and description", 0.25, force=True)
        p.put("#title-textarea #textbox", job["title"][:100])
        p.put("#description-textarea #textbox", job.get("description", "")[:5000])
        if job.get("thumbnail") and Path(job["thumbnail"]).exists():
            st.set("Adding the thumbnail", 0.32, force=True)
            try:
                p.files("input[type=file]#file-loader", 0, [job["thumbnail"]])
                time.sleep(3)
            except RuntimeError as e:  # a channel that may not set thumbnails yet (unverified phone)
                st.set(note=f"Thumbnail not set: {e}", force=True)
        kids = "VIDEO_MADE_FOR_KIDS_MFK" if job.get("kids") else "VIDEO_MADE_FOR_KIDS_NOT_MFK"
        p.ev(f"(()=>{{const r=document.querySelector('tp-yt-paper-radio-button[name={kids}]'); if(r) r.click()}})()")
        p.ev(
            "(()=>{const b=document.querySelector('#toggle-button'); if(b && /Show more/i.test(b.innerText)) b.click()})()"
        )
        time.sleep(1.5)
        p.ev(
            "(()=>{const r=document.querySelector('tp-yt-paper-radio-button[name=VIDEO_HAS_ALTERED_CONTENT_NO]'); if(r) r.click()})()"
        )
        tags = ",".join(t.replace(",", " ") for t in job.get("tags") or [])[:480]
        if tags:
            p.ev(
                "(()=>{const t=document.querySelector('#tags-container input, ytcp-free-text-chip-bar input'); if(t){t.scrollIntoView(); t.focus()}})()"
            )
            p.call("Input.insertText", text=tags + ",")
        st.set("Setting who can watch", 0.45, force=True)
        for _ in range(3):
            p.ev("(()=>{const b=document.querySelector('#next-button'); if(b) b.click()})()")
            time.sleep(2)
        vis = job.get("visibility", "PRIVATE")
        if vis not in ("PRIVATE", "UNLISTED", "PUBLIC"):
            vis = "PRIVATE"
        p.wait(f"!!document.querySelector('tp-yt-paper-radio-button[name={vis}]')", 30, "The visibility page")
        p.ev(f"document.querySelector('tp-yt-paper-radio-button[name={vis}]').click()")
        time.sleep(1)
        link = p.ev("(document.querySelector('ytcp-video-info a, .video-url-fadeable a')||{}).href||''") or ""

        # wait for the file to reach YouTube, then save
        end = time.time() + 6 * 3600
        while time.time() < end:
            words = (
                p.ev(
                    "(document.querySelector('ytcp-video-upload-progress .progress-label, .progress-label')||{}).innerText||''"
                )
                or ""
            )
            done = p.ev(
                "(()=>{const b=document.querySelector('#done-button'); return !!b && b.getAttribute('aria-disabled')!='true' && !b.disabled})()"
            )
            pct = 0.0
            for w in words.replace("%", " % ").split():
                if w.isdigit():
                    pct = int(w) / 100
                    break
            st.set(words.strip() or "Uploading", 0.5 + 0.45 * pct, url=link)
            if done and ("Upload complete" in words or "Checks complete" in words or "Processing" in words or pct >= 1):
                break
            time.sleep(2)
        if p.ev(
            "[...document.querySelectorAll('tp-yt-paper-dialog')].some(d=>/Verify it/.test(d.innerText) && d.opened)"
        ):
            raise RuntimeError(
                "Google asks you to confirm it is you: type your password in Mado, then press Save there."
            )
        p.ev("document.querySelector('#done-button').click()")
        time.sleep(3)
        click_text(p, "Close")
        st.done(url=link)
    except Exception as e:
        st.fail(e)


if __name__ == "__main__":
    upload(sys.argv[1])
