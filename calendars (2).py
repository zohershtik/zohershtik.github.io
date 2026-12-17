"""איחוד היומנים: גוגל (פרטי) + אאוטלוק (עבודה)."""
import logging
from datetime import datetime, timedelta

import db
import google_api
import ics
from config import OUTLOOK_ICS_URL
from timeutils import DAY_NAMES

log = logging.getLogger("taskbot")


def outlook_url() -> str:
    return db.get_setting("outlook_ics") or OUTLOOK_ICS_URL


async def events(start: datetime, end: datetime) -> tuple[list[dict], list[str]]:
    """מחזיר (אירועים, שגיאות). אירוע שמופיע בשני היומנים מוצג פעם אחת, מיומן העבודה."""
    result, errors = [], []
    if outlook_url():
        try:
            result += await ics.fetch_events(outlook_url(), start, end)
        except Exception:  # noqa: BLE001
            log.exception("outlook")
            errors.append("לא הצלחתי לקרוא את יומן אאוטלוק")
    if google_api.connected():
        try:
            result += await google_api.list_events(start, end)
        except google_api.NotConnected:
            errors.append("החיבור לגוגל פג. שלח/י /google כדי להתחבר מחדש")
        except Exception:  # noqa: BLE001
            log.exception("google calendar")
            errors.append("לא הצלחתי לקרוא את יומן גוגל")
    # אירוע שמופיע גם ביומן העבודה וגם בפרטי: מציגים רק את העותק של העבודה
    work_keys = {(e["title"].strip(), e["start"]) for e in result if e["source"] == "outlook"}
    seen, merged = set(), []
    for e in result:
        key = (e["title"].strip(), e["start"])
        if (e["source"] != "outlook" and key in work_keys) or (e["source"], key) in seen:
            continue
        seen.add((e["source"], key))
        merged.append(e)
    merged.sort(key=lambda e: (not e["all_day"], e["start"]))
    return merged, errors


def event_line(e: dict) -> str:
    icon = "💼" if e["source"] == "outlook" else "🏠"
    when = "כל היום" if e["all_day"] else f"{e['start']:%H:%M}–{e['end']:%H:%M}"
    loc = f" · 📍{e['location']}" if e.get("location") else ""
    return f"{icon} {when} {e['title']}{loc}"


def for_prompt(evs: list[dict]) -> str:
    """פורמט קצר לבינה המלאכותית."""
    lines = []
    for e in evs:
        day = f"{DAY_NAMES[e['start'].weekday()]} {e['start']:%d/%m}"
        when = "כל היום" if e["all_day"] else f"{e['start']:%H:%M}-{e['end']:%H:%M}"
        src = "עבודה" if e["source"] == "outlook" else "פרטי"
        lines.append(f"{day} {when} | {e['title']} | {src}")
    return "\n".join(lines) or "אין"


async def upcoming(days: int = 7) -> tuple[list[dict], list[str]]:
    from timeutils import now
    start = now().replace(hour=0, minute=0)
    return await events(start, start + timedelta(days=days))
