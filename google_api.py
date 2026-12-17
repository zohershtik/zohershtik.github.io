"""חיבור לגוגל: התחברות, יומן גוגל (קריאה וכתיבה) ו-Gmail (קריאה בלבד)."""
import base64
import json
import re
import time
from datetime import datetime, timedelta
from urllib.parse import parse_qs, quote, urlencode, urlparse

import httpx

import db
from config import GOOGLE_CLIENT_ID, GOOGLE_CLIENT_SECRET, TZ, WORK_CALENDAR_NAME

SCOPES = [
    "https://www.googleapis.com/auth/calendar",
    "https://www.googleapis.com/auth/gmail.readonly",
]
REDIRECT_URI = "http://localhost"
TOKEN_URL = "https://oauth2.googleapis.com/token"
CAL = "https://www.googleapis.com/calendar/v3/calendars/primary/events"
GMAIL = "https://gmail.googleapis.com/gmail/v1/users/me"


class NotConnected(Exception):
    pass


def configured() -> bool:
    return bool(GOOGLE_CLIENT_ID and GOOGLE_CLIENT_SECRET)


def connected() -> bool:
    return bool(db.get_setting("google_token"))


# ---------- התחברות ----------

def auth_url() -> str:
    params = {
        "client_id": GOOGLE_CLIENT_ID,
        "redirect_uri": REDIRECT_URI,
        "response_type": "code",
        "scope": " ".join(SCOPES),
        "access_type": "offline",
        "prompt": "consent",
    }
    return "https://accounts.google.com/o/oauth2/v2/auth?" + urlencode(params)


def extract_code(text: str) -> str | None:
    """מוציא את הקוד מהכתובת של localhost שהמשתמש מדביק."""
    m = re.search(r"https?://localhost\S*", text)
    if not m:
        return None
    qs = parse_qs(urlparse(m.group(0)).query)
    return qs.get("code", [None])[0]


async def exchange_code(code: str) -> None:
    async with httpx.AsyncClient(timeout=30) as c:
        r = await c.post(TOKEN_URL, data={
            "code": code,
            "client_id": GOOGLE_CLIENT_ID,
            "client_secret": GOOGLE_CLIENT_SECRET,
            "redirect_uri": REDIRECT_URI,
            "grant_type": "authorization_code",
        })
    r.raise_for_status()
    tok = r.json()
    if "refresh_token" not in tok:
        raise RuntimeError("גוגל לא החזיר refresh_token. נסה/י שוב /google")
    tok["expires_at"] = time.time() + tok.get("expires_in", 3600) - 60
    db.set_setting("google_token", json.dumps(tok))


async def _access_token() -> str:
    raw = db.get_setting("google_token")
    if not raw:
        raise NotConnected()
    tok = json.loads(raw)
    if time.time() < tok.get("expires_at", 0):
        return tok["access_token"]
    async with httpx.AsyncClient(timeout=30) as c:
        r = await c.post(TOKEN_URL, data={
            "client_id": GOOGLE_CLIENT_ID,
            "client_secret": GOOGLE_CLIENT_SECRET,
            "refresh_token": tok["refresh_token"],
            "grant_type": "refresh_token",
        })
    if r.status_code in (400, 401):
        # ההרשאה בוטלה או פגה: צריך להתחבר מחדש
        db.set_setting("google_token", None)
        raise NotConnected()
    r.raise_for_status()
    new = r.json()
    tok["access_token"] = new["access_token"]
    tok["expires_at"] = time.time() + new.get("expires_in", 3600) - 60
    db.set_setting("google_token", json.dumps(tok))
    return tok["access_token"]


async def _request(method: str, url: str, **kw) -> dict:
    token = await _access_token()
    async with httpx.AsyncClient(timeout=30) as c:
        r = await c.request(method, url, headers={"Authorization": f"Bearer {token}"}, **kw)
    r.raise_for_status()
    return r.json() if r.content else {}


# ---------- יומן גוגל ----------

def _parse_g_time(t: dict) -> tuple[datetime, bool]:
    if "dateTime" in t:
        return datetime.fromisoformat(t["dateTime"].replace("Z", "+00:00")).astimezone(TZ), False
    d = datetime.fromisoformat(t["date"])
    return d.replace(tzinfo=TZ), True


