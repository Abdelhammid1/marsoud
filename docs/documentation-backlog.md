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

## أولوية 2 — توثيق المجالات من المحتوى (تحويل ◐ إلى ✅) — جزئيًا 2026-12-17 (توقف عند حد معدل GitHub)

- [x] محاسبة: account/journal/open_items/party_ledger/treasury/cash_custody/asset/currency — الكلاسات والقيود وقواعد الترحيل
- [x] فوترة: invoice/invoicing/installments/deposits/refunds/recurring/POS/commissions/loyalty/coupons — دورة حياة الفاتورة والقيد المصاحب
- [x] مشتريات ومخزون وتصنيع: purchase_orders/vendor_bills/goods_receipt/inventory/manufacturing
- [x] CRM وليدز: lead lifecycle والتكاملات (Meta/مواقع/واتساب) وcompany_360
- [x] HR: attendance/payroll/leave/advances/evaluations/hr_decisions/خدمة ذاتية
- [ ] منصة SaaS: plans/quotas/plan_gating/subscription/saas_billing/superadmin/feature flags/consent/account deletion/backup — جزئي 2026-12-17: models/services مفحوصة، متبقٍ routes superadmin/settings_backup/settings_usage
- [ ] وكيل ذكي: agent tools/insights batches/ai_actions وحدود الموافقة والسلامة — لم يُفحص بعد: توقف جلب 2026-12-17 عند حد معدل GitHub
- [ ] تكاملات: whatsapp/calendar/FCM/broadcasts/mentions/rich_text/user_files/api_tokens/webhooks — لم يُفحص بعد: توقف جلب 2026-12-17 عند حد معدل GitHub
- [ ] API v1: كل endpoints وصلاحياتها مقابل `docs/mobile-api-contract.md` — لم يُفحص بعد: توقف جلب 2026-12-17 عند حد معدل GitHub
- [ ] موبايل Flutter: أيهما الحي `features` أم `features_new`، وشاشات كل منهما — لم يُفحص بعد: توقف جلب 2026-12-17 عند حد معدل GitHub
- [ ] بوابات portal/portal_emp: من يدخلها وماذا يرى وصلاحياتها — لم يُفحص بعد: توقف جلب 2026-12-17 عند حد معدل GitHub
- [ ] قوالب وواجهة: design tokens/macros/مكونات مشتركة وكيف تُبنى شاشة جديدة على النمط — لم يُفحص بعد: توقف جلب 2026-12-17 عند حد معدل GitHub
- [ ] تقارير وتصدير: reports/export وPDF العربي — قائمة التقارير الفعلية — لم يُفحص بعد: توقف جلب 2026-12-17 عند حد معدل GitHub
- [ ] اختبارات: كيف تُشغَّل audits وPlaywright محليًا، و`_audit_guard` ماذا يحرس بالضبط — جزئي 2026-12-17: _audit_guard و_teardown وtest_tickets_playwright مفحوصة، متبقٍ طريقة التشغيل الموحدة والـ audits الحارسة

## أولوية 3 — نظافة واتساق

- [ ] README الحالي قديم جزئيًا (قائمة مميزات ناقصة، رابط clone لrepo آخر) — تحديثه من الخريطة بعد اكتمالها
- [ ] ملفات `.bak` داخل الريبو — قرار حذف أو أرشفة
- [ ] merge heads في migrations — توثيق الـ head الحالي وسياسة الدمج
- [ ] ملفات ضخمة (superadmin/leads/export/tasks/invoices) — خريطة أقسام داخل كل ملف في الخريطة

## سجل الإنجاز

- 2026-12-17: إنشاء الـ backlog مع أول خريطة نظام.
- 2026-12-17: أولوية 1 كاملة مفحوصة من الكود بطلبات متسلسلة هادئة (18 ملفًا: app/__init__، permissions/access/roles_seed، feature_registry/feature_flags/nav_search/category_visibility/base.html، cron/cron_tracking/reminders، email، company، migration قوالب المهام + tasks_extras/task_schedule/routes/tasks) وحُدّثت خريطة النظام بقسم «كيف تُضاف وحدة جديدة». قوالب templates/tasks وtemplates/projects أسماؤها معروفة من فحص سابق (tasks: index/form/detail/archive/archive_mine/stats؛ projects: index/form/edit/detail/archive) ومحتواها لم يُفحص — يبقى ضمن بند القوالب في أولوية 2.
- 2026-12-17: أولوية 2 جزئيًا بطلبات متسلسلة هادئة واستخراج توقيعات فقط (92 ملفًا، محفوظة في وثائق العمل الخارجية): مجالات محاسبة وفوترة ومشتريات/مخزون/تصنيع وCRM/HR أُنجزت وحُوّلت في الخريطة إلى ✅، وSaaS models/services والاختبارات جزئيًا. توقف الجلب عند حد معدل GitHub عند routes/superadmin.py — المتبقي: routes SaaS الثلاثة، وكيل ذكي، تكاملات، API v1، موبايل، بوابات، قوالب/واجهة (شامل templates/tasks وprojects)، تقارير/تصدير، وطريقة تشغيل الاختبارات. يُستكمل لاحقًا بنفس الأسلوب الهادئ دون إعادة فحص المنجز.
