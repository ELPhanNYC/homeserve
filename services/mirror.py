import calendar
import errno
import functools
import json
import os
import re
import shutil
import signal
import subprocess
import threading
import time
import uuid
import services.file_share as share

# Copies the shared folder to a second drive with rsync, shortly after each
# change and once an hour for anything changed outside HomeServe:
#   <mirror>/current/           the shared files as of the last sync
#   <mirror>/deleted/<time>/    files that sync replaced or removed (UTC)
#   <mirror>/.homeserve-mirror  which share this is a mirror of, and its state
#
# If the main drive goes offline, HomeServe switches to current/. From then on
# the mirror has the newest files, so when the main drive returns, changes are
# copied from the mirror to it. HomeServe only moves back when somebody asks.
#
# The danger in all of this is copying in the wrong direction or from a drive
# that isn't mounted: an empty share would empty the mirror. _check() runs
# before every sync to rule that out.
SETTLE_SECS = 60  # lets a batch of uploads go in one sync
FULL_SECS = 3600
RETRY_SECS = 300
KEEP_DAYS = 30
CHECK_SECS = 10
FAILED_CHECKS = 3  # in a row before switching: a USB drive can drop out briefly
_ANSWER_SECS = 60  # a sleeping or very busy drive needs a while
_FINISH_SECS = 60  # how long switching back waits for running uploads

_SYS = "/sys"
_STATE_FILE = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))),
                           "data", "mirror-state.json")
_MARKER = ".homeserve-mirror"
_SHARE_ID = ".homeserve-id"  # in the share, and so in current/ as well
_PROBE = ".homeserve-check"
_MAIN_OLD = ".homeserve-deleted"  # like deleted/, for syncs back to the main drive
_STAMP = "%Y-%m-%d_%H%M%S"
_STAMP_RE = re.compile(r"\d{4}-\d\d-\d\d_\d{6}")
# the trash stays out: what's in it is among the old versions already
_EXCLUDE = ("/.trash/", ".upload-*", "/lost+found/", f"/{_PROBE}", f"/{_MAIN_OLD}/")
_VANISHED = 24  # rsync's exit code when a file was removed while it ran

_changed = threading.Event()
_deep_check = threading.Event()
_want_back = threading.Event()
_lock = threading.RLock()
_status = {"running": False, "last_success": None, "error": None,
           "on_mirror": False, "main_back": False}
_sync_lock = threading.Lock()
_rsync_process = None
_writers = 0
_paused = False
_ask_lock = threading.Lock()
_hung_check = None


class MirrorError(Exception):
    pass


def _set(**values):
    with _lock:
        _status.update(values)


def _configured():
    return bool(os.getenv("SHARE_MIRROR_DIR", "").strip() and share.isConfigured())


@functools.lru_cache(maxsize=1)
def _resolve(main, mirror):
    # remembered, because looking a path up can hang once its drive is failing
    return share.mainDir(), os.path.realpath(os.path.expanduser(mirror.strip()))


def _paths():
    return _resolve(os.getenv("SHARE_DIR", ""), os.getenv("SHARE_MIRROR_DIR", ""))


def _write(path, text):
    # swapped in whole, so losing power can't leave half a file
    part = f"{path}.new"
    with open(part, "w", encoding="utf-8") as f:
        f.write(text)
        f.flush()
        os.fsync(f.fileno())
    os.replace(part, path)


def _read_id(root):
    try:
        with open(os.path.join(root, _SHARE_ID), encoding="utf-8") as f:
            return f.read().strip()
    except FileNotFoundError:
        return None


def _read_marker(mirror):
    try:
        with open(os.path.join(mirror, _MARKER), encoding="utf-8") as f:
            marker = json.load(f)
        # active: HomeServe is running from this mirror
        return {"share": str(marker["share"]), "last_success": marker["last_success"],
                "last_stamp": marker["last_stamp"], "active": bool(marker["active"]),
                "back_success": marker["back_success"]}
    except FileNotFoundError:
        return None
    except (ValueError, KeyError, TypeError):
        raise MirrorError(f"{_MARKER} on the mirror drive is damaged.")