async def _work_calendar_id() -> str | None:
    """מזהה היומן "עבודה" בגוגל (אליו קיצור הדרך באייפון מעתיק את פגישות אאוטלוק)."""
    data = await _request("GET", "https://www.googleapis.com/calendar/v3/users/me/calendarList")
    for c in data.get("items", []):
        if c.get("summary", "").strip() == WORK_CALENDAR_NAME:
            return c["id"]
    return None


async def _list_calendar(cal_id: str, start: datetime, end: datetime, source: str) -> list[dict]:
    url = f"https://www.googleapis.com/calendar/v3/calendars/{quote(cal_id, safe='')}/events"
    data = await _request("GET", url, params={
        "timeMin": start.isoformat(),
        "timeMax": end.isoformat(),
        "singleEvents": "true",
        "orderBy": "startTime",
        "maxResults": 250,
    })
    out = []
    for e in data.get("items", []):
        if e.get("status") == "cancelled":
            continue
        s, all_day = _parse_g_time(e["start"])
        en, _ = _parse_g_time(e["end"])
        out.append({"title": e.get("summary", "(ללא כותרת)"), "start": s, "end": en,
                    "all_day": all_day, "location": e.get("location", ""), "source": source})
    return out


async def list_events(start: datetime, end: datetime) -> list[dict]:
    """היומן הראשי (פרטי) + היומן "עבודה" אם קיים (מסומן כיומן עבודה)."""
    events = await _list_calendar("primary", start, end, "google")
    work_id = await _work_calendar_id()
    if work_id:
        events += await _list_calendar(work_id, start, end, "outlook")
    return events


async def add_event(title: str, start: datetime, end: datetime | None = None,
                    location: str = "", description: str = "", all_day: bool = False) -> dict:
    if all_day:
        body = {"start": {"date": start.date().isoformat()},
                "end": {"date": (start.date() + timedelta(days=1)).isoformat()}}
    else:
        end = end or start + timedelta(hours=1)
        body = {"start": {"dateTime": start.isoformat(), "timeZone": "Asia/Jerusalem"},
                "end": {"dateTime": end.isoformat(), "timeZone": "Asia/Jerusalem"}}
    body["summary"] = title
    if location:
        body["location"] = location
    if description:
        body["description"] = description
    return await _request("POST", CAL, json=body)


# ---------- Gmail ----------

def _decode(data: str) -> str:
    return base64.urlsafe_b64decode(data + "=" * (-len(data) % 4)).decode("utf-8", errors="ignore")


def _body_text(payload: dict) -> str:
    """מחלץ טקסט מהמייל (מעדיף text/plain, אחרת מנקה HTML)."""
    plain, html = [], []

    def walk(p):
        mime = p.get("mimeType", "")
        data = p.get("body", {}).get("data")
        if data and mime == "text/plain":
            plain.append(_decode(data))
        elif data and mime == "text/html":
            html.append(_decode(data))
        for sub in p.get("parts", []) or []:
            walk(sub)

    walk(payload)
    if plain:
        return "\n".join(plain)
    text = " ".join(html)
    text = re.sub(r"(?is)<(script|style).*?</\1>", " ", text)
    text = re.sub(r"<[^>]+>", " ", text)
    text = re.sub(r"&nbsp;", " ", text)
    return re.sub(r"\s+", " ", text)


async def recent_messages(days: int = 2, limit: int = 40) -> list[dict]:
    """מיילים חדשים שעוד לא נבדקו (בלי קידומי מכירות ורשתות חברתיות)."""
    q = f"newer_than:{days}d -category:promotions -category:social"
    data = await _request("GET", f"{GMAIL}/messages", params={"q": q, "maxResults": limit})
    out = []
    for m in data.get("messages", []):
        if db.is_seen(m["id"]):
            continue
        full = await _request("GET", f"{GMAIL}/messages/{m['id']}", params={"format": "full"})
        headers = {h["name"].lower(): h["value"] for h in full["payload"].get("headers", [])}
        out.append({
            "id": m["id"],
            "from": headers.get("from", ""),
            "subject": headers.get("subject", ""),
            "date": headers.get("date", ""),
            "text": _body_text(full["payload"])[:1500],
        })
    return out
