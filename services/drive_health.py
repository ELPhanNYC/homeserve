import json
import os
import sys
import time

# Written every 30 minutes by the root-owned timer in deploy/drive-health. This
# app never runs smartctl itself: that needs root.
_DEFAULT_FILE = "/var/lib/homeserve/drive-health.json"
# three missed checks: a stopped timer must not leave "Healthy" on the page
_STALE_SECS = 95 * 60

# too hot for each kind of drive, in °C
_HOT = {"hdd": 55, "ssd": 70, "nvme": 80}
_WORN_PERCENT = 90

# the attributes that best predict a failing drive
_PENDING, _OFFLINE_BAD, _REALLOCATED, _REPORTED_BAD, _CABLE = 197, 198, 5, 187, 199
# SATA SSDs report life left under various names, as a value counting down from 100
_LIFE_LEFT = {"Percent_Lifetime_Remain", "SSD_Life_Left", "Media_Wearout_Indicator",
              "Wear_Leveling_Count"}

_NVME_SPARE, _NVME_HOT, _NVME_UNRELIABLE, _NVME_READ_ONLY = 1, 2, 4, 8


def _plural(n, one, many):
    return f"{n:,} {one if n == 1 else many}"


def _kind(drive, smart):
    if "nvme_smart_health_information_log" in smart or drive["name"].startswith("nvme"):
        return "nvme"
    return "hdd" if drive["rotational"] else "ssd"


def _judge_nvme(log, crit, warn):
    flags = log.get("critical_warning", 0)
    if flags & _NVME_UNRELIABLE:
        crit.append("The drive says it's no longer reliable")
    if flags & _NVME_READ_ONLY:
        crit.append("The drive has locked itself to read-only")
    if flags & _NVME_SPARE:
        crit.append(f"Spare space is nearly used up ({log.get('available_spare', 0)}% left)")
    if flags & _NVME_HOT:
        warn.append("The drive says its temperature is out of range")
    if flags & ~(_NVME_SPARE | _NVME_HOT | _NVME_UNRELIABLE | _NVME_READ_ONLY):
        crit.append("The drive reports a critical warning")
    errors = log.get("media_errors", 0)
    if errors:
        warn.append(_plural(errors, "data error", "data errors"))


def _judge_ata(table, kind, crit, warn, notes):
    raw = {a["id"]: a["raw"]["value"] for a in table}
    for a in table:
        # "prefailure" attributes are the ones the maker says predict failure
        if a.get("when_failed") == "now" and a.get("flags", {}).get("prefailure"):
            crit.append(f"{a['name'].replace('_', ' ')} is past the maker's limit")
    if raw.get(_PENDING):
        warn.append(_plural(raw[_PENDING], "unreadable sector waiting", "unreadable sectors waiting")
                    + " to be replaced")
    if raw.get(_OFFLINE_BAD):
        warn.append(_plural(raw[_OFFLINE_BAD], "uncorrectable sector", "uncorrectable sectors"))
    if raw.get(_REPORTED_BAD):
        warn.append(_plural(raw[_REPORTED_BAD], "uncorrectable read error", "uncorrectable read errors"))
    if raw.get(_REALLOCATED):
        text = _plural(raw[_REALLOCATED], "sector replaced", "sectors replaced") + " with spares"
        # SSDs retire a few blocks in normal use
        (warn if kind == "hdd" else notes).append(text)
    if raw.get(_CABLE):
        # a lifetime count that never resets, so one old bad cable isn't a warning
        notes.append(_plural(raw[_CABLE], "cable error", "cable errors")
                     + " so far; if this keeps rising, check the cable")


def _life_used(smart, table, kind):
    log = smart.get("nvme_smart_health_information_log", {})
    if "percentage_used" in log:
        return log["percentage_used"]
    if "endurance_used" in smart:
        return smart["endurance_used"].get("current_percent")
    if kind == "ssd":
        for a in table:
            if a["name"] in _LIFE_LEFT and 0 < a["value"] <= 100:
                return 100 - a["value"]
    return None


def _drive(drive, stale):
    smart = drive.get("smart", {})
    kind = _kind(drive, smart)
    log = smart.get("nvme_smart_health_information_log", {})
    table = smart.get("ata_smart_attributes", {}).get("table", [])
    passed = smart.get("smart_status", {}).get("passed")
    temperature = smart.get("temperature", {}).get("current") or None
    used = _life_used(smart, table, kind)
    crit, warn, notes = [], [], []

    _judge_nvme(log, crit, warn)
    _judge_ata(table, kind, crit, warn, notes)
    # NVMe drives fail this for any warning at all, even heat, and those are
    # already covered above
    if passed is False and not (crit or (log and warn)):
        crit.append("The drive says it's failing")
    if used is not None and used >= _WORN_PERCENT:
        warn.append(f"{used}% of its rated life is used")
    if temperature and temperature >= _HOT[kind]:
        warn.append(f"Running hot at {temperature}°C")

    if crit:
        status = "crit"
    elif warn:
        status = "warn"
    elif passed is None and not log and not table:
        status = "unknown"
        if drive["asleep"]:
            notes.append("Asleep since the first check, so not read yet")
        elif smart.get("smart_support", {}).get("enabled") is False:
            notes.append("Health reporting is turned off on this drive")
        else:
            notes.append(drive.get("error") or "This drive doesn't report its health")
    elif stale:
        status = "unknown"
        notes.append("Was healthy when last checked")
    else:
        status = "ok"

    return {
        "name": drive["name"],
        "model": smart.get("model_name") or drive["model"] or "Unknown drive",
        "size": drive["size"],
        "kind": kind,
        "usb": drive["usb"],
        "status": status,
        "problems": crit + warn,
        "notes": notes,
        "temperature": temperature,
        "hours": smart.get("power_on_time", {}).get("hours"),
        "life_used": used,
        "asleep": drive["asleep"],
        "checked": drive["checked"],
    }


def getDriveHealth():
    """None where it can't work at all (the timer needs Linux)."""
    path = os.getenv("DRIVE_HEALTH_FILE", "").strip()
    if not path:
        if not sys.platform.startswith("linux"):
            return None
        path = _DEFAULT_FILE
    try:
        with open(path, encoding="utf-8") as f:
            saved = json.load(f)
        stale = time.time() - saved["checked"] > _STALE_SECS
        return {
            "state": "stale" if stale else "ok",
            "checked": saved["checked"],
            "drives": [_drive(d, stale) for d in saved["drives"]],
        }
    except FileNotFoundError:
        return {"state": "missing", "checked": None, "drives": []}
    except (OSError, ValueError, KeyError, TypeError, AttributeError):
        # a bad file must not take the rest of the dashboard down
        return {"state": "unreadable", "checked": None, "drives": []}
