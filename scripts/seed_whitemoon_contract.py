#!/usr/bin/env python3
"""MARSOUD-CONTRACTS-SEED-WM (Abdelhamid 2026-12-17) — one-time seed for
the WhiteMoon (وايت مون) contract inside the Marsoud contracts module.

Fills an EXISTING contract (created by Abdelhamid in company #8, client
«بلاك صن» / Black Sun) with its 11 sprints, internal tasks (the 208
tickets of the internal developer manual, classified by task_type),
summarised acceptance items, and the 8 contract payments totalling
200,000 EGP. It does NOT activate the contract (baseline freezes at
activation, which stays Abdelhamid's decision after review) and sends
NO client emails: creation here uses the models + service mirrors
(ensure_project / ensure_milestone / log_event) only, none of which
notify; notify_client is never called by this script.

Sprint durations come from the contract payment schedule (15 weeks):
S1=2w, S2=1w, S3=1w, S4=2w, S5=2w, S6=1w, S7=1w, S8=2w, S9=1w,
S10=1w, S11=1w. The module counts duration_days in BUSINESS days
(company weekend, default Fri/Sat), so one week = 5 business days:
two-week sprints get duration_days=10, one-week sprints 5. Total
75 business days = 15 weeks. Client review (5 business days) and
re-review (3) run after each delivery per the contract and are not
inside duration_days; the schedule engine shifts forecast on overrun.

Payments: signing 40,000 fixed_date = contract start_date (closest
trigger the model supports; due immediately at signing), then
on_acceptance payments linked to the last sprint of each group
(S1 / S3 / S4 / S5 / S7 / S8), final 40,000 on acceptance of S11.

Idempotent: sprints matched by seq, tasks by "[TICKET-ID]" title
prefix inside the sprint milestone, acceptance items and payments
by exact title. Re-running creates nothing twice. --dry-run prints
the plan and writes nothing (session is rolled back).

Usage (on the server, from the repo root):
    .venv/bin/python scripts/seed_whitemoon_contract.py --dry-run
    .venv/bin/python scripts/seed_whitemoon_contract.py
    .venv/bin/python scripts/seed_whitemoon_contract.py --contract-id 12
"""
import argparse
import os
import sys
from decimal import Decimal
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
os.environ.setdefault("MARSOUD_ORPHAN_SWEEP_ON_BOOT", "0")

CONTRACT_VALUE = Decimal("200000")
CURRENCY = "EGP"
REVIEW_DAYS = 5
REREVIEW_DAYS = 3
BUSINESS_DAYS_PER_WEEK = 5

# (title, amount, trigger, [sprint_seqs], percent) — MARSOUD-CONTRACTS-UX-01:
# multi-sprint payments link ALL their sprints; due only when all accepted.
PAYMENTS = [
    ("دفعة التوقيع", "40000", "fixed_date", [], "20"),
    ("دفعة قبول السبرنت 1 (الأسبوع 2)", "20000", "on_acceptance", [1], "10"),
    ("دفعة قبول السبرنتين 2+3 (الأسبوع 4)", "20000", "on_acceptance", [2, 3], "10"),
    ("دفعة قبول السبرنت 4 (الأسبوع 6)", "20000", "on_acceptance", [4], "10"),
    ("دفعة قبول السبرنت 5 (الأسبوع 8)", "20000", "on_acceptance", [5], "10"),
    ("دفعة قبول السبرنتين 6+7 (الأسبوع 10)", "20000", "on_acceptance", [6, 7], "10"),
    ("دفعة قبول السبرنت 8 (الأسبوع 12)", "20000", "on_acceptance", [8], "10"),
    ("الدفعة الختامية — محضر التسليم والقبول (السبرنتات 9+10+11)",
     "40000", "on_acceptance", [9, 10, 11], "20"),
]

