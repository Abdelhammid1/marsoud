"""Marketing Play assets for Marsoud: feature graphic + framed screenshots.

Benefit headlines, real Marsoud logo, «تطوير منصتي» with the real Manasety
logo, demo data only. Run from repo root:
    python mobile/store/tools/gen_play_marketing.py
Outputs feature-graphic-1024x500.png, screenshots-2026/*.png (1080x1920)
and a combined preview at ~/workspace/marsoud/play-preview-2026-12-19/preview.png
"""
from pathlib import Path
from PIL import Image, ImageDraw, ImageFont

ROOT = Path(__file__).resolve().parents[3]
STORE = ROOT / "mobile/store"
FONT = ROOT / "mobile/assets/fonts/Rubik.ttf"
LOGO = ROOT / "mobile/assets/images/logo.png"
MANASETY = ROOT / "mobile/assets/images/manasety-logo.png"
GREEN = (21, 155, 84); DEEP = (8, 84, 48); DARK = (18, 38, 63)
MUTED = (100, 116, 139); LINE = (226, 232, 240); SOFT = (232, 248, 238)
AMBER = (254, 243, 199); RED = (254, 226, 226); BLUE = (219, 234, 254)
WHITE = (255, 255, 255); MINT = (205, 240, 220)

SCREENS = [
 ("01-home", "شركتك كلها في جوالك", "إدارة شركات ومحاسبة ومهام في لمحة واحدة", "يومي", "السبت 19 ديسمبر", [("مهام متأخرة", "3", RED), ("موافقات تنتظرك", "5", AMBER), ("تحصيل اليوم", "12,400 ر.س", SOFT), ("عملاء جدد", "8", BLUE)], ["متابعة عرض سعر شركة الأفق", "اعتماد طلب إجازة", "فاتورة مستحقة اليوم"]),
 ("02-whatsapp", "واتساب أعمال بلا فوضى", "محادثات عملائك وقوالب معتمدة ورد ذكي بمراجعتك", "واتساب", "صندوق محادثات الشركة", [("غير مقروءة", "6", SOFT), ("تحتاج ردًا", "4", AMBER), ("قوالب معتمدة", "8", BLUE), ("متابعات اليوم", "3", RED)], ["شركة الأفق: شكرًا، نراجع العرض", "مؤسسة النور: تم استلام الفاتورة", "مسودة رد ذكية جاهزة للمراجعة"]),
 ("03-invoices", "فواتير وتحصيل تحت السيطرة", "أصدر وتابع المستحق والمتأخر من جوالك", "الفواتير", "ملخص هذا الشهر", [("المحصّل", "86,200 ر.س", SOFT), ("المستحق", "24,750 ر.س", AMBER), ("المتأخر", "6,300 ر.س", RED), ("فواتير جديدة", "18", BLUE)], ["INV-1048 · شركة الأفق · مدفوعة", "INV-1049 · مؤسسة النور · مستحقة", "INV-1050 · مجموعة الريان · جزئية"]),
 ("04-contracts", "عقودك ودفعاتها تحت عينك", "سبرنتات وبنود قبول ومحاضر بلا ملفات مبعثرة", "العقود", "تقدم التنفيذ والدفعات", [("عقود نشطة", "12", SOFT), ("دفعة قريبة", "3", AMBER), ("بنود قبول", "7", BLUE), ("متأخرات", "1", RED)], ["عقد تشغيل سنوي · 68٪ منجز", "دفعة السبرنت الثاني · الأحد", "محضر قبول جاهز للتوقيع"]),
 ("05-leads", "CRM لا يضيّع فرصة", "عملاء محتملون ومراحل ومتابعات في وقتها", "العملاء المحتملون", "مراحل ومتابعات مستحقة", [("جدد", "14", BLUE), ("تم التواصل", "9", SOFT), ("تفاوض", "6", AMBER), ("أُرسل العرض", "4", RED)], ["شركة الأفق · اجتماع غدًا", "مؤسسة النور · أُرسل العرض", "مجموعة الريان · متابعة اليوم"]),
 ("06-tasks", "مهام فريقك بأولويات واضحة", "كل مهمة بمسؤول وموعد، وإشعار بصوت", "المهام", "كل مهمة وموعد تسليمها", [("جديدة", "8", BLUE), ("قيد التنفيذ", "6", AMBER), ("مراجعة", "3", SOFT), ("منجزة", "21", SOFT)], ["إعداد تقرير المبيعات · عالية", "زيارة العميل الأسبوعية · متوسطة", "مراجعة عقد الصيانة · اليوم"]),
 ("07-approvals", "حضور وموافقات من مكان واحد", "إجازات وسلف وعهد ومشتريات بقرار سريع", "الموافقات", "طلبات تنتظر قرارك", [("إجازات", "3", BLUE), ("سلف", "2", AMBER), ("عهد", "1", SOFT), ("مشتريات", "4", RED)], ["طلب إجازة · 3 أيام", "طلب عهدة تشغيل", "طلب شراء مستلزمات مكتبية"]),
 ("08-assistants", "مساعدون أذكياء يعرفون شركتك", "محاسبة وتحليل وإرشاد — ولا إجراء إلا بتأكيدك", "المساعدون", "لا إجراء إلا بتأكيدك", [("فهيم أفندي", "محاسبة", SOFT), ("عبدالغفور البرعي", "تحليل", BLUE), ("ابن الشركة", "إرشاد", AMBER), ("تأكيدك أولًا", "دائمًا", RED)], ["اسأل عن أرصدة العملاء", "حلّل تحصيل هذا الشهر", "دلّني على إعدادات الشركة"]),
]

