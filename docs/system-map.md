# مرصود — خريطة النظام والمميزات (وثيقة حية)

> **هذه هي الوثيقة المرجعية الأولى لأي شخص أو وكيل يدخل على مرصود.**
> اقرأها قبل قراءة الكود. أي ميزة تُضاف أو تُعدَّل أو تُحذف يجب أن تُكتب هنا
> في نفس المهمة التي نُفذت فيها — انظر `development-rules.md`. لا تعتمد على
> ذاكرتك عن النظام؛ اعتمد على هذه الوثيقة، وتحقق من الكود عند الشك.

- الريبو: `Abdelhammid1/marsoud` — Flask monolith + Flutter mobile
- آخر تحديث: 2026-12-17 (مراجعة شاملة + أولوية 1 كاملة + أولوية 2 جزئيًا: مجالات 1–5 واختبارات مفحوصة، SaaS جزئي، والباقي توقف عند حد معدل GitHub؛ توقيعات الملفات المفحوصة محفوظة في وثائق العمل الخارجية)
- علامات الحالة: ✅ مفحوص من محتوى الكود فعليًا · ◐ مستنتج من أسماء ملفات/اختبارات/مigrations وصفية (أكّد عند البناء) · 🗓 مخطط ولم يُبنَ بعد

## البنية

- طبقات: `app/models` (78 ملفًا) + `app/routes` blueprints (68) + `app/services` منطق أعمال (123) + `app/agent` وكيل ذكي (16) + `app/templates` Jinja (63 مجلدًا) + `app/static` + `app/cli.py`
- دخول: `flask_app.py`، إعدادات `config.py`، نشر `deploy.sh`، تهيئة `setup.py`/`seed.py`/`make_superadmin.py`
- قاعدة بيانات SQLAlchemy + Flask-Migrate/Alembic (181 migration، merge heads كثيرة — تحقق من الـ head قبل أي migration جديدة)
- موبايل Flutter في `mobile/`، وAPI في `app/routes/api_v1*` مع عقد موثق `docs/mobile-api-contract.md`
- أسلوب العمل موثق في الريبو: `TICKETS.md` حتى `TICKETS-CYCLE7.md` وrunbooks في `docs/`
- اختبارات ✅ جزئيًا (2026-12-17): 285 `tests/audit_*.py` + 22 Playwright + `test_tickets_playwright.py` الضخم (فحوصات تذاكر E2E بلقطات وتقرير، خادم محلي يُستدعى تلقائيًا). `_audit_guard.py` يمنع حذفًا جماعيًا بلا WHERE على جداول حساسة، و`_teardown.py` يمسح آثار شركة الاختبار ويكنس الصفوف اليتيمة. توجد audits حارسة شاملة (route coverage, sidebar, registry, permissions, tenant isolation, design tokens, a11y) ◐ من الأسماء: أي وحدة جديدة يجب أن تُسجَّل في كل السجلات المركزية وإلا كسرتها. طريقة التشغيل الموحدة ◐ لم تُفحص بعد.

## اتفاقيات الكود

- كود تذكرة في التعليقات: `MARSOUD-<FEATURE>-<NN> (Abdelhamid YYYY-MM-DD)` ✅
- الحالات Enum/ثوابت + `label_ar` + `badge_class` ✅
- كل جدول تقريبًا `company_id` مفهرس (multi-tenant) ✅
- التوقيت: تخزين UTC naive، وحساب/عرض بتوقيت الشركة عبر `app/services/time.py`، الافتراضي Asia/Riyadh ✅
- أيام عطلة الشركة على الشركة نفسها ✅: `Company.weekend_days` نص CSV لأرقام weekday بايثون (الاثنين=0)، والخاصية `Company.rest_weekdays` ترجع مجموعة وافتراضيها {4,5} جمعة/سبت عند الفراغ — لا تُكرَّر في كيانات جديدة، ومحرك أيام العمل يقرأها من الشركة
- حذف ناعم: نمط Project/Task هو `deleted_at/deleted_by_id/deletion_reason` + `archived_at` ✅ (يوجد `is_deleted` في CalendarEvent — لا تتبعه)
- ترقيم لكل شركة: `models/numbering.py` + `services/numbering.py` ◐
- قوالب: `base.html` + `_design_tokens.html` + `_macros.html` + مجلد لكل وحدة؛ إيميلات على `templates/emails/_base.html` ✅
- لا Celery في المشروع ✅ — الأتمتة عبر `routes/cron.py` (انظر قسم كيف تُضاف وحدة جديدة)

