import time
from services.db import connect as _db

# The Kanban board: one board, shared by every account.
COLUMNS = {
    "ideas": "Ideas",
    "backlog": "Backlog",
    "planned": "Planned",
    "in_progress": "In Progress",
    "testing": "Testing",
    "completed": "Completed",
}
DONE = "completed"
# Cards that have been in Completed for longer than this count as archived.
# That's worked out from the date each time, so nothing has to run to archive them.
ARCHIVE_DAYS = 3
MAX_TITLE = 200
MAX_NOTES = 5000


class BoardError(Exception):
    def __init__(self, message, status=400):
        super().__init__(message)
        self.message = message
        self.status = status


def _check(title, notes, column):
    title, notes = title.strip(), notes.strip()
    if not title:
        raise BoardError("Give the card a title.")
    if len(title) > MAX_TITLE:
        raise BoardError(f"Titles can be up to {MAX_TITLE} characters.")
    if len(notes) > MAX_NOTES:
        raise BoardError(f"Notes can be up to {MAX_NOTES} characters.")
    _check_column(column)
    return title, notes


def _check_column(column):
    if column not in COLUMNS:
        raise BoardError("There's no such column.")


def _place(con, card_id, column, before=None, top=False):
    """Puts a card in a column: at the top, before another card, or at the end."""
    row = con.execute("SELECT status FROM board_cards WHERE id = ?", (card_id,)).fetchone()
    if not row:
        raise BoardError("That card was deleted.", 404)
    if row[0] != column:
        con.execute("UPDATE board_cards SET status = ?, completed = ? WHERE id = ?",
                    (column, time.time() if column == DONE else None, card_id))
    ids = [r[0] for r in con.execute(
        "SELECT id FROM board_cards WHERE status = ? AND id != ? ORDER BY position, id", (column, card_id))]
    index = 0 if top else ids.index(before) if before in ids else len(ids)
    ids.insert(index, card_id)
    con.executemany("UPDATE board_cards SET position = ? WHERE id = ?", list(enumerate(ids)))


def listCards(include_archived=False):
    """The cards in display order, and how many are archived."""
    cutoff = time.time() - ARCHIVE_DAYS * 86400
    with _db() as con:
        rows = con.execute("SELECT id, title, notes, status, completed FROM board_cards "
                           "ORDER BY position, id").fetchall()
    cards = [{"id": r[0], "title": r[1], "notes": r[2], "column": r[3], "completed": r[4],
              "archived": r[4] is not None and r[4] < cutoff} for r in rows]
    archived = [c for c in cards if c["archived"]]
    current = [c for c in cards if not c["archived"]]
    # newest first, below the current ones
    archived.sort(key=lambda c: c["completed"], reverse=True)
    return {"cards": current + (archived if include_archived else []), "archived": len(archived)}


def addCard(title, notes, column):
    title, notes = _check(title, notes, column)
    with _db() as con:
        con.execute("BEGIN IMMEDIATE")
        card_id = con.execute(
            "INSERT INTO board_cards (title, notes, status, position, completed) VALUES (?, ?, ?, 0, ?)",
            (title, notes, column, time.time() if column == DONE else None)).lastrowid
        _place(con, card_id, column, top=True)
    return card_id


def updateCard(card_id, title, notes, column):
    title, notes = _check(title, notes, column)
    with _db() as con:
        con.execute("BEGIN IMMEDIATE")
        row = con.execute("SELECT status FROM board_cards WHERE id = ?", (card_id,)).fetchone()
        if not row:
            raise BoardError("That card was deleted.", 404)
        con.execute("UPDATE board_cards SET title = ?, notes = ? WHERE id = ?", (title, notes, card_id))
        if row[0] != column:
            _place(con, card_id, column, top=True)


def moveCard(card_id, column, before=None):
    """Moves a card in front of the card with id `before`, or to the end."""
    _check_column(column)
    with _db() as con:
        con.execute("BEGIN IMMEDIATE")
        _place(con, card_id, column, before)


def deleteCard(card_id):
    with _db() as con:
        con.execute("DELETE FROM board_cards WHERE id = ?", (card_id,))
