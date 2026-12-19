# إشعارات Push في مرصود — المنظومة والتشغيل الفعلي

آخر تحديث: 2026-12-19 (MARSOUD-PUSH-COMPLETE-01، بطلب عبدالحميد:
Push بصوت وتظهر فوق الموبايل وكل المصادر متكاملة).

## كيف تعمل الآن

```
مصدر حدث ─► opsflow_extras.notify()/emit_notification()  (النقطة المركزية الوحيدة)
              ├─► صف notifications (الجرس — دائمًا، مع dedup)
              └─► push_notifications.dispatch_push()
                    ├─ مفتاح منصة / شركة / تفضيلات مستخدم+أنواع
                    ├─ طابور الخلفية p148 (kind=push_notification)
                    │    └─ فشل طابور/إيقافه ─► إرسال متزامن احتياطي
                    └─► fcm.push_to_user_detailed() ─► FCM ─► أندرويد / APNs
              سجل كل إرسال في push_delivery_logs (سوبر أدمن)
```

- **كل المصادر** تمر بالمركزي: مهام (إسناد/تعليق/تعديل/حالة/مهلة)،
  منشن، تقارير يومية، بث، عقود، موافقات (إجازة/استئذان/سلف/عهد
  طلبًا وقرارًا)، دعم عميل وداخلي، ليدز/متابعات/تصعيد، واتساب،
  فواتير/أقساط/تحصيل، اجتماعات تقويم، حضور غياب/تأخير، عقود
  موظفين، جهاز جديد، اشتراك/حصة/موازنة/كاش فلو، تسليم مشروع.
  إدخال `Notification(...)` مباشر خارج المركزي ممنوع ويحرسه
  `tests/audit_push_complete.py`.
- **أندرويد صوت وheads-up**: قناة `marsoud_default` أهمية عالية
  بصوت واهتزاز وإضاءة في التطبيق، السيرفر يرسل `channel_id` نفسه
  + أيقونة `ic_stat_marsoud` (سيلويت لوجو مرصود الحقيقي بثلاث ضربات، مرسوم من `mobile/assets/images/logo.png` لا جرس افتراضي — MARSOUD-PUSH-ICON-LOGO-01) + لون العلامة `#159B54` + أولوية
  عالية + collapse/tag + TTL يوم. المانيفست فيه meta-data القناة/
  الأيقونة/اللون الافتراضية فإشعار الخلفية/المقتول على نفس القناة.
- **iOS**: صلاحية alert/badge/sound، بادج بعدد غير المقروء من
  السيرفر، صوت، thread grouping، بانر أمامي واحد فقط (النظام
  alert مطفأ والبانر المحلي هو الظاهر بصوت)،
  `aps-environment`: ‏Debug=development وRelease/Profile=production
  (`RunnerRelease.entitlements`).
- **التطبيق**: Push يتفعّل مع أي جلسة (مستعادة/دخول/إعادة قبول
  شروط) لا شاشة الدخول فقط؛ مستمعون foreground/background/
  terminated؛ ضغطة مقتول/مقفل ببصمة تصل لوجهتها؛ كل شاشات
  التفاصيل تفتح في الشركة الصح (تبديل شركة قبل التنقل)؛ الضغطة
  تعلّم الإشعار مقروءًا؛ رفض الصلاحية ظاهر في إعدادات الإشعارات.
- **سلامة التوكن**: تسجيل توكن جهاز يعطّل نفس التوكن لأي مستخدم
  آخر (جهاز مشترك لا يسرّب محتوى)، خروج/401 يحذف توكن الجهاز،
  `UNREGISTERED/SENDER_ID_MISMATCH` فقط يقتل التوكن
  (`INVALID_ARGUMENT` لا يقتل)، كنس دوري (كرون + زر سوبر أدمن):
  نشط غير مرئي 180 يومًا يُعطَّل وميت 90 يومًا يُحذف.
