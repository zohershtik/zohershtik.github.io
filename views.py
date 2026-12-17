"""עיצוב הודעות, כפתורים וקישורי וואטסאפ."""
import re
from datetime import timedelta
from urllib.parse import quote

from telegram import InlineKeyboardButton, InlineKeyboardMarkup

from config import CONTEXT_NAMES, PRIORITY_ICONS
from timeutils import fmt, now, parse


def normalize_phone(phone: str | None) -> str | None:
    """05X-XXXXXXX -> 9725XXXXXXXX (הפורמט שוואטסאפ צריך)."""
    if not phone:
        return None
    digits = re.sub(r"\D", "", phone)
    if digits.startswith("00"):
        digits = digits[2:]
    if digits.startswith("0"):
        digits = "972" + digits[1:]
    return digits or None


def whatsapp_text(task) -> str:
    if task["whatsapp_message"]:
        return task["whatsapp_message"]
    name = task["assignee_name"] or ""
    due = parse(task["due_at"])
    due_part = f" (עד {fmt(due)})" if due else ""
    return f"היי {name}, רק מזכיר לגבי: {task['title']}{due_part}. תודה!"


def whatsapp_link(task) -> str | None:
    phone = normalize_phone(task["assignee_phone"])
    text = quote(whatsapp_text(task))
    if phone:
        return f"https://wa.me/{phone}?text={text}"
    # בלי מספר: נפתח וואטסאפ ובוחרים איש קשר ידנית
    return f"https://wa.me/?text={text}"


def task_line(t) -> str:
    icon = PRIORITY_ICONS.get(t["priority"], "⚪")
    parts = [f"{icon} <b>#{t['id']}</b> {escape(t['title'])}"]
    due = parse(t["due_at"])
    if due:
        late = " ⚠️" if due < now() else ""
        parts.append(f"📅 {fmt(due)}{late}")
    if t["assignee_name"]:
        days = (now() - parse(t["created_at"])).days
        parts.append(f"👤 {escape(t['assignee_name'])} · פתוח {days} ימים")
    return " · ".join(parts)


def escape(s: str | None) -> str:
    return (s or "").replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;")


def task_buttons(t, with_whatsapp: bool = True) -> InlineKeyboardMarkup:
    row1 = [
        InlineKeyboardButton("✅ בוצע", callback_data=f"done:{t['id']}"),
        InlineKeyboardButton("⏰ עוד שעה", callback_data=f"snooze:{t['id']}:1h"),
        InlineKeyboardButton("📅 מחר", callback_data=f"snooze:{t['id']}:tomorrow"),
    ]
    rows = [row1]
    if with_whatsapp and t["assignee_name"]:
        rows.append([InlineKeyboardButton(
            f"📲 תזכורת ל{t['assignee_name']} בוואטסאפ", url=whatsapp_link(t))])
    return InlineKeyboardMarkup(rows)


def reminder_text(t) -> str:
    ctx = CONTEXT_NAMES.get(t["context"], "")
    if t["assignee_name"]:
        head = f"⏳ <b>מעקב ({ctx})</b>\n{escape(t['assignee_name'])} אמור/ה לטפל ב:"
    else:
        head = f"🔔 <b>תזכורת ({ctx})</b>"
    body = f"{head}\n{task_line(t)}"
    if t["notes"]:
        body += f"\n📝 {escape(t['notes'])}"
    return body


def morning_summary(tasks, include_work: bool, events=None, errors=None) -> str:
    n = now()
    end_of_day = n.replace(hour=23, minute=59)
    tasks = [t for t in tasks if include_work or t["context"] == "home"]

    def due(t):
        return parse(t["due_at"])

    late = [t for t in tasks if due(t) and due(t) < n.replace(hour=0, minute=0)]
    today = [t for t in tasks if t not in late and due(t) and due(t) <= end_of_day]
    urgent = [t for t in tasks if t["priority"] == "urgent" and t not in late and t not in today]
    mine_ids = {t["id"] for t in late + today + urgent}
    waiting = [t for t in tasks if t["assignee_name"] and t["id"] not in mine_ids]

    out = ["☀️ <b>בוקר טוב! הנה היום שלך</b>"]
    if events:
        from calendars import event_line
        out.append("\n<b>📅 ביומן היום</b>")
        out.extend(escape(event_line(e)) for e in events)
    for title, items in [("⚠️ באיחור", late), ("📅 להיום", today), ("🔴 דחוף", urgent),
                         ("⏳ מחכה לאחרים", waiting)]:
        if items:
            out.append(f"\n<b>{title}</b>")
            out.extend(task_line(t) for t in items)
    if not (late or today or urgent or waiting):
        out.append("\nאין משימות דחופות להיום 🎉")
    others = len(tasks) - len(mine_ids) - len(waiting)
    if others > 0:
        out.append(f"\nועוד {others} משימות פתוחות. /all לרשימה המלאה")
    for err in errors or []:
        out.append(f"\n⚠️ {escape(err)}")
    return "\n".join(out)