## خريطة المميزات بالمجالات

### محاسبة ومالية ✅ (مفحوص 2026-12-17: models/services/routes الأساسية)
- شجرة حسابات `Account` (code/name_ar/type ASSET..EXPENSE/normal_side/parent/is_postable) بأرصدة rollup مخزنة مؤقتًا، وقيود `JournalEntry/JournalLine` (عملة وسعر صرف، debit/credit + base، cost_center على السطر، source_type/source_id، إيقاف/إعادة تفعيل، عكس reversal).
- **كل ترحيل يمر بـ `services/ledger.py:post_journal`** (قيد متوازن) و`reverse_journal` يعكس ويفك آثار المصدر. قوالب قيود وقيود متكررة في `services/journals.py` (تعويض الفترات الفائتة كلها في tick واحد)، وتصدير Excel/PDF من قائمة القيود.
- بنود مفتوحة معممة `OpenItem/OpenItemSettlement` (OPEN/PARTIALLY_SETTLED/SETTLED/CANCELLED/WRITTEN_OFF، طرف type/id، قيد إنشاء وقيد تسوية) في `services/open_items.py` — نمط يُحتذى لأي التزام يُسدد لاحقًا.
- دفتر طرف موحد `services/party_ledger.py` (عميل/مورد/موظف، كشف برصيد متحرك، PDF/XLSX) لمن له حساب فرعي.
- خزينة `services/treasury.py` (قبض/صرف/تحويل بين حسابات نقدية وبنكية، بحث فواتير وفواتير موردين مفتوحة) بصلاحية treasury.operate.
- عهد نقدية كاملة: طلب (موظف/قسم) ← اعتماد ← صرف بقيد ← بنود تسوية مصروفات ← إغلاق بقيد، عجز يُحمَّل للموظف أو مصروف، حساب فرعي 1180 للحامل، تنبيه تأخير.
- أصول ثابتة `FixedAsset/DepreciationEntry`: شراء بقيد (نقد/بنك/ائتمان)، إهلاك شهري بقيد لكل أصل، استبعاد (بيع/فقد/تلف/نهاية عمر) بقيد.
- عملات: `services/currency.py` أسماء عربية فقط (SAR/EGP/AED/USD/EUR) — لا خدمة أسعار صرف؛ الـ FX داخل القيود/الفواتير نفسها. مراكز تكلفة على سطور القيود والفواتير ◐ (موديلها لم يُفحص).

### فوترة ومبيعات ✅ (مفحوص 2026-12-17)
- `Invoice/InvoiceItem/Payment`: حالات DRAFT/SENT/PARTIALLY_PAID/PAID/OVERDUE/CANCELLED/REFUNDED/PARTIALLY_REFUNDED/VOIDED/WRITTEN_OFF، خصم فاتورة وبند، ضريبة، عملات خمس، بنود بمتغير/مخزن/وحدة/لوت/سيريال/مركز تكلفة/باقة، نقاط ولاء على الفاتورة، مندوب مبيعات.
- دورة الحياة في `services/invoicing.py`: إرسال يرحّل Dr ذمم/Cr إيراد (مقسم بمركز التكلفة) + حركة مخزون وCOGS، دفع Dr وسيلة/Cr ذمم، مسار FX مؤجل، إلغاء void هو «الحذف»، تحديث overdue، إيميل عميل عند الإرسال. webhook فواتير خارجي `/invoices/webhook/<secret>` وتكاملات فواتير من نفس الـ blueprint.
- أقساط `InvoiceInstallment` (حتى 24، دفعة مقدمة، خطة معلقة JSON تُطبق عند التفعيل، حالة الفاتورة تُشتق من الأقساط) وتذكيرات dedup. عربون عميل `CustomerDeposit` (ACTIVE/APPLIED/REFUNDED) بقيد ويُستهلك كدفعة.
- مرتجعات `Refund/CreditNote` (FULL/PARTIAL/CREDIT_NOTE) مع إعادة مخزون وعكس COGS، وصفحة مرتجعات موحدة بيع+شراء وتقرير مجمع. فواتير متكررة (يومي/أسبوعي/شهري/سنوي، تعويض الفترات الفائتة، سجل تنفيذ/فشل).
- POS: طلبات هي فواتير بوردية كاشير (فتح/إغلاق/فرق نقدية)، بحث باركود، إلغاء ذري كامل، إيصال برقم POS-xxxx، ولاء عميل من شاشة POS. عمولات مبيعات نقدية الأساس عند التحصيل (clawback عند المرتجع، تسوية يدوية أو عبر الرواتب، تقرير لكل مندوب). ولاء بسجل معاملات نقاط (كسب/استبدال/عكس/تعديل يدوي).
- **تصحيح**: `Coupon` كوبونات خطط SaaS (applies_to_plan_ids) لا كوبونات مبيعات. منتجات/باقات/وحدات قياس ◐ (موديل product لم يُفحص في هذه الجولة).

