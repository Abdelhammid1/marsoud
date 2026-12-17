# مرصود — فحوصات توثيق ناقصة (Backlog)

> الهدف: نوصل لتوثيق كل حاجة في النظام في `system-map.md` بعلامة ✅
> (مفحوص من الكود)، بدل ◐ (مستنتج من أسماء الملفات). كل بند يخلص:
> يُفحص بهدوء ملفًا ملفًا، تُحدَّث الخريطة، ويُعلَّم هنا بتاريخه.
> لا جلب محتوى بالجملة — حد معدل GitHub يوقف العمل (حدث 2026-12-17).

## أولوية 1 — قبل بناء أي وحدة جديدة ✅ أُنجزت 2026-12-17

- [x] `app/__init__.py`: تسجيل blueprints والextensions وترتيب التهيئة
- [x] `app/services/permissions.py` + `access.py` + `roles_seed.py`: كيف تُسجَّل صلاحية وحدة جديدة ومن يملكها افتراضيًا
- [x] `app/services/feature_registry.py` + `feature_flags.py` + category visibility + `nav_search.py` + sidebar في `templates/base.html`: كل سجلات إظهار وحدة جديدة
- [x] `app/routes/cron.py` + `services/cron_tracking.py` + `reminders.py`: قائمة الـ jobs الدورية الحالية وكيف يُسجَّل job جديد ويُتتبع
- [x] `app/services/email.py`: قيمة إرجاع `send_email` ومعالجة الأخطاء (هل تصلح أساسًا لسجل إخطارات قانوني؟)
- [x] حقل weekend_days في `app/models/company.py`: نوعه وقيمه الافتراضية ومن يستهلكه
- [x] قوالب المهام (task templates): بنيتها وكيف تُنشأ منها مهام، و`templates/tasks/` و`templates/projects/`

## أولوية 2 — توثيق المجالات من المحتوى (تحويل ◐ إلى ✅) — ✅ أُنجزت 2026-12-17 محليًا

- [x] محاسبة: account/journal/open_items/party_ledger/treasury/cash_custody/asset/currency — الكلاسات والقيود وقواعد الترحيل
- [x] فوترة: invoice/invoicing/installments/deposits/refunds/recurring/POS/commissions/loyalty/coupons — دورة حياة الفاتورة والقيد المصاحب
- [x] مشتريات ومخزون وتصنيع: purchase_orders/vendor_bills/goods_receipt/inventory/manufacturing
- [x] CRM وليدز: lead lifecycle والتكاملات (Meta/مواقع/واتساب) وcompany_360
- [x] HR: attendance/payroll/leave/advances/evaluations/hr_decisions/خدمة ذاتية
- [x] منصة SaaS: اكتمل فحصه محليًا من الكود 2026-12-17 بعد clone الريبو بـ SSH (انظر خريطة النظام).
- [x] وكيل ذكي: اكتمل فحصه محليًا من الكود 2026-12-17 بعد clone الريبو بـ SSH (انظر خريطة النظام).
- [x] تكاملات: اكتمل فحصه محليًا من الكود 2026-12-17 بعد clone الريبو بـ SSH (انظر خريطة النظام).
- [x] API v1: اكتمل فحصه محليًا من الكود 2026-12-17 بعد clone الريبو بـ SSH (انظر خريطة النظام).
- [x] موبايل Flutter: اكتمل فحصه محليًا من الكود 2026-12-17 بعد clone الريبو بـ SSH (انظر خريطة النظام).
- [x] بوابات portal/portal_emp: اكتمل فحصها محليًا من الكود 2026-12-17 بعد clone الريبو بـ SSH (انظر خريطة النظام).
- [x] قوالب وواجهة: اكتمل فحصه محليًا من الكود 2026-12-17 بعد clone الريبو بـ SSH (انظر خريطة النظام).
- [x] تقارير وتصدير: اكتمل فحصه محليًا من الكود 2026-12-17 بعد clone الريبو بـ SSH (انظر خريطة النظام).
- [x] اختبارات: اكتمل فحصه محليًا من الكود 2026-12-17 بعد clone الريبو بـ SSH (انظر خريطة النظام).

## أولوية 3 — نظافة واتساق

- [ ] README الحالي قديم جزئيًا (قائمة مميزات ناقصة، رابط clone لrepo آخر) — تحديثه من الخريطة بعد اكتمالها
- [ ] ملفات `.bak` داخل الريبو — قرار حذف أو أرشفة
- [x] merge heads في migrations — الرأس الحالي وحيد `p126_invoice_integrations` (مفحوص محليًا 2026-12-17)؛ سياسة الدمج تبقى قرارًا عند الحاجة.
- [ ] ملفات ضخمة (superadmin/leads/export/tasks/invoices) — خريطة أقسام داخل كل ملف في الخريطة

