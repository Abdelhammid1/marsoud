"""Frame REAL Marsoud app captures for Google Play.

MARSOUD-PLAY-REAL-SCREENS-01 (2026-12-19) — the previous marketing
screenshots drew invented screens and were rejected. These frame
actual captures of the current app (store/tools/
store_screenshots_test.dart renders the real router/screens with
demo data in the backend's payload shapes). This script only adds
a simple brand frame + an honest benefit headline around the real
capture; it never redraws app content.

Inputs:  raw captures in $CAPTURE_DIR (default /tmp/marsoud-caps),
         named 01-dashboard.png ... 08-agents.png (1080x2400).
Outputs: mobile/store/screenshots-2026/*.png (1080x1920),
         feature-graphic-1024x500.png,
         ~/workspace/marsoud/play-preview-2026-12-19/preview-real.png
Run from repository root:
    CAPTURE_DIR=/tmp/caps python mobile/store/tools/gen_play_real_screens.py
"""
import os
from pathlib import Path

from PIL import Image, ImageDraw, ImageFont

ROOT = Path(__file__).resolve().parents[3]
STORE = ROOT / "mobile/store"
FONT = ROOT / "mobile/assets/fonts/Rubik.ttf"
LOGO = ROOT / "mobile/assets/images/logo.png"
MANASETY = ROOT / "mobile/assets/images/manasety-logo.png"
CAPS = Path(os.environ.get("CAPTURE_DIR", "/tmp/marsoud-caps"))

GREEN = (21, 155, 84); DEEP = (8, 84, 48); DARK = (18, 38, 63)
MUTED = (100, 116, 139); WHITE = (255, 255, 255); MINT = (205, 240, 220)

# slug -> (headline, sub) — each describes only what the real
# screen in the frame actually shows.
SCREENS = [
    ("01-dashboard", "شركتك كلها في جوالك", "يومك ومهامك ومتابعاتك وموافقاتك في لمحة"),
    ("02-whatsapp", "واتساب أعمالك في مكان واحد", "محادثات عملائك وردودك من التطبيق"),
    ("03-invoices", "فواتيرك وتحصيلك تحت عينك", "المستحق والمحصّل والمتأخر بوضوح"),
    ("04-contracts", "عقودك وتقدمها واضح", "سبرنتات ومهام ودفعات كل عقد"),
    ("05-leads", "عملاؤك المحتملون بمتابعاتهم", "مراحل ومواعيد متابعة لا تضيع"),
    ("06-tasks", "مهامك بمواعيدها وأولوياتها", "كل مهمة وموعد تسليمها أمامك"),
    ("07-approvals", "موافقات فريقك من مكان واحد", "إجازات وسلف وعهد وطلبات شراء"),
    ("08-agents", "ثلاثة مساعدين يعرفون شركتك", "محاسبة وتحليل وإرشاد داخل مرصود"),
]


def font(size):
    return ImageFont.truetype(str(FONT), size)


def text(d, xy, s, size=34, color=DARK, anchor="ra"):
    d.text(xy, s, font=font(size), fill=color, anchor=anchor,
           direction="rtl", language="ar")


def rounded(d, box, r, fill, outline=None, width=1):
    d.rounded_rectangle(box, radius=r, fill=fill, outline=outline, width=width)


def gradient(w, h, top, bottom):
    im = Image.new("RGB", (w, h)); d = ImageDraw.Draw(im)
    for y in range(h):
        t = y / h
        d.line([(0, y), (w, y)],
               fill=tuple(int(top[i] + (bottom[i] - top[i]) * t)
                          for i in range(3)))
    return im


def mark(path, size):
    im = Image.open(path).convert("RGBA")
    im = im.crop(im.split()[-1].getbbox())
    im.thumbnail((size, size), Image.LANCZOS)
    return im


def paste_center(base, im, cx, cy):
    base.paste(im, (int(cx - im.width / 2), int(cy - im.height / 2)), im)


