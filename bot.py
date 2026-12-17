"""בוט המשימות: טלגרם, תזכורות וסיכום בוקר."""
import logging
import os
import tempfile
from datetime import datetime, time, timedelta

from telegram import Update
from telegram.constants import ParseMode
from telegram.ext import (Application, CallbackQueryHandler, CommandHandler, ContextTypes,
                          MessageHandler, filters)

import ai
import calendars
import db
import email_scan
import google_api
import ics
from config import (ALLOWED_USER_ID, EMAIL_SCAN_HOURS, MORNING_HOUR, MORNING_MINUTE,
                    OPENAI_API_KEY, TELEGRAM_TOKEN, TRANSCRIBE_MODEL, TZ)
from timeutils import fmt, is_allowed, next_allowed, now, tomorrow_start
from vcard import parse_vcf
from views import escape, morning_summary, reminder_text, task_buttons, task_line
from telegram import InlineKeyboardButton, InlineKeyboardMarkup

logging.basicConfig(format="%(asctime)s %(levelname)s %(message)s", level=logging.INFO)
logging.getLogger("httpx").setLevel(logging.WARNING)
log = logging.getLogger("taskbot")

HTML = ParseMode.HTML


def allowed(update: Update) -> bool:
    return update.effective_user and update.effective_user.id == ALLOWED_USER_ID


# ---------- פקודות ----------

async def start(update: Update, ctx: ContextTypes.DEFAULT_TYPE):
    if not allowed(update):
        await update.message.reply_text(f"הבוט פרטי. המזהה שלך: {update.effective_user.id}")
        return
    await update.message.reply_text(
        "היי! אני עוזר המשימות שלך 👋\n\n"
        "פשוט כתוב/י לי או שלח/י הקלטה, למשל:\n"
        "• תזכיר לי ביום ראשון בבוקר לבדוק את החשבון של רב בריח\n"
        "• משה צריך להעביר תוכניות עד חמישי, טלפון 0501234567\n"
        "• לקנות מתנה ליום הולדת עד שישי\n"
        "• תדחה את זה למחר\n\n"
        "פקודות:\n"
        "/today סיכום להיום\n/work משימות עבודה\n/home משימות בית\n"
        "/waiting מחכה לאחרים\n/all כל המשימות\n/contacts אנשי קשר\n"
        "/calendar היומן להיום ומחר\n/scan סריקת מייל עכשיו\n/status מצב החיבורים\n\n"
        "חיבורים: /google (מייל + יומן גוגל) · /outlook (יומן עבודה)\n\n"
        "📇 כדי לשמור איש קשר: 📎 ← איש קשר")


async def send_list(update: Update, tasks, title: str, buttons: bool = True):
    if not tasks:
        await update.message.reply_text(f"{title}\nאין משימות פתוחות 🎉")
        return
    await update.message.reply_text(f"<b>{title}</b> ({len(tasks)})", parse_mode=HTML)
    if buttons and len(tasks) <= 15:
        for t in tasks:
            await update.message.reply_text(task_line(t), parse_mode=HTML, reply_markup=task_buttons(t))
    else:
        await update.message.reply_text("\n".join(task_line(t) for t in tasks), parse_mode=HTML)


async def cmd_work(update: Update, ctx):
    if allowed(update):
        await send_list(update, db.open_tasks("work", waiting=False), "💼 משימות עבודה")


async def cmd_home(update: Update, ctx):
    if allowed(update):
        await send_list(update, db.open_tasks("home", waiting=False), "🏠 משימות בית")


async def cmd_waiting(update: Update, ctx):
    if allowed(update):
        await send_list(update, db.open_tasks(waiting=True), "⏳ מחכה לאחרים")


async def cmd_all(update: Update, ctx):
    if allowed(update):
        await send_list(update, db.open_tasks(), "📋 כל המשימות", buttons=False)