def _update_marker(mirror, **values):
    marker = {**_read_marker(mirror), **values}
    _write(os.path.join(mirror, _MARKER), json.dumps(marker))


# ---------- is each drive there? ----------

def _check_mirror(main, mirror):
    if os.name == "nt" or not shutil.which("rsync"):
        raise MirrorError("rsync isn't installed on the server.")
    if os.path.commonpath([main, mirror]) in (main, mirror):
        raise MirrorError("SHARE_DIR and SHARE_MIRROR_DIR can't be inside each other.")
    if not os.path.isdir(mirror):
        raise MirrorError("The mirror folder isn't there. Is its drive plugged in and mounted?")
    if os.stat(mirror).st_dev == os.stat("/").st_dev:
        raise MirrorError("The mirror folder is on the system disk. Is the mirror drive mounted?")


def _probe(folder):
    """Write to the drive itself. Reading could be answered from memory, even
    after the drive is gone."""
    path = os.path.join(folder, _PROBE)
    try:
        with open(path, "w") as f:
            f.write("ok")
            f.flush()
            os.fsync(f.fileno())
        os.remove(path)
    except OSError as e:
        # full or not writable for us, but working
        if e.errno not in (errno.ENOSPC, errno.EDQUOT, errno.EACCES, errno.EPERM):
            raise


def _main_state(main, share_id, deep):
    """What's at SHARE_DIR: 'ok', 'gone', 'new' (an empty folder on a drive of
    its own) or 'other' (a different share, which is a mistake in .env)."""
    try:
        st = os.stat(main)
        if not os.path.isdir(main):
            return "gone"
        found = _read_id(main)
        if found is None:
            on_system_disk = st.st_dev == os.stat("/").st_dev
            empty = not any(n != "lost+found" for n in os.listdir(main))
            if on_system_disk:
                return "gone"  # just the folder the drive gets mounted on
            return "new" if empty else "other"
        if found != share_id:
            return "other"
        # an unplugged drive can stay mounted and keep answering from memory.
        # (major 0 isn't a real drive, but a network share or the like)
        if os.major(st.st_dev) and not os.path.exists(
                f"{_SYS}/dev/block/{os.major(st.st_dev)}:{os.minor(st.st_dev)}"):
            return "gone"
        # Linux makes a failing drive read-only
        if os.statvfs(main).f_flag & os.ST_RDONLY:
            return "gone"
        if deep:
            _probe(main)
        return "ok"
    except PermissionError:
        return "other"
    except OSError:
        return "gone"


def _ask_main(main, share_id, deep):
    """_main_state(), giving up on a drive that never answers."""
    global _hung_check
    with _ask_lock:  # both background threads ask, and must not see each other's check as hung
        if _hung_check and _hung_check.is_alive():
            return "gone"
        answer = []
        _hung_check = threading.Thread(target=lambda: answer.append(_main_state(main, share_id, deep)), daemon=True)
        _hung_check.start()
        _hung_check.join(_ANSWER_SECS)
        return answer[0] if answer else "gone"


# ---------- syncing ----------

def _old_versions(folder):
    try:
        return [os.path.join(folder, n) for n in sorted(os.listdir(folder)) if _STAMP_RE.fullmatch(n)]
    except FileNotFoundError:
        return []


def _purge(folder):
    for path in _old_versions(folder):
        made = calendar.timegm(time.strptime(os.path.basename(path), _STAMP))
        if time.time() - made > KEEP_DAYS * 86400:
            shutil.rmtree(path, ignore_errors=True)


def _rsync(source, target, backup, lock_fd, on_mirror):
    global _rsync_process
    command = [
        "nice", "-n", "10", "rsync", "-aH",
        # before, so a moved folder doesn't need room for two copies of itself
        "--delete-before", "--backup", f"--backup-dir={backup}",
        *(f"--exclude={pattern}" for pattern in _EXCLUDE),
        source + "/", target + "/",
    ]
    with _lock:
        if _status["on_mirror"] != on_mirror:
            raise MirrorError("The sync was stopped.")
        # it inherits the lock: if the app restarts while rsync carries on, a
        # second one must not start
        process = subprocess.Popen(command, stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
                                   stderr=subprocess.PIPE, text=True, errors="replace",
                                   env={**os.environ, "LC_ALL": "C"}, pass_fds=(lock_fd,),
                                   start_new_session=True)
        _rsync_process = process
    try:
        errors = process.communicate()[1].strip()
        return errors, process.returncode
    finally:
        _rsync_process = None


