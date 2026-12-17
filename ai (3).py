"""המוח של הבוט: Claude מבין את ההודעה ומפעיל פעולות על המשימות."""
import json
from collections import deque
from datetime import timedelta

from anthropic import AsyncAnthropic

import calendars
import db
import google_api
from config import ANTHROPIC_API_KEY, CLAUDE_MODEL, CONTEXT_NAMES, PRIORITY_NAMES
from timeutils import DAY_NAMES, fmt, next_allowed, now, parse

client = AsyncAnthropic(api_key=ANTHROPIC_API_KEY)

# זיכרון שיחה קצר, כדי שיהיה אפשר לכתוב "תדחה את זה למחר"
history: deque = deque(maxlen=10)

DT_DESC = "תאריך ושעה בפורמט ISO, שעון ישראל, למשל 2026-12-20T09:00"

TOOLS = [
    {
        "name": "create_task",
        "description": "יצירת משימה חדשה. אם המשימה הועברה לאדם אחר, מלא assignee_name.",
        "input_schema": {
            "type": "object",
            "properties": {
                "title": {"type": "string", "description": "תיאור קצר וברור של המשימה"},
                "context": {"type": "string", "enum": ["work", "home"],
                            "description": "work = עבודה/פרויקט/אתר/קבלנים, home = בית/משפחה/אישי"},
                "priority": {"type": "string", "enum": ["urgent", "important", "normal"]},
                "due_at": {"type": "string", "description": "מועד יעד. " + DT_DESC},
                "remind_at": {"type": "string", "description": "מתי לשלוח תזכורת. " + DT_DESC},
                "assignee_name": {"type": "string", "description": "שם האדם שהמשימה הועברה אליו"},
                "assignee_phone": {"type": "string", "description": "טלפון, רק אם המשתמש נתן"},
                "whatsapp_message": {"type": "string",
                                     "description": "למשימה של אדם אחר: הודעת תזכורת קצרה ומנומסת בעברית שתישלח לו"},
                "notes": {"type": "string"},
            },
            "required": ["title", "context", "priority"],
        },
    },
    {
        "name": "update_task",
        "description": "עדכון משימה קיימת (דחייה, שינוי מועד, עדיפות, אחראי וכו'). שלח רק את השדות שמשתנים.",
        "input_schema": {
            "type": "object",
            "properties": {
                "task_id": {"type": "integer"},
                "title": {"type": "string"},
                "context": {"type": "string", "enum": ["work", "home"]},
                "priority": {"type": "string", "enum": ["urgent", "important", "normal"]},
                "due_at": {"type": "string", "description": DT_DESC},
                "remind_at": {"type": "string", "description": DT_DESC},
                "assignee_name": {"type": "string"},
                "assignee_phone": {"type": "string"},
                "whatsapp_message": {"type": "string"},
                "notes": {"type": "string"},
            },
            "required": ["task_id"],
        },
    },
    {
        "name": "complete_task",
        "description": "סימון משימה כבוצעה",
        "input_schema": {"type": "object", "properties": {"task_id": {"type": "integer"}},
                         "required": ["task_id"]},
    },
    {
        "name": "delete_task",
        "description": "מחיקת משימה (רק אם המשתמש ביקש למחוק במפורש)",
        "input_schema": {"type": "object", "properties": {"task_id": {"type": "integer"}},
                         "required": ["task_id"]},
    },
    {
        "name": "save_contact",
        "description": "שמירת איש קשר (שם + טלפון) לתזכורות וואטסאפ",
        "input_schema": {"type": "object",
                         "properties": {"name": {"type": "string"}, "phone": {"type": "string"}},
                         "required": ["name", "phone"]},
    },
    {
        "name": "add_calendar_event",
        "description": "הוספת אירוע ליומן גוגל הפרטי (רק כשהמשתמש מבקש לקבוע ביומן). אין להוסיף ליומן העבודה.",
        "input_schema": {
            "type": "object",
            "properties": {
                "title": {"type": "string"},
                "start": {"type": "string", "description": DT_DESC},
                "end": {"type": "string", "description": "אם לא נאמר, שעה אחרי ההתחלה. " + DT_DESC},
                "all_day": {"type": "boolean"},
                "location": {"type": "string"},
            },
            "required": ["title", "start"],
        },
    },
    {
        "name": "list_calendar",
        "description": "אירועים בשני היומנים בטווח תאריכים (לשאלות כמו 'מה יש לי ביום שלישי הבא' או 'מתי אני פנוי')",
        "input_schema": {
            "type": "object",
            "properties": {"from_date": {"type": "string", "description": "YYYY-MM-DD"},
                           "to_date": {"type": "string", "description": "YYYY-MM-DD (כולל)"}},
            "required": ["from_date", "to_date"],
        },
    },
    {
        "name": "search_contacts",
        "description": "חיפוש איש קשר לפי שם או חלק משם. השתמש לפני יצירת משימה לאדם אחר כשאין טלפון בהודעה.",
        "input_schema": {"type": "object", "properties": {"name": {"type": "string"}},
                         "required": ["name"]},
    },
]


