# دليل التشغيل والصيانة (RUNBOOK) — NetPro AI Gateway

دليل تشغيلي مستقل لتشغيل ومراقبة وإدارة وصيانة منظومة NetPro AI Gateway على Windows (بمحرك Rust أو بوابة Python)، وإجراءات استكشاف الأعطال وإصلاحها والنسخ الاحتياطي.

---

## 1. البدء السريع (Quick Start)

1. **نسخ ملف الإعداد المرجعي**:
   ```powershell
   copy gateway-config.example.json gateway-config.json
   ```
2. **تعديل المفاتيح**: افتح `gateway-config.json` وأدخل مفاتيح الـ API الحقيقية لكل مزود (المفاتيح المقنّعة لا تُكشف في الواجهة).
3. **تشغيل المنظومة**:
   - انقر نقراً مزدوجاً على `start-stack.bat`، أو نفذ في الطرفية:
     ```powershell
     .\start-stack.bat
     ```
4. **الوصول للخدمات**:
   - **لوحة تحكم Next.js**: `http://localhost:3000/`
   - **نقطة نهاية OpenAI**: `http://127.0.0.1:8787/v1`
   - **واجهة الإدارة القديمة (Python)**: `http://127.0.0.1:8787/`

---

## 2. إدارة الخدمة على Windows

تم توفير سكربتات سهلة في جذر المشروع تدير العمليات والمنافذ (`8787` و `3000`) بأمان:

| السكربت | الوظيفة |
|---------|---------|
| `start-stack.bat` | تشغيل محرك البوابة ولوحة Next.js معاً مع فحص توفر المنافذ. |
| `stop-stack.bat` | إيقاف نظيف لجميع العمليات المسجلة وتحرير المنافذ. |
| `restart-stack.bat` | إعادة تشغيل المحرك والواجهة بأمان. |
| `status-stack.bat` | عرض حالة الخدمات (يعمل/متوقف، PID، سلامة استجابة الـ HTTP). |
| `watch-stack.bat` | وضع الحارس (Watchdog) يراقب الخدمات ويعيد تشغيلها تلقائياً عند التوقف المفاجئ. |

### التحكم المتقدم عبر PowerShell (`scripts/windows/manage.ps1`)

لإدارة كل خدمة على حدة أو التبديل بين محرك Rust وبوابة Python:

```powershell
# تشغيل المنظومة كاملة بمحرك Rust (افتراضي):
.\scripts\windows\manage.ps1 start -Target all -GatewayEngine rust

# تشغيل بوابة Python الكلاسيكية فقط على المنفذ 8787:
.\scripts\windows\manage.ps1 start -Target gateway -GatewayEngine python

# تشغيل محرك Rust فقط:
.\scripts\windows\manage.ps1 start -Target gateway -GatewayEngine rust

# تشغيل لوحة Next.js فقط:
.\scripts\windows\manage.ps1 start -Target frontend

# فحص الحالة والصحة:
.\scripts\windows\manage.ps1 status

# إيقاف المنظومة بالكامل:
.\scripts\windows\manage.ps1 stop -Target all

# التسجيل للعمل تلقائياً عند بدء تشغيل Windows (اختياري):
.\scripts\windows\manage.ps1 register-startup

# إلغاء التشغيل التلقائي:
.\scripts\windows\manage.ps1 unregister-startup
```

---

## 3. البناء والعمل دون إنترنت (Offline Build)

لضمان العمل في البيئات المنعزلة أو عند انقطاع الاتصال بالإنترنت:

### تجهيز الحزم عند توفر الإنترنت (Vendoring)
```powershell
# تنزيل كل حزم Rust إلى vendor/ وتثبيت حزم npm:
.\verify-build.ps1 -Vendor
```

### الفحص والبناء دون إنترنت (Offline)
```powershell
# التحقق الشامل من جاهزية البناء دون اتصال:
.\verify-build.ps1 -Offline

# بناء محرك Rust (نسخة الإنتاج):
cd edge-gateway
cargo build --release --offline

# بناء واجهة Next.js:
cd edge-frontend
npm run build
```

---

## 4. الفحص والاختبارات (Verification & Testing)

- **اختبارات الوحدة والتكامل لمحرك Rust** (مع خوادم وهمية محلية دون شبكة):
  ```powershell
  cd edge-gateway
  cargo test
  ```
