"""Monthly summary of the whole kollel, e-mailed on the 28th of every Hebrew month.

Settings (Render -> Environment):
  REPORT_EMAIL     where to send (one or more addresses, comma separated)
  SMTP_USER        the SMTP login (Gmail: the address; Brevo: the login shown under SMTP & API)
  SMTP_FROM        the sender address shown on the e-mail (default: SMTP_USER). Must be a verified sender.
  SMTP_PASSWORD    a Gmail "app password" (16 letters) - not the normal Gmail password
  SMTP_HOST / SMTP_PORT   default smtp.gmail.com / 587
  (the night summary goes out on the morning the night month closes - the 29th)
  REPORT_HOUR      hour to send at (default 8:00)
"""
import csv
import io
import os
import smtplib
import threading
import time
from email.message import EmailMessage
from html import escape

import db
import hebcal
import schedule

REPORT_HOUR = int(os.environ.get("REPORT_HOUR", 8))
CHECK_EVERY_SECONDS = 15 * 60


def settings():
    return {
        "to": [a.strip() for a in os.environ.get("REPORT_EMAIL", "").split(",") if a.strip()],
        "user": os.environ.get("SMTP_USER", ""),
        "from": os.environ.get("SMTP_FROM", "") or os.environ.get("SMTP_USER", ""),
        "password": os.environ.get("SMTP_PASSWORD", "").replace(" ", ""),
        "host": os.environ.get("SMTP_HOST", "smtp.gmail.com"),
        "port": int(os.environ.get("SMTP_PORT", 587)),
    }


def enabled():
    s = settings()
    return bool(s["to"] and s["user"] and s["password"])


# The end-of-month comparison summaries (each one a separate e-mail): (percent bonus, zrizin makdimim, title).
# zrizin "no_meron": the early +10 is not counted on the nights the avrech went to Meron.
VARIANTS = [
    (False, False, "בלי בונוס אחוזי נוכחות ובלי זריזין מקדימים"),
    (True, False, "רק בונוס אחוזי נוכחות"),
    (False, True, "רק זריזין מקדימים"),
    (True, True, "בונוס אחוזי נוכחות וזריזין מקדימים"),
    (True, "no_meron", "בונוס אחוזי נוכחות וזריזין מקדימים בלי לילות מירון"),
    (False, "no_meron", "רק זריזין מקדימים בלי לילות מירון"),
]


def rows_for(hy, hm, until=None, variant=None):
    with db.connect() as c:
        emps = c.execute("SELECT * FROM employees WHERE active=1 ORDER BY name").fetchall()
    out = []
    for e in emps:
        if variant:
            s = schedule.month_summary(e, hy, hm, until=until, percent=variant[0], early=variant[1])
        else:
            s = schedule.month_summary(e, hy, hm, until=until)
        out.append((e, s))
    return out


def totals(rows):
    keys = ("kollel", "meron", "gifts", "total", "jerusalem", "ohr_hatzadik")
    out = dict.fromkeys(keys, 0.0)
    for _e, s in rows:
        sp = schedule.payer_split(s)
        if sp:
            for k in keys:
                out[k] += sp[k]
    return {k: round(v, 2) for k, v in out.items()}


