"""Chanukah campaign "Mosif VeHolech" for the Otzar HaSfarim: dedicate a book by its catalog number (SKU).

While the campaign is on (settings campaign_start .. campaign_end) every caller reaches the campaign menu first.
Avrechim are taken to the kollel menu only in kollel hours (when key 1 is open for them); at other hours
they can press * for their usual menu.

Rules (all set on the admin page "Otzar HaSfarim"):
  - the catalog is split into pages; SKU = (page + 10) * 100 + place on the page (page 1 = 11xx, page 8 = 18xx)
  - page discount = base (25%) + step (5%) for every EARLIER page that reached the target (80% dedicated)
  - at dedication the donor pays the price less the base discount; at the end the final discount of the
    book's page is known and the difference is returned to him (refund list on the admin page)
  - the kollel's matching = full price - what the donor finally pays

Payment: the phone system's credit card module with Nedarim Plus (credit_card=nedarim_plus,...).
The card details are keyed into the phone system and go to Nedarim Plus; they never reach this server.
"""
import math
import os
from datetime import datetime, timedelta

import db

DEFAULTS = {
    "campaign_title": "מוסיף והולך - אוצר הספרים",
    "campaign_start": "2026-12-04T08:00",          # Friday morning, 24 Kislev 5787
    "campaign_end": "2026-12-14T12:00",            # Monday noon after Chanuka, 4 Teves 5787
    "campaign_base": "25",
    "campaign_step": "5",
    "campaign_target": "75",
    "campaign_night1": "2026-12-04",               # the first night of Chanuka (page 1); a day changes at 17:00
    "campaign_extra_name": "עשרה בטבת, הילולת רבי נתן",   # the added day (EXTRA_PAGE); the part after the comma is the subtitle
    "campaign_extra_date": "2026-12-19",           # its eve: general donations from 17:00 that day count for it
}
EXTRA_PAGE = 9                                     # item codes 1901, 1902...; the day exists once it has books
TEXT_SETTINGS = ("campaign_title", "campaign_extra_name")
DATE_SETTINGS = ("campaign_start", "campaign_end", "campaign_night1", "campaign_extra_date")
HOLD_MINUTES = 15                                  # a book being paid for is kept for this caller meanwhile

MOSAD = os.environ.get("NEDARIM_MOSAD", "")        # Nedarim Plus institution number
API_VALID = os.environ.get("NEDARIM_API_VALID", "")
MAX_PAYMENTS = int(os.environ.get("NEDARIM_MAX_PAYMENTS", "12"))   # the donor chooses 1..this many payments
GIFT_MAX = 100000                                  # a general donation (no book): up to this many shekels
OK_CODES = {x.strip().upper() for x in os.environ.get("NEDARIM_OK_CODES", "OK,000,0").split(",") if x.strip()}

SCHEMA = """
CREATE TABLE IF NOT EXISTS camp_books (
    sku INTEGER PRIMARY KEY,
    page INTEGER NOT NULL,
    pos INTEGER NOT NULL,
    title TEXT NOT NULL,
    price REAL NOT NULL
);
CREATE TABLE IF NOT EXISTS camp_photos (
    sku INTEGER PRIMARY KEY,
    jpeg BLOB NOT NULL
);
CREATE TABLE IF NOT EXISTS camp_messages (
    id INTEGER PRIMARY KEY,
    phone TEXT,
    employee_id INTEGER,
    recording TEXT NOT NULL,
    created_at TEXT NOT NULL,
    done_at TEXT
);
CREATE TABLE IF NOT EXISTS camp_dedications (
    id INTEGER PRIMARY KEY,
    sku INTEGER NOT NULL,
    status TEXT NOT NULL,              -- paying | paid | check (unclear, see Nedarim) | pledge (no payment) | failed | cancelled
    phone TEXT,
    employee_id INTEGER,
    donor TEXT,                        -- typed on the admin page (manual dedications)
    recording TEXT,                    -- the dedication text the donor recorded
    paid REAL,                         -- what he paid at dedication
    code TEXT,                         -- the payment answer (CreditCard_CODE)
    details TEXT,                      -- CreditCard_All
    created_at TEXT NOT NULL,
    updated_at TEXT,
    refunded_at TEXT,
    note TEXT
);
"""