async def summary_text() -> str:
    include_work = now().weekday() not in (4, 5)  # בשישי-שבת בלי עבודה
    start = now().replace(hour=0, minute=0)
    evs, errors = await calendars.events(start, start + timedelta(days=1))
    return morning_summary(db.open_tasks(), include_work, evs, errors)


async def cmd_today(update: Update, ctx):
    if allowed(update):
        await update.message.reply_text(await summary_text(), parse_mode=HTML)


async def cmd_calendar(update: Update, ctx):
    if not allowed(update):
        return
    if not (google_api.connected() or calendars.outlook_url()):
        await update.message.reply_text("אין יומן מחובר. /google ליומן גוגל, /outlook ליומן העבודה")
        return
    start = now().replace(hour=0, minute=0)
    out = []
    for i, label in enumerate(["היום", "מחר"]):
        evs, errors = await calendars.events(start + timedelta(days=i), start + timedelta(days=i + 1))
        out.append(f"<b>📅 {label}</b>")
        out.extend(escape(calendars.event_line(e)) for e in evs)
        if not evs:
            out.append("אין אירועים")
        out.extend(f"⚠️ {escape(e)}" for e in errors if i == 0)
        out.append("")
    await update.message.reply_text("\n".join(out), parse_mode=HTML)


# ---------- חיבורים ----------

async def cmd_google(update: Update, ctx):
    if not allowed(update):
        return
    if not google_api.configured():
        await update.message.reply_text(
            "חסרים GOOGLE_CLIENT_ID ו-GOOGLE_CLIENT_SECRET ב-Variables של Railway. ראה/י את המדריך.")
        return
    await update.message.reply_text(
        "🔗 <b>חיבור לגוגל</b>\n\n"
        f"1. פתח/י את <a href=\"{google_api.auth_url()}\">הקישור הזה</a> והתחבר/י עם zoherstik@gmail.com\n"
        "2. אם מופיע \"Google hasn't verified this app\", לוחצים Advanced ואז Go to ... (unsafe). "
        "זו האפליקציה שלך, אז זה בסדר.\n"
        "3. מאשרים את ההרשאות.\n"
        "4. בסוף ייפתח דף שגיאה (\"This site can't be reached\"). זה תקין!\n"
        "5. מעתיקים את <b>כל הכתובת</b> מהשורה של הדפדפן (מתחילה ב-http://localhost) ושולחים לי אותה כאן.",
        parse_mode=HTML, disable_web_page_preview=True)


async def handle_google_code(update: Update, code: str):
    try:
        await google_api.exchange_code(code)
    except Exception as e:  # noqa: BLE001
        log.exception("google auth")
        await update.message.reply_text(f"❌ החיבור נכשל: {e}\nנסה/י שוב /google")
        return
    await update.message.reply_text(
        "✅ גוגל מחובר! מעכשיו:\n• היומן הפרטי יופיע בסיכום הבוקר ואפשר לקבוע בו אירועים\n"
        f"• אסרוק את המייל כל {EMAIL_SCAN_HOURS} שעות ואשאל אותך על חשבונות וחידושים\n\n"
        "שולח/ת /scan כדי לסרוק עכשיו.")


async def cmd_outlook(update: Update, ctx):
    if not allowed(update):
        return
    arg = " ".join(ctx.args).strip() if ctx.args else ""
    if arg.lower() in ("off", "בטל", "remove"):
        db.set_setting("outlook_ics", None)
        await update.message.reply_text("יומן אאוטלוק נותק")
        return
    if not arg.startswith(("http", "webcal")):
        await update.message.reply_text(
            "שלח/י: /outlook ואחריו קישור ה-ICS של יומן העבודה.\n"
            "את הקישור מקבלים ב-Outlook באינטרנט: הגדרות ⚙ ← לוח שנה ← לוחות שנה משותפים ← "
            "פרסום לוח שנה ← \"יכול להציג את כל הפרטים\" ← פרסם ← מעתיקים את קישור ה-ICS.")
        return
    start = now().replace(hour=0, minute=0)
    try:
        evs = await ics.fetch_events(arg, start, start + timedelta(days=7))
    except Exception:  # noqa: BLE001
        log.exception("outlook link")
        await update.message.reply_text("❌ לא הצלחתי לקרוא את הקישור. בדוק/י שהעתקת את קישור ה-ICS (לא HTML).")
        return
    db.set_setting("outlook_ics", arg)
    try:
        await update.message.delete()  # מוחק את ההודעה עם הקישור הסודי
    except Exception:  # noqa: BLE001
        pass
    await update.message.chat.send_message(
        f"✅ יומן העבודה מחובר (קריאה בלבד). מצאתי {len(evs)} אירועים בשבוע הקרוב.\n"
        "מחקתי את ההודעה עם הקישור, כי הוא סודי.")