def build(hy, hm, until=None, variant=None):
    """(subject, html, csv_text) for one Hebrew month. variant: one of VARIANTS (else as chosen for the month)."""
    month = f"{hebcal.month_name(hm, hy, 'he')} {hy}"
    rows = rows_for(hy, hm, until, variant)
    first, last = schedule.night_month_range(hy, hm)
    upto = f" ({hebcal.format_date(first, 'he')} עד {hebcal.format_date(last, 'he')})"
    if until and until < last:
        upto += f" נכון ל{hebcal.format_date(until, 'he')}"
    t = totals(rows)
    not_eligible = [e["name"] for e, s in rows if e["role"] == "employee" and not s["eligible"]]
    removed = [e["name"] for e, _ in rows if schedule.removed_by_rule(e, until or schedule.night_month_range(hy, hm)[1])]

    th = 'style="background:#e8edf3;padding:6px 8px;border:1px solid #c9d1db;text-align:right"'
    td = 'style="padding:5px 8px;border:1px solid #dde3ea;text-align:right"'
    tdb = 'style="padding:6px 10px;border:1px solid #dde3ea;text-align:right;font-weight:bold"'
    money = lambda x: f"{x:,.0f}"

    summary = f"""<table style="border-collapse:collapse;margin:8px 0 16px" dir="rtl">
<tr><td {td}>סך הכל כולל</td><td {tdb}>{money(t["kollel"])} ש"ח</td></tr>
<tr><td {td}>סך הכל מירון</td><td {tdb}>{money(t["meron"])} ש"ח</td></tr>
{f'<tr><td {td}>בונוסים מיוחדים (לא חלק מהמלגה)</td><td {tdb}>{money(t["gifts"])} ש"ח</td></tr>' if t["gifts"] else ""}
<tr><td {td}>סך הכל, הכל ביחד</td><td {tdb}>{money(t["total"])} ש"ח</td></tr>
<tr><td {td}>לשלוח לכולל חצות ירושלים, סניף צפת</td><td {tdb}>{money(t["jerusalem"])} ש"ח</td></tr>
<tr><td {td}>הוצאות כולל חצות אור הצדיק מגן אברהם</td><td {tdb}>{money(t["ohr_hatzadik"])} ש"ח</td></tr>
</table>"""

    lines = []
    for e, s in rows:
        sp = schedule.payer_split(s) or {"kollel": 0, "meron": 0, "total": 0}
        hours = s["present_min"] / 60
        kollel = money(sp["kollel"]) if s["eligible"] else f'<span style="color:#b00020">0</span>'
        lines.append(
            f"<tr><td {td}>{escape(e['name'])}</td><td {td}>{round(s['percent'] * 100)}%</td>"
            f"<td {td}>{hours:.1f}</td><td {td}>{s['nights']}</td><td {td}>{s['whole']}</td><td {td}>{s['early']}</td>"
            f"<td {td}>{s['meron_nights']}</td><td {td}>{s['percent_bonus']}</td>"
            f"<td {td}>{kollel}</td><td {td}>{money(sp['meron'])}</td><td {td}><b>{money(sp['total'])}</b></td></tr>")

    html = f"""<div dir="rtl" style="font-family:Arial,sans-serif;font-size:14px;color:#222">
<h2 style="color:#1f3a5f;margin:0 0 8px">סיכום חודש {month}{upto}</h2>
{f'<p style="margin:0 0 10px;font-weight:bold;color:#1f3a5f">סיכום: {variant[2]}</p>' if variant else
 f"""<p style="margin:0 0 10px;font-weight:bold;color:{'#1f3a5f' if schedule.bonuses_on(hy, hm) else '#b00020'}">{'החישוב כולל בונוס אחוזי נוכחות ותוספת זריזין מקדימים' if schedule.bonuses_on(hy, hm) else 'החישוב ללא בונוס אחוזי נוכחות וללא תוספת זריזין מקדימים'}</p>"""}
{summary}
<h3 style="color:#1f3a5f;margin:12px 0 6px">נוכחות לפי אברך</h3>
<table style="border-collapse:collapse" dir="rtl">
<tr><th {th}>שם</th><th {th}>נוכחות</th><th {th}>שעות</th><th {th}>לילות</th><th {th}>שלמים</th>
<th {th}>זריזין מקדימים</th><th {th}>לילות מירון</th><th {th}>בונוס אחוזים</th>
<th {th}>כולל</th><th {th}>מירון</th><th {th}>סה"כ</th></tr>
{''.join(lines)}
</table>
<p style="color:#555">כולל = מלגת כל הלילות, תוספות ובונוס אחוזים. מירון = 35 ש"ח ללילה ו־60 ש"ח לנהיגה.
חלוקה: מירון כולו על כולל חצות ירושלים. בונוס האחוזים כולו על כולל אור הצדיק. השאר חצי חצי.</p>
{"<p><b>מתחת למינימום החודש (0 בעמודת כולל):</b> " + escape(", ".join(not_eligible)) + "</p>" if not_eligible else ""}
{"<p><b>נמחקים לפי כללי הכולל (חודשיים ללא מלגה):</b> " + escape(", ".join(removed)) + "</p>" if removed else ""}
<p style="color:#777">מצורף קובץ לאקסל עם כל הפרטים.</p>
</div>"""

    buf = io.StringIO()
    w = csv.writer(buf)
    w.writerow(["מספר", "שם", "אחוז נוכחות", "שעות", "לילות", "לילות שלמים", "זריזין מקדימים", "לילות מירון",
                "בונוס אחוזים", "עומד במינימום", "כולל", "מירון", "סה\"כ", "חלק ירושלים", "חלק אור הצדיק"])
    for e, s in rows:
        sp = schedule.payer_split(s) or {}
        w.writerow([e["emp_number"], e["name"], round(s["percent"] * 100, 1), round(s["present_min"] / 60, 1),
                    s["nights"], s["whole"], s["early"], s["meron_nights"], s["percent_bonus"],
                    "כן" if s["eligible"] else "לא", sp.get("kollel", ""), sp.get("meron", ""), sp.get("total", ""),
                    sp.get("jerusalem", ""), sp.get("ohr_hatzadik", "")])
    w.writerow([])
    for label, k in (("סך הכל כולל", "kollel"), ("סך הכל מירון", "meron"), ("סך הכל הכל ביחד", "total"),
                     ("לשלוח לכולל חצות ירושלים", "jerusalem"), ("הוצאות כולל אור הצדיק", "ohr_hatzadik")):
        w.writerow(["", label, t[k]])
    subject = f"סיכום כולל חצות - {month}" + (f" - {variant[2]}" if variant else "")
    return subject, html, "\ufeff" + buf.getvalue()