def font(size): return ImageFont.truetype(str(FONT), size)
def text(d, xy, s, size=34, color=DARK, anchor="ra"):
    d.text(xy, s, font=font(size), fill=color, anchor=anchor, direction="rtl", language="ar")
def rounded(d, box, r, fill, outline=None, width=1):
    d.rounded_rectangle(box, radius=r, fill=fill, outline=outline, width=width)
def gradient(w, h, top, bottom):
    im = Image.new("RGB", (w, h)); d = ImageDraw.Draw(im)
    for y in range(h):
        t = y / h
        d.line([(0, y), (w, y)], fill=tuple(int(top[i] + (bottom[i]-top[i])*t) for i in range(3)))
    return im
def mark(path, size):
    im = Image.open(path).convert("RGBA")
    im = im.crop(im.split()[-1].getbbox())
    im.thumbnail((size, size), Image.LANCZOS)
    return im
def paste_center(base, im, cx, cy):
    base.paste(im, (int(cx - im.width/2), int(cy - im.height/2)), im)

def screenshot(item):
    slug, headline, sub, title, subtitle, stats, rows = item
    W, H = 1080, 1920
    im = gradient(W, H, DEEP, GREEN); d = ImageDraw.Draw(im)
    # brand row: Marsoud logo chip + name, Manasety credit opposite
    rounded(d, (W-210, 48, W-60, 198), 36, WHITE)
    paste_center(im, mark(LOGO, 118), W-135, 123)
    text(d, (W-235, 78), "مرصود", 54, WHITE)
    text(d, (W-235, 142), "Marsoud", 34, MINT)
    rounded(d, (60, 48, 210, 198), 36, WHITE)
    paste_center(im, mark(MANASETY, 118), 135, 123)
    text(d, (235, 92), "تطوير منصتي", 36, WHITE, "la")
    text(d, (235, 142), "manasety.ai/business", 27, MINT, "la")
    text(d, (W//2, 252), headline, 66, WHITE, "ma")
    text(d, (W//2, 340), sub, 36, MINT, "ma")
    # phone
    rounded(d, (90, 430, 990, 1860), 56, (10, 18, 28))
    rounded(d, (108, 448, 972, 1842), 44, (248, 250, 252))
    text(d, (170, 492), "9:41", 30, DARK, "la")
    paste_center(im, mark(LOGO, 66), 895, 540)
    text(d, (845, 512), "شركة الأفق التجارية", 35, DARK)
    text(d, (845, 558), "حساب تجريبي", 27, MUTED)
    d.line((150, 620, 930, 620), fill=LINE, width=2)
    text(d, (930, 660), title, 56, DARK)
    text(d, (930, 732), subtitle, 32, MUTED)
    y = 810
    for i, (label, value, color) in enumerate(stats):
        x2 = 930 - (i % 2) * 400; x1 = x2 - 370; yy = y + (i // 2) * 185
        rounded(d, (x1, yy, x2, yy+155), 28, color)
        text(d, (x2-26, yy+24), label, 29, MUTED)
        text(d, (x2-26, yy+78), value, 41, DARK)
    y += 420
    text(d, (930, y), "يحتاج انتباهك", 38, DARK); y += 72
    for row in rows:
        rounded(d, (170, y, 930, y+124), 26, WHITE, LINE, 2)
        d.ellipse((855, y+40, 895, y+80), fill=GREEN)
        text(d, (830, y+40), row, 31, DARK)
        y += 148
    out = STORE / "screenshots-2026" / f"{slug}.png"
    out.parent.mkdir(parents=True, exist_ok=True); im.save(out)
    return out

def feature():
    W, H = 1024, 500
    im = gradient(W, H, DEEP, GREEN); d = ImageDraw.Draw(im)
    rounded(d, (W-330, 70, W-70, 330), 48, WHITE)
    paste_center(im, mark(LOGO, 215), W-200, 200)
    text(d, (W-375, 92), "مرصود", 88, WHITE)
    text(d, (W-375, 196), "Marsoud", 46, MINT)
    text(d, (W-375, 262), "إدارة شركات ومحاسبة وفواتير وواتساب أعمال", 34, WHITE)
    # Manasety credit bar
    rounded(d, (150, 372, 540, 462), 28, WHITE)
    paste_center(im, mark(MANASETY, 72), 465, 417)
    text(d, (415, 392), "تطوير منصتي", 34, DARK)
    text(d, (415, 430), "manasety.ai/business", 24, MUTED)
    out = STORE / "feature-graphic-1024x500.png"; im.save(out)
    return out

def preview(paths, feat):
    cols, tw = 4, 420
    th = int(tw * 1920 / 1080)
    W = cols * tw + 50; H = 300 + 2 * (th + 20) + 30
    im = Image.new("RGB", (W, H), (245, 248, 246)); d = ImageDraw.Draw(im)
    f = Image.open(feat).resize((1024, 250), Image.LANCZOS)
    im.paste(f, (25, 25))
    text(d, (W-40, 60), "معاينة إدراج مرصود على Google Play", 44, DARK)
    text(d, (W-40, 125), "صور تسويقية باللوجو وتطوير منصتي — قبل الرفع", 32, MUTED)
    for i, p in enumerate(paths):
        s = Image.open(p).resize((tw, th), Image.LANCZOS)
        x = 20 + (i % cols) * (tw + 10); y = 300 + (i // cols) * (th + 20)
        im.paste(s, (x, y))
    out = Path.home() / "workspace/marsoud/play-preview-2026-12-19/preview.png"
    out.parent.mkdir(parents=True, exist_ok=True); im.save(out)
    return out

if __name__ == "__main__":
    feat = feature(); paths = [screenshot(s) for s in SCREENS]
    print("feature", feat); print("screenshots", len(paths)); print("preview", preview(paths, feat))
