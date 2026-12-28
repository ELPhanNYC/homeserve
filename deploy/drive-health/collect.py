"""Saves every drive's SMART data to a file for the HomeServe home page.

Reading SMART data needs root, which the web app shouldn't have, so a systemd
timer runs this instead and the app only reads the file. install.sh copies it
to /usr/local/lib/homeserve: root must never run a script from a folder that
the app's own user can write to.

It saves what smartctl reports and judges nothing. That happens in
services/drive_health.py, so changing the rules doesn't need a reinstall.
"""
import json
import os
import subprocess
import sys
import tempfile
import time

OUTPUT = os.path.join(os.environ.get("STATE_DIRECTORY", "/var/lib/homeserve"), "drive-health.json")
# smartctl's exit code when the drive is asleep. Its default, 2, is also what
# it returns when a drive can't be read.
ASLEEP = 3
# RAM disks, loop devices and the like, which have no hardware to check
VIRTUAL = ("loop", "ram", "zram", "nbd", "md", "dm-", "sr", "fd")
# The home page doesn't show serial numbers, so they're left out
KEEP = ("model_name", "scsi_model_name", "device", "user_capacity", "rotation_rate",
        "smart_support", "smart_status", "temperature", "power_on_time",
        "ata_smart_attributes", "nvme_smart_health_information_log",
        "endurance_used", "scsi_grown_defect_list")


def list_drives():
    out = subprocess.run(
        ["lsblk", "-J", "-b", "-d", "-o", "NAME,TYPE,MODEL,SIZE,ROTA,TRAN"],
        capture_output=True, text=True, timeout=30, check=True).stdout
    return [d for d in json.loads(out)["blockdevices"]
            if d["type"] == "disk" and int(d["size"] or 0)
            and not d["name"].startswith(VIRTUAL)]


def smartctl(name, *options):
    """-> (exit code, parsed output). Never wakes a sleeping drive."""
    done = subprocess.run(
        ["smartctl", "--json=c", "-n", f"standby,{ASLEEP}", "-i", "-H", "-A",
         *options, f"/dev/{name}"],
        capture_output=True, text=True, timeout=60)
    return done.returncode, json.loads(done.stdout)


def has_health(data):
    return any(key in data for key in
               ("smart_status", "ata_smart_attributes", "nvme_smart_health_information_log"))


def read_drive(drive, previous):
    entry = {
        "name": drive["name"],
        "model": (drive["model"] or "").strip(),
        "size": int(drive["size"]),
        "rotational": bool(drive["rota"]),
        "usb": drive["tran"] == "usb",
        "checked": time.time(),
        "asleep": False,
    }
    try:
        code, data = smartctl(drive["name"])
        if code != ASLEEP and not has_health(data) and entry["usb"]:
            # many USB enclosures work, but only when told how to pass it on
            code, data = smartctl(drive["name"], "-d", "sat")
    except subprocess.TimeoutExpired:
        return {**entry, "error": "The drive didn't answer within a minute."}
    except ValueError:
        return {**entry, "error": "smartctl gave no readable answer."}

    if code == ASLEEP:
        last = previous.get(drive["name"])
        if last and (last["model"], last["size"]) == (entry["model"], entry["size"]):
            return {**last, "asleep": True}
        return {**entry, "checked": None, "asleep": True}

    if not has_health(data):
        messages = data.get("smartctl", {}).get("messages", [])
        entry["error"] = messages[0]["string"] if messages else ""
    entry["smart"] = {key: data[key] for key in KEEP if key in data}
    return entry


def boot_id():
    with open("/proc/sys/kernel/random/boot_id") as f:
        return f.read().strip()


def load_previous(boot):
    # names like sda can point at another drive after a reboot
    try:
        with open(OUTPUT, encoding="utf-8") as f:
            saved = json.load(f)
        return {d["name"]: d for d in saved["drives"]} if saved["boot"] == boot else {}
    except (OSError, ValueError, KeyError, TypeError):
        return {}


def save(report):
    # swapped in whole, so the app never reads a half-written file
    fd, part = tempfile.mkstemp(dir=os.path.dirname(OUTPUT))
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            json.dump(report, f)
        os.chmod(part, 0o644)
        os.replace(part, OUTPUT)
    except BaseException:
        os.unlink(part)
        raise


def main():
    boot = boot_id()
    previous = load_previous(boot)
    drives = [read_drive(d, previous) for d in list_drives()]
    save({"checked": time.time(), "boot": boot, "drives": drives})
    print(f"Checked {len(drives)} drive(s): {', '.join(d['name'] for d in drives) or 'none found'}")


if __name__ == "__main__":
    try:
        main()
    except FileNotFoundError as e:
        sys.exit(f"Not found: {e.filename}. Is smartmontools installed?")