BOOK_EXTRA = (("category", "TEXT"), ("publisher", "TEXT"), ("note", "TEXT"), ("volumes", "TEXT"),
              ("counted", "INTEGER NOT NULL DEFAULT 1"),
              ("copies", "INTEGER NOT NULL DEFAULT 1"))   # how many donors can dedicate this book (each a copy)


def init():
    with db.connect() as c:
        c.executescript(SCHEMA)
        have = {r[1] for r in c.execute("PRAGMA table_info(camp_books)")}
        for name, kind in BOOK_EXTRA:
            if name not in have:
                c.execute(f"ALTER TABLE camp_books ADD COLUMN {name} {kind}")
        if "night" not in {r[1] for r in c.execute("PRAGMA table_info(camp_dedications)")}:
            c.execute("ALTER TABLE camp_dedications ADD COLUMN night INTEGER")     # a cash donation's night


def setting(key):
    return db.get_setting(key) or DEFAULTS[key]


def _dt(key):
    return datetime.fromisoformat(setting(key)).replace(tzinfo=db.TZ)


def start():
    return _dt("campaign_start")


def end():
    return _dt("campaign_end")


def shabbos(now):
    """No dedications from Friday 13:00 until Motzaei Shabbos 18:00 (the line is as usual then)."""
    wd = now.weekday()
    return (wd == 4 and now.hour >= 13) or (wd == 5 and now.hour < 18)


def active(now=None):
    now = now or db.now()
    return start() <= now <= end() and not shabbos(now)


def pct(key):
    return float(setting(key)) / 100


def sku_of(page, pos):
    return (int(page) + 10) * 100 + int(pos)


def sku_digits(sku):
    """For the speech engine: '1 1 0 3' and not 'one thousand one hundred and three'."""
    return " ".join(str(sku))


# ---- catalog --------------------------------------------------------------

TEST_SKU = 9999                                    # page 89, place 99: the test book (see start_test)
TEST_MINUTES = 30


def test_running(now=None):
    t = db.get_setting("campaign_test_until")
    return bool(t) and (now or db.now()) < db.parse(t)


def start_test():
    """A trial for managers only: the campaign menu for them for half an hour, with one book at 2 shekels."""
    db.set_setting("campaign_test_until", (db.now() + timedelta(minutes=TEST_MINUTES)).isoformat())
    # a different sum every trial: Nedarim Plus refuses the same sum from the same card on the same day
    price = int(db.get_setting("campaign_test_price") or 1) % 8 + 2          # 2..9
    db.set_setting("campaign_test_price", price)
    with db.connect() as c:
        c.execute("INSERT OR REPLACE INTO camp_books(sku, page, pos, title, price) VALUES (?,?,?,?,?)",
                  (TEST_SKU, 89, 99, "ספר ניסיון", price * 4 / 3))


def end_test():
    db.set_setting("campaign_test_until", "")
    db.set_setting("camp_debug", "[]")
    with db.connect() as c:
        c.execute("DELETE FROM camp_books WHERE sku=?", (TEST_SKU,))
        c.execute("DELETE FROM camp_dedications WHERE sku=?", (TEST_SKU,))


PREVIEW_FROM = "2026-12-02T18:00"                  # managers have the campaign menu from this time (setting: off)


def preview(now=None):
    """Managers only, before the campaign opens: on from PREVIEW_FROM until the campaign ends, unless turned off."""
    now = now or db.now()
    if (db.get_setting("campaign_preview") or "on") == "off":
        return False
    return datetime.fromisoformat(PREVIEW_FROM).replace(tzinfo=db.TZ) <= now <= end() and not shabbos(now)


def active_for(emps, now=None):
    """The campaign menu for this caller: in the campaign, or a manager in the preview or while a trial is running."""
    if active(now):
        return True
    manager = len(emps) == 1 and emps[0]["role"] in db.MANAGER_ROLES
    return manager and (test_running(now) or preview(now))