### مشتريات ومخزون وتصنيع ✅ (مفحوص 2026-12-17)
- أوامر شراء `PurchaseOrder/Item`: REQUESTED→APPROVED→PARTIALLY_RECEIVED→RECEIVED→CLOSED (+REJECTED/CANCELLED)، اعتماد يسلّم البنود غير المخزنية تلقائيًا، إلغاء فقط بلا استلامات، حذف ناعم في REQUESTED فقط، تقرير معلقة. إذن استلام GRN يرفع عدّادات البند (مستلم/مفوتر).
- فواتير موردين `VendorBill/Item/Payment`: DRAFT/POSTED/PARTIALLY_PAID/PAID/OVERDUE/CANCELLED/REFUNDED…، أنواع بنود EXPENSE/FIXED_ASSET/INVENTORY (الأصل يُنشأ من البند، المخزني يدخل المخزون)، ترحيل بقيد، دفع Dr ذمم دائنة، مرتجع/إشعار مدين، تأجيل استحقاق، متكررة بقوالب وoverrides (تخطي/تعديل لكل occurrence)، ربط بأمر شراء.
- مخزون: مخازن، متغيرات منتج (SKU/باركود/حد إعادة طلب)، `StockBalance` و`StockMovement` بأنواع (افتتاحي/استلام/بيع/مرتجع/تسوية/تحويل/إنتاج…) مع رصيد بعد كل حركة وقيد مصاحب، لوتات FIFO/FEFO وانتهاء، سيريالات/IMEI وضمان، جرد (مسودة←تأكيد بقيد فرق)، تحويلات بين مخازن (مسودة←ترحيل ذري، المرحّلة لا تُلغى)، تنبيه نقص وتصدير أرصدة/حركات، باركود PNG وطباعة.
- تصنيع: BOM وبنوده، أوامر عمل DRAFT/IN_PROGRESS/COMPLETED/CANCELLED، إكمال يرحّل استهلاك المكونات + عمالة مباشرة + overhead مخزونًا وقيدًا، تقارير.
- عهد أصناف عينية: طلب←اعتماد←تسليم (موظف/قسم)، إرجاع سليم/تالف/فقد/تحويل، تحميل قيمة التلف، ربط بأصل ثابت.