SPRINTS = [
 {
  "seq": 1,
  "title": "سبرنت 1 — الأساس والمحركات والبنية التحتية",
  "weeks": 2,
  "goal": "الطبقة التي يقوم عليها كل ما بعدها: الشجرة التنظيمية والصلاحيات والمحاسبة ومحركات التسعير والآجل وواجهة البرمجة، مع حراس البناء وأعلام الميزات.",
  "acceptance": [
   "النشر الآلي يعمل على بيئة الاختبار من الفرع الرئيسي، والبيئات الأربع منفصلة",
   "الشجرة التنظيمية والصلاحيات تعزل بيانات كل فرع/وكيل عن غيره",
   "القيود المحاسبية ببُعد تنظيمي إلزامي ولا تُعدَّل بعد الترحيل، والتصحيح بقيد عكسي",
   "مفتاح العملية يمنع تكرار أي عملية عند إعادة الإرسال",
   "محركا التسعير والآجل يعملان بطبقاتهما، والدفع المختلط مدعوم من الأساس",
   "واجهة البرمجة موثقة وعميل TypeScript مولّد منها، وأعلام الميزات تتحكم في كل سبرنت"
  ],
  "tasks": [
   [
    "S1-01",
    "إعداد المستودع والبيئات الأربع (تطوير، اختبار، تجريبية، إنتاج) وخط النشر الآلي",
    "feature"
   ],
   [
    "S1-02",
    "نموذج الهيكل التنظيمي: شركة، قطاع، منطقة، محافظة، مدينة، فرع، وكيل",
    "feature"
   ],
   [
    "S1-03",
    "التسلسل الإداري الهرمي أسفل كل وكيل وفرع وإدارة ومندوب",
    "feature"
   ],
   [
    "S1-04",
    "الأدوار والصلاحيات وحدود الرؤية وقواعد فصل المهام",
    "feature"
   ],
   [
    "S1-05",
    "سجل التدقيق لكل إنشاء وتعديل واعتماد وإلغاء",
    "feature"
   ],
   [
    "S1-06",
    "شجرة الحسابات والبُعد الإلزامي (شركة، وكيل، فرع) على كل قيد",
    "feature"
   ],
   [
    "S1-07",
    "دفتر الأستاذ مزدوج القيد ومبدأ القيد العكسي",
    "feature"
   ],
   [
    "S1-08",
    "مفتاح العملية الفريد وطابور العمليات (تهيئة العمل دون اتصال)",
    "feature"
   ],
   [
    "S1-09",
    "واجهة البرمجة الموحدة وتوثيقها",
    "feature"
   ],
   [
    "S1-10",
    "استيراد وتصدير البيانات: الأصناف والموردين والعملاء",
    "feature"
   ],
   [
    "S1-11",
    "مولّد مستندات PDF بالعربية",
    "feature"
   ],
   [
    "S1-12",
    "محرك التسعير: خصم المورد وهامش المنصة بأولوية قواعد قابلة للضبط",
    "feature"
   ],
   [
    "S1-13",
    "محرك الآجل بوحدة قابلة للضبط (يومي أو شهري أو سنوي) بمعاينة رقمية",
    "feature"
   ],
   [
    "S1-14",
    "إصدار النسب بتواريخ سريان وحفظ نسخة الشروط في كل أوردر",
    "feature"
   ],
   [
    "S1-15",
    "البيئة التجريبية ببيانات وهمية منفصلة عن الإنتاج",
    "feature"
   ],
   [
    "S1-16",
    "سجل الإصدارات داخل النظام",
    "feature"
   ],
   [
    "S1-17",
    "الأدوار تُنشأ وتُعدَّل من الإعدادات، لا أدوار مكتوبة في الشيفرة",
    "feature"
   ],
   [
    "S1-22",
    "قواعد الضريبة القابلة للضبط: نسبة لكل فئة أو صنف، وشمولها أو استبعادها من السعر",
    "feature"
   ],
   [
    "S1-23",
    "محرك الدفع المختلط: تقسيم الأوردر إلى جزء نقدي وجزء آجل",
    "feature"
   ],
   [
    "S1-24",
    "التزام قابلية التوسع: لا سقف مبرمج في أعداد الموردين والوكلاء والفروع والمستخدمين والطلبات",
    "feature"
   ],
   [
    "INF-01",
    "بادئة إصدار على كل المسارات: /api/v1/",
    "feature"
   ],
   [
    "INF-02",
    "توليد توثيق OpenAPI من نماذج Pydantic القائمة",
    "feature"
   ],
   [
    "INF-03",
    "توليد عميل TypeScript من التوثيق",
    "feature"
   ],
   [
    "INF-04",
    "تخزين سجل الإعدادات في Redis مع إبطاله عند التغيير",
    "feature"
   ],
   [
    "INF-05",
    "PgBouncer أمام قاعدة البيانات",
    "feature"
   ],
   [
    "INF-06",
    "فهارس إلزامية على (البُعد التنظيمي، التاريخ) في كل جداول الحركات",
    "feature"
   ],
   [
    "INF-10",
    "pyright و ruff و pytest-xdist في التكامل المستمر",
    "feature"
   ],
   [
    "INF-11",
    "GlitchTip لتتبع الأخطاء وسجلات بمعرّف طلب",
    "feature"
   ],
   [
    "INF-13",
    "إخراج وحدة التصنيع من النطاق وحفظها في فرع مؤرخ",
    "feature"
   ],
   [
    "SA-01",
    "طبقة أعلام الميزات: كل تذكرة وكل سبرنت خلفه علم يُشغَّل ويُطفأ",
    "feature"
   ],
   [
    "D-01",
    "الرموز التصميمية في مصدر واحد: الألوان والخطوط والمسافات والزوايا والظلال",
    "feature"
   ],
   [
    "D-02",
    "مكتبة مكونات لكل منصة فوق الرموز نفسها: زر، حقل، قائمة، جدول، بطاقة، تنبيه، نافذة، تبويب",
    "feature"
   ]
  ]
 },
 {
  "seq": 2,
  "title": "سبرنت 2 — الأدوار المتعددة والعمولات والضريبة",
  "weeks": 1,
  "goal": "استكمال طبقة الهوية بحسابات المورد والوكيل المتعددة وأدوارها، وشرائح العمولة وقواعد الضريبة.",
  "acceptance": [
   "حسابات المورد والوكيل المتعددة تعمل بأدوارها الخمسة لكل منهما",
   "شرائح العمولة تُحسب وتُعرض لكل مستحق",
   "قواعد الضريبة تُطبق على العمليات بحسب إعداداتها"
  ],
  "tasks": [
   [
    "S1-18",
    "حسابات متعددة للمورد بأدواره الخمسة (مندوب مبيعات، مدير مبيعات، مسؤول مخازن، مسؤول تحصيل، مسؤول حسابات)",
    "feature"
   ],
   [
    "S1-19",
    "حسابات متعددة للوكيل بأدواره الخمسة (حسابات العملاء، مدير ومندوبو المبيعات، مسؤول المخازن، عمال المخازن، مسؤول التحصيل)",
    "feature"
   ],
   [
    "S1-20",
    "العمولة بشرائح متدرجة بحسب قيمة التعامل أو الفئة",
    "feature"
   ],
   [
    "S1-21",
    "العمولة اختيارية لكل مورد، ويُقبل المورد بعمولة صفر",
    "feature"
   ],
   [
    "SA-02",
    "لوحة السبرنتات: التعريف والتذاكر والحالة ونسبة الإنجاز",
    "feature"
   ],
   [
    "SA-11",
    "انتحال شخصية أي مستخدم للمعاينة، مسجَّلًا ومحدودًا بوقت",
    "feature"
   ],
   [
    "SA-12",
    "مفاتيح وصول المبرمجين وتتبع نشاطهم",
    "feature"
   ],
   [
    "D-03",
    "شبكة الاستجابة ونقاط الكسر: 360 و768 و1024 و1440",
    "feature"
   ],
   [
    "D-04",
    "العربية والاتجاه من اليمين أصل، والإنجليزية إعداد",
    "feature"
   ]
  ]
 },
 {
  "seq": 3,
  "title": "سبرنت 3 — الكتالوج والسلة والأوردر",
  "weeks": 1,
  "goal": "واجهة العميل: الكتالوج وعروض الموردين والكميات والسلة، وإنشاء الأوردر وتقسيمه على الموردين، وتسجيل العميل وتغطية المناطق.",
  "acceptance": [
   "العميل يتصفح الكتالوج وعروض الموردين المعتمدة ويبني سلة بالكميات",
   "الأوردر يُنشأ ويُقسَّم على الموردين مع جزأيه النقدي والآجل",
   "تسجيل العميل وتغطية المناطق يعملان بحسب نطاق الخدمة"
  ],
  "tasks": [
   [
    "S2-01",
    "الكتالوج وعروض المورد: الصور والكميات والأسعار وصلاحية العرض",
    "feature"
   ],
   [
    "S2-02",
    "اعتماد عروض المورد من الإدارة قبل النشر",
    "feature"
   ],
   [
    "S2-03",
    "الكميات: المتاح والمحجوز، والنقص مع كل عملية شراء",
    "feature"
   ],
   [
    "S2-04",
    "الحد الأدنى للطلب لكل مورد وإلزام استكماله قبل الانتقال لمورد آخر",
    "feature"
   ],
   [
    "S2-05",
    "السلة: الإضافة والحذف وإظهار القيمة بعد كل تحديث",
    "feature"
   ],
   [
    "S2-06",
    "الأوردر وتقسيمه إلى أوردرات فرعية لكل مورد",
    "feature"
   ],
   [
    "S2-19",
    "تسجيل العميل: الفرع بحسب المنطقة، ورفع السجل التجاري والبطاقة الضريبية والرقم القومي، والتحقق برمز",
    "feature"
   ],
   [
    "S2-20",
    "الطلب من منطقة أخرى بعد التحقق من التغطية وفصل عنوان التسليم عن الفرع",
    "feature"
   ],
   [
    "S2-27",
    "أصناف بدون صور مع صورة افتراضية تلقائية بحسب الفئة",
    "feature"
   ],
   [
    "S2-29",
    "المفضلة وقوائم الأصناف المتكررة للعميل",
    "feature"
   ],
   [
    "S2-30",
    "مقارنة الأصناف جنبًا إلى جنب",
    "feature"
   ],
   [
    "INF-08",
    "TanStack Query لإدارة بيانات الخادم في الويب",
    "feature"
   ]
  ]
 },
 {
  "seq": 4,
  "title": "سبرنت 4 — الاعتماد والتسعير والائتمان",
  "weeks": 2,
  "goal": "الفحص الآلي ومستويا الاعتماد وتثبيت السعر، ونظام ائتمان وشروط دفع مرنين بالكامل، بما فيهما الدفع المختلط وحجز الائتمان وتحريره.",
  "acceptance": [
   "الفحص الآلي للسياسة يسبق الاعتماد، ومستويا الاعتماد والتصعيد يعملان بالحدود",
   "السعر يُثبَّت عند الاعتماد ولا يتغير بعده",
   "الائتمان يُحجز ويُحرَّر، والدفع المختلط وشروط الدفع المرنة تعمل"
  ],
  "tasks": [
   [
    "S2-07",
    "الفحص الآلي للسياسة قبل الاعتماد",
    "feature"
   ],
   [
    "S2-08",
    "مستويا الاعتماد (الفرع أو الوكيل ثم الشركة) والتصعيد عند تجاوز الحدود",
    "feature"
   ],
   [
    "S2-09",
    "محاور الحالة الخمسة: بيع وتوريد وتنفيذ وتحصيل ومحاسبة",
    "feature"
   ],
   [
    "S2-10",
    "تثبيت السعر والشروط عند الاعتماد النهائي",
    "feature"
   ],
   [
    "S2-11",
    "منع رفع السعر على الكمية المحجوزة مع إتاحته على الكمية الحرة",
    "feature"
   ],
   [
    "S2-12",
    "شفافية سعر المورد: إظهار وجود سعر أقل دون كشف الهوية",
    "feature"
   ],
   [
    "S2-13",
    "كتالوج شروط الدفع (المدة وعدد الأقساط والفاصل) وربطه بالعميل",
    "feature"
   ],
   [
    "S2-14",
    "الائتمان: التصنيفات والحدود ومعادلة المستخدم والمتاح",
    "feature"
   ],
   [
    "S2-15",
    "مدد ائتمان مرنة حتى 365 يومًا وأنماط تحصيل معرّفة من الإعدادات",
    "feature"
   ],
   [
    "S2-16",
    "العميل الموثق وغير الموثق بعلامة ظاهرة",
    "feature"
   ],
   [
    "S2-17",
    "الفاتورة الدوارة وعرض انضباط عملائها",
    "feature"
   ],
   [
    "S2-18",
    "ربط العميل بأكثر من وكيل أو فرع مع تحديد الأساسي ومنع الازدواجية",
    "feature"
   ],
   [
    "S2-21",
    "الإيقاف التلقائي عند التأخر ورفعه بصلاحية الإدارة أو الوكيل",
    "feature"
   ],
   [
    "S2-22",
    "مركز الإشعارات الموحّد وتنبيه العميل عند ورود عرض من مورد",
    "feature"
   ],
   [
    "S2-23",
    "الدفع المختلط في الأوردر: تحديد الكمية أو المبلغ الآجل والباقي نقدًا، باعتماد الإدارة",
    "feature"
   ],
   [
    "S2-24",
    "حجز الائتمان على الجزء الآجل وحده، وحد أدنى لمدة الآجل قابل للضبط",
    "feature"
   ],
   [
    "S2-25",
    "تحرير الائتمان تلقائيًا عند رفض الأوردر أو إلغائه أو تسليمه وتحوله لذمة",
    "feature"
   ],
   [
    "S2-26",
    "محرك تقييم العميل: حساب التقييم من حجم التعامل والالتزام بالسداد",
    "feature"
   ],
   [
    "S2-28",
    "الطلبات المؤجلة عند نفاد الكمية (back-order) بعلامة ظاهرة وموعد متوقع",
    "feature"
   ],
   [
    "INF-07",
    "بحث الكتالوج بـ pg_trgm وفهرس GIN مع تطبيع النص العربي",
    "feature"
   ],
   [
    "INF-09",
    "TanStack Table و react-hook-form و zod",
    "feature"
   ]
  ]
 },
 {
  "seq": 5,
  "title": "سبرنت 5 — الشراء والمخزون",
  "weeks": 2,
  "goal": "الجانب الآخر من الدورة: الشراء من المورد والاستلام والفاتورة والسداد، وحركة المخزون كاملة.",
  "acceptance": [
   "أمر الشراء يُنشأ لكل أوردر فرعي معتمد ويُستلم كليًا أو جزئيًا",
   "فاتورة المورد وسدادها مرتبطتان بالاستلام",
   "حركات المخزون كاملة ومتوازنة مع القيود"
  ],
  "tasks": [
   [
    "S3-01",
    "أمر الشراء لكل أوردر فرعي بعد الاعتماد",
    "feature"
   ],
   [
    "S3-02",
    "الاستلام: مقبول ومرفوض وناقص، مع الاستلام الجزئي",
    "feature"
   ],
   [
    "S3-03",
    "فاتورة المورد ومطابقتها بالكمية المستلمة",
    "feature"
   ],
   [
    "S3-04",
    "حسابات الموردين: كاش وآجل ودفعات مقدمة ومردودات",
    "feature"
   ],
   [
    "S3-05",
    "سداد المورد وكشف حسابه وطلبات السحب",
    "feature"
   ],
   [
    "S3-06",
    "تفعيل حدثي supply.received و supplier.payment.recorded في دليل القيود",
    "feature"
   ],
   [
    "S3-07",
    "المخزون: سجل حركات لا يُعدَّل، بالفعلي والمحجوز والمتاح والتالف",
    "feature"
   ],
   [
    "S3-08",
    "الجرد والتسوية بالاعتماد",
    "feature"
   ],
   [
    "S3-09",
    "العجز والزيادة بالصنف والكمية والفرع والمسؤول والسبب والمستند",
    "feature"
   ],
   [
    "S3-10",
    "التحويل بين الفروع والوكلاء",
    "feature"
   ],
   [
    "S3-11",
    "المردودات على الطرف الرافض ومعالجتها محاسبيًا",
    "feature"
   ],
   [
    "S3-12",
    "حد الطلب وأوامر الشراء التلقائية غير المعتمدة مع التجميع والتصعيد",
    "feature"
   ],
   [
    "S3-21",
    "مسار التصعيد الرباعي لأوامر الشراء التلقائية: العميل ثم الفرع أو الوكيل ثم الشركة ثم المورد، باعتماد عند كل خطوة",
    "feature"
   ]
  ]
 },
 {
  "seq": 6,
  "title": "سبرنت 6 — الشحن الداخلي والتسليم",
  "weeks": 1,
  "goal": "مناديب الشحن وخطوط السير وأنماط التسليم وإثباته، فوق طبقة مزوّد مجرّدة.",
  "acceptance": [
   "مناديب الشحن وخطوط السير والتعيين اليدوي والتلقائي تعمل",
   "أنماط التسليم وإثباته موثقة لكل شحنة"
  ],
  "tasks": [
   [
    "S3-13",
    "مناديب الشحن: الملف والمنطقة والمركبة والطاقة اليومية وساعات العمل",
    "feature"
   ],
   [
    "S3-14",
    "تعيين الشحنات يدويًا وتلقائيًا بحسب المنطقة والطاقة",
    "feature"
   ],
   [
    "S3-15",
    "خط السير اليومي لكل مندوب مرتبًا بالأولوية",
    "feature"
   ],
   [
    "S3-16",
    "حالات الشحنة وإثبات التسليم بكود تأكيد وتوقيع وصورة اختيارية",
    "feature"
   ],
   [
    "S3-17",
    "أنماط التسليم الثلاثة وحقل موعد التسليم في الشحنة",
    "feature"
   ],
   [
    "S3-18",
    "التسليم الجزئي وبدء الاستحقاق من تاريخ كل تسليم",
    "feature"
   ],
   [
    "S3-19",
    "عهدة المندوب للبضاعة والنقدية والتسوية اليومية",
    "feature"
   ],
   [
    "S3-20",
    "طبقة مزوّد شحن مجرّدة، والأسطول الداخلي أول مزوّد فيها",
    "feature"
   ],
   [
    "S3-22",
    "قواعد شحن لكل مورد عند التوصيل المباشر: المناطق والمدد والرسوم وسياسة المتجر",
    "feature"
   ],
   [
    "S3-23",
    "نقطة الاستلام كنمط تسليم رابع",
    "feature"
   ]
  ]
 },
 {
  "seq": 7,
  "title": "سبرنت 7 — التحصيل والمدفوعات",
  "weeks": 1,
  "goal": "دورة التحصيل كاملة بالعهدة والتوريد والمطابقة، وطبقة وسائل الدفع وبوابتها.",
  "acceptance": [
   "التحصيل يُسجَّل ويُؤكَّد برمز بين المندوب والعميل",
   "التوريد والمطابقة والعهدة مغلقة دون فروق غير مفسرة",
   "وسائل الدفع وبوابتها تعمل في دورة التحصيل"
  ],
  "tasks": [
   [
    "S4-01",
    "تسجيل التحصيل بالمندوب وتأكيده برمز بينه وبين العميل",
    "feature"
   ],
   [
    "S4-02",
    "توريد المندوب للفرع أو الوكيل برمز تأكيد",
    "feature"
   ],
   [
    "S4-03",
    "التوريد للخزينة أو البنك والمطابقة",
    "feature"
   ],
   [
    "S4-04",
    "فروق العجز والزيادة تُسجَّل ولا تُعدَّل بصمت",
    "feature"
   ],
   [
    "S4-05",
    "التوزيع على الفواتير والتحصيل الجزئي والدفعات المقدمة والمبالغ غير المخصصة",
    "feature"
   ],
   [
    "S4-06",
    "حالات التحصيل الكاملة من البدء حتى المطابقة أو العكس",
    "feature"
   ],
   [
    "S4-07",
    "قراءة مستندات السداد بالذكاء الاصطناعي ومسار المراجعة اليدوية",
    "feature"
   ],
   [
    "S4-08",
    "طبقة وسائل الدفع (نقدي، تحويل، خزينة، شيك، محفظة) وواجهة بوابة محجوزة",
    "feature"
   ],
   [
    "S4-09",
    "مرجع سداد موحّد يظهر في التنبيهات والفواتير",
    "feature"
   ],
   [
    "S4-10",
    "تنبيهات التحصيل الدورية والاستباقية قبل الاستحقاق",
    "feature"
   ],
   [
    "S4-21",
    "تكامل بوابة الدفع مع EasyKash فوق طبقة وسائل الدفع",
    "feature"
   ],
   [
    "S4-22",
    "روابط دفع حقيقية في تنبيهات التحصيل عبر البوابة",
    "feature"
   ],
   [
    "S4-25",
    "محفظة العميل ورصيد المتجر ونقاط المكافآت",
    "feature"
   ]
  ]
 },
 {
  "seq": 8,
  "title": "سبرنت 8 — النطاقات التجارية الثلاثة",
  "weeks": 2,
  "goal": "التموين والإيجارات والأراضي الزراعية، كل نطاق بواجهته المستقلة ودورته الكاملة فوق البنية المشتركة.",
  "acceptance": [
   "نطاق التموين يعمل بسجله وأصنافه وحصصه ودورته الكاملة",
   "نطاق الإيجارات يعمل بعقوده ودورته الكاملة",
   "نطاق الأراضي الزراعية يعمل بدورته الكاملة فوق البنية المشتركة"
  ],
  "tasks": [
   [
    "TM-01",
    "سجل المنافذ التموينية: البيانات والترخيص والمنطقة والحصة الدورية",
    "feature"
   ],
   [
    "TM-02",
    "الأصناف التموينية بسعرها المقرر ووحدة صرفها، منفصلة عن الكتالوج التجاري",
    "feature"
   ],
   [
    "TM-03",
    "الحصص: تعريف حصة كل منفذ لكل فترة، وترحيل غير المنصرف أو إسقاطه بإعداد",
    "feature"
   ],
   [
    "TM-04",
    "طلب الصرف من المنفذ ضمن حصته المتاحة",
    "feature"
   ],
   [
    "TM-05",
    "اعتماد الصرف بمستوياته وربطه بمحرك الاعتماد القائم",
    "feature"
   ],
   [
    "TM-06",
    "التسليم بإثبات بكود، وخصم الحصة لحظة التسليم المؤكَّد لا عند الطلب",
    "feature"
   ],
   [
    "TM-07",
    "التسعير المقرر: سعر ثابت لا يخضع للهامش ولا لرسوم الآجل",
    "feature"
   ],
   [
    "TM-08",
    "فرق الدعم: تسجيل الفرق بين السعر المقرر والتكلفة في حساب مستقل",
    "support"
   ],
   [
    "TM-09",
    "التسوية الدورية مع الجهة: كشف بالمنصرف والمستحق",
    "feature"
   ],
   [
    "TM-10",
    "تقارير التموين: المنصرف لكل منفذ ومنطقة وفترة، والمتبقي من الحصص",
    "feature"
   ],
   [
    "TM-11",
    "واجهة التموين المستقلة: لوحة للمنفذ ولوحة للإدارة",
    "feature"
   ],
   [
    "TM-12",
    "صلاحيات التموين: دور مسؤول التموين بحدود رؤيته",
    "feature"
   ],
   [
    "EJ-01",
    "سجل الوحدات: النوع والمساحة والموقع والمرافق والحالة",
    "feature"
   ],
   [
    "EJ-02",
    "حالات الوحدة: متاحة، محجوزة، مؤجرة، تحت الصيانة",
    "feature"
   ],
   [
    "EJ-03",
    "عقد الإيجار: المدة والقيمة والدورية وتاريخ البدء وشروط التجديد",
    "feature"
   ],
   [
    "EJ-04",
    "السداد المقدم والتأمين، وقيدهما التزامًا لا إيرادًا",
    "feature"
   ],
   [
    "EJ-05",
    "جدول الأقساط مولَّدًا من العقد ومربوطًا بدورة التحصيل القائمة",
    "feature"
   ],
   [
    "EJ-06",
    "الاعتراف بالإيراد موزعًا على المدة لا عند التحصيل",
    "feature"
   ],
   [
    "EJ-07",
    "التجديد والإنهاء المبكر وتسوية التأمين",
    "feature"
   ],
   [
    "EJ-08",
    "الزيادة الدورية بنسبة أو قيمة من الإعدادات",
    "feature"
   ],
   [
    "EJ-09",
    "مصروفات الوحدة وأثرها على صافي العائد",
    "feature"
   ],
   [
    "EJ-10",
    "تقارير الإيجارات: الإشغال والعائد والمتأخرات لكل وحدة ومنطقة",
    "feature"
   ],
   [
    "EJ-11",
    "واجهة الإيجارات المستقلة: لوحة المستأجر ولوحة الإدارة",
    "feature"
   ],
   [
    "EJ-12",
    "صلاحيات الإيجارات: دور مسؤول العقارات بحدود رؤيته",
    "feature"
   ],
   [
    "ZR-01",
    "سجل الأراضي: المساحة والموقع ونوع التربة ومصدر الري",
    "feature"
   ],
   [
    "ZR-02",
    "حالات الأرض: متاحة، متعاقد عليها، تحت الزراعة، بعد الحصاد",
    "feature"
   ],
   [
    "ZR-03",
    "عقد المشاركة: الموسم والمحصول ونسبة الحصة وشروطها",
    "feature"
   ],
   [
    "ZR-04",
    "الموسم الزراعي: تاريخ الزراعة والحصاد المتوقع ومراحله",
    "feature"
   ],
   [
    "ZR-05",
    "مدخلات الموسم: التكاليف وتحميلها على الطرف المسؤول عنها",
    "feature"
   ],
   [
    "ZR-06",
    "تقدير المحصول المتوقع وتحديثه خلال الموسم",
    "feature"
   ],
   [
    "ZR-07",
    "الحصاد: تسجيل الكمية الفعلية وجودتها",
    "feature"
   ],
   [
    "ZR-08",
    "التقييم: سعر التسويق المعتمد للمحصول وطريقة تحديده",
    "feature"
   ],
   [
    "ZR-09",
    "توزيع الحصص: حساب حصة كل طرف وقيدها محاسبيًا",
    "feature"
   ],
   [
    "ZR-10",
    "تسوية المشاركة: استلام الحصة عينًا أو نقدًا وأثرها على المخزون",
    "feature"
   ],
   [
    "ZR-11",
    "واجهة الزراعة المستقلة: لوحة المزارع ولوحة الإدارة",
    "feature"
   ],
   [
    "ZR-12",
    "تقارير المواسم: الإنتاجية والعائد لكل أرض وموسم ومحصول",
    "feature"
   ]
  ]
 },
 {
  "seq": 9,
  "title": "سبرنت 9 — المحاسبة والتقارير واللوحة الإشرافية",
  "weeks": 1,
  "goal": "القوائم المالية لكل فرع ووكيل، والتقارير والإقفال، واستكمال لوحة التحكم الإشرافية.",
  "acceptance": [
   "القوائم المالية تصدر لكل فرع ووكيل",
   "التقارير والإقفال يعملان دون كسر توازن القيود",
   "اللوحة الإشرافية تعرض حالة النظام والسبرنتات"
  ],
  "tasks": [
   [
    "S4-11",
    "حساب تأمين الوكيل وقيوده في شجرة الحسابات",
    "feature"
   ],
   [
    "S4-12",
    "العائد الاستثماري الشهري للوكيل والاسترداد بإخطار والخصم عند التعثر",
    "feature"
   ],
   [
    "S4-13",
    "حوافز الالتزام بالسداد بشرائح الهدف البيعي ونسبة الالتزام",
    "feature"
   ],
   [
    "S4-14",
    "محرك قواعد العقوبات وتفعيله وضبط شرائحه من الإعدادات",
    "feature"
   ],
   [
    "S4-15",
    "القوائم المالية: أستاذ عام وميزان مراجعة وأرباح وخسائر لكل فرع ووكيل ومجمعة",
    "feature"
   ],
   [
    "S4-16",
    "تقرير الإقفال اليومي لكل فرع ولكل وكيل ومجمع للإدارة",
    "feature"
   ],
   [
    "S4-17",
    "قفل الفترة المالية ومنع التعديل عليها",
    "feature"
   ],
   [
    "S4-18",
    "تصدير كل التقارير إلى Excel و PDF",
    "feature"
   ],
   [
    "S4-19",
    "لوحة مؤشرات الإدارة: مبيعات اليوم والتحصيل والمتأخرات وأعلى العملاء والموردين",
    "feature"
   ],
   [
    "S4-20",
    "إظهار الضريبة وأثرها على الربح، وإصدار الفواتير PDF",
    "feature"
   ],
   [
    "S4-23",
    "تقرير الربحية مفصّلًا بمصدر الربح: عمولة المورد وعمولة العميل ورسوم الآجل وهامش المنصة",
    "feature"
   ],
   [
    "S4-24",
    "لوحة تنافس العملاء: الأكثر شراءً والأكثر التزامًا بالسداد، بتفعيل اختياري",
    "feature"
   ],
   [
    "S4-26",
    "التوقيع الرقمي على الفواتير",
    "feature"
   ],
   [
    "INF-12",
    "جداول ملخّصة للوحة المؤشرات والأعمار يحدّثها Celery",
    "feature"
   ],
   [
    "SA-03",
    "بوابة المعاينة: تفعيل السبرنت المنتهي لحسابك وحدك قبل العميل",
    "feature"
   ],
   [
    "SA-04",
    "النشر والإخفاء بضغطة لكل ميزة وسبرنت",
    "feature"
   ],
   [
    "SA-05",
    "سجل المراجعة: حالة كل تذكرة ومن قبلها ومتى وسبب الرفض",
    "feature"
   ],
   [
    "SA-06",
    "فجوات المساعد الذكي: ما عجز عنه وإجابته وإعادة الفهرسة",
    "feature"
   ],
   [
    "SA-07",
    "قائمة النواقص والملاحظات المفتوحة بمصدرها وموعدها",
    "feature"
   ],
   [
    "SA-08",
    "قناة بلاغات المبرمجين: مشكلة أو استيضاح أو طلب قرار",
    "feature"
   ],
   [
    "SA-09",
    "صحة النظام: الطوابير والمهام الدورية وآخر نسخة احتياطية",
    "feature"
   ],
   [
    "SA-10",
    "سجل الإصدارات: ما أُضيف في كل سبرنت بتاريخه",
    "feature"
   ]
  ]
 },
 {
  "seq": 10,
  "title": "سبرنت 10 — التوسع التجاري والتطبيقات ونقاط البيع",
  "weeks": 1,
  "goal": "المناقصات والاشتراكات والدعم، وتطبيقات الموبايل، والعمل دون اتصال ونقاط البيع وسطح المكتب.",
  "acceptance": [
   "المناقصات والاشتراكات والدعم تعمل بدوراتها",
   "تطبيقات الموبايل ونقاط البيع تعمل، بما فيها العمل دون اتصال والمزامنة",
   "غلاف سطح المكتب يعمل فوق الويب"
  ],
  "tasks": [
   [
    "S5-01",
    "المناقصات: طرح الاحتياج ومنافسة الموردين المؤهلين بعروض وشروط ومواعيد",
    "feature"
   ],
   [
    "S5-02",
    "اختيار العرض وتحويله إلى أوردر مباشرة",
    "feature"
   ],
   [
    "S5-03",
    "طرح المناقصة من جانب المورد كذلك",
    "feature"
   ],
   [
    "S5-04",
    "الشات مع الشركة فقط وسجل المحادثات متاح للإدارة",
    "feature"
   ],
   [
    "S5-05",
    "منع تبادل أرقام الاتصال نصًا وبالصور البديلة",
    "feature"
   ],
   [
    "S5-06",
    "اشتراكات الموردين: الفئات والمدد والتفعيل والإيقاف والفوترة",
    "feature"
   ],
   [
    "S5-07",
    "بانر الإعلانات في الويب والتطبيقين وإدارته من لوحة التحكم",
    "feature"
   ],
   [
    "S5-08",
    "الفئات التجارية المرنة بحقول وتصنيفات ديناميكية",
    "feature"
   ],
   [
    "S5-09",
    "مواعيد التسليم بالطاقة الاستيعابية وتعطيل المشغول",
    "feature"
   ],
   [
    "S5-10",
    "ساعات العمل واقتراح الموعد من العميل أو من النظام",
    "feature"
   ],
   [
    "S5-11",
    "طلب إضافة مورد جديد ودورة اعتماده وتفعيل حسابه",
    "feature"
   ],
   [
    "S5-12",
    "تذاكر الدعم منفصلة عن الشات بحالات وأولوية ومسؤول",
    "support"
   ],
   [
    "S5-13",
    "شارات المورد والتحقق منه وتقييمه",
    "feature"
   ],
   [
    "S6-01",
    "الهيكل المشترك للتطبيقات فوق واجهة البرمجة الموحدة",
    "feature"
   ],
   [
    "S6-02",
    "تطبيق العميل: التسجيل ورفع المستندات والتصفح والسلة والطلب واختيار شرط الدفع",
    "feature"
   ],
   [
    "S6-03",
    "تطبيق العميل: متابعة الأوردرات والشحنات والمدفوعات وتقييمه وحد ائتمانه",
    "feature"
   ],
   [
    "S6-04",
    "تطبيق العميل: رفع مستند السداد وإعادة الطلب بنقرة واحدة مع التأكيد",
    "feature"
   ],
   [
    "S6-05",
    "تطبيق المورد: إدارة العروض والأصناف والكميات والأسعار ضمن قواعد التسعير",
    "feature"
   ],
   [
    "S6-06",
    "تطبيق المورد: أوامر الشراء وكشف الحساب والإشعارات",
    "feature"
   ],
   [
    "S6-07",
    "تطبيق المندوب: خط السير والتسليم وكود التأكيد",
    "feature"
   ],
   [
    "S6-08",
    "تطبيق المندوب: التحصيل والرمز والعهدة والتوريد",
    "feature"
   ],
   [
    "S6-09",
    "تطبيق المندوب: البيع وإنشاء الطلب",
    "feature"
   ],
   [
    "S6-10",
    "تتبع الموقع الجغرافي وصفحة متابعة الشحنة",
    "feature"
   ],
   [
    "S6-11",
    "البناء والنشر على Android و iOS عبر حسابات صاحب المشروع",
    "feature"
   ],
   [
    "S7-01",
    "التخزين المحلي وطابور العمليات في كل تطبيق",
    "feature"
   ],
   [
    "S7-02",
    "المزامنة التلقائية عند عودة الاتصال وإظهار حالتها",
    "feature"
   ],
   [
    "S7-03",
    "معالجة تعارض البيانات بقواعد معلنة",
    "feature"
   ],
   [
    "S7-04",
    "منع تكرار الطلب والتحصيل والقيد عند المزامنة",
    "feature"
   ],
   [
    "S7-05",
    "نسخة سطح المكتب تعمل متصلة وغير متصلة",
    "feature"
   ],
   [
    "S7-06",
    "تطبيق نقاط البيع: البيع السريع والباركود والخصومات والفاتورة",
    "feature"
   ],
   [
    "S7-07",
    "نقاط البيع: الورديات وتقفيل الخزينة وأثر البيع على المخزون",
    "feature"
   ],
   [
    "S7-08",
    "النسخ الاحتياطي اليومي على ثلاثة مستويات واختبار الاستعادة",
    "feature"
   ],
   [
    "S7-09",
    "المساعدة داخل الشاشة لكل وظيفة جديدة",
    "feature"
   ],
   [
    "D-05",
    "إعادة كساء الشاشات الـ96 القائمة على الاتجاه الجديد",
    "feature"
   ],
   [
    "D-06",
    "الحالات الأربع لكل شاشة: تحميل، فارغة، خطأ، نجاح",
    "feature"
   ],
   [
    "D-07",
    "معايير بصرية: تباين كافٍ، وحد أدنى لمساحة اللمس، ورسائل خطأ بالعربية مفهومة",
    "feature"
   ]
  ]
 },
 {
  "seq": 11,
  "title": "سبرنت 11 — القبول والتسليم",
  "weeks": 1,
  "goal": "تنفيذ سيناريوهات القبول كاملة، وتصحيح الملاحظات، وتفعيل الإنتاج والنشر، وتسليم الأدلة.",
  "acceptance": [
   "نجاح جميع سيناريوهات القبول دون ملاحظة حرجة مفتوحة",
   "إغلاق كل ملاحظة بسجل يوضح ما جرى",
   "النظام يعمل على الإنتاج والتطبيقات متاحة للتثبيت",
   "تسليم دليل التشغيل وتوقيع محضر التسليم والقبول"
  ],
  "tasks": [
   [
    "A-01",
    "تنفيذ سيناريوهات القبول كاملة بتسلسلها الفعلي",
    "feature"
   ],
   [
    "A-02",
    "تصحيح الملاحظات الواقعة ضمن النطاق",
    "bug"
   ],
   [
    "A-03",
    "تفعيل بيئة الإنتاج والنشر على متجري التطبيقات",
    "feature"
   ],
   [
    "A-04",
    "دليل التشغيل الشامل ومحضر التسليم والقبول",
    "feature"
   ]
  ]
 }
]

