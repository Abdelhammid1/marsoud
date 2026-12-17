# مرصود — خريطة النظام والمميزات (وثيقة حية)

> **هذه هي الوثيقة المرجعية الأولى لأي شخص أو وكيل يدخل على مرصود.**
> اقرأها قبل قراءة الكود. أي ميزة تُضاف أو تُعدَّل أو تُحذف يجب أن تُكتب هنا
> في نفس المهمة التي نُفذت فيها — انظر `development-rules.md`. لا تعتمد على
> ذاكرتك عن النظام؛ اعتمد على هذه الوثيقة، وتحقق من الكود عند الشك.

- الريبو: `Abdelhammid1/marsoud` — Flask monolith + Flutter mobile
- آخر تحديث: 2026-12-17 (مراجعة شاملة قراءة-فقط؛ فحوصات التوثيق الناقصة في `documentation-backlog.md`)
- علامات الحالة: ✅ مفحوص من محتوى الكود فعليًا · ◐ مستنتج من أسماء ملفات/اختبارات/مigrations وصفية (أكّد عند البناء) · 🗓 مخطط ولم يُبنَ بعد

## البنية

- طبقات: `app/models` (78 ملفًا) + `app/routes` blueprints (68) + `app/services` منطق أعمال (123) + `app/agent` وكيل ذكي (16) + `app/templates` Jinja (63 مجلدًا) + `app/static` + `app/cli.py`
- دخول: `flask_app.py`، إعدادات `config.py`، نشر `deploy.sh`، تهيئة `setup.py`/`seed.py`/`make_superadmin.py`
- قاعدة بيانات SQLAlchemy + Flask-Migrate/Alembic (181 migration، merge heads كثيرة — تحقق من الـ head قبل أي migration جديدة)
- موبايل Flutter في `mobile/`، وAPI في `app/routes/api_v1*` مع عقد موثق `docs/mobile-api-contract.md`
- أسلوب العمل موثق في الريبو: `TICKETS.md` حتى `TICKETS-CYCLE7.md` وrunbooks في `docs/`
- اختبارات: 285 `tests/audit_*.py` + 23 Playwright — كل ميزة لها audit خاص، وهو معيار القبول الفعلي. توجد audits حارسة شاملة (route coverage, sidebar, registry, permissions, tenant isolation, design tokens, a11y): أي وحدة جديدة يجب أن تُسجَّل في كل السجلات المركزية وإلا كسرتها.

## اتفاقيات الكود

- كود تذكرة في التعليقات: `MARSOUD-<FEATURE>-<NN> (Abdelhamid YYYY-MM-DD)` ✅
- الحالات Enum/ثوابت + `label_ar` + `badge_class` ✅
- كل جدول تقريبًا `company_id` مفهرس (multi-tenant) ✅
- التوقيت: تخزين UTC naive، وحساب/عرض بتوقيت الشركة عبر `app/services/time.py`، الافتراضي Asia/Riyadh ✅
- أيام عطلة الشركة موجودة على الشركة نفسها (migration company_weekend_days) ◐ — لا تُكرَّر في كيانات جديدة
- حذف ناعم: نمط Project/Task هو `deleted_at/deleted_by_id/deletion_reason` + `archived_at` ✅ (يوجد `is_deleted` في CalendarEvent — لا تتبعه)
- ترقيم لكل شركة: `models/numbering.py` + `services/numbering.py` ◐
- قوالب: `base.html` + `_design_tokens.html` + `_macros.html` + مجلد لكل وحدة؛ إيميلات على `templates/emails/_base.html` ✅
- لا Celery في المشروع ✅ — الأتمتة عبر `routes/cron.py` + `services/reminders.py` + `services/cron_tracking.py` ◐

## خريطة المميزات بالمجالات

### محاسبة ومالية ◐
شجرة حسابات وقيود يومية، مراكز تكلفة، دفتر طرف وأرصدة افتتاحية وبنود مفتوحة، خزينة وعهد نقدية، أصول وإهلاك، عملات وفروق صرف، تقارير مالية وPDF عربي RTL، تصدير.

### فوترة ومبيعات ◐
فواتير بيع كاملة، أقساط بتذكيرات، عربون عميل، مرتجعات وإشعارات دائنة، فواتير متكررة، POS وورديات، عمولات مبيعات، ولاء، كوبونات، منتجات وباقات ووحدات قياس مزدوجة وباركود.

### مشتريات ومخزون وتصنيع ◐
أوامر شراء، فواتير موردين، استلام بضاعة، مخزون وجرد وتحويلات، عهد أصناف، تصنيع، باقات منتجات.

### CRM وليدز ◐
ليدز بحالات ومصادر وخيارات قابلة للضبط، تعليقات، عروض أسعار، حملات، أنشطة ونتائج، تواصل تلقائي عند عدم الرد، تكاملات Meta/مواقع، عملاء بملاحظات وصفحة 360 وتقادم أرصدة. العميل `Customer` في `app/models/partner.py` فيه email وcontact_person وtax_number ✅.

