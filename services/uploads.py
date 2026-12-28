import os
import services.db as db

# Who uploaded what. A file is recognised by its exact modification time and
# size rather than its path. Those stay the same when it's renamed, moved,
# trashed, restored or copied to the mirror, so nothing here has to keep up with
# that. A file whose contents were changed on the server no longer matches.


def recordUpload(path, username):
    """Call before the file gets its final name. May adjust its time by a few
    milliseconds, so that no two uploads look the same."""
    with db.connect() as con:
        con.execute("BEGIN IMMEDIATE")
        st = os.stat(path)
        for step in range(1, 20):
            if not con.execute("SELECT 1 FROM uploads WHERE mtime_ns = ? AND size = ?",
                               (st.st_mtime_ns, st.st_size)).fetchone():
                break
            os.utime(path, ns=(st.st_atime_ns, st.st_mtime_ns + step * 1_000_000))
            st = os.stat(path)
        con.execute("INSERT OR REPLACE INTO uploads (mtime_ns, size, username) VALUES (?, ?, ?)",
                    (st.st_mtime_ns, st.st_size, username))


def addUploaders(entries):
    """Set "uploader" on each entry of a folder listing: a username or None."""
    with db.connect() as con:
        for e in entries:
            row = None if e["is_dir"] else con.execute(
                "SELECT username FROM uploads WHERE mtime_ns = ? AND size = ?",
                (e["mtime_ns"], e["size"])).fetchone()
            e["uploader"] = row[0] if row else None