### CRM وليدز ✅ (مفحوص 2026-12-17؛ موديل Lead نفسه في crm.py لم يُعد فحصه)
- ليدز بصلاحيات leads.view/manage/convert/delete ورؤية كاملة owner/admin/sales_manager (والأدوار المخصصة بالصلاحية): قائمة، «لا رد»، صفحة اليوم (متابعات متأخرة/اليوم/جدد/راكدون)، درجة حرارة ليد قابلة للضبط، كشف تكرار، تعليقات، ملفات عرض سعر/عقد بحالات، ربط بعميل مقترح تلقائيًا، تحويل لعميل/مشروع، حذف ناعم owner/admin فقط. حالات مغلقة WON/LOST/NO_RESPONSE/UNQUALIFIED.
- أنشطة `LeadActivity` (مكالمة/إيميل/اجتماع/واتساب/زيارة/عرض سعر/توقيع عقد…) بنتائج تقترح تغيير الحالة، جهات اتصال، حملات بتحليلات، خيارات قابلة للضبط لكل شركة (السيستم المطلوب/مجال العميل/مرحلة الفكرة/سبب عدم التأهيل) بقيم افتراضية من منتجات Manasety، نصوص واتساب جاهزة لأول تواصل.
- تكامل ليدز `LeadIntegration`: Meta Lead Ads + Web Form webhook لكل شركة (`/leads/webhook/<secret>`) بمُسند وحملة ومصدر افتراضيين وعدّاد مستقبَل.
- عملاء: ملاحظات وتعليقات، مندوب ونسبة عمولة، عربون من صفحة العميل، تقادم أرصدة aging. `Customer` فيه email/contact_person/tax_number ✅.
- **تصحيح**: `services/company_360.py` ليس صفحة عميل 360 — هو مجمّع سوبر أدمن لشركة tenant (اشتراك/استخدام/وحدات/AI/أخطاء). سجل نشاط مستخدمين وجلسات `UserSession/UserActivityLog` موجود.

### مشاريع ومهام ✅ (مفحوص في `app/models/crm.py`)
- `Project`: customer_id, manager_id, progress_pct، حالات PLANNING/IN_PROGRESS/REVIEW/DELIVERED/CLIENT_FEEDBACK/CLOSED بانتقالات مقيدة، حذف ناعم وأرشفة.
- `Milestone`: project_id, name, target_date, order, completed_at — فقير، يصلح مرآة لا مصدر حقيقة.
- `Task`: project_id, milestone_id, parent_task_id, assigned_to_id, priority, status TODO/IN_PROGRESS/REVIEW/DONE/BLOCKED, deadline، أرشفة، مهام متكررة. **لا عمود نوع/تصنيف للمهمة حاليًا.**
- حولها: تعليقات وسجل نشاط وإشعارات ومسؤولون متعددون (`task_assignees` مع `assigned_to_id` مسؤولًا أساسيًا) ✅ في `services/tasks_extras.py`، جدولة متكررة `TaskSchedule` (project/milestone/assignee/recurrence/run_time/exclude_weekdays) ✅، وهرمية وأرشفة وإحصائيات فريق ◐.
- قوالب المهام ✅: جدول `task_templates` (company_id, name, payload_json) بلا ORM model — SQL خام في `routes/tasks.py` (MARSOUD-TASKS-P61): حفظ مهمة موجودة كقالب (حد 200/شركة) واختياره في نموذج مهمة جديدة يملأ الحقول مسبقًا (title/description/priority/notes/project/milestone/parent/assignees). **قالب مهمة واحدة للملء المسبق، وليس قالب تشيك ليست متعدد المهام** — لا يصلح وحده لقوالب تشيك ليست سبرنت.

### HR وموظفون ✅ (مفحوص 2026-12-17)
- موظفون `Employee` (قسم/مدير/عقد ونوعه ونهايته وتنبيهها/راتب وبدلات وتأمينات وضرائب/حساب محاسبي وحساب عهدة/ربط بمستخدم) وسجل تغييرات، إنهاء وإعادة تفعيل وأرشفة غير النشطين.
- حضور: سياسات بنطاق شركة/قسم/موظف ونوع ثابت/مرن وأيام عمل (افتراضي أحد–خميس) وغياب تلقائي، check-in/out واحد يوميًا (من بوابة الموظف بإحداثيات موقع)، تأخير يولّد استثناء، sweep غياب الأمس عبر cron، تقويم شهري وتفصيل موظف. استثناءات ABSENT/LATE/UNPAID_LEAVE/APPROVED_LEAVE بإلغاء موثق وتغذية الرواتب.
- إجازات: أنواع باستحقاق شهري وحد أقصى، أرصدة سنوية، طلب←اعتماد يخصم ويولّد استثناءات أيام عمل، استحقاق شهري cron، إذن/تصريح permission requests.
- رواتب: تشغيل شهري بسطور (أساسي/بدلات/إضافي/مكافأة/خصومات غياب وتأخير وسلف وتأمين وضرائب وعمولات) وقيد، حذف تشغيل يعكس قيوده، مستحقات موظف `EmployeeAccrual` تُسوّى جزئيًا بقيد، قسيمة PDF وتصدير.
- سلف: طلب من بوابة الموظف←اعتماد بقيد صرف، أقساط شهرية تُخصم من الرواتب، إلغاء بعكس القيد. تقييمات: دورات تجريبية/شهرية OPEN→SUBMITTED→LOCKED، أهداف بمقاييس وأوزان فئات (إنجاز/جودة/نمو)، actuals يدوية/تلقائية/مجمعة من سجل مقاييس، درجة وشرائح مكافأة. قرارات HR (تعيين/ترقية/نقل/إنذار/جزاء/مكافأة/إنهاء) مسودة←تنفيذ فوري أو مع الرواتب القادمة بقيد.
- خدمة ذاتية/بوابة موظف `/my`: تفعيل حسابات الموظفين من المالك، قسائم، إجازة/إذن/سلفة، عهد نقدية وعينية، تقارير يومية، حضور، نشاطه، أرشيف مهامه. مستندات موظفين ومخالفات ◐ (لم تُفحص موديلاتها).

