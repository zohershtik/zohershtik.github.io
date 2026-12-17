"""הגדרות הבוט. את הערכים הסודיים מגדירים כמשתני סביבה ב-Railway."""
import os
from zoneinfo import ZoneInfo

# --- סודות (משתני סביבה) ---
TELEGRAM_TOKEN = os.environ.get("TELEGRAM_TOKEN", "")
ANTHROPIC_API_KEY = os.environ.get("ANTHROPIC_API_KEY", "")
OPENAI_API_KEY = os.environ.get("OPENAI_API_KEY", "")  # לתמלול הקלטות (לא חובה)
# מזהה הטלגרם שלך. רק את/ה תוכל/י להשתמש בבוט
ALLOWED_USER_ID = int(os.environ.get("ALLOWED_USER_ID", "0"))

CLAUDE_MODEL = os.environ.get("CLAUDE_MODEL", "claude-sonnet-5-5")
# מודל זול ומהיר לסריקת מיילים
CLAUDE_FAST_MODEL = os.environ.get("CLAUDE_FAST_MODEL", "claude-haiku-5-5")

# --- גוגל (Gmail + יומן) ---
GOOGLE_CLIENT_ID = os.environ.get("GOOGLE_CLIENT_ID", "")
GOOGLE_CLIENT_SECRET = os.environ.get("GOOGLE_CLIENT_SECRET", "")
# קישור ICS של יומן אאוטלוק (אפשר גם לשלוח לבוט: /outlook קישור)
OUTLOOK_ICS_URL = os.environ.get("OUTLOOK_ICS_URL", "")
# כל כמה שעות לסרוק את המייל
# שם היומן בגוגל שאליו קיצור הדרך באייפון מעתיק את פגישות העבודה
WORK_CALENDAR_NAME = os.environ.get("WORK_CALENDAR_NAME", "עבודה")
EMAIL_SCAN_HOURS = int(os.environ.get("EMAIL_SCAN_HOURS", "3"))
TRANSCRIBE_MODEL = os.environ.get("TRANSCRIBE_MODEL", "whisper-1")

# ב-Railway מחברים Volume לתיקייה /data כדי שהמשימות לא יימחקו בכל עדכון
DB_PATH = os.environ.get("DB_PATH", "/data/tasks.db" if os.path.isdir("/data") else "tasks.db")

TZ = ZoneInfo("Asia/Jerusalem")

# --- שעות לכל הקשר ---
# ימים לפי פייתון: 0=שני 1=שלישי 2=רביעי 3=חמישי 4=שישי 5=שבת 6=ראשון
# לכל יום: (שעת התחלה, שעת סיום). יום שלא מופיע = אין תזכורות באותו יום.
HOURS = {
    "work": {
        6: (7, 18), 0: (7, 18), 1: (7, 18), 2: (7, 18), 3: (7, 18),
    },
    "home": {
        6: (18, 22), 0: (18, 22), 1: (18, 22), 2: (18, 22), 3: (18, 22),
        4: (8, 22), 5: (8, 22),
    },
}

# סיכום בוקר
MORNING_HOUR = int(os.environ.get("MORNING_HOUR", "7"))
MORNING_MINUTE = int(os.environ.get("MORNING_MINUTE", "0"))

CONTEXT_NAMES = {"work": "עבודה", "home": "בית"}
PRIORITY_NAMES = {"urgent": "דחוף", "important": "חשוב", "normal": "רגיל"}
PRIORITY_ICONS = {"urgent": "🔴", "important": "🟠", "normal": "⚪"}