## سجل الإنجاز

- 2026-12-17: إنشاء الـ backlog مع أول خريطة نظام.
- 2026-12-17: أولوية 1 كاملة مفحوصة من الكود بطلبات متسلسلة هادئة (18 ملفًا: app/__init__، permissions/access/roles_seed، feature_registry/feature_flags/nav_search/category_visibility/base.html، cron/cron_tracking/reminders، email، company، migration قوالب المهام + tasks_extras/task_schedule/routes/tasks) وحُدّثت خريطة النظام بقسم «كيف تُضاف وحدة جديدة». قوالب templates/tasks وtemplates/projects أسماؤها معروفة من فحص سابق (tasks: index/form/detail/archive/archive_mine/stats؛ projects: index/form/edit/detail/archive) ومحتواها لم يُفحص — يبقى ضمن بند القوالب في أولوية 2.
- 2026-12-17: أولوية 2 جزئيًا بطلبات متسلسلة هادئة واستخراج توقيعات فقط (92 ملفًا، محفوظة في inventory/priority2-signatures.md): مجالات محاسبة وفوترة ومشتريات/مخزون/تصنيع وCRM/HR أُنجزت وحُوّلت في الخريطة إلى ✅، وSaaS models/services والاختبارات جزئيًا. توقف الجلب عند حد معدل GitHub عند routes/superadmin.py — المتبقي: routes SaaS الثلاثة، وكيل ذكي، تكاملات، API v1، موبايل، بوابات، قوالب/واجهة (شامل templates/tasks وprojects)، تقارير/تصدير، وطريقة تشغيل الاختبارات. يُستكمل لاحقًا بنفس الأسلوب الهادئ دون إعادة فحص المنجز.
- 2026-12-17: محاولة استكمال بعد PR #4: ملف واحد (`routes/settings_backup.py`، توقيعاته في inventory/priority2b-signatures.md) ثم HTTP 429 عند `routes/superadmin.py` — توقف فوري بلا إعادة محاولة. قائمة الاستكمال (80 ملفًا: SaaS routes، وكيل، تكاملات، API، موبايل، بوابات، قوالب، تقارير، اختبارات) جاهزة للاستئناف من نفس النقطة عند تصفير الحد.
- 2026-12-17: استكمال مجدول 05:07 بتوقيت الرياض بنفس الأسلوب الهادئ (بدء بالصغير قبل superadmin الضخم): ملف واحد (`routes/settings_usage.py`، توقيعاته في inventory/priority2b-signatures.md) ثم HTTP 429 عند `routes/superadmin.py` — توقف فوري بلا إعادة محاولة وبلا نشر. المتبقي 78 ملفًا من القائمة (superadmin، وكيل، تكاملات، API، موبايل، بوابات، قوالب، تقارير، اختبارات) ويحتاج موعدًا جديدًا بقرار عبدالحميد.
- 2026-12-17: استكمال مجدول 06:10 بتوقيت الرياض (بدء بالصغير وتأجيل superadmin.py لآخر القائمة): 3 ملفات (`routes/agent.py`، `routes/ai_actions.py`، `services/ai_actions.py`، توقيعاتها في inventory/priority2b-signatures.md) ثم HTTP 429 عند `services/agent_safety.py` — توقف فوري بلا إعادة محاولة وبلا نشر وبلا بدء بناء العقود. المتبقي 75 ملفًا (وكيل 14، تكاملات 16، API ‏9، موبايل 8، بوابات 4، قوالب 8، تقارير 7، اختبارات 8، superadmin أخيرًا) ويحتاج موعدًا جديدًا بقرار عبدالحميد.
- 2026-12-17: إكمال أولوية 2 محليًا بعد clone الريبو بـ SSH (لا حد معدل): فُحصت الملفات الـ75 المتبقية كلها من الكود (وكيل 14، تكاملات 16، API ‏9، موبايل 8، بوابات 4، قوالب 8، تقارير 7، audits ‏8، وroutes/superadmin.py أخيرًا) وحُدّثت الخريطة. بقيت ◐ صغيرة خارج قائمة أولوية 2: ترقيم لكل شركة، موديل مراكز التكلفة، موديل المنتجات، هرمية/إحصاءات مهام، مستندات موظفين/مخالفات.