### SaaS ومنصة ◐ جزئيًا ✅ (models/services مفحوصة 2026-12-17؛ routes superadmin/backup/usage لم تُفحص — حد معدل)
- خطط `Plan/PlanPrice` (وحدات وعناصر فرعية مسموحة، أسعار عملات) وplan gating بصلاحيات ووحدات وعناصر sidebar فرعية، اشتراك: تجربة افتراضية 14 يومًا، تذكيرات 7/5/3/1/0، سماح 7 أيام ثم read-only باستثناءات مصادقة/بوابة.
- حصص `Quota` (مستخدمون/تخزين/فروع + توكنات AI وسقف موظف) بأنماط BLOCK/ALLOW_NOTIFY/UNLIMITED وتنبيهات 80/90/100% وفوترة تجاوز.
- فوترة SaaS على دفاتر Manasty: عميل tenant تلقائي، أول فاتورة عند اختيار الخطة، فاتورة دورة تالية بعد الدفع، ترحيل idempotent، متأخرات.
- superadmin service: حارس 403، سجل إجراءات منصة، impersonation للقراءة فقط، نظرة شركات/مستخدمين/AI/فواتير موردين متأخرة عبر tenants. feature flags kill switch وoverrides شركة بصلاحية وانتهاء، موافقات شروط `ConsentEvent` (نسخة مستند/IP).
- حذف حساب بمعاينة قبل التنفيذ وحماية آخر مالك، حذف شركة ناعم/استعادة/حذف نهائي، نسخ احتياطي شركة Excel شامل (حسابات/قيود/عملاء/مخزون/موظفون/رواتب/مشاريع/ليدز/أصول).
- صلاحيات وأدوار مخصصة ✅ (انظر قسم كيف تُضاف وحدة جديدة): 13 دورًا نظاميًا، و96 كود صلاحية في `P`، وكتالوج 95 في `PERMISSION_CATALOG`.

### وكيل ذكي وAI ◐
`app/agent`: accountant, guide, insights (catalog/tools/batches)، محادثات واقتراحات، إجراءات AI بموافقة، تحكم وسلامة. نمط إضافة أداة قراءة: `insights_batches/*_reads.py`.

### تكاملات وإشعارات
إيميل SMTP لكل شركة ✅: `services/email.py: send_email(to, subject, html_body, attachments, text_body, company_id=, bcc=, force_platform=)` يرجع True/False ولا يرفع استثناء أبدًا — **لكن True أيضًا في وضع log-only عند غياب SMTP_HOST، فليس إثبات تسليم**؛ الفشل SMTP يرجع False دون تفاصيل خطأ للمستدعي، ويُختم على `CompanySMTP.last_send_*` عند استخدام إعداد الشركة. مهام الخلفية يجب أن تمرر `company_id=` صراحة. دوال جاهزة للفواتير والأقساط والمهام ✅، واتساب Meta Cloud API + wa.me ◐، تقويم Google وحجوزات ◐، Push FCM ◐، broadcasts وmentions ومحرر نص غني وملفات مستخدم ◐، API tokens، webhooks فواتير/ليدز ◐، rate limiting وحماية بوت ◐. التقويم يجمع أحداثًا مشتقة (تسليمات مشاريع وdeadlines مهام) ✅.