def build_day(hy, hm):
    """(subject, html, csv_text): Kollel Horaah, rosh chodesh to rosh chodesh. Paid by Ohr Hatzadik."""
    month = f"{hebcal.month_name(hm, hy, 'he')} {hy}"
    with db.connect() as c:
        emps = c.execute("SELECT * FROM employees ORDER BY name").fetchall()
    rows = [(e, schedule.day_month_summary(e, hy, hm)) for e in emps if schedule.in_day(e)]
    total = round(sum(s["total"] for _, s in rows), 2)
    days = len(schedule.day_dates(hy, hm))
    th = 'style="background:#e8edf3;padding:6px 8px;border:1px solid #c9d1db;text-align:right"'
    td = 'style="padding:5px 8px;border:1px solid #dde3ea;text-align:right"'
    lines = []
    for e, s in rows:
        if s["vacation"]:
            lines.append(f"<tr><td {td}>{escape(e['name'])}</td><td {td} colspan='5'>אין כולל החודש, ממוצע 3 חודשים</td>"
                         f"<td {td}><b>{s['total']:,.0f}</b></td></tr>")
        else:
            lines.append(f"<tr><td {td}>{escape(e['name'])}</td><td {td}>{round(s['percent'] * 100)}%</td>"
                         f"<td {td}>{s['hours']:.1f}</td><td {td}>{s['days']} / {s['held']}</td><td {td}>{s['kept']}</td>"
                         f"<td {td}>{s['base']:,.0f}</td><td {td}><b>{s['total']:,.0f}</b></td></tr>")
    html = f"""<div dir="rtl" style="font-family:Arial,sans-serif;font-size:14px;color:#222">
<h2 style="color:#1f3a5f;margin:0 0 8px">כולל הוראה, סיכום חודש {month}</h2>
<p>סך הכל לתשלום: <b>{total:,.0f} ש"ח</b>, הכל על ידי כולל אור הצדיק. ימי כולל בחודש: {days}.</p>
<table style="border-collapse:collapse" dir="rtl">
<tr><th {th}>שם</th><th {th}>נוכחות</th><th {th}>שעות</th><th {th}>ימים</th><th {th}>שמירת הזמן</th>
<th {th}>לפי שעות</th><th {th}>סה"כ</th></tr>
{''.join(lines)}
</table>
<p style="color:#555">800 ש"ח לחודש לחלוקה לפי שעות הכולל. 200 ש"ח לחודש לשמירת הזמן, לחלוקה לפי ימי הכולל.
ניסן ותשרי לפי ממוצע שלושת החודשים הקודמים. אב: עד ז' באב לפי נוכחות, ושאר החודש לפי הממוצע.</p>
</div>"""
    buf = io.StringIO()
    w = csv.writer(buf)
    w.writerow(["מספר", "שם", "אחוז נוכחות", "שעות", "ימים", "ימי כולל", "שמירת הזמן", "לפי שעות", "שמירת הזמן (ש\"ח)", "סה\"כ"])
    for e, s in rows:
        w.writerow([e["emp_number"], e["name"], round(s["percent"] * 100, 1), s["hours"], s["days"], s["held"], s["kept"],
                    s["base"], s["keep"], s["total"]])
    w.writerow([])
    w.writerow(["", "סך הכל, על ידי כולל אור הצדיק", total])
    return f"סיכום כולל הוראה - {month}", html, "\ufeff" + buf.getvalue()


