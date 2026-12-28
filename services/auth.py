import hashlib
import ipaddress
import re
import secrets
import sqlite3
import threading
import time
from werkzeug.security import check_password_hash, generate_password_hash
from services.db import connect as _db

# Accounts and logins, kept in a small SQLite file. Accounts are only made on
# the server with manage_users.py: there's no sign-up page to find or abuse.
SESSION_DAYS = 30  # since the last visit
_TOUCH_SECS = 3600  # the dashboard polls constantly; don't write every time
MIN_PASSWORD = 12
_MAX_PASSWORD = 1000
# failed logins allowed per address before it has to wait
MAX_ATTEMPTS = 10
ATTEMPT_WINDOW = 15 * 60

_USERNAME = re.compile(r"[A-Za-z0-9][A-Za-z0-9._-]{0,31}")
# each check deliberately costs about 32 MB and real CPU time, so a burst of
# logins has to queue instead of swamping the server
_hash_slots = threading.Semaphore(2)
# checked when the username doesn't exist, so the response takes just as long
_DUMMY_HASH = generate_password_hash(secrets.token_hex())


class AuthError(Exception):
    pass


class TooManyAttempts(AuthError):
    pass


def _hash_token(token):
    # only hashes are stored, so a leaked database can't be used to log in
    return hashlib.sha256(token.encode()).hexdigest()


def _hash_password(password):
    if len(password) < MIN_PASSWORD:
        raise AuthError(f"Use at least {MIN_PASSWORD} characters.")
    if len(password) > _MAX_PASSWORD:
        raise AuthError("That password is too long.")
    return generate_password_hash(password)


def _network(address):
    # one IPv6 customer gets a whole /64, so it counts as a single address
    try:
        ip = ipaddress.ip_address(address)
    except ValueError:
        return str(address)
    if ip.version == 6 and ip.ipv4_mapped:
        return str(ip.ipv4_mapped)
    return str(ipaddress.ip_network((ip, 64), strict=False)) if ip.version == 6 else str(ip)


# ---------- logging in ----------

def _start_attempt(address):
    """Counts an attempt before the password is checked, so that many at once
    can't slip past the limit. Returns its id."""
    now = time.time()
    with _db() as con:
        con.execute("BEGIN IMMEDIATE")
        con.execute("DELETE FROM login_attempts WHERE time < ?", (now - ATTEMPT_WINDOW,))
        count, = con.execute("SELECT COUNT(*) FROM login_attempts WHERE address = ?", (address,)).fetchone()
        if count >= MAX_ATTEMPTS:
            raise TooManyAttempts("Too many failed logins. Wait 15 minutes and try again.")
        return con.execute("INSERT INTO login_attempts (address, time) VALUES (?, ?)",
                           (address, now)).lastrowid


def logIn(username, password, address):
    """Returns (username, session token). Raises AuthError if it's refused."""
    attempt = _start_attempt(_network(address))
    with _db() as con:
        user = con.execute("SELECT id, username, password_hash FROM users WHERE username = ?",
                           (username.strip(),)).fetchone()
    with _hash_slots:
        correct = check_password_hash(user[2] if user else _DUMMY_HASH, password[:_MAX_PASSWORD])
    if not user or not correct:
        raise AuthError("Wrong username or password.")

    token = secrets.token_urlsafe(32)
    now = time.time()
    with _db() as con:
        con.execute("DELETE FROM login_attempts WHERE id = ?", (attempt,))
        con.execute("DELETE FROM sessions WHERE last_used < ?", (now - SESSION_DAYS * 86400,))
        # the hash is compared again in case the password was changed meanwhile
        added = con.execute(
            "INSERT INTO sessions (token_hash, user_id, last_used) "
            "SELECT ?, id, ? FROM users WHERE id = ? AND password_hash = ?",
            (_hash_token(token), now, user[0], user[2])).rowcount
    if not added:
        raise AuthError("Wrong username or password.")
    return user[1], token


def sessionUser(token):
    """Username a session token belongs to, or None."""
    if not token:
        return None
    now = time.time()
    token_hash = _hash_token(token)
    with _db() as con:
        row = con.execute(
            "SELECT username, last_used FROM sessions JOIN users ON users.id = user_id "
            "WHERE token_hash = ? AND last_used > ?",
            (token_hash, now - SESSION_DAYS * 86400)).fetchone()
        if not row:
            return None
        if now - row[1] > _TOUCH_SECS:
            con.execute("UPDATE sessions SET last_used = ? WHERE token_hash = ?", (now, token_hash))
    return row[0]


def logOut(token):
    if token:
        with _db() as con:
            con.execute("DELETE FROM sessions WHERE token_hash = ?", (_hash_token(token),))


# ---------- accounts ----------

def listUsers():
    with _db() as con:
        return [row[0] for row in con.execute("SELECT username FROM users ORDER BY username")]


def addUser(username, password):
    if not _USERNAME.fullmatch(username):
        raise AuthError("Usernames can use letters, digits, dots, dashes and underscores, up to 32.")
    password_hash = _hash_password(password)
    try:
        with _db() as con:
            con.execute("INSERT INTO users (username, password_hash, created) VALUES (?, ?, ?)",
                        (username, password_hash, time.time()))
    except sqlite3.IntegrityError:
        raise AuthError(f"There's already an account called {username}.")


def setPassword(username, password):
    """Also logs the account out everywhere."""
    password_hash = _hash_password(password)
    with _db() as con:
        if not con.execute("UPDATE users SET password_hash = ? WHERE username = ?",
                           (password_hash, username)).rowcount:
            raise AuthError(f"There's no account called {username}.")
        con.execute("DELETE FROM sessions WHERE user_id = (SELECT id FROM users WHERE username = ?)",
                    (username,))


def removeUser(username):
    with _db() as con:
        if not con.execute("DELETE FROM users WHERE username = ?", (username,)).rowcount:
            raise AuthError(f"There's no account called {username}.")
