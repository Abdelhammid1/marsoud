# ريل تايم/سرعة — ملاحظات تشغيل (MARSOUD-REALTIME-SPEED-01، 2026-12-18)

وثيقة للفريق/المبرمج، ليست للمستخدم. لا شيء هنا نُفّذ على الإنتاج؛
هذه توصيات فحص/ضبط على السيرفر يقوم بها عبدالحميد أو من يدير السيرفر.

## ما وُجد في الريبو (فحص 2026-12-18)

- لا إعداد gunicorn/workers في الريبو إطلاقًا (لا `gunicorn.conf.py`
  ولا وحدة systemd ولا `Procfile`). `deploy.sh` = `git pull` +
  `pip install` شرطي + `flask db upgrade` + `systemctl restart`
  لخدمة اسمها الافتراضي `accountant`. عدد workers/threads الفعلي
  يعيش فقط في وحدة systemd على السيرفر — غير معروف من الريبو.
- `/static/` يمر على Flask (لا قاعدة nginx في الريبو). أضيف في الكود:
  تخطّي تحميل الهوية لـ`/static/` وهيدر
  `public, max-age=3600, stale-while-revalidate=86400`.
- gzip وkeep-alive يعملان (قياس خارجي في خطة الريل تايم).
- قياس خارجي سابق: رد ٤٤ بايت ≈ ١٩٥–٢٦٤ms مقابل مرجع ٤٠–٤٥ms،
  ما يشير إلى زمن معالجة/انتظار worker لا إلى حجم الرد.

## فحص مقترح على السيرفر (قراءة فقط أولًا)

1. `systemctl cat accountant` — كم worker/thread؟ هل `--preload`؟
   هل `keep-alive` مضبوط (مثلًا ٥ ثوانٍ)؟ قارن بعدد أنوية CPU:
   قاعدة بداية شائعة workers ≈ 2×CPU+1 مع threads ٢–٤ لعمل I/O.
2. تقديم `/static/` من nginx مباشرة بدل Flask، مثال:

   ```nginx
   location /static/ {
       alias /path/to/marsoud/app/static/;
       expires 1d;
       add_header Cache-Control "public, stale-while-revalidate=86400";
       access_log off;
   }
   ```

   (المسار يطابق مكان نشر التطبيق على السيرفر.)
3. تفعيل قياس الزمن مؤقتًا: `MARSOUD_SERVER_TIMING=1` في بيئة
   الخدمة يضيف هيدر `Server-Timing` (زمن المعالجة وعدد
   الاستعلامات) لكل رد — للقياس فقط، يُطفأ بعدها.

## كاشات داخل العملية (تنبيه)

`app/services/perf_cache.py` كاش ذاكرة داخل كل worker: الإبطال في
worker لا يصل للبقية، لكن TTL قصير (٣٠–٦٠ ثانية غالبًا) فيتقارب
الجميع سريعًا. هذا مقصود كمرحلة أولى بلا Redis؛ إن كبر الحمل
يُنقل لنفس الواجهة فوق Redis دون تغيير المستدعين.

## قناة التغييرات

- جدول `company_change_log` (migration p147) + `GET /api/v1/changes`.
- احتفاظ: ٧ أيام وبحد أقصى ٥٠٠٠ صف/شركة، تنظيف مخنوق داخل
  endpoint نفسه (لا cron مطلوب).
- مفاتيح: الشركة من التطبيق/الـAPI، والمنصة من
  `/admin/change-feed` (رؤية عبر الشركات + عدادات + إيقاف منصّي).