def system_prompt(events_text: str = "לא מחובר") -> str:
    n = now()
    tasks = db.open_tasks()
    lines = []
    for t in tasks:
        line = (f"#{t['id']} | {t['title']} | {CONTEXT_NAMES[t['context']]} | "
                f"{PRIORITY_NAMES.get(t['priority'])}")
        if t["due_at"]:
            line += f" | יעד {t['due_at']}"
        if t["remind_at"]:
            line += f" | תזכורת {t['remind_at']}"
        if t["assignee_name"]:
            line += f" | אחראי: {t['assignee_name']}"
        lines.append(line)
    n_contacts = db.contacts_count()
    return f"""אתה עוזר אישי לניהול משימות. המשתמש עובד בניהול פרויקטי בנייה וכותב בעברית.
עכשיו: יום {DAY_NAMES[n.weekday()]}, {n:%Y-%m-%dT%H:%M} (שעון ישראל).

כללים:
- הבן מההודעה מה המשתמש רוצה והפעל את הכלים המתאימים. אפשר כמה כלים בהודעה אחת.
- סווג הקשר: work לעבודה (פרויקט, אתר, קבלנים, חשבונות, תוכניות, מזמין), home לבית ומשפחה.
- אם אין מועד תזכורת מפורש: למשימה עם יעד, תזכורת ביום היעד בתחילת היום. למשימה של אדם אחר, תזכורת יום לפני היעד. בלי יעד בכלל, אל תקבע תזכורת.
- "בוקר" = 08:00, "צהריים" = 12:00, "אחה״צ" = 15:00, "ערב" = 19:00. שבוע עבודה: ראשון עד חמישי.
- למשימה שהועברה לאדם אחר, כתוב whatsapp_message קצרה, חברית ומקצועית.
- כשמתייחסים למשימה ("את זה", "את החשבון של משה"), זהה אותה מהרשימה למטה ומההיסטוריה.
- כשמעבירים משימה לאדם אחר ואין טלפון בהודעה, חפש אותו עם search_contacts. אם יש כמה תוצאות, שאל את מי הכוונה (הצג את השמות). השתמש בשם המלא מאנשי הקשר ב-assignee_name.
- אם לא ברור מה לעשות, שאל שאלה קצרה אחת במקום לנחש.
- תשובות קצרות מאוד בעברית: אישור במשפט אחד עם המועד שנקבע. בלי הקדמות.

משימות פתוחות:
{chr(10).join(lines) or "אין"}

שמורים {n_contacts} אנשי קשר (חפש עם search_contacts).

יומן ל-3 הימים הקרובים (עבודה = העתק של אאוטלוק, קריאה בלבד. פרטי = גוגל):
{events_text}
כשקובעים תזכורת או אירוע, שים לב לא להתנגש עם פגישות. אם יש התנגשות, ציין אותה."""


def _clean(inp: dict) -> dict:
    return {k: v for k, v in inp.items() if v not in (None, "")}