async def cmd_status(update: Update, ctx):
    if not allowed(update):
        return
    g = "✅ מחובר" if google_api.connected() else ("❌ לא מחובר (/google)" if google_api.configured()
                                                  else "❌ חסרים פרטי גוגל ב-Railway")
    o = "✅ מחובר" if calendars.outlook_url() else "❌ לא מחובר (/outlook)"
    await update.message.reply_text(
        f"🔌 מצב חיבורים\nגוגל (מייל + יומן): {g}\nיומן עבודה (אאוטלוק): {o}\n"
        f"אנשי קשר: {db.contacts_count()}\nמשימות פתוחות: {len(db.open_tasks())}")


async def cmd_scan(update: Update, ctx):
    if not allowed(update):
        return
    if not google_api.connected():
        await update.message.reply_text("גוגל לא מחובר. שלח/י /google")
        return
    await update.message.reply_text("🔎 סורק את המייל...")
    found = await run_scan(ctx)
    if found == 0:
        await update.message.reply_text("לא מצאתי חשבונות או חידושים חדשים 👍")


async def cmd_contacts(update: Update, ctx: ContextTypes.DEFAULT_TYPE):
    if not allowed(update):
        return
    query = " ".join(ctx.args) if ctx.args else ""
    if query:
        rows = db.search_contacts(query, limit=20)
        text = "\n".join(f"• {c['name']}: {c['phone']}" for c in rows) or "לא נמצא"
        await update.message.reply_text(f"📇 חיפוש: {query}\n{text}")
        return
    await update.message.reply_text(
        f"📇 שמורים {db.contacts_count()} אנשי קשר.\n\n"
        "לחיפוש: /contacts משה\n"
        "להוספה: 📎 ← איש קשר, ובוחרים מאנשי הקשר בטלפון\n"
        "לייבוא של כולם: שולחים לכאן קובץ ‎.vcf")


async def on_contact(update: Update, ctx: ContextTypes.DEFAULT_TYPE):
    if not allowed(update):
        return
    c = update.message.contact
    name = " ".join(p for p in [c.first_name, c.last_name] if p).strip()
    db.save_contact(name, c.phone_number)
    # משלים טלפון למשימות פתוחות של אותו אדם
    for t in db.open_tasks(waiting=True):
        if t["assignee_name"] and not t["assignee_phone"] and t["assignee_name"] in name:
            db.update_task(t["id"], assignee_name=name, assignee_phone=c.phone_number)
    await update.message.reply_text(f"📇 נשמר: {name} ({c.phone_number})")


async def on_document(update: Update, ctx: ContextTypes.DEFAULT_TYPE):
    if not allowed(update):
        return
    doc = update.message.document
    if not (doc.file_name or "").lower().endswith(".vcf"):
        await update.message.reply_text("כרגע אני יודע לקרוא רק קובצי אנשי קשר (‎.vcf)")
        return
    f = await doc.get_file()
    data = bytes(await f.download_as_bytearray())
    items = parse_vcf(data.decode("utf-8", errors="ignore"))
    if not items:
        await update.message.reply_text("לא מצאתי אנשי קשר עם טלפון בקובץ")
        return
    db.save_contacts_bulk(items)
    await update.message.reply_text(
        f"📇 יובאו {len(items)} אנשי קשר. סה״כ שמורים: {db.contacts_count()}")


