"""קריאת יומן אאוטלוק מקישור ICS (קריאה בלבד), כולל אירועים חוזרים."""
import re
from datetime import datetime, timedelta, timezone
from zoneinfo import ZoneInfo

import httpx
from dateutil.rrule import rrulestr

from config import TZ

# אאוטלוק משתמש בשמות אזורי זמן של Windows
WINDOWS_TZ = {
    "israel standard time": "Asia/Jerusalem",
    "jerusalem standard time": "Asia/Jerusalem",
    "utc": "UTC",
    "coordinated universal time": "UTC",
    "gmt standard time": "Europe/London",
    "w. europe standard time": "Europe/Berlin",
    "central europe standard time": "Europe/Budapest",
    "romance standard time": "Europe/Paris",
    "eastern standard time": "America/New_York",
    "pacific standard time": "America/Los_Angeles",
}


def _tz(name: str | None):
    if not name:
        return TZ
    name = name.strip('"')
    mapped = WINDOWS_TZ.get(name.lower())
    try:
        return ZoneInfo(mapped or name)
    except Exception:  # noqa: BLE001
        return TZ


def _unfold(text: str) -> list[str]:
    lines = []
    for raw in text.replace("\r\n", "\n").split("\n"):
        if raw.startswith((" ", "\t")) and lines:
            lines[-1] += raw[1:]
        else:
            lines.append(raw)
    return lines


def _prop(line: str) -> tuple[str, dict, str]:
    head, _, value = line.partition(":")
    parts = head.split(";")
    params = {}
    for p in parts[1:]:
        k, _, v = p.partition("=")
        params[k.upper()] = v
    return parts[0].upper(), params, value


def _dt(params: dict, value: str) -> tuple[datetime, bool]:
    value = value.strip()
    if params.get("VALUE") == "DATE" or re.fullmatch(r"\d{8}", value):
        d = datetime.strptime(value[:8], "%Y%m%d")
        return d.replace(tzinfo=TZ), True
    if value.endswith("Z"):
        return datetime.strptime(value, "%Y%m%dT%H%M%SZ").replace(tzinfo=timezone.utc), False
    return datetime.strptime(value[:15], "%Y%m%dT%H%M%S").replace(tzinfo=_tz(params.get("TZID"))), False


def _text(v: str) -> str:
    return v.replace("\\n", " ").replace("\\,", ",").replace("\\;", ";").strip()


def parse_events(text: str, start: datetime, end: datetime) -> list[dict]:
    raw_events, cur = [], None
    for line in _unfold(text):
        if line == "BEGIN:VEVENT":
            cur = {"exdates": []}
        elif line == "END:VEVENT" and cur is not None:
            raw_events.append(cur)
            cur = None
        elif cur is not None and ":" in line:
            name, params, value = _prop(line)
            if name == "DTSTART":
                cur["DTSTART"], cur["all_day"] = _dt(params, value)
            elif name == "DTEND":
                cur["DTEND"] = _dt(params, value)[0]
            elif name == "EXDATE":
                for v in value.split(","):
                    cur["exdates"].append(_dt(params, v)[0])
            elif name == "RECURRENCE-ID":
                cur["RECURRENCE-ID"] = _dt(params, value)[0]
            elif name in ("SUMMARY", "LOCATION", "UID", "RRULE", "STATUS"):
                cur[name] = value

    # מופעים שהוזזו או שונו (RECURRENCE-ID) מחליפים את המופע המקורי
    overridden = {(e.get("UID"), e["RECURRENCE-ID"]) for e in raw_events if "RECURRENCE-ID" in e}

    out = []
    for e in raw_events:
        if "DTSTART" not in e or e.get("STATUS", "").upper() == "CANCELLED":
            continue
        s = e["DTSTART"]
        all_day = e.get("all_day", False)
        duration = (e.get("DTEND") or (s + (timedelta(days=1) if all_day else timedelta(hours=1)))) - s
        if "RRULE" in e and "RECURRENCE-ID" not in e:
            rule = rrulestr(e["RRULE"], dtstart=s, forceset=True)
            for ex in e["exdates"]:
                rule.exdate(ex.astimezone(s.tzinfo))
            starts = rule.between(start - duration, end, inc=True)
            moved = [o for (u, o) in overridden if u == e.get("UID")]
            starts = [x for x in starts if not any(abs((x - o).total_seconds()) < 60 for o in moved)]
        else:
            starts = [s] if (s < end and s + duration > start) else []
        for st in starts:
            out.append({
                "title": _text(e.get("SUMMARY", "(ללא כותרת)")),
                "start": st.astimezone(TZ),
                "end": (st + duration).astimezone(TZ),
                "all_day": all_day,
                "location": _text(e.get("LOCATION", "")),
                "source": "outlook",
            })
    out.sort(key=lambda x: x["start"])
    return out


_cache: dict = {"url": None, "at": None, "text": ""}


async def fetch_events(url: str, start: datetime, end: datetime) -> list[dict]:
    """מוריד את היומן (עם מטמון של 10 דקות) ומחזיר אירועים בטווח."""
    n = datetime.now(TZ)
    url = url.strip().replace("webcal://", "https://")
    if _cache["url"] != url or not _cache["at"] or n - _cache["at"] > timedelta(minutes=10):
        async with httpx.AsyncClient(timeout=30, follow_redirects=True) as c:
            r = await c.get(url)
        r.raise_for_status()
        _cache.update(url=url, at=n, text=r.text)
    return parse_events(_cache["text"], start, end)

