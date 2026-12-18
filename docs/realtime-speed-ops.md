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

## أساس السيرفر الفعلي (فحص قراءة فقط 2026-12-19، MARSOUD-PERF-CHEAPEST-01)

- **gunicorn:** وحدة systemd `accountant` على `/opt/accountant`:
  `gunicorn -w 4 -b 0.0.0.0:5050 --timeout 120 flask_app:app` —
  ٤ workers متزامنين (thread واحد لكل worker)، بلا `--preload`،
  keep-alive افتراضي (ثانيتان)، يعمل root. السيرفر ٤ أنوية و7.7GB RAM،
  كل worker حوالي 175–200MB RSS. أي طلب بطيء (PDF/إيميل متزامن)
  يحجز ربع الطاقة حتى ينتهي — مرشح لاحق: gthread (٤×٤) بعد قياس.
- **nginx:** حاوية `manasety-nginx-1` (صورة nginx الرسمية 1.29.8)
  تملك 80/443؛ إعداد مرصود في `/opt/manasety/nginx/marsoud-com.conf`
  (marsoud.com + *.marsoud.com) وكل شيء يُمرَّر لـFlask على 5050 بما فيه
  `/static/`، بلا upstream keepalive. gzip مفعّل level 5 من 2026-11-13.
- **Brotli غير متاح:** لا موديول ngx_brotli في الصورة الرسمية ولا على
  المضيف (فقط libbrotli1) — تفعيله يحتاج صورة nginx مخصصة، مؤجل؛
  gzip يبقى، والمقترح الرخيص level 6 مع تطبيق snippet الثابت.
- **static على السيرفر 189MB** بينما أصول الكود في الريبو 5.1MB —
  الباقي ملفات تشغيل (uploads/logos/backups/staging وAPK تجربة).
  لذلك snippet nginx الجاهز (`docs/nginx/marsoud-static.conf`) يقدّم
  css/js/img/fonts فقط ويترك الباقي على Flask. تنبيه يستحق قرارًا:
  مجلد `backups/` داخل static يعني روابطه العامة تمر على Flask اليوم؛
  نقله خارج static بند أمني منفصل لم يُمس في هذه الدفعة.
- **قياس قبل (2026-12-19):** من الخارج عبر الشبكة: `/` ‏1.27–1.37s،
  `/login` ‏0.75–0.89s، `/api/v1/me` (401) ‏0.74–0.89s،
  `/static/js/agent-common.js` ‏0.79–1.12s، `/static/img/logo.png`
  (87KB) ‏1.40–1.52s — أرضية الشبكة نفسها ~0.75s فالفروق النسبية هي
  المعنى. على السيرفر نفسه (localhost، بلا حمل) كلها 1–2ms: الخادم
  سريع فارغًا، والثقل يظهر عند انشغال الـworkers الأربعة وغياب كاش
  طويل للأصول. «بعد» الحقيقي يُقاس بعد تطبيق snippet بموافقة عبدالحميد.

## تطبيق nginx static (2026-12-19، بموافقة عبدالحميد بعد نشره 79f208c)

- أُضيف mount قراءة فقط `/opt/accountant/app/static:/var/www/marsoud-static:ro`
  لخدمة nginx في `/opt/manasety/docker-compose.yml` وأُعيد إنشاء
  `manasety-nginx-1` (قامت معها تبعيات n8n/chatwoot).
- لُصقت كتل `docs/nginx/marsoud-static.conf` في كتلتي 443
  (marsoud.com و*.marsoud.com): css/js/fonts ‏30 يومًا immutable،
  img ‏7 أيام stale-while-revalidate؛ uploads/logos/backups تبقى على Flask.
  رُفع `gzip_comp_level` من 5 إلى 6 في الكتلتين.
- نسخ احتياطية قبل التعديل: `docker-compose.yml.bak-20261219-023006`
  و`nginx/marsoud-com.conf.bak-20261219-023006`.
- `nginx -t` ناجح ثم reload. تحقق حي: JS يرجع
  `Cache-Control: public, immutable` وExpires بعد 30 يومًا، اللوجو
  كاش 7 أيام، gzip يعمل، `/` و`/login` ‏200، `/api/v1/me` ‏401 كما هو،
  وثابت التنانت الفرعي 200.
- قياس بعد من الخارج (3 مرات): `/` ‏1.00–1.13s، `/login` ‏0.79–1.19s،
  `/api/v1/me` ‏0.95–1.20s، JS ثابت 0.88–1.05s، لوجو 0.98–1.55s —
  أرضية الشبكة ~0.75s تهيمن فلا فرق خارجي حاسم في قياس مفرد؛ المكسب
  الفعلي: الثابت لم يعد يحجز worker من الأربعة، وكاش المتصفح الطويل
  يلغي إعادة جلب الأصول المؤرخة أصلًا. على السيرفر نفسه: الثابت
  3.3–5.7ms والصفحات 4–11ms.
