"""The catalog page of one campaign day as an A3 PDF, in the design of the printed Chanuka catalog:
cream page, navy header with a gold frame, white cards with a red item code, full price and price at the maximum discount."""
import io
import os

from bidi.algorithm import get_display
from fpdf import FPDF

import campaign

FONTS = os.path.join(os.path.dirname(os.path.abspath(__file__)), "fonts")
CREAM, NAVY, GOLD, RED = (253, 248, 239), (24, 37, 78), (196, 160, 80), (160, 46, 42)
LINE, GREY, TAG = (226, 220, 206), (95, 95, 95), (232, 237, 249)
LINE_PHONE = "08-313-4689"
W, H, M = 297, 420, 14                        # A3 portrait, mm


def grid(n):
    """(columns, rows) of the cards on a page, by the number of books."""
    for cols, rows in ((3, 5), (3, 6), (4, 6), (4, 7), (5, 7)):
        if n <= cols * rows:
            return cols, rows
    return 5, 7


class Page(FPDF):
    def __init__(self):
        super().__init__(orientation="P", unit="mm", format="A3")
        self.set_auto_page_break(False)
        self.set_margin(0)
        self.add_font("body", "", os.path.join(FONTS, "Heebo_400Regular.ttf"))
        self.add_font("body", "B", os.path.join(FONTS, "Heebo_700Bold.ttf"))
        self.add_font("title", "B", os.path.join(FONTS, "FrankRuhlLibre_700Bold.ttf"))

    def width(self, txt, font, style, size):
        self.set_font(font, style, size)
        return self.get_string_width(txt)

    def put(self, right, y, txt, font="body", style="", size=10, color=NAVY, max_w=None, floor=6):
        """One line whose RIGHT edge is at `right`; shrinks, and then cuts, to fit max_w. Returns its width."""
        w = self.width(txt, font, style, size)
        while max_w and w > max_w and size > floor:
            size -= 0.5
            w = self.width(txt, font, style, size)
        while max_w and w > max_w and len(txt) > 4:
            txt = txt[:-2].rstrip() + "…"
            w = self.width(txt, font, style, size)
        self.set_text_color(*color)
        self.set_xy(right - w, y)
        self.cell(w, size * 0.45, get_display(txt, base_dir="R"))      # Hebrew in its visual order
        return w

    def wrap(self, txt, font, style, size, max_w):
        lines, cur = [], ""
        for word in txt.split():
            t = (cur + " " + word).strip()
            if cur and self.width(t, font, style, size) > max_w:
                lines.append(cur)
                cur = word
            else:
                cur = t
        return lines + ([cur] if cur else [])

    def frame(self, x, y, w, h, fill, border, r=3, lw=0.4):
        self.set_fill_color(*fill)
        self.set_draw_color(*border)
        self.set_line_width(lw)
        self.rect(x, y, w, h, style="DF", round_corners=True, corner_radius=r)


def _shekel(x):
    return f"{campaign.money(x):,} ₪"


def build(page_no=None):
    """PDF bytes of the day's catalog page (None when the day has no books yet)."""
    page_no = page_no or campaign.EXTRA_PAGE
    books = [b for b in campaign.books() if b["page"] == page_no]
    if not books:
        return None
    row = next(r for r in campaign.summary() if r["page"] == page_no)
    disc = row["max_discount"]
    pics = campaign.photos([b["sku"] for b in books])
    cols, rows = grid(len(books))
    per = cols * rows
    pdf = Page()
    pdf.set_title(campaign.page_title(page_no))
    for start in range(0, len(books), per):
        _page(pdf, page_no, books[start:start + per], pics, disc, cols, rows)
    return bytes(pdf.output())