from app import create_app, db  # noqa: E402
from app.models import (  # noqa: E402
    Company, Customer, Contract, ContractSprint, SprintAcceptanceItem,
    ContractPayment, Task, TaskPriority,
)
from app.services import contracts as svc  # noqa: E402


def find_customer(company_id):
    """«بلاك صن» / Black Sun as a Customer inside the company."""
    rows = Customer.query.filter_by(company_id=company_id).all()
    hits = [c for c in rows
            if "بلاك صن" in (c.name or "")
            or "black sun" in (c.name or "").lower()
            or "blacksun" in (c.name or "").lower().replace(" ", "")]
    return hits, rows


def find_contract(company_id, contract_id, customer):
    if contract_id:
        c = Contract.query.filter_by(id=contract_id,
                                     company_id=company_id).first()
        return [c] if c else []
    rows = (Contract.query.filter_by(company_id=company_id)
            .filter(Contract.deleted_at.is_(None)).all())
    hits = [c for c in rows
            if "وايت مون" in (c.title or "")
            or "whitemoon" in (c.title or "").lower().replace(" ", "")
            or (customer and c.customer_id == customer.id)]
    return hits


def main():
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--company-id", type=int, default=8)
    ap.add_argument("--contract-id", type=int, default=None)
    ap.add_argument("--dry-run", action="store_true")
    args = ap.parse_args()
    dry = args.dry_run
    tag = "[dry-run] " if dry else ""

    app = create_app()
    with app.app_context():
        company = db.session.get(Company, args.company_id)
        if company is None:
            print(f"❌ لا توجد شركة برقم {args.company_id}")
            return 1
        print(f"الشركة: #{company.id} {company.name}")

        customers, all_customers = find_customer(args.company_id)
        if len(customers) != 1:
            print(f"❌ وجدت {len(customers)} عميلًا يطابق «بلاك صن» "
                  f"داخل الشركة #{args.company_id}؛ لن أنشئ عميلًا من عندي.")
            for c in customers:
                print(f"   - عميل #{c.id}: {c.name}")
            partial = [c for c in all_customers
                       if "بلاك" in (c.name or "")
                       or "black" in (c.name or "").lower()
                       or "صن" in (c.name or "")]
            if partial:
                print("عملاء مطابقون جزئيًا:")
                for c in partial:
                    print(f"   - عميل #{c.id}: {c.name}")
            tenants = [t for t in Company.query.all()
                       if "بلاك صن" in (t.name or "")
                       or "black sun" in (t.name or "").lower()]
            for t in tenants:
                print(f"ملحوظة: توجد شركة tenant مطابقة: #{t.id} {t.name} "
                      "(لم أستخدمها؛ المطلوب عميل داخل شركة عبدالحميد)")
            return 1
        customer = customers[0]
        print(f"العميل: #{customer.id} {customer.name}")

        hits = find_contract(args.company_id, args.contract_id, customer)
        if len(hits) != 1:
            print(f"❌ وجدت {len(hits)} عقدًا مطابقًا؛ توقفت دون تعديل. "
                  "استخدم --contract-id لتحديد العقد.")
            for c in hits:
                print(f"   - عقد #{c.id}: «{c.title}» عميل #{c.customer_id} "
                      f"حالة {c.status.value} بدء {c.start_date}")
            return 1
        contract = hits[0]
        print(f"العقد: #{contract.id} «{contract.title}» "
              f"حالة {contract.status.value} بدء {contract.start_date} "
              f"قيمة {contract.value} {contract.currency}")

        created = {"sprints": 0, "tasks": 0, "acceptance": 0, "payments": 0}
        skipped = {"sprints": 0, "tasks": 0, "acceptance": 0, "payments": 0}

        # Link to Black Sun + fill only missing contract fields.
        if contract.customer_id != customer.id:
            print(f"{tag}ربط العقد بالعميل «{customer.name}» "
                  f"(كان عميل #{contract.customer_id})")
            contract.customer_id = customer.id
        if not contract.value:
            print(f"{tag}قيمة العقد ← {CONTRACT_VALUE}")
            contract.value = CONTRACT_VALUE
        if not contract.currency or contract.currency == "SAR":
            # SAR is the module default; the WhiteMoon contract is EGP.
            # Only override the untouched default, never a set currency
            # other than the default.
            if contract.currency != CURRENCY:
                print(f"{tag}عملة العقد ← {CURRENCY} (كانت {contract.currency})")
                contract.currency = CURRENCY
        if not contract.review_days:
            contract.review_days = REVIEW_DAYS
        if not contract.rereview_days:
            contract.rereview_days = REREVIEW_DAYS
        db.session.flush()
        svc.ensure_project(contract, contract.created_by_id)
        db.session.flush()

        existing_sprints = {s.seq: s for s in contract.sprints}
        sprint_by_seq = {}
        # Planned windows from contract start (business days) so tasks
        # carry start/deadline even before activation freezes baseline.
        from whitemoon_ticket_details import ticket_description
        _rest = contract.company.rest_weekdays if contract.company else {4, 5}
        _cursor = svc.next_business_day(contract.start_date, _rest)
        planned = {}
        for spec in SPRINTS:
            _dur = spec["weeks"] * BUSINESS_DAYS_PER_WEEK
            _end = svc.sprint_end(_cursor, _dur, _rest)
            planned[spec["seq"]] = (_cursor, _end)
            _cursor = svc.add_business_days(_end, 1, _rest)
        for spec in SPRINTS:
            sprint = existing_sprints.get(spec["seq"])
            duration = spec["weeks"] * BUSINESS_DAYS_PER_WEEK
            if sprint is None:
                sprint = ContractSprint(
                    company_id=contract.company_id, contract_id=contract.id,
                    seq=spec["seq"], title=spec["title"], goal=spec["goal"],
                    duration_days=duration,
                    created_by_id=contract.created_by_id)
                db.session.add(sprint)
                db.session.flush()
                created["sprints"] += 1
                print(f"{tag}+ {spec['title']} ({spec['weeks']} أسبوع = "
                      f"{duration} أيام عمل، {len(spec['tasks'])} مهمة)")
            else:
                skipped["sprints"] += 1
                print(f"= موجود: {sprint.title} (seq {sprint.seq})")
            sprint_by_seq[spec["seq"]] = sprint
            svc.ensure_milestone(contract, sprint)
            db.session.flush()

            have_items = {i.text for i in sprint.acceptance_items}
            seq = max([i.seq for i in sprint.acceptance_items], default=0)
            for text in spec["acceptance"]:
                if text in have_items:
                    skipped["acceptance"] += 1
                    continue
                seq += 1
                db.session.add(SprintAcceptanceItem(
                    company_id=contract.company_id, sprint_id=sprint.id,
                    seq=seq, text=text,
                    created_by_id=contract.created_by_id))
                created["acceptance"] += 1
            db.session.flush()

            have_tasks = {
                t.title for t in Task.query.filter_by(
                    company_id=contract.company_id,
                    milestone_id=sprint.milestone_id).all()}
            for tid, title, task_type in spec["tasks"]:
                full = f"[{tid}] {title}"
                if full in have_tasks:
                    skipped["tasks"] += 1
                    continue
                _ps, _pe = planned[spec["seq"]]
                db.session.add(Task(
                    company_id=contract.company_id, title=full,
                    description=ticket_description(
                        tid, sprint_title=spec["title"],
                        sprint_goal=spec["goal"],
                        acceptance_items=spec["acceptance"]),
                    project_id=contract.project_id,
                    milestone_id=sprint.milestone_id,
                    assigned_to_id=contract.created_by_id,
                    created_by_id=contract.created_by_id,
                    priority=TaskPriority.MEDIUM,
                    start_date=sprint.forecast_start or _ps,
                    deadline=sprint.forecast_end or _pe,
                    task_type=task_type))
                created["tasks"] += 1
            db.session.flush()

        have_payments = {p.title: p for p in contract.payments}
        for title, amount, trigger, sprint_seqs, percent in PAYMENTS:
            payment = have_payments.get(title)
            if payment is not None:
                skipped["payments"] += 1
                print(f"= موجودة: {title}")
            else:
                payment = ContractPayment(
                    company_id=contract.company_id, contract_id=contract.id,
                    sprint_id=(sprint_by_seq[sprint_seqs[-1]].id
                               if sprint_seqs else None),
                    title=title, amount=Decimal(amount),
                    percent=Decimal(percent), trigger=trigger,
                    due_date=(contract.start_date
                              if trigger == "fixed_date" else None),
                    created_by_id=contract.created_by_id)
                db.session.add(payment)
                db.session.flush()
                created["payments"] += 1
                print(f"{tag}+ دفعة: {title} — {amount} {CURRENCY} ({trigger})")
            if sprint_seqs:
                svc.link_payment_sprints(
                    contract, payment,
                    [sprint_by_seq[q].id for q in sprint_seqs])
        db.session.flush()

        if created["sprints"] or created["payments"]:
            svc.log_event(
                contract, "contract_seeded",
                "بُذر هيكل عقد وايت مون: 11 سبرنتًا و208 مهمة داخلية "
                "و8 دفعات (200,000 جنيه) عبر سكربت seed؛ "
                "العقد لم يُفعَّل بعد.")
        total = sum(Decimal(p[1]) for p in PAYMENTS)
        print(f"\nالملخص: أُنشئ {created} · موجود مسبقًا {skipped}")
        print(f"مجموع الدفعات المخططة: {total} {CURRENCY}")
        if dry:
            db.session.rollback()
            print("[dry-run] لم يُكتب شيء. شغّل دون --dry-run للتنفيذ.")
        else:
            db.session.commit()
            print("✅ تم. راجع السبرنتات في صفحة العقد ثم فعّله بنفسك "
                  "لتثبيت الـ baseline.")
        return 0


if __name__ == "__main__":
    raise SystemExit(main())