def books():
    with db.connect() as c:
        rows = c.execute("SELECT * FROM camp_books ORDER BY page, pos").fetchall()
    return rows if test_running() else [b for b in rows if b["sku"] != TEST_SKU]


def book(sku):
    if sku == TEST_SKU and not test_running():
        return None
    with db.connect() as c:
        return c.execute("SELECT * FROM camp_books WHERE sku=?", (sku,)).fetchone()


def pages():
    return sorted({b["page"] for b in books()})


def replace_catalog(rows):
    """rows: (page, pos, title, price[, extra]) - extra: category, publisher, note, volumes, counted.
    Books already dedicated keep their dedications (by SKU). The added day stays, unless the rows bring it too."""
    out = []
    for r in rows:
        p, n, t, pr = r[:4]
        x = r[4] if len(r) > 4 else {}
        out.append((sku_of(p, n), int(p), int(n), t.strip(), float(pr), x.get("category"), x.get("publisher"),
                    x.get("note"), x.get("volumes"), 0 if x.get("counted") is False else 1))
    with db.connect() as c:
        keep = {(r[0], r[1]): r[2] for r in c.execute("SELECT sku, title, copies FROM camp_books WHERE copies>1")}
        c.execute("DELETE FROM camp_books WHERE page<>? OR ?", (EXTRA_PAGE, any(int(r[0]) == EXTRA_PAGE for r in rows)))
        c.executemany("INSERT OR REPLACE INTO camp_books(sku, page, pos, title, price, category, publisher, note, "
                      "volumes, counted) VALUES (?,?,?,?,?,?,?,?,?,?)", out)
        for (sku, title), n in keep.items():          # the same book at the same code keeps its number of copies
            c.execute("UPDATE camp_books SET copies=? WHERE sku=? AND title=?", (n, sku, title))


def page_title(page):
    return setting("campaign_extra_name") if page == EXTRA_PAGE else f"יום {page}"


def add_to_day(rows, page=EXTRA_PAGE):
    """Add books to the added day; each one gets the next free item code by itself. rows: (title, price, extra).
    A book whose title and publisher are already there is skipped. Adding never changes the codes already given.
    Returns [(sku, title)]."""
    out = []
    with db.connect() as c:
        have = {(b["title"], b["publisher"] or "") for b in c.execute("SELECT * FROM camp_books WHERE page=?", (page,))}
        lo, hi = sku_of(page, 0), sku_of(page, 99)
        last = max(c.execute("SELECT MAX(sku) FROM camp_books WHERE sku BETWEEN ? AND ?", (lo, hi)).fetchone()[0] or lo,
                   c.execute("SELECT MAX(sku) FROM camp_dedications WHERE sku BETWEEN ? AND ?", (lo, hi)).fetchone()[0] or lo)
        for title, price, x in rows:
            title = title.strip()
            if (title, x.get("publisher") or "") in have or last >= hi:
                continue
            last += 1
            have.add((title, x.get("publisher") or ""))
            c.execute("INSERT INTO camp_books(sku, page, pos, title, price, category, publisher, note, volumes, counted) "
                      "VALUES (?,?,?,?,?,?,?,?,?,?)", (last, page, last - lo, title, float(price), x.get("category"),
                                                       x.get("publisher"), x.get("note"), x.get("volumes"),
                                                       0 if x.get("counted") is False else 1))
            out.append((last, title))
    return out


def remove_from_day(sku, page=EXTRA_PAGE):
    """Take a book off the added day, only while nobody donated it."""
    if taken(sku) or sku in dedicated_skus():
        return False
    with db.connect() as c:
        n = c.execute("DELETE FROM camp_books WHERE sku=? AND page=?", (sku, page)).rowcount
        if n:
            c.execute("DELETE FROM camp_photos WHERE sku=?", (sku,))
    return bool(n)


def set_photo(sku, stream):
    """A picture of the book for the printed page, kept small. False when the file is not a picture."""
    import io
    from PIL import Image, ImageOps
    try:
        im = ImageOps.exif_transpose(Image.open(stream)).convert("RGBA")
    except Exception:
        return False
    im.thumbnail((900, 900))
    flat = Image.new("RGB", im.size, "white")
    flat.paste(im, mask=im.getchannel("A"))
    buf = io.BytesIO()
    flat.save(buf, "JPEG", quality=85)
    with db.connect() as c:
        c.execute("INSERT OR REPLACE INTO camp_photos(sku, jpeg) VALUES (?,?)", (sku, buf.getvalue()))
    return True


