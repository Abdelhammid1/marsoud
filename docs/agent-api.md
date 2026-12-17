# ربط وكلاء ذكاء اصطناعي بمرصود على مستوى الشركة

MARSOUD-AGENT-API-01 (2026-12-17). الوكيل (مثل Muse) يقرأ وينفّذ داخل
شركة واحدة فقط، بمفتاح مربوط بالشركة ونطاقات محدودة وبصلاحيات دور
صاحب المفتاح في الشركة.

## إنشاء مفتاح

من داخل مرصود: **الإعدادات والنظام ← ربط الوكلاء** (أو مركز الإعدادات ← الباقة والربط البرمجي) (صلاحية `agent_api.manage`،
مالك/مدير). اختر النطاقات وحد النداءات ومدة الصلاحية. المفتاح يُعرض
مرة واحدة فقط؛ يُحفظ hash فقط. التدوير يلغي القديم فورًا، والإلغاء
يسري من النداء التالي.

## الاستخدام

```bash
curl -H "Authorization: Bearer <المفتاح>" \
  https://marsoud.com/api/v1/agent/contracts
curl -H "Authorization: Bearer <المفتاح>" \
  https://marsoud.com/api/v1/agent/contracts/dashboard
curl -H "Authorization: Bearer <المفتاح>" \
  https://marsoud.com/api/v1/agent/tasks
```

المواصفة الكاملة: `GET /api/v1/agent/openapi.json`.

## النطاقات

| النطاق | يسمح بـ | ويشترط صلاحية الدور |
|---|---|---|
| `contracts:read` | قراءة العقود ولوحتها | `contracts.view` |
| `contracts:write` | بدء/تسليم سبرنت، استحقاق دفعة، تسجيل رد عميل، إرسال ملخص تقدم | `contracts.manage` |
| `contracts:create` | إنشاء عقد مسودة من قالب | `contracts.create` |
| `tasks:read` | قراءة المهام (برؤية صاحب المفتاح) | `tasks.view` |
| `tasks:write` | إنشاء وتحديث المهام وتغيير حالتها | `tasks.manage` |
| `projects:read` | قراءة المشاريع | `projects.view` |
| `customers:read` | قراءة العملاء | `customers.view` |
| `invoices:read` | قراءة الفواتير | `invoices.view` |

قراءة العقود تشمل اللوحة وتحليل التأخير (لكل عقد ولكل العقود)
وقوالب العقود (ملخص بلا payload داخلي). المفاتيح القائمة لا تكتسب
نطاقات جديدة تلقائيًا — أنشئ مفتاحًا جديدًا بالنطاقات المطلوبة.

النطاق يضيّق ولا يوسّع: صلاحية الدور تُفحص في كل نداء، فلو تغيّر دور
صاحب المفتاح أو خرج من الشركة توقف المفتاح عمليًا.

## قواعد الأمان

- الشركة تأتي من المفتاح لا من الطلب؛ أي `company_id` مختلف يُرفض
  403 ويُسجل في التدقيق. لا توجد طريقة لقراءة شركة أخرى بالمفتاح.
- مفاتيح API العامة القديمة (غير مربوطة بشركة، نطاق `*`) مرفوضة هنا.
- الإجراءات الخارجية/المالية تحتاج `{"confirm": true}` صريحًا بعد
  عرض الأثر على المستخدم، وتجاوز محفز الدفعة أو بوابة التسليم يحتاج
  `reason` موثقًا — نفس حارس الإجراءات اليدوية في الواجهة.
- حد نداءات لكل مفتاح في الدقيقة (افتراضي 60)، وسجل تدقيق لكل نداء
  (إجراء/نطاق/نتيجة/وقت) يظهر في صفحة ربط الوكلاء.
- إدارة المنصة تستطيع إيقاف ربط الوكلاء لشركة بعينها
  (`companies.agent_api_enabled`) وترى المفاتيح والاستخدام في
  `/admin/contracts`.

## أمثلة تنفيذ

```bash
# تسليم سبرنت (بعد تأكيد المستخدم)
curl -X POST -H "Authorization: Bearer <المفتاح>" \
  -H "Content-Type: application/json" \
  -d '{"confirm": true}' \
  https://marsoud.com/api/v1/agent/contracts/1/sprints/2/deliver

# تسجيل رد عميل (قبول أو ملاحظات)
curl -X POST -H "Authorization: Bearer <المفتاح>" \
  -H "Content-Type: application/json" \
  -d '{"confirm": true, "reply_type": "issues", "issues_text": "...", "classification": "defect", "fix_days": 2}' \
  https://marsoud.com/api/v1/agent/contracts/1/sprints/2/reply

# إنشاء مهمة وتحديثها
curl -X POST -H "Authorization: Bearer <المفتاح>" \
  -H "Content-Type: application/json" \
  -d '{"confirm": true, "title": "مهمة جديدة"}' \
  https://marsoud.com/api/v1/agent/tasks

# إنشاء عقد مسودة من قالب
curl -X POST -H "Authorization: Bearer <المفتاح>" \
  -H "Content-Type: application/json" \
  -d '{"confirm": true, "customer_id": 5, "title": "عقد جديد", "value": 100000, "currency": "EGP", "start_date": "2027-01-01"}' \
  https://marsoud.com/api/v1/agent/contracts/templates/1/create-contract
```
