import errno
import json
import os
import re
import shutil
import threading
import time
import uuid

# Uploads stop before the disk is completely full: on a server where the share
# lives on the system disk, running out of space breaks everything else.
RESERVE_BYTES = 1024 ** 3
_CHUNK = 1024 * 1024
_PART_PREFIX = ".upload-"
_PART_MAX_AGE = 24 * 3600
_MAX_NAME_BYTES = 200
MAX_PER_PAGE = 200
TRASH_DAYS = 30
_TRASH = ".trash"

# Windows lets simultaneous renames of one file all "succeed", so they take
# turns. Held only for the rename itself, never while data is being copied.
_rename_lock = threading.Lock()
_TRASH_ID = re.compile(r"[0-9a-f]{32}")

# not allowed in file names on Windows, so clients there couldn't save them
_BAD_CHARS = re.compile(r'[<>:"/\\|?*\x00-\x1f\x7f]')


class ShareError(Exception):
    def __init__(self, status, message):
        super().__init__(message)
        self.status = status
        self.message = message


# set by services/mirror.py when the main drive is offline
_other_root = None
_problem = None


def useRoot(path, problem=None):
    """Serve files from path instead of SHARE_DIR (None: SHARE_DIR again), or
    refuse everything because of a problem."""
    global _other_root, _problem
    _other_root, _problem = path, problem


def mainDir():
    return os.path.realpath(os.path.expanduser(os.getenv("SHARE_DIR", "").strip()))


def rootDir():
    if not isConfigured():
        raise ShareError(503, "File sharing isn't set up. Add SHARE_DIR to .env and restart the app.")
    if _problem:
        raise ShareError(503, _problem)
    root = _other_root or mainDir()
    # never create it: if a data drive isn't mounted, uploads would silently
    # fill the system disk instead
    if not os.path.isdir(root):
        raise ShareError(503, "The shared folder isn't available. Is its drive mounted?")
    return root


def isConfigured():
    return bool(os.getenv("SHARE_DIR", "").strip())


def _resolve(rel):
    """Absolute path for a share-relative one, refusing anything outside the share."""
    root = rootDir()
    parts = [p for p in (rel or "").split("/") if p]
    for p in parts:
        # dotfiles are never listed, so they aren't reachable by name either
        if p.startswith(".") or _BAD_CHARS.search(p):
            raise ShareError(404, "Not found.")
    path = os.path.realpath(os.path.join(root, *parts))
    # realpath follows symlinks, so a link pointing out of the share fails here
    if os.path.commonpath([root, path]) != root:
        raise ShareError(404, "Not found.")
    return path


def resolveFolder(rel):
    path = _resolve(rel)
    if not os.path.isdir(path):
        raise ShareError(404, "That folder doesn't exist.")
    return path


def _check_name(name):
    name = (name or "").strip().rstrip(". ")
    if not name or name.startswith(".") or _BAD_CHARS.search(name):
        raise ShareError(400, 'Names can\'t be empty, start with a dot, or contain < > : " / \\ | ? *')
    if len(name.encode("utf-8")) > _MAX_NAME_BYTES:
        raise ShareError(400, "That name is too long.")
    return name


def _natural(name):
    # "photo 2" before "photo 10"; split() alternates text and digits, so
    # every key compares str to str and int to int
    parts = re.split(r"([0-9]+)", name.casefold())
    return [int(p) if i % 2 else p for i, p in enumerate(parts)]