def _stop_rsync():
    process = _rsync_process
    if not process:
        return
    for sig in (signal.SIGTERM, signal.SIGKILL):  # the first lets it clean up
        try:
            os.killpg(process.pid, sig)
        except ProcessLookupError:
            return
        if _sync_lock.acquire(timeout=5):
            _sync_lock.release()
            return


def _copy(source, target, old_folder, lock_fd, on_mirror):
    """Make target match source. Returns (start time, name of its old versions)."""
    _purge(old_folder)
    while True:
        started = time.time()
        stamp = time.strftime(_STAMP, time.gmtime())
        errors, code = _rsync(source, target, os.path.join(old_folder, stamp), lock_fd, on_mirror)
        old = _old_versions(old_folder)
        if code and "No space left on device" in errors:
            # current files matter more than old versions of them
            if not old:
                raise MirrorError("The drive being copied to is full.")
            shutil.rmtree(old[0], ignore_errors=True)
            if os.path.exists(old[0]):
                raise MirrorError("The drive being copied to is full, and old versions couldn't be removed.")
            continue
        if code < 0 or code == 20:  # 20: told to stop
            raise MirrorError("The sync was stopped.")
        if code not in (0, _VANISHED):
            raise MirrorError("Some files couldn't be copied. "
                              + (errors.splitlines()[0] if errors else f"rsync stopped with code {code}."))
        os.sync()  # on the drive itself, not just in memory
        # when it started: anything newer may not be included
        return started, stamp


def _pair(main, mirror):
    """First use of a mirror folder: record which share it belongs to."""
    # never take over a folder that holds something else
    if any(n not in ("lost+found", f"{_MARKER}.new") for n in os.listdir(mirror)):
        raise MirrorError("The mirror folder isn't empty. Give the mirror a folder of its own.")
    share_id = _read_id(main)
    if not share_id:
        share_id = uuid.uuid4().hex
        _write(os.path.join(main, _SHARE_ID), share_id)
    marker = {"share": share_id, "last_success": None, "last_stamp": "", "active": False, "back_success": None}
    _write(os.path.join(mirror, _MARKER), json.dumps(marker))
    return marker


def _check():
    """(main, mirror, marker), or MirrorError if syncing could do damage."""
    main, mirror = _paths()
    _check_mirror(main, mirror)
    marker = _read_marker(mirror)
    on_mirror = _status["on_mirror"]
    if marker is None:
        if on_mirror:
            raise MirrorError("The mirror drive in use has lost its files. Is it the right drive?")
        if not os.path.isdir(main):
            raise MirrorError("The shared folder isn't available. Is its drive mounted?")
        marker = _pair(main, mirror)
    if marker["active"] != on_mirror:
        raise MirrorError("The mirror has newer files than the main drive. Restart HomeServe to use them.")

    state = _ask_main(main, marker["share"], deep=True)
    if state == "other":
        raise MirrorError("The mirror belongs to a different shared folder, so nothing was copied. "
                          "Is the drive with the shared files mounted?")
    if state == "gone" or (state == "new" and not on_mirror):
        _deep_check.set()
        raise MirrorError("The main drive is offline.")
    if os.stat(main).st_dev == os.stat(mirror).st_dev:
        raise MirrorError("The mirror folder is on the same drive as the shared folder.")
    if state == "new":
        # a replacement for the main drive
        _write(os.path.join(main, _SHARE_ID), marker["share"])
    return main, mirror, marker