def photo_skus():
    with db.connect() as c:
        return {r[0] for r in c.execute("SELECT sku FROM camp_photos")}


def photos(skus):
    with db.connect() as c:
        return {r["sku"]: r["jpeg"] for r in c.execute("SELECT * FROM camp_photos") if r["sku"] in set(skus)}


def read_catalog_file(path, auto_number=False):
    """The 'קטלוג' sheet (or the first sheet) of an .xlsx, or a .csv: columns עמוד, מס' בעמוד, שם הספר, מחיר מלא.
    auto_number (the added day): the columns עמוד and מס' are not needed, the rows are numbered 1, 2, 3...
    Returns (rows, warnings)."""
    import csv
    if path.lower().endswith((".xlsx", ".xlsm")):
        import openpyxl
        wb = openpyxl.load_workbook(path, data_only=True, read_only=True)
        ws = wb["קטלוג"] if "קטלוג" in wb.sheetnames else wb.worksheets[0]
        table = [list(r) for r in ws.iter_rows(values_only=True)]
    else:
        with open(path, encoding="utf-8-sig") as f:
            table = list(csv.reader(f))
    head = None
    for i, r in enumerate(table):
        names = [str(x or "").strip() for x in r]
        if (any(n == "עמוד" for n in names) or (auto_number and any("מחיר" in n for n in names))) \
                and any("שם" in n for n in names):
            head = i
            break
    if head is None:
        return [], ["לא נמצאה שורת כותרות (עמוד, מס' בעמוד, שם הספר, מחיר מלא)"]
    names = [str(x or "").strip() for x in table[head]]

    def col(*keys):
        return next((i for i, n in enumerate(names) if any(k in n for k in keys)), None)
    cp = next((i for i, n in enumerate(names) if n == "עמוד"), None)
    cn, ct, cpr = col("מס' בעמוד", "מס׳ בעמוד", "מספר בעמוד"), col("שם הספר", "שם"), col("מחיר מלא", "מחיר")
    ccat, cpub, cnote, cvol, ccount = col("קטגוריה"), col("הוצאה"), col("מחבר", "הערה"), col("כרכים"), col("נספר")
    cat = None
    rows, warns, seen = [], [], set()
    for line, r in enumerate(table[head + 1:], start=head + 2):
        get = lambda i: r[i] if i is not None and i < len(r) else None   # noqa: E731
        title, price = str(get(ct) or "").strip(), get(cpr)
        cat = str(get(ccat) or "").strip() or cat             # the category is written on its first book only
        if not title:
            continue
        note = str(get(cnote) or "").strip()
        extra = {"category": cat, "publisher": str(get(cpub) or "").strip(), "note": note,
                 "volumes": str(get(cvol) or "").strip(),
                 "counted": not (str(get(ccount) or "").strip() == "לא" or "לא כלול באחוזים" in note)}
        try:
            p, n = (EXTRA_PAGE, len(rows) + 1) if auto_number else (int(float(get(cp))), int(float(get(cn))))
            pr = float(str(price).replace(",", "").replace("₪", ""))
        except (TypeError, ValueError):
            warns.append(f"שורה {line}: חסר עמוד, מספר או מחיר ({title})")
            continue
        if not (1 <= p <= 89 and 1 <= n <= 99) or pr <= 0:
            warns.append(f"שורה {line}: עמוד 1 עד 89, מספר 1 עד 99 ומחיר חיובי ({title})")
            continue
        if "דוגמה" in title:
            warns.append(f"שורה {line}: ספר לדוגמה, לא נקלט ({title})")
            continue
        if (p, n) in seen:
            warns.append(f"שורה {line}: עמוד {p} מספר {n} כבר מופיע, לא נקלט פעם שנייה")
            continue
        seen.add((p, n))
        rows.append((p, n, title, pr, extra))
    return rows, warns


# ---- dedications ------------------------------------------------------------

