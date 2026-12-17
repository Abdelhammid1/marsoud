# مرصود — فحوصات توثيق ناقصة (Backlog)

> الهدف: نوصل لتوثيق كل حاجة في النظام في `system-map.md` بعلامة ✅
> (مفحوص من الكود)، بدل ◐ (مستنتج من أسماء الملفات). كل بند يخلص:
> يُفحص بهدوء ملفًا ملفًا، تُحدَّث الخريطة، ويُعلَّم هنا بتاريخه.
> لا جلب محتوى بالجملة — حد معدل GitHub يوقف العمل (حدث 2026-12-17).

## أولوية 1 — قبل بناء أي وحدة جديدة

- [ ] `app/__init__.py`: تسجيل blueprints والextensions وترتيب التهيئة
- [ ] `app/services/permissions.py` + `access.py` + `roles_seed.py`: كيف تُسجَّل صلاحية وحدة جديدة ومن يملكها افتراضيًا
- [ ] `app/services/feature_registry.py` + `feature_flags.py` + category visibility + `nav_search.py` + sidebar في `templates/base.html`: كل سجلات إظهار وحدة جديدة
- [ ] `app/routes/cron.py` + `services/cron_tracking.py` + `reminders.py`: قائمة الـ jobs الدورية الحالية وكيف يُسجَّل job جديد ويُتتبع
- [ ] `app/services/email.py`: قيمة إرجاع `send_email` ومعالجة الأخطاء (هل تصلح أساسًا لسجل إخطارات قانوني؟)
- [ ] حقل weekend_days في `app/models/company.py`: نوعه وقيمه الافتراضية ومن يستهلكه
- [ ] قوالب المهام (task templates): بنيتها وكيف تُنشأ منها مهام، و`templates/tasks/` و`templates/projects/`

## أولوية 2 — توثيق المجالات من المحتوى (تحويل ◐ إلى ✅)

- [ ] محاسبة: account/journal/open_items/party_ledger/treasury/cash_custody/asset/currency — الكلاسات والقيود وقواعد الترحيل
- [ ] فوترة: invoice/invoicing/installments/deposits/refunds/recurring/POS/commissions/loyalty/coupons — دورة حياة الفاتورة والقيد المصاحب
- [ ] مشتريات ومخزون وتصنيع: purchase_orders/vendor_bills/goods_receipt/inventory/manufacturing
- [ ] CRM وليدز: lead lifecycle والتكاملات (Meta/مواقع/واتساب) وcompany_360
- [ ] HR: attendance/payroll/leave/advances/evaluations/hr_decisions/خدمة ذاتية
- [ ] منصة SaaS: plans/quotas/plan_gating/subscription/saas_billing/superadmin/feature flags/consent/account deletion/backup
- [ ] وكيل ذكي: agent tools/insights batches/ai_actions وحدود الموافقة والسلامة
- [ ] تكاملات: whatsapp/calendar/FCM/broadcasts/mentions/rich_text/user_files/api_tokens/webhooks
- [ ] API v1: كل endpoints وصلاحياتها مقابل `docs/mobile-api-contract.md`
- [ ] موبايل Flutter: أيهما الحي `features` أم `features_new`، وشاشات كل منهما
- [ ] بوابات portal/portal_emp: من يدخلها وماذا يرى وصلاحياتها
- [ ] قوالب وواجهة: design tokens/macros/مكونات مشتركة وكيف تُبنى شاشة جديدة على النمط
- [ ] تقارير وتصدير: reports/export وPDF العربي — قائمة التقارير الفعلية
- [ ] اختبارات: كيف تُشغَّل audits وPlaywright محليًا، و`_audit_guard` ماذا يحرس بالضبط

## أولوية 3 — نظافة واتساق

- [ ] README الحالي قديم جزئيًا (قائمة مميزات ناقصة، رابط clone لrepo آخر) — تحديثه من الخريطة بعد اكتمالها
- [ ] ملفات `.bak` داخل الريبو — قرار حذف أو أرشفة
- [ ] merge heads في migrations — توثيق الـ head الحالي وسياسة الدمج
- [ ] ملفات ضخمة (superadmin/leads/export/tasks/invoices) — خريطة أقسام داخل كل ملف في الخريطة

## سجل الإنجاز

- 2026-12-17: إنشاء الـ backlog مع أول خريطة نظام.