### API وموبايل وبوابات ◐
API v1 مقسم (auth/me/misc/mobile_extras/notifications/push). Flutter في `mobile/` وفيه `features` و`features_new` معًا (هجرة جارية — تحقق أيهما الحي قبل البناء). بوابات `portal` و`portal_emp` بصلاحيات — أعد استخدامها ولا تبنِ بوابة جديدة.

### عقود وتشغيل مشاريع ✅ (MARSOUD-CONTRACTS-01، 2026-12-17)
- وحدة شركات عامة (module `contracts` في feature registry، ضمن خطتي Growth وPro في PLAN_SEED، صلاحيات contracts.view/create/manage، صف sidebar في «إدارة العمل» وقوائم project_manager/ceo): عقد مرتبط بعميل ومشروع إلزاميًا (يُنشأ المشروع تلقائيًا إن لم يُختر)، سبرنتات baseline ثابتة عند التفعيل وforecast تتحرك بالأحداث، Milestone مرآة لكل سبرنت، تشيك ليست مهام داخلية كمهام حقيقية (project+milestone) مصنفة بعمود `tasks.task_type` الجديد (task/bug/feature/change_request/support، nullable)، بنود قبول منفصلة، دورات تسليم/مراجعة (5 أيام عمل افتراضيًا، إعادة 3، من عطلة الشركة)/إصلاح/إعادة تسليم/قبول، دفعات on_acceptance/on_delivery/fixed_date، طلبات تغيير لا تؤثر قبل الاعتماد، سجل أحداث append-only، و«الكرة عند من؟» في القائمة وصفحة العقد.
- محرك الجدولة `services/contracts.py`: رد العميل داخل المهلة ليس تأخيرًا، التجاوز فقط يرحّل forecast، أيام الإصلاح ومدة إعادة المراجعة الفعلية ترحّل اللاحق، المقبولة لا تتحرك. تسليم بمهام داخلية غير منتهية يُحذَّر ويُتجاوز بسبب مسجل. ملاحظات العميل تولّد مهمة إصلاح مصنفة bug/change_request تلقائيًا.
- إيميلات عميل عند التفعيل/بدء سبرنت/التسليم (إثبات إخطار بمهلة صريحة)/الملاحظات/القبول/استحقاق دفعة/اعتماد تغيير/ملخص تقدم، عبر SMTP الشركة وقالب `emails/contract_event.html`، مع `contract_email_log` يميّز sent/log_only/failed. تذكيرات مهلة المراجعة (قبلها بيوم عمل وعند التجاوز) ودفعات التاريخ الثابت عبر job `contract_review_reminders` في cron مع dedup.
- طبقة سوبر أدمن: صفحة `/admin/contracts` (رؤية عبر الشركات وإحصاءات استخدام) وروابط لمفاتيح الميزات واستثناءات الشركات والباقات للتفعيل/التعطيل والحدود. أُصلح عدم تطابق مفتاح kill-switch: `enforce_feature_flags` يحلّ الـ blueprint إلى كود الوحدة عبر registry.
- نماذج `app/models/contract.py` (9 جداول company-scoped) وmigration `p127_contracts_module` بعد رأس Alembic الوحيد `p126_invoice_integrations`. اختبار `tests/audit_contracts_phase1.py`. خارج النطاق بعد: بوابة عميل، قبول ضمني تلقائي، توليد فواتير، واتساب، موبايل.

## ما لا يوجد بعد (مؤكد من القوائم)

- لا Celery/Redis.

## مخطط ولم يُبنَ 🗓


## كيف تُضاف وحدة جديدة ✅ (مفحوص 2026-12-17)