def _page(pdf, page_no, books, pics, disc, cols, rows):
    pdf.add_page()
    pdf.set_fill_color(*CREAM)
    pdf.rect(0, 0, W, H, style="F")
    pdf.put(W - 8, 5, 'בס"ד', size=10, color=GREY)
    pdf.frame(M, 14, W - 2 * M, 48, NAVY, GOLD, r=5, lw=1)
    name, _, sub = campaign.page_title(page_no).partition(",")
    right = W - M - 10
    pdf.put(right, 20, name.strip(), "title", "B", 50, (255, 255, 255), max_w=170)
    if sub.strip():
        pdf.put(right, 46, sub.strip(), "title", "B", 24, (232, 205, 140), max_w=170)
    pdf.put(M + 78, 24, "עד", size=20, color=(255, 255, 255))
    pdf.put(M + 66, 21, f"{round(disc * 100)}%", "title", "B", 48, (232, 205, 140))
    pdf.put(M + 68, 46, "הנחה", size=20, color=(255, 255, 255))
    top, bottom, gap = 69, H - 20, 5
    cw = (W - 2 * M - gap * (cols - 1)) / cols
    ch = min((bottom - top - gap * (rows - 1)) / rows, 62)
    for i, b in enumerate(books):
        _card(pdf, W - M - cw - (i % cols) * (cw + gap), top + (i // cols) * (ch + gap), cw, ch, b, pics.get(b["sku"]), disc)
    pdf.set_draw_color(*GOLD)
    pdf.set_line_width(0.5)
    pdf.line(M, H - 15, W - M, H - 15)
    pdf.put(W - M, H - 12, f"לתרומה: {LINE_PHONE} · שלוחה 3 · מקישים את קוד הספר", "body", "B", 15)
    pdf.put(M + pdf.width("אוצר הספרים · מוסיף והולך", "body", "", 11), H - 11.5, "אוצר הספרים · מוסיף והולך", size=11, color=GREY)


def _card(pdf, x, y, w, h, b, pic, disc):
    k = w / 86                                # the sizes are for three columns
    pdf.frame(x, y, w, h, (255, 255, 255), LINE)
    right = x + w - 4 * k
    if pic:                                   # the picture at the right, the text beside it
        box = w * 0.32
        pdf.image(io.BytesIO(pic), x + w - box - 3 * k, y + 5 * k, box, h - 10 * k, keep_aspect_ratio=True)
        right = x + w - box - 6 * k
    tw = right - x - 4 * k
    pdf.set_fill_color(*RED)
    pdf.rect(x + 3 * k, y + 3 * k, 18 * k, 8 * k, style="F", round_corners=True, corner_radius=1.5)
    pdf.put(x + 3 * k + (18 * k + pdf.width(str(b["sku"]), "body", "B", 15 * k)) / 2, y + 3.8 * k, str(b["sku"]), "body", "B",
            15 * k, (255, 255, 255))
    if b["category"]:
        cat_w = min(pdf.width(b["category"], "body", "", 9 * k), tw - 22 * k)
        pdf.set_fill_color(*TAG)
        pdf.rect(right - cat_w - 3 * k, y + 4 * k, cat_w + 3 * k, 6 * k, style="F", round_corners=True, corner_radius=1)
        pdf.put(right - 1.5 * k, y + 5 * k, b["category"], size=9 * k, max_w=cat_w + 0.1)
    ty = y + 14 * k
    for line in pdf.wrap(b["title"], "title", "B", 17 * k, tw)[:2]:
        pdf.put(right, ty, line, "title", "B", 17 * k, max_w=tw)
        ty += 7.2 * k
    if b["note"] and ty < y + h - 27 * k:
        pdf.put(right, ty + 0.5 * k, b["note"], size=10 * k, color=GREY, max_w=tw)
    vol = (b["volumes"] or "").strip()
    vol = ("כרך אחד" if vol in ("1", "1.0") else f"{vol.removesuffix('.0')} כרכים") if vol.replace(".", "").isdigit() else vol
    info = " · ".join(t for t in (b["publisher"], vol) if t)
    base = y + h
    if info:
        pdf.put(right, base - 24 * k, info, size=10 * k, color=GREY, max_w=tw)
    pdf.set_draw_color(*LINE)
    pdf.set_line_width(0.2)
    pdf.set_dash_pattern(dash=1, gap=0.8)
    pdf.line(x + 4 * k, base - 18.5 * k, right, base - 18.5 * k)
    pdf.set_dash_pattern()
    lw = pdf.put(right, base - 16.5 * k, "מחיר מלא", size=10 * k, color=GREY)
    pw = pdf.put(right - lw - 1.5 * k, base - 16.5 * k, _shekel(b["price"]), size=10 * k, color=GREY)
    pdf.set_draw_color(*GREY)
    pdf.line(right - lw - 1.5 * k - pw, base - 14 * k, right - lw - 1.5 * k, base - 14 * k)
    fw = pdf.put(right, base - 9.5 * k, _shekel(b["price"] * (1 - disc)), "body", "B", 17 * k)
    pdf.put(right - fw - 2 * k, base - 8 * k, "במקסימום הנחה", size=9 * k, color=GREY, max_w=tw - fw - 2 * k)


def send(page_no=None):
    """E-mail the A3 page to the manager. Returns (ok, message)."""
    import html
    import report
    page_no = page_no or campaign.EXTRA_PAGE
    data = build(page_no)
    if not data:
        return False, "אין עדיין ספרים ביום הזה"
    name = campaign.page_title(page_no)
    body = f'<div dir="rtl"><p>מצורף דף הקטלוג של {html.escape(name)}, בגודל A3, מוכן להדפסה.</p></div>'
    return report.send(None, None, builder=lambda: (f"דף קטלוג A3 - {name}", body, None),
                       to=[os.environ.get("CATALOG_EMAIL", "5271578@gmail.com")],
                       files=[(f"catalog-{page_no + 10}00-A3.pdf", "application/pdf", data)])
