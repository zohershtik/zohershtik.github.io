"""חישובי זמנים: מתי מותר לשלוח תזכורת לכל הקשר."""
from datetime import datetime, timedelta

from config import HOURS, TZ

DAY_NAMES = ["שני", "שלישי", "רביעי", "חמישי", "שישי", "שבת", "ראשון"]


def now() -> datetime:
    return datetime.now(TZ).replace(second=0, microsecond=0)


def parse(s: str | None) -> datetime | None:
    if not s:
        return None
    dt = datetime.fromisoformat(s)
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=TZ)
    return dt.astimezone(TZ)


def fmt(dt: datetime | None) -> str:
    if dt is None:
        return ""
    today = now().date()
    d = dt.date()
    if d == today:
        day = "היום"
    elif d == today + timedelta(days=1):
        day = "מחר"
    elif 0 < (d - today).days < 7:
        day = f"יום {DAY_NAMES[dt.weekday()]}"
    else:
        day = dt.strftime("%d/%m")
    return f"{day} {dt:%H:%M}"


def is_allowed(context: str, dt: datetime) -> bool:
    window = HOURS.get(context, {}).get(dt.weekday())
    if not window:
        return False
    start, end = window
    return start <= dt.hour < end


def next_allowed(context: str, dt: datetime) -> datetime:
    """הזמן הקרוב ביותר (מ-dt והלאה) שבו מותר לשלוח תזכורת להקשר הזה."""
    dt = dt.astimezone(TZ)
    for offset in range(8):
        day = (dt + timedelta(days=offset)).date()
        window = HOURS.get(context, {}).get(day.weekday())
        if not window:
            continue
        start, end = window
        start_dt = datetime(day.year, day.month, day.day, start, tzinfo=TZ)
        end_dt = datetime(day.year, day.month, day.day, end, tzinfo=TZ)
        if offset == 0:
            if dt < start_dt:
                return start_dt
            if dt < end_dt:
                return dt
        else:
            return start_dt
    return dt  # לא אמור לקרות אם יש לפחות חלון אחד בשבוע


def tomorrow_start(context: str) -> datetime:
    t = now() + timedelta(days=1)
    return next_allowed(context, t.replace(hour=0, minute=0))