### التهيئة والتسجيل
- `app/__init__.py:create_app` ملف ضخم (~1750 سطرًا): extensions هي `db` و`login_manager` و`migrate` فقط، ثم استيراد وتسجيل 75 blueprint بـ `url_prefix` صريح لكل واحد (مثل `projects_bp` على `/projects`). وحدة جديدة = ملف `app/routes/<name>.py` فيه `bp = Blueprint("<name>", __name__)` + سطرا استيراد وتسجيل هنا.
- عند الإقلاع يعمل تلقائيًا: `seed_permissions_catalog()` ومزامنة `PLAN_SEED` (`sync_plans_from_seed`) — إضافة صلاحية أو وحدة للبذور تنعكس على الشركات القائمة دون migration يدوية للبذور.
- سلسلة `before_request` بالترتيب تقريبًا: حل tenant من subdomain، تحميل الشركة النشطة، حظر الأدوار غير المالية من المالية، `enforce_feature_flags`، حظر غير الموثّق إيميله، اختيار الخطة، قبول الشروط، `enforce_subitem_gating`، `enforce_access`، اشتراك read-only، حصر client/employee في بوابتيهما، و`lazy_fire_schedules` (توليد مهام مجدولة كل 15 دقيقة كحد أقصى لكل شركة دون اعتماد على cron خارجي).
- `inject_globals` يمرر للقوالب: active_company, current_role, has_permission, can_access_endpoint, subscription, plan_snapshot, subitem_allowed. فلاتر قوالب: money, currency_ar, amount_ar, mentions, rich_text, linkify, company_dt, relative_date.

### الصلاحيات
- صلاحية جديدة = مدخلان معًا: كود في قاموس `P` بـ `services/permissions.py` (الكود → مجموعة أدوار)، ومدخل في `PERMISSION_CATALOG` بـ `services/roles_seed.py` (الكود → مجموعة عربية، ليبل عربي، نوع إجراء view/add/edit/delete/run). الأدوار النظامية تُبذر من `P` لكل شركة وتُعاد مزامنتها عند الإقلاع؛ الأدوار المخصصة لا تُلمس.
- الحماية على الروت بـ `@require_permission("contracts.manage")` (يختم `__required_permission__` على الدالة فيقرأه `access.py`)، والفحص البرمجي `has_permission(action)`. ترتيب `has_permission`: استثناء tasks.view/manage لكل عضو شركة، ثم plan gating قبل الأدوار، ثم DB (`role_permissions`)، ثم قاموس `P` الاحتياطي مع خريطة `_IMPLIES` (صلاحية أوسع تلمّح لأضيق).
- نمط قائم يُحتذى: projects.view/view_all/create/manage/archive وtasks.view/view_all/manage/delete/archive. ملحوظة: tasks.view وtasks.manage متاحتان فعليًا لأي عضو شركة بغض النظر عن الدور والخطة.

### الإظهار والوصول (sidebar/nav/خطط)
- مصدر الحقيقة للوحدات `services/feature_registry.py`: 15 وحدة (accounting, sales, purchases, inventory, pos, reports, crm, hr, employee_reports, manufacturing, evaluations, cash_custody, agent, insights, settings) و72 Feature، بلا قراءة DB. **المشاريع والمهام والتقويم داخل وحدة `crm`** (blueprint_prefixes: leads, crm, tasks, projects, calendar) — وحدة عقود جديدة إما Feature داخل crm أو Module جديد يدخل خطط `PLAN_SEED` وإلا اختفت عن الشركات القائمة.
- `services/access.py:can_access(endpoint, user, company)` قرار واحد للإظهار والفتح معًا: superadmin/معفى ← feature flag منصة ← overrides شركة ← وحدة الخطة ← sub-item الخطة ← صلاحية الدور (من ختم الروت أولًا ثم سجل الـ feature). `enforce_access` في `__init__` يطبقه على كل طلب، والقالب يسأله عبر `can_access_endpoint`.
- **الـ sidebar نفسه مكتوب يدويًا في `templates/base.html`** (أقسام sections للمالك/المدير/المحاسب/المشاهد، وقوائم links منفصلة لأدوار hr_manager/sales/project_manager/team_member/ceo/client/employee) — تسجيل Feature في الـ registry وحده لا يضيف صفًا؛ يجب إضافة الصف في قسم «إدارة العمل» وقوائم الأدوار المعنية يدويًا.
- `services/feature_flags.py`: kill switch لكل وحدة من superadmin، غياب الصف = مفعّل، كاش 60 ثانية. تنبيه مفحوص: `enforce_feature_flags` ما زال يفتّش بمفتاح اسم الـ blueprint لا كود الوحدة، بينما `can_access` يستخدم سجل الوحدات — سمِّ الـ blueprint بما يطابق مفتاح العلم المقصود أو وحّد المفتاحين عند البناء.
- `services/nav_search.py` بحث Ctrl+K **للسوبر أدمن فقط** (NAV_CATALOG ثابت) — لا علاقة له بتنقل الشركات، ولا تُسجَّل فيه وحدات الشركات.
- `services/category_visibility.py` يخص ظهور فئات المنتجات في POS/تصنيع/فواتير — **ليس** سجل إظهار وحدات، ولا علاقة له بوحدة جديدة.

