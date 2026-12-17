"""מסד נתונים: משימות ואנשי קשר (SQLite)."""
import sqlite3
from datetime import datetime

from config import DB_PATH
from timeutils import now

TASK_FIELDS = [
    "title", "context", "priority", "due_at", "remind_at", "assignee_name",
    "assignee_phone", "whatsapp_message", "notes",
]


def conn() -> sqlite3.Connection:
    c = sqlite3.connect(DB_PATH)
    c.row_factory = sqlite3.Row
    return c


def init():
    with conn() as c:
        c.executescript("""
        CREATE TABLE IF NOT EXISTS tasks (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            title TEXT NOT NULL,
            context TEXT NOT NULL DEFAULT 'work',
            priority TEXT NOT NULL DEFAULT 'normal',
            due_at TEXT,
            remind_at TEXT,
            reminded INTEGER NOT NULL DEFAULT 0,
            assignee_name TEXT,
            assignee_phone TEXT,
            whatsapp_message TEXT,
            notes TEXT,
            status TEXT NOT NULL DEFAULT 'open',
            created_at TEXT NOT NULL,
            done_at TEXT
        );
        CREATE TABLE IF NOT EXISTS contacts (
            name TEXT PRIMARY KEY,
            phone TEXT NOT NULL
        );
        CREATE TABLE IF NOT EXISTS settings (
            key TEXT PRIMARY KEY,
            value TEXT
        );
        CREATE TABLE IF NOT EXISTS seen_emails (
            msg_id TEXT PRIMARY KEY
        );
        CREATE TABLE IF NOT EXISTS email_items (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            msg_id TEXT,
            kind TEXT,
            title TEXT,
            company TEXT,
            amount TEXT,
            due_date TEXT,
            status TEXT NOT NULL DEFAULT 'pending',
            created_at TEXT NOT NULL
        );
        """)


def _iso(dt: datetime | None) -> str | None:
    return dt.isoformat() if dt else None


def add_task(**fields) -> int:
    data = {k: fields.get(k) for k in TASK_FIELDS}
    data["created_at"] = _iso(now())
    cols = ", ".join(data)
    marks = ", ".join("?" for _ in data)
    with conn() as c:
        cur = c.execute(f"INSERT INTO tasks ({cols}) VALUES ({marks})", list(data.values()))
        return cur.lastrowid


def update_task(task_id: int, **fields) -> bool:
    data = {k: v for k, v in fields.items() if k in TASK_FIELDS + ["reminded", "status", "done_at"]}
    if "remind_at" in data:
        data["reminded"] = 0
    if not data:
        return False
    sets = ", ".join(f"{k} = ?" for k in data)
    with conn() as c:
        cur = c.execute(f"UPDATE tasks SET {sets} WHERE id = ?", [*data.values(), task_id])
        return cur.rowcount > 0


def complete_task(task_id: int) -> bool:
    return update_task(task_id, status="done", done_at=_iso(now()))


def delete_task(task_id: int) -> bool:
    with conn() as c:
        return c.execute("DELETE FROM tasks WHERE id = ?", (task_id,)).rowcount > 0


def get_task(task_id: int):
    with conn() as c:
        return c.execute("SELECT * FROM tasks WHERE id = ?", (task_id,)).fetchone()


def open_tasks(context: str | None = None, waiting: bool | None = None):
    q = "SELECT * FROM tasks WHERE status = 'open'"
    args = []
    if context:
        q += " AND context = ?"
        args.append(context)
    if waiting is True:
        q += " AND assignee_name IS NOT NULL AND assignee_name != ''"
    elif waiting is False:
        q += " AND (assignee_name IS NULL OR assignee_name = '')"
    q += """ ORDER BY CASE priority WHEN 'urgent' THEN 0 WHEN 'important' THEN 1 ELSE 2 END,
             COALESCE(due_at, '9999'), id"""
    with conn() as c:
        return c.execute(q, args).fetchall()


def due_reminders(at: datetime):
    with conn() as c:
        return c.execute(
            "SELECT * FROM tasks WHERE status = 'open' AND reminded = 0 "
            "AND remind_at IS NOT NULL AND remind_at <= ?",
            (_iso(at),),
        ).fetchall()


def save_contact(name: str, phone: str):
    with conn() as c:
        c.execute("INSERT OR REPLACE INTO contacts (name, phone) VALUES (?, ?)", (name.strip(), phone.strip()))


def search_contacts(name: str, limit: int = 10):
    """חיפוש אנשי קשר לפי חלק מהשם."""
    if not name:
        return []
    with conn() as c:
        return c.execute("SELECT * FROM contacts WHERE name LIKE ? ORDER BY name LIMIT ?",
                         (f"%{name.strip()}%", limit)).fetchall()


def find_contact(name: str) -> str | None:
    """מחזיר טלפון רק אם יש התאמה מדויקת או התאמה אחת בלבד."""
    if not name:
        return None
    with conn() as c:
        row = c.execute("SELECT phone FROM contacts WHERE name = ?", (name.strip(),)).fetchone()
    if row:
        return row["phone"]
    matches = search_contacts(name, limit=2)
    return matches[0]["phone"] if len(matches) == 1 else None


def save_contacts_bulk(items):
    with conn() as c:
        c.executemany("INSERT OR REPLACE INTO contacts (name, phone) VALUES (?, ?)",
                      [(n.strip(), p.strip()) for n, p in items])


def contacts_count() -> int:
    with conn() as c:
        return c.execute("SELECT COUNT(*) FROM contacts").fetchone()[0]


def contacts():
    with conn() as c:
        return c.execute("SELECT * FROM contacts ORDER BY name").fetchall()


# ---------- הגדרות (טוקנים, קישורים) ----------

def get_setting(key: str) -> str | None:
    with conn() as c:
        row = c.execute("SELECT value FROM settings WHERE key = ?", (key,)).fetchone()
        return row["value"] if row else None


def set_setting(key: str, value: str | None):
    with conn() as c:
        if value is None:
            c.execute("DELETE FROM settings WHERE key = ?", (key,))
        else:
            c.execute("INSERT OR REPLACE INTO settings (key, value) VALUES (?, ?)", (key, value))


# ---------- מיילים ----------

def is_seen(msg_id: str) -> bool:
    with conn() as c:
        return c.execute("SELECT 1 FROM seen_emails WHERE msg_id = ?", (msg_id,)).fetchone() is not None


def mark_seen(msg_ids):
    with conn() as c:
        c.executemany("INSERT OR IGNORE INTO seen_emails (msg_id) VALUES (?)", [(m,) for m in msg_ids])


def add_email_item(**f) -> int:
    with conn() as c:
        cur = c.execute(
            "INSERT INTO email_items (msg_id, kind, title, company, amount, due_date, created_at) "
            "VALUES (?, ?, ?, ?, ?, ?, ?)",
            (f.get("msg_id"), f.get("kind"), f.get("title"), f.get("company"), f.get("amount"),
             f.get("due_date"), _iso(now())))
        return cur.lastrowid


def get_email_item(item_id: int):
    with conn() as c:
        return c.execute("SELECT * FROM email_items WHERE id = ?", (item_id,)).fetchone()


def set_email_item_status(item_id: int, status: str):
    with conn() as c:
        c.execute("UPDATE email_items SET status = ? WHERE id = ?", (status, item_id))
