"""סריקת Gmail: מוצא חשבונות לתשלום, חידושי ביטוח ומועדים, ומציע להוסיף משימה."""
import logging

from anthropic import AsyncAnthropic

import db
import google_api
from config import ANTHROPIC_API_KEY, CLAUDE_FAST_MODEL
from timeutils import now
from views import escape

log = logging.getLogger("taskbot")
client = AsyncAnthropic(api_key=ANTHROPIC_API_KEY)

TOOL = {
    "name": "report_items",
    "description": "דיווח על מיילים שדורשים פעולה כספית או חידוש",
    "input_schema": {
        "type": "object",
        "properties": {
            "items": {
                "type": "array",
                "items": {
                    "type": "object",
                    "properties": {
                        "email_id": {"type": "string"},
                        "kind": {"type": "string",
                                 "enum": ["payment", "insurance", "renewal", "deadline"]},
                        "title": {"type": "string",
                                  "description": "תיאור קצר בעברית, למשל: לשלם חשבון חשמל"},
                        "company": {"type": "string"},
                        "amount": {"type": "string", "description": "סכום עם מטבע, אם מופיע"},
                        "due_date": {"type": "string",
                                     "description": "מועד אחרון YYYY-MM-DD, אם מופיע"},
                    },
                    "required": ["email_id", "kind", "title"],
                },
            }
        },
        "required": ["items"],
    },
}

PROMPT = """עבור על המיילים ומצא רק כאלה שדורשים ממני פעולה:
- payment: חשבון או דרישת תשלום שעוד לא שולמה (חשמל, מים, ארנונה, גז, תקשורת, ועד בית, קנס, שכר לימוד וכו')
- insurance: חידוש ביטוח או הצעת חידוש (רכב, דירה, בריאות, חיים), או ביטוח שעומד לפוג
- renewal: מנוי, רישיון, טסט לרכב, דרכון או שירות שצריך לחדש
- deadline: מועד אחרון אחר שדורש פעולה ממני

אל תכלול: קבלות על תשלום שכבר בוצע, חיוב אוטומטי שכבר עבר (הוראת קבע) בלי פעולה נדרשת, פרסומות, ניוזלטרים והודעות כלליות.
היום: {today}. דווח עם report_items (רשימה ריקה אם אין)."""


async def scan() -> list[int]:
    """מחזיר את מזהי הפריטים החדשים שנמצאו."""
    if not google_api.connected():
        return []
    msgs = await google_api.recent_messages()
    if not msgs:
        return []
    new_ids = []
    for i in range(0, len(msgs), 15):
        batch = msgs[i:i + 15]
        content = "\n\n".join(
            f"=== email_id: {m['id']}\nמאת: {m['from']}\nנושא: {m['subject']}\nתאריך: {m['date']}\n{m['text']}"
            for m in batch)
        resp = await client.messages.create(
            model=CLAUDE_FAST_MODEL, max_tokens=2000,
            system=PROMPT.format(today=now().date().isoformat()),
            tools=[TOOL], tool_choice={"type": "tool", "name": "report_items"},
            messages=[{"role": "user", "content": content}])
        ids = {m["id"] for m in batch}
        for block in resp.content:
            if block.type == "tool_use":
                for it in block.input.get("items", []):
                    if it.get("email_id") in ids:
                        new_ids.append(db.add_email_item(msg_id=it["email_id"], **{
                            k: it.get(k) for k in ("kind", "title", "company", "amount", "due_date")}))
        db.mark_seen(ids)
    log.info("email scan: %d messages, %d items", len(msgs), len(new_ids))
    return new_ids


KIND_ICONS = {"payment": "💳", "insurance": "🛡️", "renewal": "🔄", "deadline": "⏰"}


def item_text(it) -> str:
    icon = KIND_ICONS.get(it["kind"], "📧")
    parts = [f"{icon} <b>{escape(it['title'])}</b>"]
    if it["company"]:
        parts.append(f"🏢 {escape(it['company'])}")
    if it["amount"]:
        parts.append(f"💰 {escape(it['amount'])}")
    if it["due_date"]:
        parts.append(f"📅 עד {it['due_date']}")
    return "📧 <b>מצאתי במייל:</b>\n" + "\n".join(parts) + "\n\nלהוסיף משימה?"