- **اختبارات التوافق والمقارنة الآلية بين Python و Rust**:
  ```powershell
  # تأكد من تشغيل البوابتين أولاً (مثلاً Python على 8787 و Rust على 8788):
  python tests/parity_python_vs_rust.py --py-url http://127.0.0.1:8787 --rust-url http://127.0.0.1:8788 --report parity-report.json
  ```

---

## 5. تتبع الاستهلاك وسجل الطلبات (Telemetry & Metrics)

يوفر محرك Rust نقطة نهاية لمراقبة الاستهلاك وسجل الطلبات الأخيرة:

```powershell
# عرض ملخص الاستهلاك وآخر 100 طلب:
curl http://127.0.0.1:8787/api/telemetry

# مسح سجل الطلبات وتصفير إحصاءات الاستهلاك:
curl -X POST http://127.0.0.1:8787/api/telemetry/reset
```

- **عرض في لوحة التحكم**: انتقل لتبويب **«إحصاءات الاستهلاك»** في واجهة Next.js (`http://localhost:3000/`) لعرض بطاقات الإحصاءات وجدول آخر الطلبات مع شارات الحالة والكاش والكمون والمفاتيح المقنعة.
- **التوافق مع Python**: عند تشغيل بوابة Python (التي لا توفر نقطة `/api/telemetry`)، تظهر الواجهة رسالة محايدة دون أي كسر.
- **مقاييس EMA Latency**: ضمن نفس الاستجابة (`latencyTracking`) يعرض متوسط الكمون التناقصي وعدد العينات لكل مزود — يُستخدم تلقائياً في ترتيب سلاسل استراتيجية `fastest`.

### استراتيجيات التوجيه داخل السلاسل (Routing Strategies)
في `gateway-config.json` لكل سلسلة حقل `strategy` اختياري:

| القيمة | السلوك |
|--------|--------|
| `ordered` (افتراضي) | ترتيب ثابت كما في الإعداد. |
| `fastest` | ترتيب ديناميكي حسب أقل `EMA Latency`؛ المرشحون غير المقيسين يُجرّبون أولاً بشكل عادل. |
| `priority` | ترتيب حسب `weights` (الأقل رقماً = أولى؛ الافتراضي 100). |

معامل التنعيم العام في `latency.alpha` (افتراضي `0.3`) ويمكن تجاوزه لكل سلسلة بحقل `alpha`. مثال:

```json
"chains": [
  { "alias": "smart", "members": ["openai/gpt-4o", "deepseek/deepseek-chat"], "strategy": "fastest", "weights": {} }
],
"latency": { "alpha": 0.3, "explorationMinSamples": 3 }
```

---

## 6. إعادة التحميل الساخنة للإعدادات (Hot Config Reload)

لتطبيق تعديلات `gateway-config.json` فوراً **دون إيقاف البوابة** أو فقدان الطلبات الجارية:

### من لوحة التحكم (الأسهل)
انقر زر **«إعادة تحميل الإعدادات»** في شريط لوحة Next.js. سيظهر إشعار نجاح بعدد المزودين والسلاسل والتحذيرات، أو رسالة خطأ واضحة مع بقاء الإعدادات القديمة سليمة.

### من سطر الأوامر
```powershell
# التحقق ثم تطبيق التغييرات فوراً:
curl -X POST http://127.0.0.1:8787/api/config/reload
```

### سلوك التحقق قبل التبديل (Validate-Before-Swap)
| الحالة | الاستجابة | الإعدادات النشطة |
|--------|-----------|------------------|
| JSON سليم + بنية صحيحة | `200 OK` مع عدد المزودين/السلاسل والتحذيرات | تُستبدل فوراً (بدون توقف) |
| JSON تالف | `422` مع `config_invalid_json` | تبقى سليمة كما هي |
| معرف مزود مكرر | `422` مع `config_duplicate_provider` | تبقى سليمة كما هي |
| ملف غير موجود/غير قابل للقراءة | `422` مع `config_read_failed` | تبقى سليمة كما هي |

> **ملاحظة**: إعادة التحميل الحية متاحة في محرك Rust فقط؛ بوابة Python تتطلب إعادة تشغيل العملية بعد تعديل الملف.