async def run_tool(name: str, inp: dict) -> str:
    inp = _clean(inp)
    if name == "create_task":
        if inp.get("assignee_name") and not inp.get("assignee_phone"):
            inp["assignee_phone"] = db.find_contact(inp["assignee_name"])
        if inp.get("assignee_name") and inp.get("assignee_phone"):
            db.save_contact(inp["assignee_name"], inp["assignee_phone"])
        if inp.get("remind_at"):
            inp["remind_at"] = next_allowed(inp["context"], parse(inp["remind_at"])).isoformat()
        task_id = db.add_task(**inp)
        t = db.get_task(task_id)
        res = {"ok": True, "task_id": task_id, "remind_at": fmt(parse(t["remind_at"])) or "ללא"}
        if t["assignee_name"] and not t["assignee_phone"]:
            res["note"] = f"אין מספר טלפון ל{t['assignee_name']}. בקש מהמשתמש לשלוח אותו."
        return json.dumps(res, ensure_ascii=False)
    if name == "update_task":
        task_id = inp.pop("task_id")
        t = db.get_task(task_id)
        if not t:
            return "משימה לא נמצאה"
        if inp.get("remind_at"):
            ctx = inp.get("context", t["context"])
            inp["remind_at"] = next_allowed(ctx, parse(inp["remind_at"])).isoformat()
        ok = db.update_task(task_id, **inp)
        return json.dumps({"ok": ok, "remind_at": fmt(parse(inp.get("remind_at")))}, ensure_ascii=False)
    if name == "complete_task":
        return json.dumps({"ok": db.complete_task(inp["task_id"])})
    if name == "delete_task":
        return json.dumps({"ok": db.delete_task(inp["task_id"])})
    if name == "add_calendar_event":
        if not google_api.connected():
            return "יומן גוגל לא מחובר. המשתמש צריך לשלוח /google"
        start = parse(inp["start"])
        end = parse(inp.get("end"))
        await google_api.add_event(inp["title"], start, end, inp.get("location", ""),
                                   all_day=bool(inp.get("all_day")))
        return json.dumps({"ok": True, "start": fmt(start)}, ensure_ascii=False)
    if name == "list_calendar":
        start = parse(inp["from_date"] + "T00:00")
        end = parse(inp["to_date"] + "T00:00") + timedelta(days=1)
        evs, errors = await calendars.events(start, end)
        return calendars.for_prompt(evs) + ("\n" + "\n".join(errors) if errors else "")
    if name == "search_contacts":
        rows = db.search_contacts(inp["name"])
        return json.dumps([{"name": r["name"], "phone": r["phone"]} for r in rows] or "לא נמצא",
                          ensure_ascii=False)
    if name == "save_contact":
        db.save_contact(inp["name"], inp["phone"])
        # עדכון משימות פתוחות של אותו אדם שחסר להן מספר
        for t in db.open_tasks(waiting=True):
            if t["assignee_name"] == inp["name"] and not t["assignee_phone"]:
                db.update_task(t["id"], assignee_phone=inp["phone"])
        return json.dumps({"ok": True})
    return "כלי לא מוכר"


async def handle(text: str) -> str:
    messages = list(history) + [{"role": "user", "content": text}]
    events_text = "לא מחובר"
    if google_api.connected() or calendars.outlook_url():
        try:
            evs, _ = await calendars.upcoming(days=3)
            events_text = calendars.for_prompt(evs)
        except Exception:  # noqa: BLE001
            events_text = "לא זמין כרגע"
    system = system_prompt(events_text)
    for _ in range(6):
        resp = await client.messages.create(
            model=CLAUDE_MODEL, max_tokens=1024, system=system, tools=TOOLS, messages=messages)
        if resp.stop_reason != "tool_use":
            break
        messages.append({"role": "assistant", "content": resp.content})
        results = []
        for block in resp.content:
            if block.type == "tool_use":
                try:
                    out = await run_tool(block.name, dict(block.input))
                except Exception as e:  # noqa: BLE001
                    out = f"שגיאה: {e}"
                results.append({"type": "tool_result", "tool_use_id": block.id, "content": out})
        messages.append({"role": "user", "content": results})
    reply = "".join(b.text for b in resp.content if b.type == "text").strip() or "✔️"
    history.append({"role": "user", "content": text})
    history.append({"role": "assistant", "content": reply})
    return reply
