"""Generate current Marsoud Play screenshots (1080x1920) with demo data.

The screens mirror the current app modules and identity. No customer data.
Run from repository root: python mobile/store/tools/gen_screenshots_2026.py
"""
from pathlib import Path
from PIL import Image, ImageDraw, ImageFont

ROOT = Path(__file__).resolve().parents[3]
OUT = ROOT / "mobile/store/screenshots-2026"
FONT = ROOT / "mobile/assets/fonts/Rubik.ttf"
LOGO = ROOT / "mobile/assets/images/logo.png"
W, H = 1080, 1920
GREEN = (21, 155, 84); DARK = (18, 38, 63); MUTED = (100, 116, 139)
BG = (237, 247, 241); CARD = (255, 255, 255); LINE = (226, 232, 240)
SOFT = (232, 248, 238); AMBER = (254, 243, 199); RED = (254, 226, 226); BLUE = (219, 234, 254)

SCREENS = [
 ("01-home", "شركتك كلها في لمحة", "يومي", "السبت 19 ديسمبر", [("مهام متأخرة", "3", RED), ("موافقات تنتظرك", "5", AMBER), ("تحصيل اليوم", "12,400 ر.س", SOFT), ("عملاء جدد", "8", BLUE)], ["متابعة عرض سعر شركة الأفق", "اعتماد طلب إجازة", "فاتورة مستحقة اليوم"]),
 ("02-whatsapp", "واتساب عملائك في مكان واحد", "واتساب", "صندوق محادثات الشركة", [("غير مقروءة", "6", SOFT), ("تحتاج ردًا", "4", AMBER), ("قوالب معتمدة", "8", BLUE), ("متابعات اليوم", "3", RED)], ["شركة الأفق: شكرًا، نراجع العرض", "مؤسسة النور: تم استلام الفاتورة", "مسودة رد ذكية جاهزة للمراجعة"]),
 ("03-invoices", "فواتير وتحصيل بلا متابعة يدوية", "الفواتير", "ملخص هذا الشهر", [("المحصّل", "86,200 ر.س", SOFT), ("المستحق", "24,750 ر.س", AMBER), ("المتأخر", "6,300 ر.س", RED), ("فواتير جديدة", "18", BLUE)], ["INV-1048 · شركة الأفق · مدفوعة", "INV-1049 · مؤسسة النور · مستحقة", "INV-1050 · مجموعة الريان · جزئية"]),
 ("04-contracts", "عقودك ودفعاتها تحت عينك", "العقود", "تقدم التنفيذ والدفعات", [("عقود نشطة", "12", SOFT), ("دفعة قريبة", "3", AMBER), ("بنود قبول", "7", BLUE), ("متأخرات", "1", RED)], ["عقد تشغيل سنوي · 68٪ منجز", "دفعة السبرنت الثاني · الأحد", "محضر قبول جاهز للتوقيع"]),
 ("05-leads", "عملاؤك المحتملون بلا فرصة ضائعة", "العملاء المحتملون", "مراحل ومتابعات مستحقة", [("جدد", "14", BLUE), ("تم التواصل", "9", SOFT), ("تفاوض", "6", AMBER), ("أُرسل العرض", "4", RED)], ["شركة الأفق · اجتماع غدًا", "مؤسسة النور · أُرسل العرض", "مجموعة الريان · متابعة اليوم"]),
 ("06-tasks", "مهام فريقك بأولويات واضحة", "المهام", "كل مهمة وموعد تسليمها", [("جديدة", "8", BLUE), ("قيد التنفيذ", "6", AMBER), ("مراجعة", "3", SOFT), ("منجزة", "21", SOFT)], ["إعداد تقرير المبيعات · عالية", "زيارة العميل الأسبوعية · متوسطة", "مراجعة عقد الصيانة · اليوم"]),
 ("07-approvals", "قراراتك من مكان واحد", "الموافقات", "طلبات تنتظر قرارك", [("إجازات", "3", BLUE), ("سلف", "2", AMBER), ("عهد", "1", SOFT), ("مشتريات", "4", RED)], ["طلب إجازة · 3 أيام", "طلب عهدة تشغيل", "طلب شراء مستلزمات مكتبية"]),
 ("08-assistants", "ثلاثة مساعدين يعرفون شركتك", "المساعدون", "لا إجراء إلا بتأكيدك", [("فهيم أفندي", "محاسبة", SOFT), ("عبدالغفور البرعي", "تحليل", BLUE), ("ابن الشركة", "إرشاد", AMBER), ("تأكيدك أولًا", "دائمًا", RED)], ["اسأل عن أرصدة العملاء", "حلّل تحصيل هذا الشهر", "دلّني على إعدادات الشركة"]),
]

def font(size, bold=False):
    return ImageFont.truetype(str(FONT), size)

def text(d, xy, s, size=34, color=DARK, anchor="ra"):
    d.text(xy, s, font=font(size), fill=color, anchor=anchor, direction="rtl", language="ar")

def rounded(d, box, radius, fill, outline=None, width=1):
    d.rounded_rectangle(box, radius=radius, fill=fill, outline=outline, width=width)

def make(item):
    slug, caption, title, subtitle, stats, rows = item
    im = Image.new("RGB", (W, H), BG); d = ImageDraw.Draw(im)
    d.rectangle((0, 0, W, 14), fill=GREEN)
    text(d, (W//2, 92), caption, 52, DARK, "ma")
    rounded(d, (70, 190, 1010, 1810), 54, (10, 18, 28))
    rounded(d, (88, 208, 992, 1792), 42, (248, 250, 252))
    text(d, (150, 258), "9:41", 30, DARK, "la")
    logo = Image.open(LOGO).convert("RGBA"); logo.thumbnail((72, 72))
    im.paste(logo, (880, 300), logo)
    text(d, (855, 312), "شركة الأفق التجارية", 36, DARK, "ra")
    text(d, (855, 362), "حساب تجريبي", 27, MUTED, "ra")
    d.line((130, 430, 950, 430), fill=LINE, width=2)
    text(d, (930, 485), title, 58, DARK, "ra")
    text(d, (930, 562), subtitle, 32, MUTED, "ra")
    y = 650
    for i, (label, value, color) in enumerate(stats):
        x2 = 930 - (i % 2) * 405; x1 = x2 - 375; yy = y + (i // 2) * 190
        rounded(d, (x1, yy, x2, yy+160), 28, color)
        text(d, (x2-28, yy+28), label, 29, MUTED, "ra")
        text(d, (x2-28, yy+82), value, 42, DARK, "ra")
    y += 430
    text(d, (930, y), "يحتاج انتباهك", 38, DARK, "ra"); y += 75
    for row in rows:
        rounded(d, (150, y, 930, y+132), 26, CARD, LINE, 2)
        d.ellipse((860, y+42, 900, y+82), fill=GREEN)
        text(d, (835, y+42), row, 31, DARK, "ra")
        y += 158
    rounded(d, (150, 1640, 930, 1745), 52, GREEN)
    text(d, (540, 1668), "مرصود", 40, (255,255,255), "ma")
    OUT.mkdir(parents=True, exist_ok=True)
    im.save(OUT / f"{slug}.png")

if __name__ == "__main__":
    for s in SCREENS: make(s)
    print(f"wrote {len(SCREENS)} screenshots to {OUT}")
