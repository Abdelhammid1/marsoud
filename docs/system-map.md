# مرصود — خريطة النظام والمميزات (وثيقة حية)

> **هذه هي الوثيقة المرجعية الأولى لأي شخص أو وكيل يدخل على مرصود.**
> اقرأها قبل قراءة الكود. أي ميزة تُضاف أو تُعدَّل أو تُحذف يجب أن تُكتب هنا
> في نفس المهمة التي نُفذت فيها — انظر `development-rules.md`. لا تعتمد على
> ذاكرتك عن النظام؛ اعتمد على هذه الوثيقة، وتحقق من الكود عند الشك.

- الريبو: `Abdelhammid1/marsoud` — Flask monolith + Flutter mobile
- آخر تحديث: 2026-12-17 (مراجعة شاملة + فحوصات الأولوية 1 من الـ backlog مفحوصة من الكود؛ فحوصات التوثيق الناقصة في `documentation-backlog.md`)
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
- أيام عطلة الشركة على الشركة نفسها ✅: `Company.weekend_days` نص CSV لأرقام weekday بايثون (الاثنين=0)، والخاصية `Company.rest_weekdays` ترجع مجموعة وافتراضيها {4,5} جمعة/سبت عند الفراغ — لا تُكرَّر في كيانات جديدة، ومحرك أيام العمل يقرأها من الشركة
- حذف ناعم: نمط Project/Task هو `deleted_at/deleted_by_id/deletion_reason` + `archived_at` ✅ (يوجد `is_deleted` في CalendarEvent — لا تتبعه)
- ترقيم لكل شركة: `models/numbering.py` + `services/numbering.py` ◐
- قوالب: `base.html` + `_design_tokens.html` + `_macros.html` + مجلد لكل وحدة؛ إيميلات على `templates/emails/_base.html` ✅
- لا Celery في المشروع ✅ — الأتمتة عبر `routes/cron.py` (انظر قسم كيف تُضاف وحدة جديدة)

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
- حولها: تعليقات وسجل نشاط وإشعارات ومسؤولون متعددون (`task_assignees` مع `assigned_to_id` مسؤولًا أساسيًا) ✅ في `services/tasks_extras.py`، جدولة متكررة `TaskSchedule` (project/milestone/assignee/recurrence/run_time/exclude_weekdays) ✅، وهرمية وأرشفة وإحصائيات فريق ◐.
- قوالب المهام ✅: جدول `task_templates` (company_id, name, payload_json) بلا ORM model — SQL خام في `routes/tasks.py` (MARSOUD-TASKS-P61): حفظ مهمة موجودة كقالب (حد 200/شركة) واختياره في نموذج مهمة جديدة يملأ الحقول مسبقًا (title/description/priority/notes/project/milestone/parent/assignees). **قالب مهمة واحدة للملء المسبق، وليس قالب تشيك ليست متعدد المهام** — لا يصلح وحده لقوالب تشيك ليست سبرنت.

### HR وموظفون ◐
موظفون وأقسام ومستندات، حضور GPS وسياسات، إجازات، رواتب وقيودها، سلف، عهد، تقييمات، قرارات HR، مخالفات، خدمة ذاتية وبوابة موظف، تقارير موظفين.

### SaaS ومنصة ◐
شركات multi-tenant، خطط وأسعار وحصص وplan gating، اشتراكات وفوترة SaaS وتجربة مجانية، كوبونات، feature flags وoverrides لكل شركة، superadmin (شركات، impersonation، AI control، broadcasts، help center، ops health)، موافقات مقيدة، مكافحة بوت وحظر، موافقات شروط، حذف حساب وتصدير، نسخ احتياطي شركة، صلاحيات وأدوار مخصصة ✅ (انظر قسم كيف تُضاف وحدة جديدة): 13 دورًا نظاميًا (owner/admin/ceo/accountant/hr_manager/sales_manager/sales_rep/project_manager/team_member/employee/viewer/client/support_agent)، و96 كود صلاحية في قاموس `P` بـ `services/permissions.py`، وكتالوج 95 صلاحية بـ `PERMISSION_CATALOG` في `services/roles_seed.py`.

### وكيل ذكي وAI ◐
`app/agent`: accountant, guide, insights (catalog/tools/batches)، محادثات واقتراحات، إجراءات AI بموافقة، تحكم وسلامة. نمط إضافة أداة قراءة: `insights_batches/*_reads.py`.

### تكاملات وإشعارات
إيميل SMTP لكل شركة ✅: `services/email.py: send_email(to, subject, html_body, attachments, text_body, company_id=, bcc=, force_platform=)` يرجع True/False ولا يرفع استثناء أبدًا — **لكن True أيضًا في وضع log-only عند غياب SMTP_HOST، فليس إثبات تسليم**؛ الفشل SMTP يرجع False دون تفاصيل خطأ للمستدعي، ويُختم على `CompanySMTP.last_send_*` عند استخدام إعداد الشركة. مهام الخلفية يجب أن تمرر `company_id=` صراحة. دوال جاهزة للفواتير والأقساط والمهام ✅، واتساب Meta Cloud API + wa.me ◐، تقويم Google وحجوزات ◐، Push FCM ◐، broadcasts وmentions ومحرر نص غني وملفات مستخدم ◐، API tokens، webhooks فواتير/ليدز ◐، rate limiting وحماية بوت ◐. التقويم يجمع أحداثًا مشتقة (تسليمات مشاريع وdeadlines مهام) ✅.

### API وموبايل وبوابات ◐
API v1 مقسم (auth/me/misc/mobile_extras/notifications/push). Flutter في `mobile/` وفيه `features` و`features_new` معًا (هجرة جارية — تحقق أيهما الحي قبل البناء). بوابات `portal` و`portal_emp` بصلاحيات — أعد استخدامها ولا تبنِ بوابة جديدة.

## ما لا يوجد بعد (مؤكد من القوائم)

- لا وحدة عقود ولا سبرنتات بأي اسم في models/routes. قالب `templates/emails/contract_expiry.html` وحده لا يعني وحدة عقود.
- لا تصنيف نوع للمهمة (task_type).
- لا Celery/Redis.

## مخطط ولم يُبنَ 🗓

- **وحدة العقود وتشغيل المشاريع** (استخدام داخلي لعقود عملاء عبدالحميد أولًا): عقد مرتبط بعميل ومشروع إلزاميًا، سبرنتات baseline/forecast وMilestone مرآة، تشيك ليست مهام داخلية كتيكتات حقيقية مصنفة، دورات تسليم/مراجعة عميل/إصلاح/قبول، دفعات مرتبطة بالسبرنتات، طلبات تغيير، سجل أحداث، إيميلات عميل عند كل حدث وملخص تقدم. الـ spec في وثيقة spec وحدة العقود (خارج الريبو حاليًا). عند بنائها تُنقل من هنا إلى قسم المميزات بعلامة ✅.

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
