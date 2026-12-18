"""The scheduled helper (Claude, a few times a day) works on the managers' phone requests (9 -> 9 -> 2) through
these key-protected addresses, with the same key as /open-requests:

  GET  /agent/employees                 the avrechim (id, name, number) to know who a request means
  POST /agent/action    {json}          a data action, the same ones a manager has on the phone (see do())
  POST /agent/request   {id, status, note}      mark a request done / still open, with a note
  POST /agent/question  {request_id, text, options:{"1": "...", "2": "..."}}   ask the manager on the phone
  GET  /open-requests                   the open requests, with the questions and their answers

On the phone, the manager who left the request hears the question right after signing in and answers with a key.
"""
import json

import db

SCHEMA = """
CREATE TABLE IF NOT EXISTS agent_questions (
    id INTEGER PRIMARY KEY,
    request_id INTEGER,
    employee_id INTEGER NOT NULL,
    text TEXT NOT NULL,
    options TEXT NOT NULL,             -- JSON {"1": "...", "2": "..."}
    created_at TEXT NOT NULL,
    answer TEXT,                       -- the key pressed
    answer_text TEXT,
    answered_at TEXT
);
CREATE TABLE IF NOT EXISTS agent_log (
    id INTEGER PRIMARY KEY,
    t TEXT NOT NULL,
    what TEXT NOT NULL,
    result TEXT
);
"""


def init():
    with db.connect() as c:
        c.executescript(SCHEMA)


def log(what, result):
    with db.connect() as c:
        c.execute("INSERT INTO agent_log(t, what, result) VALUES (?,?,?)",
                  (db.now().isoformat(), json.dumps(what, ensure_ascii=False)[:2000], str(result)[:1000]))


def employees():
    with db.connect() as c:
        return [dict(id=e["id"], name=e["name"], emp_number=e["emp_number"], active=e["active"], role=e["role"],
                     in_night=e["in_night"], in_day=e["in_day"], phone=e["phone"])
                for e in c.execute("SELECT * FROM employees ORDER BY name")]


def _emp(eid):
    with db.connect() as c:
        return c.execute("SELECT * FROM employees WHERE id=?", (int(eid),)).fetchone()


def do(a):
    """One action. Returns (ok, message). The same actions and code as the phone's voice actions (9 -> 9 -> 1).
      attendance  {employee_id, date: morning of the night YYYY-MM-DD, whole: true | in: "HH:MM", out: "HH:MM",
                   meron: true (also mark the night as Meron)}
      meron       {employee_id, date}
      gift        {employee_id, amount}                  a separate bonus this month
      full_month  {employee_id, meron: bool}
      undo_fill   {employee_id}
      tefila_add  {employee_id, day}
      campaign_cash {amount, donor, night: the candle (1-8, 9 = the added day), note}   a general cash donation to the Chanuka campaign
                    (the same as typing it on the admin page). The same donor, amount and night twice is refused.
      campaign_dedicate {sku, donor, note, paid (default: the price to pay now), title_has (refuse unless the
                    book's title contains it)}   a manual book dedication, the same as the admin page
      campaign_end {until: "YYYY-MM-DDTHH:MM"}   move the end of the Chanuka campaign (the same as the admin page);
                    the answer tells the old end
      campaign_copies {copies, title_has | sku, page (optional), dry: bool}   how many donors can dedicate a book
                    (default 1: the book closes after one donation). title_has sets every book whose title contains it
                    (on that page if given); dry only lists the matches. The answer lists the books and their donations.
      tefila_draw {again: bool, email: bool, repeat: bool (the same avrech can win several prizes)}   the Tefila B'Koach raffle, the same as the admin page button. Refused
                    when a draw is already on record, unless again; email sends the results to REPORT_EMAIL
    """
    from datetime import date as _date
    import corrections
    import ivr
    import schedule
    import tefila
    kind = a.get("action")
    if kind == "campaign_cash":
        return _campaign_cash(a)
    if kind == "campaign_dedicate":
        return _campaign_dedicate(a)
    if kind == "campaign_end":
        return _campaign_end(a)
    if kind == "campaign_copies":
        return _campaign_copies(a)
    if kind == "tefila_draw":
        return _tefila_draw(a)
    e = _emp(a.get("employee_id", 0)) if a.get("employee_id") is not None else None
    if e is None:
        return False, "no such employee_id"
    eid = e["id"]
    if kind == "attendance":
        d = _date.fromisoformat(a["date"])
        x = {"kind": "attendance", "eid": eid, "date": d.isoformat(), "whole": bool(a.get("whole")),
             "in": _hm(a.get("in")), "out": _hm(a.get("out"))}
        if not (x["whole"] or x["in"] or x["out"]):
            return False, "whole, in or out is needed"
        ok = ivr.do_attendance(x)
        if ok and a.get("meron"):
            ok = corrections.set_meron(eid, d)
            return ok, "attendance and Meron set" if ok else "attendance set, Meron failed"
        return ok, "attendance set" if ok else "attendance failed"
    if kind == "meron":
        ok = corrections.set_meron(eid, _date.fromisoformat(a["date"]))
        return ok, "Meron set" if ok else "no clock-in that night"
    if kind == "gift":
        amount = float(a["amount"])
        hy, hm = schedule.night_month_of(schedule.session_date(db.now()))
        with db.connect() as c:
            c.execute("INSERT INTO gifts(employee_id, heb_year, heb_month, amount, note, created_at) VALUES (?,?,?,?,?,?)",
                      (eid, hy, hm, amount, a.get("note") or "נוסף מבקשה בקו", db.now().isoformat()))
        return True, f"bonus {amount} added"
    if kind == "full_month":
        hy, hm = schedule.night_month_of(schedule.session_date(db.now()))
        corrections.full_month(eid, hy, hm, meron=bool(a.get("meron")))
        return True, "full month filled"
    if kind == "undo_fill":
        f = corrections.last_fill_any(eid)
        if f is None:
            return False, "no fill to undo"
        corrections.undo_fill(eid, f["heb_year"], f["heb_month"])
        return True, "fill undone"
    if kind == "tefila_add":
        new = tefila.add_manual(eid, _date.fromisoformat(a["day"]), eid)
        return True, "entry added" if new else "entry was already there"
    return False, f"unknown action {kind}"