def copies_of(sku):
    """How many copies of this book can be dedicated (1 unless set otherwise)."""
    with db.connect() as c:
        r = c.execute("SELECT copies FROM camp_books WHERE sku=?", (sku,)).fetchone()
    return max(1, (r["copies"] if r and r["copies"] else 1))


def taken(sku, now=None, except_id=None):
    """All its copies dedicated (paid), or being paid for right now by someone else."""
    now = now or db.now()
    n = 0
    with db.connect() as c:
        for d in c.execute("SELECT * FROM camp_dedications WHERE sku=? AND status IN ('paid','paying','check','pledge')", (sku,)):
            if d["id"] == except_id:
                continue
            if d["status"] != "paying" or db.parse(d["created_at"]) > now - timedelta(minutes=HOLD_MINUTES):
                n += 1
    return n >= copies_of(sku)


def dedicated_counts():
    """{sku: how many copies were dedicated (paid or pledged)}."""
    with db.connect() as c:
        return {r[0]: r[1] for r in c.execute("SELECT sku, COUNT(*) FROM camp_dedications "
                                             "WHERE status IN ('paid','pledge') GROUP BY sku")}


def dedicated_skus():
    """Books with at least one dedication."""
    return set(dedicated_counts())


def full_skus():
    """Books with all their copies dedicated (no more donations for them)."""
    n = dedicated_counts()
    return {b["sku"] for b in books() if n.get(b["sku"], 0) >= max(1, b["copies"] or 1)}


def set_copies(sku, copies):
    with db.connect() as c:
        return c.execute("UPDATE camp_books SET copies=? WHERE sku=?", (max(1, int(copies)), sku)).rowcount


def hold(sku, phone, employee_id, recording, status="paying"):
    """Keep the book for this caller while he pays. Returns the dedication id, or None when it is taken.
    status 'pledge': no card payment on the line yet (Nedarim Plus not connected) - the office collects it."""
    if taken(sku):
        return None
    b = book(sku)
    with db.connect() as c:
        return c.execute("INSERT INTO camp_dedications(sku, status, phone, employee_id, recording, paid, created_at) "
                         "VALUES (?,?,?,?,?,?,?)", (sku, status, phone, employee_id, recording,
                                                    pay_now(b), db.now().isoformat())).lastrowid


def unclear_if_paying(did):
    """The call ended (or the answer was lost) while paying: whether it was paid is checked in Nedarim Plus."""
    with db.connect() as c:
        c.execute("UPDATE camp_dedications SET status='check', updated_at=? WHERE id=? AND status='paying'",
                  (db.now().isoformat(), did))


def payment_result(did, code, details):
    """The answer of the phone system's card module. True when paid."""
    code = (code or "").strip()
    status = "paid" if code.upper() in OK_CODES else ("cancelled" if code == "GoBack" else "failed")
    first = (details or "").split("#")[0].strip().upper()
    if status == "paid" and details and first not in OK_CODES:     # Nedarim's own answer says it was not approved
        status = "failed"
    with db.connect() as c:
        c.execute("UPDATE camp_dedications SET status=?, code=?, details=?, updated_at=? WHERE id=?",
                  (status, code, details, db.now().isoformat(), did))
    return status == "paid"


def set_status(did, status, note=None):
    with db.connect() as c:
        c.execute("UPDATE camp_dedications SET status=?, updated_at=?, note=COALESCE(?, note) WHERE id=?",
                  (status, db.now().isoformat(), note, did))


def add_manual(sku, donor, phone, paid, note=""):
    with db.connect() as c:
        return c.execute("INSERT INTO camp_dedications(sku, status, phone, donor, paid, created_at, note, code) "
                         "VALUES (?,?,?,?,?,?,?,?)", (sku, "paid", phone, donor, paid, db.now().isoformat(),
                                                      note, "manual")).lastrowid


def dedications():
    with db.connect() as c:
        return c.execute("SELECT d.*, b.title, b.page, b.price, e.name AS emp_name FROM camp_dedications d "
                         "LEFT JOIN camp_books b ON b.sku=d.sku LEFT JOIN employees e ON e.id=d.employee_id "
                         "ORDER BY d.created_at DESC").fetchall()