def send_day(hy, hm):
    return send(hy, hm, builder=lambda: build_day(hy, hm))


def send(hy, hm, until=None, builder=None, to=None, files=()):
    s = settings()
    if to:
        s["to"] = to
    if not enabled():
        return False, "REPORT_EMAIL, SMTP_USER and SMTP_PASSWORD are not set"
    subject, html, csv_text = builder() if builder else build(hy, hm, until)
    msg = EmailMessage()
    msg["Subject"] = subject
    msg["From"] = s["from"]
    msg["To"] = ", ".join(s["to"])
    msg.set_content("סיכום החודש מצורף. לתצוגה מלאה יש לפתוח את המייל בתצוגת HTML.")
    msg.add_alternative(html, subtype="html")
    if csv_text:
        msg.add_attachment(csv_text.encode("utf-8"), maintype="text", subtype="csv",
                           filename=f"summary-{hy}-{hm}.csv")
    for name, mime, data in files:
        kind, sub = mime.split("/")
        msg.add_attachment(data, maintype=kind, subtype=sub, filename=name)
    try:
        with smtplib.SMTP(s["host"], s["port"], timeout=30) as smtp:
            smtp.starttls()
            smtp.login(s["user"], s["password"])
            smtp.send_message(msg)
    except (smtplib.SMTPException, OSError) as ex:
        return False, str(ex)
    return True, "sent"


BONUS_WAIT_HOUR = 20


def due(now):
    """(hy, hm, today) if the monthly report should go out now, else None."""
    today = now.date()
    hy, hm, hd = hebcal.from_gregorian(today)
    last = schedule.night_month_range(hy, hm)[1]          # the 29th: the night month closes that morning
    if (today == last and now.hour < BONUS_WAIT_HOUR and not schedule.bonuses_chosen(hy, hm)
            and schedule.after_bonus_era(hy, hm)):
        return None                       # waiting for the with / without choice (asked on the line), at most until 20:00
    if today > last or (today == last and now.hour >= REPORT_HOUR):
        return hy, hm, today
    return None


def claim(key):
    with db.connect() as c:
        return c.execute("INSERT OR IGNORE INTO settings(key, value) VALUES (?, 'sending')", (key,)).rowcount


