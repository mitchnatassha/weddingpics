"""Builds the website, with small copies of the photos in the Dropbox folder.

GitHub runs this automatically (see .github/workflows/gallery.yml).
The app key and secret come from GitHub's settings. Never write them here.
"""
import base64
import hashlib
import json
import os
import shutil
import sys
import time
import urllib.error
import urllib.request
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

FOLDER = "https://www.dropbox.com/scl/fo/5ov9te4e9og92sfc6eez9/AAZtNriWM7P3TtRcP5JTUQY?rlkey=nk3b1lj7fhkkwhog18hf0o1f8&dl=0"
PHOTO_TYPES = (".jpg", ".jpeg", ".png", ".webp", ".gif", ".tif", ".tiff", ".bmp")

API = os.environ.get("DROPBOX_API", "https://api.dropboxapi.com/2/")
CONTENT = os.environ.get("DROPBOX_CONTENT", "https://content.dropboxapi.com/2/")
HERE = Path(__file__).resolve().parent
CACHE, SITE = HERE / "cache", HERE / "_site"


def call(url, headers, body=None):
    """POST to Dropbox, waiting and retrying if it is busy."""
    key, secret = os.environ["DROPBOX_APP_KEY"].strip(), os.environ["DROPBOX_APP_SECRET"].strip()
    login = base64.b64encode(f"{key}:{secret}".encode()).decode()
    for attempt in range(5):
        request = urllib.request.Request(
            url, data=body or b"", method="POST", headers={"Authorization": f"Basic {login}", **headers})
        try:
            with urllib.request.urlopen(request, timeout=60) as reply:
                return reply.read()
        except urllib.error.HTTPError as error:
            if (error.code == 429 or error.code >= 500) and attempt < 4:
                time.sleep(min(int(error.headers.get("Retry-After") or 2 ** attempt), 30))
                continue
            raise RuntimeError(f"Dropbox said {error.code}: {error.read().decode(errors='replace')[:300]}")
        except OSError:
            if attempt == 4:
                raise
            time.sleep(2 ** attempt)


def list_photos():
    def ask(route, args):
        return json.loads(call(API + route, {"Content-Type": "application/json"}, json.dumps(args).encode()))

    page = ask("files/list_folder", {"path": "", "shared_link": {"url": FOLDER}})
    entries = page["entries"]
    while page["has_more"]:
        page = ask("files/list_folder/continue", {"cursor": page["cursor"]})
        entries += page["entries"]
    photos = [e for e in entries if e[".tag"] == "file" and e["name"].lower().endswith(PHOTO_TYPES)]
    return sorted(photos, key=lambda e: e["server_modified"], reverse=True), len(entries)


def small_copy(photo):
    """Save a web-sized copy. The public file name hides the guest's name."""
    name = hashlib.sha256((photo["id"] + photo["rev"]).encode()).hexdigest()[:20] + ".jpg"
    if not (CACHE / name).exists():
        args = {"resource": {".tag": "link", "url": FOLDER, "path": "/" + photo["name"]},
                "format": "jpeg", "size": "w1024h768", "mode": "fitone_bestfit"}
        try:
            data = call(CONTENT + "files/get_thumbnail_v2",
                        {"Dropbox-API-Arg": json.dumps(args), "Content-Type": "application/octet-stream"})
        except (RuntimeError, OSError) as error:
            print(f"Skipped one photo: {error}")
            return None
        partial = CACHE / (name + ".part")
        partial.write_bytes(data)
        partial.rename(CACHE / name)
    return name


def main():
    if not os.environ.get("DROPBOX_APP_KEY") or not os.environ.get("DROPBOX_APP_SECRET"):
        sys.exit("Missing DROPBOX_APP_KEY or DROPBOX_APP_SECRET. Add both in GitHub: "
                 "Settings > Secrets and variables > Actions.")
    CACHE.mkdir(exist_ok=True)
    try:
        photos, total = list_photos()
    except (RuntimeError, OSError) as error:
        sys.exit(f"Could not read the Dropbox folder, so the website was left as it is. {error}")
    with ThreadPoolExecutor(6) as pool:
        names = [name for name in pool.map(small_copy, photos) if name]
    if photos and not names:
        sys.exit("Dropbox did not return any photos, so the website was left as it is.")

    shutil.rmtree(SITE, ignore_errors=True)
    (SITE / "photos").mkdir(parents=True)
    for file in ("index.html", "photo.jpg", "qr.png"):
        shutil.copy(HERE / file, SITE / file)
    for name in names:
        shutil.copy(CACHE / name, SITE / "photos" / name)
    (SITE / "gallery.json").write_text(json.dumps(names))
    for old in CACHE.iterdir():      # forget photos that were deleted from Dropbox
        if old.name not in names:
            old.unlink()
    print(f"{len(names)} photos in the gallery, from {total} items in the Dropbox folder.")


if __name__ == "__main__":
    main()