def _campaign_cash(a):
    import campaign
    amount = float(a["amount"])
    night = int(a["night"]) if a.get("night") not in (None, "") else None
    donor = (a.get("donor") or "").strip()
    if not 0 < amount <= campaign.GIFT_MAX or (night is not None and not (1 <= night <= 8 or night in campaign.pages())):
        return False, "bad amount or night"
    with db.connect() as c:
        dup = c.execute("SELECT id FROM camp_dedications WHERE sku=0 AND code='cash' AND status='paid' AND paid=? "
                        "AND donor=? AND night IS ?", (amount, donor, night)).fetchone()
    if dup:
        return False, f"already recorded (#{dup['id']})"
    did = campaign.add_cash_gift(amount, donor, "", night=night, note=a.get("note") or "נרשם מבקשה בקו")
    return True, f"cash donation #{did} recorded"


def _campaign_dedicate(a):
    import campaign
    sku = int(a["sku"])
    b = campaign.book(sku)
    if not b:
        return False, f"no book {sku} in the catalog"
    if a.get("title_has") and a["title_has"] not in (b["title"] or ""):
        return False, f"book {sku} is '{b['title']}', not '{a['title_has']}'"
    if campaign.taken(sku):
        return False, f"book {sku} ('{b['title']}') is already dedicated"
    paid = float(a.get("paid") or campaign.pay_now(b))
    did = campaign.add_manual(sku, (a.get("donor") or "").strip(), "", paid, (a.get("note") or "").strip())
    return True, f"dedication #{did}: book {sku} '{b['title']}', paid {paid:g}"


def _campaign_copies(a):
    import campaign
    n = int(a.get("copies") or 0)
    if not 1 <= n <= 100 and not a.get("dry"):
        return False, "copies must be 1..100"
    sku, has, page = a.get("sku"), (a.get("title_has") or "").strip(), a.get("page")
    if not sku and not has:
        return False, "sku or title_has is needed"
    bs = [b for b in campaign.books() if (int(sku) == b["sku"] if sku else has in b["title"])
          and (page is None or b["page"] == int(page))]
    if not bs:
        return False, "no such book"
    cnt = campaign.dedicated_counts()
    if not a.get("dry"):
        for b in bs:
            campaign.set_copies(b["sku"], n)
    rows = [f"{b['sku']} {b['title']} (page {b['page']}, copies {n if not a.get('dry') else (b['copies'] or 1)}, "
            f"dedicated {cnt.get(b['sku'], 0)})" for b in bs]
    return True, ("matches: " if a.get("dry") else "set: ") + "; ".join(rows)