### الـ cron والتذكيرات
- `POST/GET /cron/tick` يشغّل كل الـ jobs مرة واحدة بمصادقة header/param token (بلا token مضبوط يُسمح — وضع تطوير)، و`/cron/schedules` tick خفيف للمهام المجدولة ومزامنة التقويم. المشغّل الخارجي (system cron) خارج الريبو.
- job جديد = دالة خدمة ترجع summary + سطر `summary["name"] = _run("name", fn)` في `routes/cron.py`؛ `_run` يلتقط الخطأ ويكتب صف `platform_cron_runs` عبر `services/cron_tracking.py:track_cron_job` (احتفاظ بآخر 1000 تشغيل لكل job). الـ jobs الحالية (~22): فواتير/فواتير موردين متأخرة، عهد متأخرة، فواتير متكررة (بيع/شراء/SaaS)، تذكيرات فواتير/أقساط/اشتراكات، تنبيهات انتهاء عقود HR، مهل مهام 24 ساعة، توليد مهام مجدولة، أرشفة مهام منتهية، تنظيف جلسات، استحقاق إجازات شهري، ملخصات يومية، غياب حضور، دورات تقييم، مقاييس، انتهاء محادثات وكيل، مزامنة تقويم.
- نمط منع التكرار في التذكيرات ✅ (`services/reminders.py`): جدول `*ReminderSent` لكل نوع (invoice/installment/subscription) بمفتاح (الكيان، نوع العتبة، الأيام)، و«اليوم» بتوقيت شركة كل فاتورة، ولا يُعلَّم مرسلًا إلا عند نجاح الإرسال فعليًا. أي تذكير عقود يتبع النمط نفسه بجدول dedup خاص.


## فحوصات توثيق ناقصة

قائمة ما لم يُفحص من الكود بعد، مرتبة بالأولوية، في `documentation-backlog.md` — تُنجز بندًا بندًا حتى يصبح كل شيء في النظام موثقًا بعلامة ✅.

## سجل التغييرات على هذه الوثيقة

- 2026-12-17: إنشاء الوثيقة من المراجعة الشاملة الأولى لمرصود، وإضافة backlog فحوصات التوثيق الناقصة، ونشر الوثائق في الريبو وربطها من README.
- 2026-12-17: فحوصات الأولوية 1 مفحوصة من الكود (تهيئة وblueprints، صلاحيات وأدوار، سجل وحدات وإظهار وsidebar، cron وتذكيرات، دلالة إرجاع send_email، weekend_days، قوالب مهام) وإضافة قسم «كيف تُضاف وحدة جديدة».
- 2026-12-17: فحوصات الأولوية 2 جزئيًا (92 ملفًا بتوقيعات مستخرجة): محاسبة وفوترة ومشتريات/مخزون/تصنيع وCRM وHR حوّلت إلى ✅، SaaS models/services ✅ وroutes متبقية، واختبارات جزئيًا؛ توقف الجلب عند حد معدل GitHub قبل وكيل ذكي وتكاملات وAPI وموبايل وبوابات وقوالب وتقارير. تصحيحات: الكوبونات لخطط SaaS لا للمبيعات، وcompany_360 للسوبر أدمن لا للعميل.
- 2026-12-17: بناء وحدة العقود المرحلة 1 (MARSOUD-CONTRACTS-01) للشركات + طبقة سوبر أدمن على فرع feature/contracts-phase1 — نُقلت من «مخطط» إلى المميزات ✅، وأُضيف task_type، وأُصلح مفتاح kill-switch.