# ---------- הודעות חופשיות ----------

async def on_text(update: Update, ctx: ContextTypes.DEFAULT_TYPE):
    if not allowed(update):
        return
    code = google_api.extract_code(update.message.text)
    if code:
        await handle_google_code(update, code)
        return
    await process(update, update.message.text)


async def on_voice(update: Update, ctx: ContextTypes.DEFAULT_TYPE):
    if not allowed(update):
        return
    if not OPENAI_API_KEY:
        await update.message.reply_text("תמלול הקלטות לא מוגדר (חסר OPENAI_API_KEY)")
        return
    from openai import AsyncOpenAI
    voice = update.message.voice or update.message.audio
    f = await voice.get_file()
    with tempfile.TemporaryDirectory() as d:
        path = os.path.join(d, "voice.ogg")
        await f.download_to_drive(path)
        with open(path, "rb") as audio:
            tr = await AsyncOpenAI(api_key=OPENAI_API_KEY).audio.transcriptions.create(
                model=TRANSCRIBE_MODEL, file=audio, language="he")
    await update.message.reply_text(f"🎙️ {tr.text}")
    await process(update, tr.text)


async def process(update: Update, text: str):
    await update.message.chat.send_action("typing")
    try:
        reply = await ai.handle(text)
    except Exception:  # noqa: BLE001
        log.exception("AI error")
        reply = "משהו השתבש, נסה/י שוב בעוד רגע"
    await update.message.reply_text(reply)


# ---------- כפתורים ----------

async def on_button(update: Update, ctx: ContextTypes.DEFAULT_TYPE):
    q = update.callback_query
    if not allowed(update):
        await q.answer()
        return
    parts = q.data.split(":")
    if parts[0] in ("mail_add", "mail_skip"):
        await on_mail_button(q, parts[0], int(parts[1]))
        return
    action, task_id = parts[0], int(parts[1])
    t = db.get_task(task_id)
    if not t:
        await q.answer("המשימה לא נמצאה")
        return
    if action == "done":
        db.complete_task(task_id)
        await q.answer("כל הכבוד! ✅")
        await q.edit_message_text(f"✅ <s>{t['title']}</s>", parse_mode=HTML)
    elif action == "snooze":
        when = next_allowed(t["context"], now() + timedelta(hours=1)) if parts[2] == "1h" \
            else tomorrow_start(t["context"])
        db.update_task(task_id, remind_at=when.isoformat())
        await q.answer(f"נדחה ל{fmt(when)}")
        await q.edit_message_text(f"⏰ {t['title']}\nתזכורת: {fmt(when)}")


async def on_mail_button(q, action: str, item_id: int):
    it = db.get_email_item(item_id)
    if not it or it["status"] != "pending":
        await q.answer("כבר טופל")
        return
    if action == "mail_skip":
        db.set_email_item_status(item_id, "ignored")
        await q.answer("התעלמתי")
        await q.edit_message_text(f"✖️ {it['title']}")
        return
    due = None
    if it["due_date"]:
        try:
            due = datetime.fromisoformat(it["due_date"][:10]).replace(hour=9, tzinfo=TZ)
        except ValueError:
            due = None
    # תזכורת 3 ימים לפני המועד בערב. אם המועד קרוב או עבר: בהקדם. בלי מועד: מחר.
    if due:
        remind = (due - timedelta(days=3)).replace(hour=19, minute=0)
        if remind < now():
            remind = now()
    else:
        remind = tomorrow_start("home")
    remind = next_allowed("home", remind)
    notes = " · ".join(x for x in [it["company"], it["amount"]] if x)
    task_id = db.add_task(title=it["title"], context="home", priority="important",
                          due_at=due.isoformat() if due else None, remind_at=remind.isoformat(),
                          notes=notes or None)
    db.set_email_item_status(item_id, "added")
    await q.answer("נוסף ✅")
    await q.edit_message_text(f"✅ נוספה משימה #{task_id}: {it['title']}\n🔔 תזכורת: {fmt(remind)}")