def _campaign_end(a):
    import campaign
    from datetime import datetime as _dt
    try:
        new = _dt.fromisoformat(str(a["until"])).strftime("%Y-%m-%dT%H:%M")
    except (KeyError, ValueError):
        return False, "until is needed, YYYY-MM-DDTHH:MM"
    if new <= campaign.setting("campaign_start"):
        return False, "the end is before the start"
    old = campaign.setting("campaign_end")
    db.set_setting("campaign_end", new)
    return True, f"campaign end moved from {old} to {new}"


def draw_email(d):
    """(subject, html, csv) of a raffle result, for report.send."""
    import html as _html
    import tefila
    when = db.parse(d["created_at"]).strftime("%d/%m/%Y %H:%M")
    rows = "".join(f"<li>{_html.escape(x['prize'])}: <b>{_html.escape(x['name'])}</b></li>" for x in d["winners"])
    totals = "".join(f"<tr><td>{_html.escape(r['name'])}</td><td>{r['entries']}</td></tr>" for r in tefila.totals())
    body = (f"<div dir='rtl'><h2>תוצאות ההגרלה - מבצע תפלה בכח</h2><p>ההגרלה נערכה ב־{when}, "
            f"מתוך {d['tickets']} כניסות (כל בוקר = כניסה אחת, {'אותו אברך יכול לזכות כמה פעמים' if d['repeat'] else 'כל אברך זוכה פעם אחת לכל היותר'}).</p><ol>{rows}</ol>"
            f"<h3>הכניסות של כל אברך</h3><table border='1' cellpadding='4'><tr><th>שם</th><th>כניסות</th></tr>{totals}</table></div>")
    return "תוצאות ההגרלה - מבצע תפלה בכח", body, None


def _tefila_draw(a):
    import report
    import tefila
    before = tefila.draws()
    if before and not a.get("again"):
        d = before[0]
        res = "; ".join(f"{x['prize']}: {x['name']}" for x in d["winners"])
        return False, f"a draw is already on record ({d['created_at']}): {res}"
    tefila.draw(repeat=bool(a.get("repeat")))
    d = tefila.draws()[0]
    res = "; ".join(f"{x['prize']}: {x['name']}" for x in d["winners"])
    msg = f"drawn from {d['tickets']} entries: {res}"
    if a.get("email"):
        ok, why = report.send(None, None, builder=lambda: draw_email(d))
        msg += "; e-mail " + ("sent" if ok else "failed: " + why)
    return True, msg


def _hm(v):
    if not v:
        return None
    h, m = str(v).split(":")
    return [int(h), int(m)]


def set_request(rid, status, note):
    with db.connect() as c:
        n = c.execute("UPDATE change_requests SET status=?, note=? WHERE id=?", (status, note, int(rid))).rowcount
    return bool(n)


def ask(request_id, text, options, employee_id=None):
    if employee_id is None:
        with db.connect() as c:
            row = c.execute("SELECT employee_id FROM change_requests WHERE id=?", (int(request_id),)).fetchone()
        if not row:
            return None
        employee_id = row["employee_id"]
    opts = {str(k): str(v) for k, v in (options or {}).items() if str(k) in "12345678"}
    if not opts:
        opts = {"1": "כן", "2": "לא"}
    with db.connect() as c:
        return c.execute("INSERT INTO agent_questions(request_id, employee_id, text, options, created_at) "
                         "VALUES (?,?,?,?,?)", (request_id, employee_id, text, json.dumps(opts, ensure_ascii=False),
                                                db.now().isoformat())).lastrowid


def pending_for(emp_id):
    with db.connect() as c:
        return c.execute("SELECT * FROM agent_questions WHERE employee_id=? AND answer IS NULL ORDER BY id",
                         (emp_id,)).fetchall()


def answer(qid, key):
    with db.connect() as c:
        q = c.execute("SELECT * FROM agent_questions WHERE id=?", (qid,)).fetchone()
        if not q:
            return False
        txt = json.loads(q["options"]).get(key)
        if txt is None:
            return False
        c.execute("UPDATE agent_questions SET answer=?, answer_text=?, answered_at=? WHERE id=?",
                  (key, txt, db.now().isoformat(), qid))
    return True


def questions_text(request_ids=None):
    with db.connect() as c:
        rows = c.execute("SELECT * FROM agent_questions ORDER BY id DESC LIMIT 60").fetchall()
    out = []
    for q in rows:
        if request_ids is not None and q["request_id"] not in request_ids and q["answer"] is None:
            continue
        state = f'ענה {q["answer"]} = {q["answer_text"]} ({q["answered_at"][:16].replace("T", " ")})' if q["answer"] \
            else "עוד לא ענה"
        out.append(f'שאלה {q["id"]} על בקשה #{q["request_id"]}: {q["text"]} | {state}')
    return "\n".join(out)