---

## 7. جدول استكشاف الأعطال والإجراءات الفورية (Troubleshooting)

| المشكلة / العَرَض | التشخيص والإجراء الفوري |
|--------------------|------------------------|
| **رفض الطلب بـ `401 Unauthorized` (مفتاح البوابة)** | عند تفعيل المصادقة، يجب تمرير مفتاح صحيح عبر `Authorization: Bearer <key>` أو `X-Gateway-Key: <key>`. يمكنك حفظه في المتصفح أو ضبط `"enabled": false` في `auth` داخل `gateway-config.json`. |
| **تعارض المنافذ (`8787` أو `3000`)** | افحص العملية المحجوزة: `netstat -ano | findstr :8787` ثم أوقف الخدمات بنظافة عبر `.\stop-stack.bat`. |
| **قاطع دائرة مفتوح (`Open`) لمزود معين** | تحقق من الحالة عبر `GET /api/circuit`، ثم أعد ضبط المزود عبر `DELETE /api/circuit/:id`، أو أعد ضبط الكل عبر `POST /api/circuit/reset`. |
| **استنفاد حصة أحد المفاتيح (`429` من المزود)** | المفتاح يدخل فترة تهدئة تلقائية. لتصفير الدورة فورياً: `POST /api/providers/:id/keys/reset`. |
| **الحاجة لتفريغ التخزين المؤقت للاستجابات** | استدع `POST /api/cache/clear` أو استخدم زر «تفريغ الكاش» في لوحة المراقبة. |
| **تجاوز حد المعدل (`429 Too Many Requests`)** | هذا رفض محلي للحماية. راجع ترويسة `Retry-After` لمعرفة وقت الانتظار بالثواني، أو عدّل إعدادات `rateLimit` في `gateway-config.json` ثم طبّقها فوراً عبر `POST /api/config/reload`. |
| **تعديل الإعدادات دون إعادة تشغيل** | عدّل `gateway-config.json` ثم استدعِ `POST /api/config/reload` (أو استخدم زر «إعادة تحميل الإعدادات» في اللوحة). إذا كان الملف تالفاً سيُرفض التطبيق وتبقى الإعدادات النشطة سليمة. |
| **تغيير منافذ التشغيل (`8787` / `3000`)** | من لوحة التحكم: بطاقة «إعدادات منافذ التشغيل» في تبويب النظرة العامة ثم `restart-stack.bat`. أو من الملف: عدّل `"port"` و`"frontendPort"` في `gateway-config.json` ثم أعد التشغيل. أو عبر الـ API: `POST /api/config/ports` مع `{ "gatewayPort": ..., "frontendPort": ... }`. |
| **فشل الوصول إلى Manus (`api.manus.ai`)** | إذا كانت محجوبة شبكياً، شغل البوابة مع بروكسي: `$env:HTTPS_PROXY="http://127.0.0.1:7890"; .\start-stack.bat`. |

---

## 8. النسخ الاحتياطي والاستعادة (Backup & Restore)

ملف `gateway-config.json` يحتوي على مفاتيحك وإعداداتك وسلاسل الاحتياط الخاصة بك. يُنصح بأخذ نسخ احتياطية دورية:

### إنشاء نسخة احتياطية (Backup)
```powershell
# إنشاء مجلد النسخ الاحتياطية (مستبعد من Git):
New-Item -ItemType Directory -Path backups -Force

# أخذ نسخة احتياطية بتوقيت دقيق:
$timestamp = Get-Date -Format "yyyyMMdd_HHmmss"
Copy-Item -Path "gateway-config.json" -Destination "backups\gateway-config-$timestamp.json"
```

### استعادة نسخة احتياطية (Restore)
```powershell
# 1. أوقف الخدمة أولاً:
.\stop-stack.bat

# 2. استعد النسخة المطلوبة:
Copy-Item -Path "backups\gateway-config-YYYYMMDD_HHmmss.json" -Destination "gateway-config.json" -Force

# 3. أعد تشغيل المنظومة:
.\start-stack.bat
```

> **🔒 ملاحظة أمنية**: ملف `gateway-config.json` ومجلد `backups/` مستبعدان تماماً من تتبع Git (`.gitignore`) لمنع تسريب المفاتيح.