def mark_refunded(did, on=True):
    with db.connect() as c:
        c.execute("UPDATE camp_dedications SET refunded_at=? WHERE id=?", (db.now().isoformat() if on else None, did))


# ---- the numbers -------------------------------------------------------------

def money(x):
    return int(x + 0.5)                       # whole shekels, half up


def pay_now(b, rows=None):
    """What the donor pays when he dedicates: the price less the CURRENT discount of the book's page (it can only
    grow, so at the end the donor may get back the difference, never pay more)."""
    return money(b["price"] * (1 - discount_of_page(b["page"], rows)))


def page_of_time(t, pages_list=None):
    """The page of a general donation: the night of Chanuka it was given on (night 1 = page 1; a day from 17:00)."""
    ps = pages_list or pages()
    if not ps:
        return None
    n1 = datetime.fromisoformat(setting("campaign_night1")).replace(hour=17, tzinfo=db.TZ)
    if EXTRA_PAGE in ps and len(ps) > 1:            # the added day: from its own eve, not right after the eighth candle
        if t >= datetime.fromisoformat(setting("campaign_extra_date")).replace(hour=17, tzinfo=db.TZ):
            return EXTRA_PAGE
        ps = [p for p in ps if p != EXTRA_PAGE]
    k = math.floor((t - n1).total_seconds() / 86400) + 1
    return min(max(k, ps[0]), ps[-1])


def gifts_by_page(pages_list=None):
    out = {}
    with db.connect() as c:
        rows = c.execute("SELECT paid, created_at, night FROM camp_dedications WHERE sku=0 AND status IN ('paid','pledge')").fetchall()
    for g in rows:
        p = g["night"] or page_of_time(db.parse(g["created_at"]), pages_list)
        if p:
            out[p] = out.get(p, 0) + (g["paid"] or 0)
    return out


def summary():
    """Per page: books, dedicated, filled, discount, and totals. Also the final amount of each dedication.
    A page is full at the target (75%) of its books, OR of its value, whichever comes first. The value counts the
    full price of the dedicated books and the general donations of that night. Books marked 'not counted' (like a
    very expensive set) are left out of the base of the target, but when dedicated they do add to the page."""
    base, step, target = pct("campaign_base"), pct("campaign_step"), pct("campaign_target")
    counts = dedicated_counts()
    done = set(counts)
    by_page = {}
    for b in books():
        by_page.setdefault(b["page"], []).append(b)
    gifts = gifts_by_page(sorted(by_page))
    out, filled_before = [], 0
    for p in sorted(by_page):
        bs = by_page[p]
        cb = [b for b in bs if b["counted"]]
        n_done = sum(1 for b in bs if b["sku"] in done)          # a book 'not counted' still counts when dedicated
        need = math.ceil(len(cb) * target - 1e-9)               # books needed for the target (counted books only)
        page_value = sum(b["price"] for b in cb)
        need_value = page_value * target
        got_value = sum(b["price"] * counts.get(b["sku"], 0) for b in bs) + gifts.get(p, 0)   # every copy adds
        filled = bool(cb) and (n_done >= need or got_value >= need_value - 1e-6)
        disc = base + step * filled_before
        value = sum(b["price"] * counts.get(b["sku"], 0) for b in bs)
        final = sum(money(b["price"] * (1 - disc)) * counts.get(b["sku"], 0) for b in bs)
        out.append({"page": p, "books": len(cb), "all_books": len(bs), "done": n_done, "need": need,
                    "page_value": page_value, "need_value": need_value, "got_value": got_value,
                    "gifts": gifts.get(p, 0), "filled": filled, "filled_before": filled_before, "discount": disc,
                    "value": value, "final": final, "matching": value - final, "max_discount": None})
        if filled:
            filled_before += 1
    for i, row in enumerate(out):
        row["max_discount"] = base + step * i
    return out


def discount_of_page(page, rows=None):
    rows = rows or summary()
    return next((r["discount"] for r in rows if r["page"] == page), pct("campaign_base"))


def final_amount(b, rows=None):
    return money(b["price"] * (1 - discount_of_page(b["page"], rows)))