def brand_row(im, d, W):
    rounded(d, (W - 210, 48, W - 60, 198), 36, WHITE)
    paste_center(im, mark(LOGO, 118), W - 135, 123)
    text(d, (W - 235, 78), "مرصود", 54, WHITE)
    text(d, (W - 235, 142), "Marsoud", 34, MINT)
    rounded(d, (60, 48, 210, 198), 36, WHITE)
    paste_center(im, mark(MANASETY, 118), 135, 123)
    text(d, (235, 92), "تطوير منصتي", 36, WHITE, "la")
    text(d, (235, 142), "manasety.ai/business", 27, MINT, "la")


def screenshot(slug, headline, sub):
    W, H = 1080, 1920
    im = gradient(W, H, DEEP, GREEN); d = ImageDraw.Draw(im)
    brand_row(im, d, W)
    text(d, (W // 2, 252), headline, 64, WHITE, "ma")
    text(d, (W // 2, 338), sub, 36, MINT, "ma")
    # Phone frame; the real capture fills it (top of the screen,
    # cropped by the frame — pixels are the app's own).
    rounded(d, (90, 420, 990, 1880), 56, (10, 18, 28))
    cap = Image.open(CAPS / f"{slug}.png").convert("RGB")
    inner_w, inner_h = 864, 1424
    cap = cap.resize((inner_w, int(cap.height * inner_w / cap.width)),
                     Image.LANCZOS)
    cap = cap.crop((0, 0, inner_w, inner_h))
    mask = Image.new("L", (inner_w, inner_h), 0)
    ImageDraw.Draw(mask).rounded_rectangle(
        (0, 0, inner_w, inner_h), radius=44, fill=255)
    im.paste(cap, (108, 438), mask)
    out = STORE / "screenshots-2026" / f"{slug}.png"
    out.parent.mkdir(parents=True, exist_ok=True)
    im.save(out)
    return out


def feature():
    W, H = 1024, 500
    im = gradient(W, H, DEEP, GREEN); d = ImageDraw.Draw(im)
    rounded(d, (W - 330, 70, W - 70, 330), 48, WHITE)
    paste_center(im, mark(LOGO, 215), W - 200, 200)
    text(d, (W - 375, 92), "مرصود", 88, WHITE)
    text(d, (W - 375, 196), "Marsoud", 46, MINT)
    text(d, (W - 375, 262), "إدارة شركات ومحاسبة وفواتير وواتساب أعمال", 34, WHITE)
    rounded(d, (150, 372, 540, 462), 28, WHITE)
    paste_center(im, mark(MANASETY, 72), 465, 417)
    text(d, (415, 392), "تطوير منصتي", 34, DARK)
    text(d, (415, 430), "manasety.ai/business", 24, MUTED)
    out = STORE / "feature-graphic-1024x500.png"
    im.save(out)
    return out


def preview(paths, feat):
    cols, tw = 4, 420
    th = int(tw * 1920 / 1080)
    W = cols * tw + 50; H = 300 + 2 * (th + 20) + 30
    im = Image.new("RGB", (W, H), (245, 248, 246)); d = ImageDraw.Draw(im)
    im.paste(Image.open(feat).resize((1024, 250), Image.LANCZOS), (25, 25))
    text(d, (W - 40, 60), "معاينة إدراج مرصود — شاشات حقيقية", 44, DARK)
    text(d, (W - 40, 125),
         "من التطبيق نفسه ببيانات تجريبية — قبل الرفع", 32, MUTED)
    for i, p in enumerate(paths):
        s = Image.open(p).resize((tw, th), Image.LANCZOS)
        x = 20 + (i % cols) * (tw + 10); y = 300 + (i // cols) * (th + 20)
        im.paste(s, (x, y))
    out = (Path.home()
           / "workspace/marsoud/play-preview-2026-12-19/preview-real.png")
    out.parent.mkdir(parents=True, exist_ok=True)
    im.save(out)
    return out


if __name__ == "__main__":
    feat = feature()
    paths = [screenshot(slug, h, sub) for slug, h, sub in SCREENS]
    print("feature", feat)
    print("screenshots", len(paths))
    print("preview", preview(paths, feat))