def syncNow():
    """One complete sync in whichever direction is right. Raises MirrorError if
    the two drives don't match afterwards."""
    main, mirror, _ = _check()
    on_mirror = _status["on_mirror"]
    current = os.path.join(mirror, "current")
    import fcntl  # doesn't exist on Windows, which _check() has ruled out
    with _sync_lock, open(os.path.join(mirror, ".lock"), "w") as lock:
        try:
            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            raise MirrorError("An earlier sync is still running.")
        old = os.path.join(mirror, "deleted")
        main_old = os.path.join(main, _MAIN_OLD)
        os.makedirs(current, exist_ok=True)
        os.makedirs(old, exist_ok=True)
        if on_mirror:
            os.makedirs(main_old, mode=0o700, exist_ok=True)
            started, _ = _copy(current, main, main_old, lock.fileno(), True)
            _update_marker(mirror, back_success=started)
        else:
            _purge(main_old)
            started, stamp = _copy(main, current, old, lock.fileno(), False)
            with _lock:
                if _status["on_mirror"]:
                    raise MirrorError("The sync was stopped.")
                _update_marker(mirror, last_success=started, last_stamp=stamp)
    return started


# ---------- switching drives ----------

def _undo_partial_sync(mirror, last_stamp):
    """A sync that was cut off may have cleared files away without having copied
    them to their new place yet. Bring back whatever is missing."""
    for folder in _old_versions(os.path.join(mirror, "deleted")):
        if os.path.basename(folder) <= last_stamp:
            continue
        for parent, _, names in os.walk(folder):
            target = os.path.join(mirror, "current", os.path.relpath(parent, folder))
            for name in names:
                try:
                    os.makedirs(target, exist_ok=True)
                    # fails if there's a newer one, which is what we want
                    os.link(os.path.join(parent, name), os.path.join(target, name), follow_symlinks=False)
                except (FileExistsError, NotADirectoryError):
                    pass


def _switch_to_mirror(logger):
    main, mirror = _paths()
    _check_mirror(main, mirror)
    marker = _read_marker(mirror)
    current = os.path.join(mirror, "current")
    if not marker or marker["last_success"] is None or _read_id(current) != marker["share"]:
        raise MirrorError("There's no complete copy on the mirror to switch to.")
    _probe(mirror)
    with _lock:
        _set(on_mirror=True, main_back=False)
        try:
            _update_marker(mirror, active=True, back_success=None)
        except OSError:
            _set(on_mirror=False)
            raise
    _stop_rsync()
    _undo_partial_sync(mirror, marker["last_stamp"])
    try:
        # a second note, for a restart where the mirror drive is the missing one:
        # the outdated main drive must not be used then
        os.makedirs(os.path.dirname(_STATE_FILE), mode=0o700, exist_ok=True)
        _write(_STATE_FILE, json.dumps({"main": main, "mirror": mirror}))
    except OSError as e:
        logger.error("mirror: couldn't save that the mirror is in use: %s", e)
    share.useRoot(current)
    _set(last_success=None, error=None)
    logger.error("mirror: the main drive is offline, now running from the mirror")


def _switch_back(logger):
    """Return to the main drive. Changes are refused for the moment that takes."""
    global _paused
    main, mirror = _paths()
    with _lock:
        _paused = True
    try:
        deadline = time.time() + _FINISH_SECS
        while _writers:
            if time.time() > deadline:
                raise MirrorError("Couldn't switch back while files are being uploaded. Try again later.")
            time.sleep(0.2)
        syncNow()
        trash = os.path.join(mirror, "current", ".trash")
        if os.path.isdir(trash):
            # deleted while on the mirror, and still restorable afterwards
            shutil.copytree(trash, os.path.join(main, ".trash"), symlinks=True, dirs_exist_ok=True)
            os.sync()
            shutil.rmtree(trash, ignore_errors=True)
        with _lock:
            if os.path.exists(_STATE_FILE):
                os.remove(_STATE_FILE)
            _update_marker(mirror, active=False, last_success=time.time(),
                           last_stamp=time.strftime(_STAMP, time.gmtime()))
            share.useRoot(None)
            _set(on_mirror=False, main_back=False)
        logger.info("mirror: switched back to the main drive")
    finally:
        _paused = False


def requestSwitchBack():
    with _lock:
        if not (_status["on_mirror"] and _status["main_back"] and _status["last_success"]):
            raise MirrorError("The main drive isn't ready yet.")
    _want_back.set()
    _changed.set()