- **تفضيلات**: شاشة «إعدادات الإشعارات» في التطبيق — مفتاح عام
  + أنواع رئيسية بالعربي للمستخدم، ومفتاح شركة للمالك/الأدمن.
  الجرس الداخلي لا يتأثر أبدًا.
- **سوبر أدمن** `/admin/push-notifications`: حالة Firebase وسبب
  عدم التهيئة صراحة، إحصاء إرسال/فشل/تخطٍّ، أجهزة/مستخدمون،
  مفتاح إيقاف منصّي، إيقاف لكل شركة، تنظيف توكنات، سجل أحدث
  الإرسالات. الوحدة مسجلة في feature registry
  (`push_notifications`، أساسية) وPLAN_SEED لكل الخطط.
- **غياب Firebase لا يصمت**: صفحة السوبر أدمن وسجل الإرسال
  (`skipped_not_configured`) يقولان السبب الدقيق.

## ما ينقص للتشغيل الفعلي (ملفات/حسابات — لا تُخترع في الريبو)

### مشترك — السيرفر
1. مشروع Firebase واحد للتطبيقين معًا.
2. ملف **service-account** من نفس المشروع يوضع على السيرفر:
   `instance/firebase-service-account.json` أو
   `FIREBASE_SERVICE_ACCOUNT_PATH` أو `FIREBASE_SERVICE_ACCOUNT_JSON`
   (انظر `.env.example`) بصلاحيات ملف مقيدة، ثم إعادة تشغيل.
   اختلاف مشروع السيرفر عن مشروع التطبيق = `SENDER_ID_MISMATCH`
   وتُعطَّل التوكنات — تأكد أنه نفس المشروع.
3. التحقق: `/admin/push-notifications` يعرض «Firebase مهيأ» واسم
   المشروع.

### Android
1. `google-services.json` لحزمة **`ai.manasety.marsoud`** من
   Firebase Console يوضع في `mobile/android/app/` وقت البناء
   (gitignored — لا يُرفع للريبو). بدونه لا Firebase ولا توكن،
   وبناء التجربة يعطّل بلجن google-services محليًا فقط.
2. **keystore** التوقيع + `key.properties` لأي بناء release/Play
   (عند المبرمج القديم)؛ debug يكفي لتجربة Push على جهاز لكن لا
   يصلح نشرًا ولا تحديثًا فوق نسخة موقعة بمفتاح آخر.
3. تجربة جهاز فعلي: صلاحية أندرويد 13+ قبولًا ورفضًا،
   foreground/background/terminated، صوت وheads-up، ضغطة عبر
   شركات.

### iOS
1. `GoogleService-Info.plist` لحزمة **`ai.manasety.marsoud`**
   داخل `mobile/ios/Runner/` ومضاف لمشروع Xcode (gitignored).
2. مفتاح **APNs `.p8`** من حساب Apple Developer يُرفع في Firebase
   Console (Project settings ← Cloud Messaging ← iOS app) مع
   Team ID وKey ID — بدونه FCM لا يسلّم APNs إطلاقًا.
3. App ID بقدرة **Push Notifications** في حساب Apple وبروفايل
   توقيع يحملها (الـ entitlements جاهزة في الريبو:
   development للديبج وproduction للإصدار).
4. تجربة جهاز فعلي (المحاكي لا يستقبل APNs حقيقيًا): الحالات
   الثلاث + ضغطة + بادج + صوت.

## اختبارات

- `tests/audit_push_complete.py` — محاكاة فقط، بلا إرسال حقيقي:
  توحيد المصادر، dedup، طابور وسجل، تفضيلات، جهاز مشترك،
  حمولة FCM (قناة/أيقونة/لون/بادج)، روابط موبايل، سوبر أدمن،
  migration صعود/هبوط.
- `tests/audit_push_notifications.py` — التسجيل/الإلغاء الأساسي.
- `mobile/test/push_route_test.dart` — حلّ روابط الضغط.