# ---------- משימות מתוזמנות ----------

async def run_scan(ctx) -> int:
    try:
        ids = await email_scan.scan()
    except google_api.NotConnected:
        await ctx.bot.send_message(ALLOWED_USER_ID, "⚠️ החיבור לגוגל פג. שלח/י /google כדי להתחבר מחדש")
        return 0
    except Exception:  # noqa: BLE001
        log.exception("email scan")
        return 0
    for item_id in ids:
        it = db.get_email_item(item_id)
        kb = InlineKeyboardMarkup([[
            InlineKeyboardButton("➕ הוסף משימה", callback_data=f"mail_add:{item_id}"),
            InlineKeyboardButton("✖️ התעלם", callback_data=f"mail_skip:{item_id}"),
        ]])
        await ctx.bot.send_message(ALLOWED_USER_ID, email_scan.item_text(it), parse_mode=HTML,
                                   reply_markup=kb)
    return len(ids)


async def scheduled_scan(ctx: ContextTypes.DEFAULT_TYPE):
    if 8 <= now().hour < 21 and google_api.connected():  # לא מעיר בלילה
        await run_scan(ctx)

async def check_reminders(ctx: ContextTypes.DEFAULT_TYPE):
    n = now()
    for t in db.due_reminders(n):
        if is_allowed(t["context"], n):
            await ctx.bot.send_message(ALLOWED_USER_ID, reminder_text(t), parse_mode=HTML,
                                       reply_markup=task_buttons(t))
            db.update_task(t["id"], reminded=1)
        else:
            # מחוץ לשעות של ההקשר: דוחים לחלון הבא
            later = next_allowed(t["context"], n)
            db.update_task(t["id"], remind_at=later.isoformat())


async def send_morning(ctx: ContextTypes.DEFAULT_TYPE):
    await ctx.bot.send_message(ALLOWED_USER_ID, await summary_text(), parse_mode=HTML)


def main():
    db.init()
    app = Application.builder().token(TELEGRAM_TOKEN).build()
    app.add_handler(CommandHandler(["start", "help"], start))
    app.add_handler(CommandHandler("today", cmd_today))
    app.add_handler(CommandHandler("work", cmd_work))
    app.add_handler(CommandHandler("home", cmd_home))
    app.add_handler(CommandHandler("waiting", cmd_waiting))
    app.add_handler(CommandHandler("all", cmd_all))
    app.add_handler(CommandHandler("contacts", cmd_contacts))
    app.add_handler(CommandHandler("calendar", cmd_calendar))
    app.add_handler(CommandHandler("google", cmd_google))
    app.add_handler(CommandHandler("outlook", cmd_outlook))
    app.add_handler(CommandHandler("status", cmd_status))
    app.add_handler(CommandHandler("scan", cmd_scan))
    app.add_handler(CallbackQueryHandler(on_button))
    app.add_handler(MessageHandler(filters.VOICE | filters.AUDIO, on_voice))
    app.add_handler(MessageHandler(filters.CONTACT, on_contact))
    app.add_handler(MessageHandler(filters.Document.ALL, on_document))
    app.add_handler(MessageHandler(filters.TEXT & ~filters.COMMAND, on_text))
    app.job_queue.run_repeating(check_reminders, interval=60, first=10)
    app.job_queue.run_daily(send_morning, time=time(MORNING_HOUR, MORNING_MINUTE, tzinfo=TZ))
    app.job_queue.run_repeating(scheduled_scan, interval=EMAIL_SCAN_HOURS * 3600, first=120)
    log.info("Bot started")
    app.run_polling()


if __name__ == "__main__":
    main()
