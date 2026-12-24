"""Read-only photo sources and authenticated, server-persistent slideshow settings."""
import hashlib
import hmac
import ipaddress
import json
import logging
import os
import random
import re
import time
from contextlib import contextmanager
from pathlib import Path
from threading import RLock

from fastapi import APIRouter, Header, HTTPException
from fastapi.responses import Response
from pydantic import BaseModel, Field

router = APIRouter()
log = logging.getLogger(__name__)
ROOT = Path(os.getenv("SLIDESHOW_ROOT", "/photo-drives"))
STATE = Path(os.getenv("SLIDESHOW_STATE", "/state/slideshow.json"))
TOKEN = os.getenv("SLIDESHOW_ADMIN_TOKEN", "")
ALLOWED_SMB = {s.strip() for s in os.getenv("SLIDESHOW_SMB_HOSTS", "").split(",") if s.strip()}
TYPES = {".jpg": "image/jpeg", ".jpeg": "image/jpeg", ".png": "image/png",
         ".webp": "image/webp", ".gif": "image/gif", ".bmp": "image/bmp"}
MAX_PHOTOS = 2000
MAX_ENTRIES = 25000
MAX_DEPTH = 20
MAX_BYTES = 32 * 1024 * 1024
LOCK = RLock()
cache = {"config": None, "photos": {}, "expires": 0}
ID_KEY = os.urandom(32)


class Source(BaseModel):
    kind: str = "mounted"
    folder: str = Field(default="", max_length=1024)
    host: str = Field(default="", max_length=64)
    share: str = Field(default="", max_length=128)
    username: str = Field(default="", max_length=256)
    password: str = Field(default="", max_length=1024)
    interval_seconds: int = Field(default=10, ge=3, le=120)
    enabled: bool = True


def admin(authorization):
    if not TOKEN:
        raise HTTPException(503, "Set SLIDESHOW_ADMIN_TOKEN on the server first.")
    if not hmac.compare_digest((authorization or "").encode(), ("Bearer " + TOKEN).encode()):
        raise HTTPException(401, "Invalid settings access token.")


def parts(folder):
    if "\\" in folder or "\x00" in folder or folder.startswith("/") or ":" in folder:
        raise HTTPException(400, "Use a relative folder path.")
    items = folder.split("/") if folder else []
    if any(p in ("", ".", "..") for p in items):
        raise HTTPException(400, "Invalid relative folder path.")
    return items


def local_path(rel):
    segments = parts(rel)
    root = ROOT.resolve()
    path = root.joinpath(*segments)
    # Reject every symlink, not just a final symlink.
    current = root
    for segment in segments:
        current = current / segment
        if current.is_symlink():
            raise HTTPException(400, "Symbolic links are not supported.")
    if not path.resolve().is_relative_to(root):
        raise HTTPException(400, "Folder is outside the configured drive.")
    return path


def validate(source):
    parts(source.folder)
    if source.kind == "smb":
        try:
            host = str(ipaddress.IPv4Address(source.host))
        except ValueError:
            raise HTTPException(400, "Enter an approved NAS IPv4 address.")
        if host not in ALLOWED_SMB:
            raise HTTPException(400, "NAS address must be allowed in server settings.")
        if not re.fullmatch(r"[\w .-]{1,128}", source.share) or source.share in (".", ".."):
            raise HTTPException(400, "Enter a normal SMB share name.")
    elif source.kind != "mounted":
        raise HTTPException(400, "Unsupported drive type.")
    return source


@contextmanager
def smb(source):
    import smbclient
    connection_cache = {}
    try:
        smbclient.register_session(source.host, username=source.username or None,
                                   password=source.password or None, connection_timeout=5,
                                   connection_cache=connection_cache, require_signing=True)
        yield smbclient, dict(connection_cache=connection_cache, username=source.username or None,
                              password=source.password or None, connection_timeout=5)
    finally:
        smbclient.reset_connection_cache(fail_on_error=False, connection_cache=connection_cache)


def smb_path(source, rel=""):
    return "\\\\" + source.host + "\\" + source.share + "".join("\\" + p for p in parts(source.folder) + parts(rel))


def scan(source):
    validate(source)
    found = []
    seen = 0
    pending = [("", 0)]
    def add(name, relative, directory, depth):
        if directory and depth < MAX_DEPTH:
            pending.append((relative, depth + 1))
        elif not directory and Path(name).suffix.lower() in TYPES:
            found.append(relative)

    if source.kind == "mounted":
        base = local_path(source.folder)
        if not base.is_dir():
            raise OSError("Photo folder unavailable")
        while pending and seen < MAX_ENTRIES and len(found) < MAX_PHOTOS:
            rel, depth = pending.pop()
            here = local_path("/".join(filter(None, (source.folder, rel))))
            for entry in here.iterdir():
                if seen >= MAX_ENTRIES or len(found) >= MAX_PHOTOS:
                    break
                seen += 1
                if entry.is_symlink():
                    continue
                try:
                    if len(parts(entry.name)) != 1:
                        continue
                except HTTPException:
                    continue
                if entry.is_dir() or entry.is_file():
                    add(entry.name, "/".join(filter(None, (rel, entry.name))), entry.is_dir(), depth)
    else:
        with smb(source) as (client, kwargs):
            while pending and seen < MAX_ENTRIES and len(found) < MAX_PHOTOS:
                rel, depth = pending.pop()
                for entry in client.scandir(smb_path(source, rel), **kwargs):
                    if seen >= MAX_ENTRIES or len(found) >= MAX_PHOTOS:
                        break
                    seen += 1
                    if entry.is_symlink():
                        continue
                    # A returned filename must itself be a single valid segment.
                    try:
                        if len(parts(entry.name)) != 1:
                            continue
                    except HTTPException:
                        continue
                    if entry.is_dir(follow_symlinks=False) or entry.is_file(follow_symlinks=False):
                        add(entry.name, "/".join(filter(None, (rel, entry.name))),
                            entry.is_dir(follow_symlinks=False), depth)
    return found