### مشاريع ومهام ✅ (مفحوص في `app/models/crm.py`)
- `Project`: customer_id, manager_id, progress_pct، حالات PLANNING/IN_PROGRESS/REVIEW/DELIVERED/CLIENT_FEEDBACK/CLOSED بانتقالات مقيدة، حذف ناعم وأرشفة.
- `Milestone`: project_id, name, target_date, order, completed_at — فقير، يصلح مرآة لا مصدر حقيقة.
- `Task`: project_id, milestone_id, parent_task_id, assigned_to_id, priority, status TODO/IN_PROGRESS/REVIEW/DONE/BLOCKED, deadline، أرشفة، مهام متكررة. **لا عمود نوع/تصنيف للمهمة حاليًا.**
- حولها ◐: تعليقات، سجل نشاط، جدولة، هرمية، قوالب مهام، مهام مستقلة، إحصائيات فريق، إشعارات إيميل للمهمة.

### HR وموظفون ◐
موظفون وأقسام ومستندات، حضور GPS وسياسات، إجازات، رواتب وقيودها، سلف، عهد، تقييمات، قرارات HR، مخالفات، خدمة ذاتية وبوابة موظف، تقارير موظفين.

### SaaS ومنصة ◐
شركات multi-tenant، خطط وأسعار وحصص وplan gating، اشتراكات وفوترة SaaS وتجربة مجانية، كوبونات، feature flags وoverrides لكل شركة، superadmin (شركات، impersonation، AI control، broadcasts، help center، ops health)، موافقات مقيدة، مكافحة بوت وحظر، موافقات شروط، حذف حساب وتصدير، نسخ احتياطي شركة، صلاحيات وأدوار مخصصة (`services/permissions.py`).

### وكيل ذكي وAI ◐
`app/agent`: accountant, guide, insights (catalog/tools/batches)، محادثات واقتراحات، إجراءات AI بموافقة، تحكم وسلامة. نمط إضافة أداة قراءة: `insights_batches/*_reads.py`.

### تكاملات وإشعارات
إيميل SMTP لكل شركة و`services/email.py: send_email(...)` بدوال جاهزة للفواتير والأقساط والمهام ✅، واتساب Meta Cloud API + wa.me ◐، تقويم Google وحجوزات ◐، Push FCM ◐، broadcasts وmentions ومحرر نص غني وملفات مستخدم ◐، API tokens، webhooks فواتير/ليدز ◐، rate limiting وحماية بوت ◐. التقويم يجمع أحداثًا مشتقة (تسليمات مشاريع وdeadlines مهام) ✅.

### API وموبايل وبوابات ◐
API v1 مقسم (auth/me/misc/mobile_extras/notifications/push). Flutter في `mobile/` وفيه `features` و`features_new` معًا (هجرة جارية — تحقق أيهما الحي قبل البناء). بوابات `portal` و`portal_emp` بصلاحيات — أعد استخدامها ولا تبنِ بوابة جديدة.

## ما لا يوجد بعد (مؤكد من القوائم)

- لا وحدة عقود ولا سبرنتات بأي اسم في models/routes. قالب `templates/emails/contract_expiry.html` وحده لا يعني وحدة عقود.
- لا تصنيف نوع للمهمة (task_type).
- لا Celery/Redis.

## مخطط ولم يُبنَ 🗓

- **وحدة العقود وتشغيل المشاريع** (استخدام داخلي لعقود عملاء عبدالحميد أولًا): عقد مرتبط بعميل ومشروع إلزاميًا، سبرنتات baseline/forecast وMilestone مرآة، تشيك ليست مهام داخلية كتيكتات حقيقية مصنفة، دورات تسليم/مراجعة عميل/إصلاح/قبول، دفعات مرتبطة بالسبرنتات، طلبات تغيير، سجل أحداث، إيميلات عميل عند كل حدث وملخص تقدم. الـ spec في وثيقة spec وحدة العقود (خارج الريبو حاليًا). عند بنائها تُنقل من هنا إلى قسم المميزات بعلامة ✅.

## قبل أي بناء جديد: ملفات تُفحص أولًا

`app/__init__.py` (تسجيل blueprints)، `services/permissions.py` + `services/feature_registry.py` (تسجيل وحدة وصلاحياتها)، `routes/cron.py` + `services/cron_tracking.py` (تسجيل job)، قيمة إرجاع `send_email` ومعالجة أخطائه، حقل weekend_days في `models/company.py`، بنية قوالب المهام، `templates/base.html` (sidebar). فحص هادئ ملفًا ملفًا — جلب المحتوى بالجملة يصطدم بحد معدل GitHub.

## فحوصات توثيق ناقصة

قائمة ما لم يُفحص من الكود بعد، مرتبة بالأولوية، في `documentation-backlog.md` — تُنجز بندًا بندًا حتى يصبح كل شيء في النظام موثقًا بعلامة ✅.

## سجل التغييرات على هذه الوثيقة

- 2026-12-17: إنشاء الوثيقة من المراجعة الشاملة الأولى لمرصود، وإضافة backlog فحوصات التوثيق الناقصة، ونشر الوثائق في الريبو وربطها من README.