def refunds():
    """Paid dedications with the amount to return (paid at dedication - final amount)."""
    rows = summary()
    out = []
    for d in dedications():
        if d["status"] not in ("paid", "pledge") or d["price"] is None:
            continue
        fin = final_amount(d, rows)
        out.append({"d": d, "final": fin, "refund": max(0, (d["paid"] or 0) - fin)})
    return out


def focus_page(rows=None):
    """The first page that has not reached its target yet (what the status message talks about)."""
    rows = rows or summary()
    return next((r for r in rows if r["books"] and not r["filled"]), None)


# ---- the card module ----------------------------------------------------------

def card_command(amount):
    """credit_card=<company>,<sum>,<register no.>,<max payments>,<currency>,<pelecard type>,<user>,<terminal>,
    <password>,<full answer>,<enter phone>,<name by speech>,<no ask>,<token>,<GoBack>"""
    fields = ["nedarim_plus", str(int(amount)), "", str(MAX_PAYMENTS), "1", "", "", MOSAD, API_VALID, "all", "", "", "", "",
              "GoBack"]
    return "credit_card=" + ",".join(fields)


def ready():
    return bool(MOSAD)


def approval(details):
    """Nedarim Plus answer (CreditCard_All, '#'-separated): the approval number and the card's last digits."""
    f = (details or "").split("#")
    if len(f) > 14 and f[0].strip().upper() == "OK":
        return f"אישור {f[13]} · כרטיס {f[14]} · {f[10]} ₪"
    return ""


# ---- general donations (no book) and messages -----------------------------------
# A general donation is kept with the dedications, with sku 0: it is not part of the pages and gets no refund.

def add_gift(phone, employee_id, amount, recording=None, status="paying"):
    with db.connect() as c:
        return c.execute("INSERT INTO camp_dedications(sku, status, phone, employee_id, recording, paid, created_at) "
                         "VALUES (0,?,?,?,?,?,?)", (status, phone, employee_id, recording, amount,
                                                    db.now().isoformat())).lastrowid


def add_cash_gift(amount, donor, phone, night=None, note=""):
    """A general donation in cash, typed on the admin page. It counts for the given night (default: tonight)."""
    with db.connect() as c:
        return c.execute("INSERT INTO camp_dedications(sku, status, phone, donor, paid, created_at, note, code, night) "
                         "VALUES (0,'paid',?,?,?,?,?,'cash',?)", (phone, donor, amount, db.now().isoformat(), note,
                                                                   night)).lastrowid


def gifts_total():
    with db.connect() as c:
        return c.execute("SELECT COALESCE(SUM(paid),0) FROM camp_dedications WHERE sku=0 AND status='paid'").fetchone()[0]


def add_message(phone, employee_id, recording):
    with db.connect() as c:
        mid = c.execute("INSERT INTO camp_messages(phone, employee_id, recording, created_at) VALUES (?,?,?,?)",
                        (phone, employee_id, recording, db.now().isoformat())).lastrowid
    import threading
    threading.Thread(target=_mail_message, args=(phone, recording), daemon=True).start()
    return mid


def _mail_message(phone, recording):
    import report
    try:
        report.send(0, 0, builder=lambda: (f"הודעה חדשה בשלוחת אוצר הספרים - {phone or 'מספר חסוי'}",
                                           f'<div dir="rtl"><p>מתקשר מהמספר <b>{phone or "חסוי"}</b> השאיר הודעה '
                                           f'בשלוחת המבצע.</p><p>ההקלטה במערכת הטלפונים: {recording}</p>'
                                           f'<p>כל ההודעות: בממשק הניהול, דף אוצר הספרים.</p></div>', ""))
    except Exception:
        pass


def messages():
    with db.connect() as c:
        return c.execute("SELECT m.*, e.name AS emp_name FROM camp_messages m LEFT JOIN employees e "
                         "ON e.id=m.employee_id ORDER BY m.created_at DESC").fetchall()


def message_done(mid, on=True):
    with db.connect() as c:
        c.execute("UPDATE camp_messages SET done_at=? WHERE id=?", (db.now().isoformat() if on else None, mid))