def read_settings():
    try:
        return validate(Source.model_validate_json(STATE.read_text(encoding="utf-8")))
    except FileNotFoundError:
        return None
    except Exception:
        log.warning("Slideshow settings unavailable")
        return None


def write_settings(source):
    STATE.parent.mkdir(parents=True, exist_ok=True)
    temporary = STATE.with_suffix(".tmp")
    fd = os.open(temporary, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    with os.fdopen(fd, "w", encoding="utf-8") as stream:
        stream.write(source.model_dump_json())
    os.chmod(temporary, 0o600)
    os.replace(temporary, STATE)
    cache.update(config=None, photos={}, expires=0)


def manifest(source):
    now = time.monotonic()
    # Settings changes invalidate the manifest. Paths and credentials never go to the TV.
    with LOCK:
        if cache["config"] != source or now >= cache["expires"]:
            entries = scan(source)
            photos = {hmac.new(ID_KEY, (source.model_dump_json() + "\0" + p).encode(), hashlib.sha256).hexdigest(): p
                      for p in entries}
            cache.update(config=source, photos=photos, expires=now + 60)
        return dict(cache["photos"])


@router.get("/api/slideshow")
def slideshow_list():
    source = read_settings()
    if not source or not source.enabled:
        return {"enabled": False, "interval_seconds": 10, "photos": []}
    try:
        photos = list(manifest(source))
        random.shuffle(photos)
        return {"enabled": True, "interval_seconds": source.interval_seconds,
                "photos": ["/api/slideshow/photo/" + p for p in photos]}
    except Exception:
        log.warning("Photo source unavailable")
        return {"enabled": True, "interval_seconds": source.interval_seconds, "photos": []}


@router.get("/api/slideshow/photo/{photo_id}")
def slideshow_photo(photo_id: str):
    source = read_settings()
    if not source or not source.enabled or not re.fullmatch(r"[a-f0-9]{64}", photo_id):
        raise HTTPException(404, "Photo not found")
    try:
        rel = manifest(source).get(photo_id)
        if not rel:
            raise HTTPException(404, "Photo not found")
        if source.kind == "mounted":
            path = local_path("/".join(filter(None, (source.folder, rel))))
            if not path.is_file():
                raise HTTPException(404, "Photo not found")
            with path.open("rb") as stream:
                data = stream.read(MAX_BYTES + 1)
        else:
            with smb(source) as (client, kwargs):
                with client.open_file(smb_path(source, rel), mode="rb", **kwargs) as stream:
                    data = stream.read(MAX_BYTES + 1)
        if len(data) > MAX_BYTES:
            raise HTTPException(413, "Photo too large")
        # Return only recognized image content, not HTML renamed with a photo suffix.
        from io import BytesIO
        from PIL import Image, ImageOps
        with Image.open(BytesIO(data)) as image:
            if image.format not in ("JPEG", "PNG", "WEBP", "GIF", "BMP"):
                raise ValueError("Unsupported image")
            if image.width * image.height > 40_000_000:
                raise ValueError("Image dimensions exceed limit")
            image = ImageOps.exif_transpose(image)
            image.thumbnail((1920, 1080))
            output = BytesIO()
            image.convert("RGB").save(output, "JPEG", quality=86)
        return Response(output.getvalue(), media_type="image/jpeg",
                        headers={"Cache-Control": "private, no-store", "X-Content-Type-Options": "nosniff"})
    except HTTPException:
        raise
    except Exception:
        raise HTTPException(404, "Photo unavailable")


@router.get("/api/settings/slideshow")
def get_settings(authorization: str = Header(default="")):
    admin(authorization)
    source = read_settings()
    result = (source or Source(enabled=False)).model_dump(exclude={"password"})
    result["password_saved"] = bool(source and source.password)
    return {"source": result, "allowed_smb_hosts": sorted(ALLOWED_SMB)}


@router.get("/api/settings/folders")
def folders(folder: str = "", authorization: str = Header(default="")):
    admin(authorization)
    path = local_path(folder)
    try:
        names = sorted(p.name for p in path.iterdir() if not p.is_symlink() and p.is_dir())
        return {"folder": folder, "folders": names[:1000]}
    except OSError:
        raise HTTPException(404, "Drive folder unavailable")


def resolve_credentials(source):
    old = read_settings()
    if (source.kind == "smb" and not source.password and old and old.kind == "smb"
        and (source.host, source.share, source.username) == (old.host, old.share, old.username)):
        source.password = old.password
    return source


@router.post("/api/settings/slideshow")
def save_settings(source: Source, authorization: str = Header(default="")):
    admin(authorization)
    with LOCK:
        source = validate(resolve_credentials(source))
        if source.enabled:
            try:
                count = len(scan(source))
            except Exception:
                raise HTTPException(400, "Could not read the selected drive/folder. Check the connection and credentials.")
            if not count:
                raise HTTPException(400, "No supported photos found in this folder.")
        else:
            count = 0
        write_settings(source)
        return {"saved": True, "photo_count": count}