def _paginate(entries, page, per_page):
    per_page = min(max(per_page, 1), MAX_PER_PAGE)
    pages = max(1, -(-len(entries) // per_page))
    page = min(max(page, 1), pages)
    start = (page - 1) * per_page
    return {
        "entries": entries[start:start + per_page],
        "count": len(entries),
        "start": start,
        "page": page,
        "pages": pages,
    }


def listFolder(rel, page=1, per_page=50, sort="name", descending=False, add_dates=None):
    """add_dates(folder, entries) sets "taken" on each entry, for sort="taken"."""
    folder = resolveFolder(rel)
    entries = []
    try:
        with os.scandir(folder) as found:
            for e in found:
                if e.name.startswith(".") or _BAD_CHARS.search(e.name):
                    continue
                try:
                    if e.is_symlink():
                        _resolve("/".join(filter(None, [rel, e.name])))
                    st = e.stat()
                    is_dir = e.is_dir()
                except (OSError, ShareError):
                    continue  # broken link, or one that leaves the share
                entries.append({
                    "name": e.name,
                    "is_dir": is_dir,
                    "size": None if is_dir else st.st_size,
                    "modified": st.st_mtime,
                    "mtime_ns": st.st_mtime_ns,
                })
    except PermissionError:
        raise ShareError(403, "The server isn't allowed to read that folder.")

    # sorts are stable, so ties stay in name order and folders stay on top
    entries.sort(key=lambda e: _natural(e["name"]), reverse=descending and sort == "name")
    if sort in ("size", "modified"):
        entries.sort(key=lambda e: e[sort] or 0, reverse=descending)
    elif sort == "taken":
        add_dates(folder, entries)
        entries.sort(key=lambda e: e["taken"] or "", reverse=descending)
        # whichever way round, whatever has no date comes last
        entries.sort(key=lambda e: not e["taken"])
    entries.sort(key=lambda e: not e["is_dir"])

    return {
        **_paginate(entries, page, per_page),
        "free": max(0, shutil.disk_usage(folder).free - RESERVE_BYTES),
    }


def resolveFile(rel):
    path = _resolve(rel)
    if not os.path.isfile(path):
        raise ShareError(404, "That file doesn't exist.")
    return path


def makeFolder(rel, name):
    name = _check_name(name)
    try:
        os.mkdir(os.path.join(resolveFolder(rel), name))
    except FileExistsError:
        raise ShareError(409, "Something with that name already exists.")
    except PermissionError:
        raise ShareError(403, "The server isn't allowed to write to that folder.")
    return name


def _source(rel):
    """(absolute path, name) of an item about to be moved, renamed or trashed."""
    parent, _, name = (rel or "").strip("/").rpartition("/")
    if not name:
        raise ShareError(400, "The shared folder itself can't be changed.")
    _resolve(rel)
    # not _resolve()'s result: that follows links, and would move the target
    src = os.path.join(resolveFolder(parent), name)
    if not os.path.lexists(src):
        raise ShareError(404, "That item doesn't exist any more.")
    if os.path.islink(src):
        raise ShareError(400, "Shortcuts can't be changed.")
    return src, name


def _relocate(src, dest):
    """Rename src to dest, refusing to replace anything that's already there."""
    with _rename_lock:
        _relocate_locked(src, dest)


def _relocate_locked(src, dest):
    is_dir = os.path.isdir(src)
    claimed = False
    try:
        # rename silently replaces an existing file on Linux, so claim the
        # name with an empty placeholder first. Windows can't rename over a
        # folder, but there rename refuses to replace things anyway.
        if os.name != "nt":
            if is_dir:
                os.mkdir(dest)
            else:
                open(dest, "xb").close()
            claimed = True
        os.rename(src, dest)
        claimed = False
    except FileExistsError:
        raise ShareError(409, f'"{os.path.basename(dest)}" already exists in that folder.')
    except FileNotFoundError:
        raise ShareError(404, "That item doesn't exist any more.")
    except PermissionError:
        raise ShareError(403, "The server couldn't move that. It may be in use or read-only.")
    except OSError as e:
        if e.errno == errno.EXDEV:
            raise ShareError(400, "That's on a different drive, so it can't be moved there.")
        raise
    finally:
        if claimed:
            (os.rmdir if is_dir else os.remove)(dest)


def moveItem(rel, dest_rel):
    """Move a file or folder into another folder. Never replaces anything."""
    src, name = _source(rel)
    dest_folder = resolveFolder(dest_rel)
    if dest_folder == os.path.dirname(src):
        raise ShareError(409, f'"{name}" is already in that folder.')
    if os.path.commonpath([src, dest_folder]) == src:
        raise ShareError(400, "A folder can't be moved into itself.")
    _relocate(src, os.path.join(dest_folder, name))


def renameItem(rel, new_name):
    src, name = _source(rel)
    new_name = _check_name(new_name)
    if new_name != name:
        _relocate(src, os.path.join(os.path.dirname(src), new_name))
    return new_name


# ---------- trash ----------
#
# Each deleted item gets its own folder, so equal names never clash:
#   <share>/.trash/<id>/item       the file or folder itself
#   <share>/.trash/<id>/info.json  where it came from and when it was deleted

def _trash_dir(create=False):
    path = os.path.join(rootDir(), _TRASH)
    if create:
        os.makedirs(path, mode=0o700, exist_ok=True)
    return path


def _read_info(trash_id):
    try:
        with open(os.path.join(_trash_dir(), trash_id, "info.json"), encoding="utf-8") as f:
            info = json.load(f)
        return {"path": str(info["path"]), "deleted": float(info["deleted"])}
    except (OSError, ValueError, KeyError, TypeError):
        return None


def _list_trash_dir():
    try:
        return os.listdir(_trash_dir())
    except FileNotFoundError:
        return []


def _trash_ids():
    return [n for n in _list_trash_dir() if _TRASH_ID.fullmatch(n)]


def _purge_trash():
    """Permanently delete items that have been in the trash for TRASH_DAYS."""
    trash = _trash_dir()
    # includes any that a restart interrupted last time
    doomed = [os.path.join(trash, n) for n in _list_trash_dir() if n.startswith("purge-")]
    for trash_id in _trash_ids():
        # with no readable date there's no telling its age, so leave it alone
        info = _read_info(trash_id)
        if info and time.time() - info["deleted"] > TRASH_DAYS * 86400:
            # renamed first, so nobody can restore something half deleted
            path = os.path.join(trash, f"purge-{trash_id}")
            try:
                os.rename(os.path.join(trash, trash_id), path)
                doomed.append(path)
            except OSError:
                pass
    if doomed:
        # a big folder can take a while; don't keep the browser waiting
        threading.Thread(target=lambda: [shutil.rmtree(p, ignore_errors=True) for p in doomed],
                         daemon=True).start()


def trashItem(rel):
    src, name = _source(rel)
    trash_id = uuid.uuid4().hex
    try:
        box = os.path.join(_trash_dir(create=True), trash_id)
        os.mkdir(box)
    except PermissionError:
        raise ShareError(403, "The server isn't allowed to write to the shared folder.")
    try:
        # written before the move, so an item in the trash always has its details
        with open(os.path.join(box, "info.json"), "w", encoding="utf-8") as f:
            json.dump({"path": "/".join(p for p in rel.split("/") if p), "deleted": time.time()}, f)
        _relocate(src, os.path.join(box, "item"))
    except ShareError:
        shutil.rmtree(box, ignore_errors=True)  # only holds info.json
        raise
    _purge_trash()
    return trash_id


def listTrash(page=1, per_page=50):
    _purge_trash()
    entries = []
    for trash_id in _trash_ids():
        info = _read_info(trash_id)
        item = os.path.join(_trash_dir(), trash_id, "item")
        if not info or not os.path.lexists(item):
            continue
        folder, _, name = info["path"].rpartition("/")
        is_dir = os.path.isdir(item)
        entries.append({
            "id": trash_id,
            "name": name,
            "folder": folder,
            "is_dir": is_dir,
            "size": None if is_dir else os.path.getsize(item),
            "deleted": info["deleted"],
        })
    entries.sort(key=lambda e: e["deleted"], reverse=True)
    return {**_paginate(entries, page, per_page), "days": TRASH_DAYS}


def restoreItem(trash_id):
    """Put an item back where it came from. Returns its share-relative path."""
    info = _read_info(trash_id) if _TRASH_ID.fullmatch(trash_id or "") else None
    if not info:
        raise ShareError(404, "That item isn't in the trash any more.")
    box = os.path.join(_trash_dir(), trash_id)
    folder, _, name = info["path"].rpartition("/")
    # its folder may have been deleted or renamed since
    target = _resolve(folder)
    try:
        os.makedirs(target, exist_ok=True)
    except FileExistsError:
        raise ShareError(409, f'"{folder}" is now a file, so there\'s no folder to restore to.')
    except PermissionError:
        raise ShareError(403, "The server isn't allowed to write to that folder.")

    n = 0
    while True:
        candidate = _numbered(name, n)
        try:
            _relocate(os.path.join(box, "item"), os.path.join(target, candidate))
            break
        except ShareError as e:
            if e.status != 409:
                raise
            n += 1
    shutil.rmtree(box, ignore_errors=True)
    return "/".join(filter(None, [folder, candidate]))


def _numbered(name, n):
    stem, ext = os.path.splitext(name)
    return f"{stem} ({n}){ext}" if n else name


def _claim_name(folder, name):
    # "x" fails if the name is taken, so two people uploading photo.jpg at the
    # same moment end up with photo.jpg and photo (1).jpg
    n = 0
    while True:
        candidate = _numbered(name, n)
        path = os.path.join(folder, candidate)
        try:
            open(path, "xb").close()
            return candidate, path
        except FileExistsError:
            n += 1


def _remove_stale_parts(folder):
    # left behind if the server lost power or was killed mid-upload
    for name in os.listdir(folder):
        if not name.startswith(_PART_PREFIX):
            continue
        path = os.path.join(folder, name)
        try:
            if time.time() - os.path.getmtime(path) > _PART_MAX_AGE:
                os.remove(path)
        except OSError:
            pass


def saveUpload(rel, name, stream, length, on_received):
    """Stream a request body into the share. Returns the name it was saved as.
    on_received(path) is called with the complete file, before anyone can see it."""
    name = _check_name(name)
    folder = resolveFolder(rel)
    if length is None:
        raise ShareError(411, "Upload size missing.")
    if length > shutil.disk_usage(folder).free - RESERVE_BYTES:
        raise ShareError(507, "Not enough free space on the server.")

    part = os.path.join(folder, f"{_PART_PREFIX}{uuid.uuid4().hex}")
    try:
        _remove_stale_parts(folder)
        received = 0
        # written under a hidden name first so nobody downloads half a file
        with open(part, "xb") as out:
            while chunk := stream.read(_CHUNK):
                out.write(chunk)
                received += len(chunk)
        if received != length:
            raise ShareError(400, "The upload was interrupted.")
        on_received(part)
        with _rename_lock:
            saved, path = _claim_name(folder, name)
            try:
                os.replace(part, path)
            except OSError:
                os.remove(path)
                raise
        return saved
    except FileNotFoundError:
        raise ShareError(409, "That folder was moved or removed during the upload.")
    except PermissionError:
        raise ShareError(403, "The server isn't allowed to write to that folder.")
    finally:
        if os.path.exists(part):
            os.remove(part)