def beginWrite():
    """False while changes to the shared files have to wait."""
    global _writers
    with _lock:
        if _paused:
            return False
        _writers += 1
        return True


def endWrite():
    global _writers
    with _lock:
        _writers -= 1


# ---------- background threads ----------

def _watch(logger):
    """Notices the main drive going away and coming back."""
    failed = 0
    while True:
        try:
            main, mirror = _paths()
            marker = _read_marker(mirror)
            if marker:
                deep = _deep_check.is_set()
                state = _ask_main(main, marker["share"], deep)
                if _status["on_mirror"]:
                    back = state in ("ok", "new")
                    if back and not _status["main_back"]:
                        logger.info("mirror: the main drive is back, copying changes to it")
                        _changed.set()
                    _set(main_back=back)
                elif state in ("gone", "new"):
                    failed += 1
                    _deep_check.set()
                    # at once, so nothing is saved where the drive should be
                    share.useRoot(None, "The main drive is offline. Switching to the mirror…")
                    if failed >= FAILED_CHECKS:
                        try:
                            _switch_to_mirror(logger)
                            failed = 0
                            _deep_check.clear()
                        except (MirrorError, OSError) as e:
                            message = f"The main drive is offline and the mirror can't take over: {e}"
                            share.useRoot(None, message)
                            if message != _status["error"]:
                                logger.error("mirror: %s", message)
                            _set(error=message)
                else:
                    failed = 0
                    _deep_check.clear()
                    share.useRoot(None)
        except (MirrorError, OSError):
            pass  # the mirror's own problems are reported by _run()
        except Exception:
            logger.exception("mirror: drive check failed")
        time.sleep(CHECK_SECS)


def _run(logger):
    while True:
        _changed.clear()
        back = _want_back.is_set()
        _want_back.clear()
        _set(running=True)
        try:
            try:
                on_mirror = _status["on_mirror"]
                saved = _check()[2]["back_success" if on_mirror else "last_success"]
                _set(last_success=saved)  # from before a restart
                if back and on_mirror:
                    _switch_back(logger)
                last_success = syncNow()
            except OSError as e:
                raise MirrorError(f"The mirror drive or shared folder can't be used: {e.strerror or e}")
            with _lock:
                if _status["on_mirror"] == on_mirror or back:
                    _set(last_success=last_success)
                if _status["error"]:
                    logger.info("mirror: working again")
                _set(error=None)
        except MirrorError as e:
            if str(e) != _status["error"]:  # not again on every retry
                logger.error("mirror: %s", e)
            _set(error=str(e))
        except Exception:
            # this thread has to survive anything, or syncing silently stops
            logger.exception("mirror: sync failed")
            _set(error="The sync failed. The log has the details.")
        _set(running=False)
        if _changed.wait(RETRY_SECS if _status["error"] else FULL_SECS):
            _want_back.wait(SETTLE_SECS)


def _was_on_mirror():
    main, mirror = _paths()
    try:
        marker = _read_marker(mirror)
        if marker and marker["active"]:
            return True
    except (MirrorError, OSError):
        pass
    try:
        with open(_STATE_FILE, encoding="utf-8") as f:
            return json.load(f) == {"main": main, "mirror": mirror}
    except (OSError, ValueError):
        return False


def start(logger):
    if not _configured():
        return
    if _was_on_mirror():
        _set(on_mirror=True)
        share.useRoot(os.path.join(_paths()[1], "current"))
    for work in (_run, _watch):
        threading.Thread(target=work, args=(logger,), name=f"mirror{work.__name__}", daemon=True).start()


def changed():
    """Tell the mirror that shared files changed. Returns immediately."""
    _changed.set()


def suspectDrive():
    """Something went wrong with a shared file: test the main drive properly."""
    _deep_check.set()


def getMirror():
    """None when no mirror is set up. Never touches the drives, which may hang."""
    if not _configured():
        return None
    with _lock:
        return {**_status, "pending": _changed.is_set(), "switching": _paused or _want_back.is_set()}