def release(key, info):
    with db.connect() as c:
        c.execute("DELETE FROM settings WHERE key=?", (key,))
    db.set_setting("report_last_error", f"{db.now().isoformat()} {info}")


def run_day_once():
    """On the 1st of a Hebrew month (from REPORT_HOUR): Kollel Horaah summary of the month that just ended."""
    if not enabled():
        return None
    now = db.now()
    hy, hm, hd = hebcal.from_gregorian(now.date())
    if hd != 1 or now.hour < REPORT_HOUR:
        return None
    py, pm = hebcal.prev_month(hy, hm)
    with db.connect() as c:
        anyone = c.execute("SELECT 1 FROM employees WHERE in_day=1 AND active=1").fetchone()
    if not anyone:
        return None
    key = f"report_day_sent_{py}_{pm}"
    if not claim(key):
        return None
    ok, info = send_day(py, pm)
    if ok:
        db.set_setting(key, now.isoformat())
    else:
        release(key, info)
    return ok


def run_moreshet_once():
    """On the 15th of every Gregorian month: Moreshet HaNachal expenses and income, only to MORESHET_EMAIL."""
    import moreshet
    if not enabled() or not moreshet.EMAIL:
        return None
    now = db.now()
    if not moreshet.due(now, REPORT_HOUR):
        return None
    key = f"moreshet_sent_{now.year}_{now.month}"
    if not claim(key):
        return None
    base = os.environ.get("PUBLIC_URL", "") or db.get_setting("public_url", "")
    ok, info = send(0, 0, builder=lambda: moreshet.build(now.date(), base), to=[moreshet.EMAIL])
    if ok:
        db.set_setting(key, now.isoformat())
    else:
        release(key, info)
    return ok


def run_once():
    """Send this month's report if due and not sent yet. Safe with several workers."""
    import money
    money.open_cycle()
    run_day_once()
    run_moreshet_once()
    import expenses
    expenses.run_once()
    if not enabled():
        return None
    when = due(db.now())
    if not when:
        return None
    hy, hm, today = when
    key = f"report_sent_{hy}_{hm}"
    with db.connect() as c:
        claimed = c.execute("INSERT OR IGNORE INTO settings(key, value) VALUES (?, 'sending')", (key,)).rowcount
    if not claimed:
        return None
    if schedule.after_bonus_era(hy, hm):          # from Kislev 5787: separate summaries, with and without each bonus
        ok, info = True, "sent"
        for i, v in enumerate(VARIANTS):
            vkey = f"{key}_v{i + 1}"
            if db.get_setting(vkey):
                continue
            vok, vinfo = send(hy, hm, until=today, builder=lambda v=v: build(hy, hm, today, v))
            if vok:
                db.set_setting(vkey, db.now().isoformat())
            else:
                ok, info = False, vinfo
    else:
        ok, info = send(hy, hm, until=today)
    if ok:
        db.set_setting(key, db.now().isoformat())
    else:
        with db.connect() as c:                       # failed: let the next check try again
            c.execute("DELETE FROM settings WHERE key=?", (key,))
        db.set_setting("report_last_error", f"{db.now().isoformat()} {info}")
    return ok


def start_background():
    def loop():
        while True:
            try:
                run_once()
            except Exception as ex:                   # never let the loop die
                db.set_setting("report_last_error", f"{db.now().isoformat()} {ex}")
            time.sleep(CHECK_EVERY_SECONDS)
    threading.Thread(target=loop, daemon=True, name="monthly-report").start()

    def reminders():
        import tefila
        while True:
            try:
                tefila.run_reminders()
                import money
                money.run_reminder()
            except Exception as ex:
                db.set_setting("reminder_last_error", f"{db.now().isoformat()} {ex}")
            time.sleep(60)
    threading.Thread(target=reminders, daemon=True, name="tefila-reminders").start()
