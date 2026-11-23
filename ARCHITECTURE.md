# بنية NetPro AI Gateway: توحيد المنافذ وربط Next.js مع Rust و Python

## 1. الهيكلة المعمارية الموحدة وتدفق البيانات

تم توحيد المنفذ الافتراضي للبوابة على **`8787`** مع واجهة Next.js على **`3000`**، مما يضمن التوافق التام بدون أي تعارض:

```
┌────────────────────────────────────────────────────────┐
│             Next.js Frontend (React 18)                │
│  - المنفذ: 3000 (http://localhost:3000)                │
│  - متغير البيئة: NEXT_PUBLIC_GATEWAY_URL               │
│    (افتراضي: http://127.0.0.1:8787)                    │
│  - وكيل عكسي Rewrites: /v1/:path* و /api/:path*        │
│  - رؤوس SSE: no-cache, no-transform, X-Accel-Buffering: no │
└───────────────────────────┬────────────────────────────┘
                            │
            HTTP Proxy (Rewrites + Auth Headers)
                            ▼
┌────────────────────────────────────────────────────────┐
│            Unified AI Gateway (منفذ: 8787)             │
│                                                        │
│  الخيار (أ) - الحالي: Python (ai-gateway.py)           │
│  الخيار (ب) - الجديد: Rust Edge Engine (edge-gateway)   │
│                                                        │
│  - ملف الإعداد المشترك: gateway-config.json            │
│  - كتابة ذرية آمنة (Atomic Write + Rename)             │
│  - سياسة CORS مخصصة لـ localhost:3000 و 127.0.0.1:3000 │
│  - استطلاع موثوق لمزود Manus (مهلة 600s + 300 محاولة)  │
└───────────────────────────┬────────────────────────────┘
                            │ Upstream API Calls
                            ▼
        [ OpenAI / Manus / DeepSeek / Upstream APIs ]
```

---

## 2. ميزات التحديث الهندسي المنفذ

### أ. توحيد المنافذ واستقرار الوكيل العكسي (`edge-frontend/next.config.mjs`)
- **ضبط عنوان البوابة عبر متغيرات البيئة**:
  `GATEWAY_INTERNAL_URL` أو `NEXT_PUBLIC_GATEWAY_URL` مع القيمة الافتراضية `http://127.0.0.1:8787`.
- **تمرير كامل للترويسات وتدفق البيانات**:
  تفعيل قواعد `rewrites` لمسارات `/v1/:path*` و `/api/:path*` مع ترويسات تمنع الـ Buffering:
  - `Cache-Control: no-cache, no-transform`
  - `X-Accel-Buffering: no`
  مما يضمن تدفق استجابات SSE (Server-Sent Events) لـ Kilo Code والواجهة دون انقطاع.

### ب. ضبط المنفذ وسياسة CORS في Rust (`edge-gateway/src/main.rs`)
- قراءة منفذ الاستماع بأولويات واضحة:
  1. متغير البيئة `GATEWAY_PORT`.
  2. حقل `port` في `gateway-config.json`.
  3. المنفذ الافتراضي الموحد `8787`.
- إعداد `CorsLayer` دقيق يسمح صراحة بأصول الطلب:
  - `http://localhost:3000`
  - `http://127.0.0.1:3000`
  والترويسات: `Authorization`, `Content-Type`, `Accept`, `x-admin-session`, `x-requested-with`.

### ج. موثوقية استطلاع مهام Manus (`Manus Polling`)
- حد أقصى للانتظار (`timeout`): **600 ثانية** (`MANUS_TASK_TIMEOUT_SECS`).
- حد أقصى لعدد المحاولات: **300 محاولة** (`MANUS_MAX_POLL_ATTEMPTS`).
- فاصل زمني آمن: **2 ثانية** بين كل محاولة.
- ردود أخطاء موحدة بصيغة OpenAI القياسية في حالات:
  - `upstream_connect_failed`: فشل الاتصال.
  - `task_failed`: فشل المهمة لدى مزود Manus مع نص الحالة.
  - `task_timeout`: انتهاء المهلة المحددة مع تسجيل تفاصيل المحاولات.

### د. الكتابة الذرية الآمنة لملف `gateway-config.json`
- قفل تزامني غير تزامني (`Mutex<()>`) يمنع التضارب بين العمليات المتزامنة.
- حفظ الإعدادات يتم بكتابة المحتوى كاملاً أولاً إلى ملف مؤقت عشوائي في نفس المجلد:
  `.gateway-config.<uuid>.tmp`
- ثم استبدال الملف الأصلي عبر عملية استبدال ذرية للنظام (`tokio::fs::rename`).
- حماية تامة ضد تلف الملف في حال حدوث انقطاع أثناء الكتابة.

### هـ. نواة التوجيه الذكي وقواطع الدائرة (`Circuit Breakers & Fallback Chains`)
- **وحدة قاطع الدائرة (`src/circuit_breaker.rs`)**:
  - الحالات الثلاث القياسية: `Closed` -> `Open` -> `HalfOpen` -> `Closed`.
  - العتبة الافتراضية: 5 محاولات فشل متتالية لفتح القاطع (`failure_threshold`).
  - مدة التبريد: 30 ثانية قبل تجربة طلب استكشافي واحد (`recovery_timeout_secs: 30`, `half_open_probes: 1`).
  - تسجيل الفشل والنجاح تزامناً عبر `RwLock` و `AtomicU32` دون إيقاف الطلبات المتزامنة.
  - واجهات الفحص وإعادة الضبط:
    - `GET /api/circuit` و `GET /api/circuit-breakers`: جلب لقطة حية لحالة كل مزود.
    - `POST /api/circuit/reset`: إعادة ضبط جميع القواطع يدوياً.
    - `DELETE /api/circuit/:id`: إعادة ضبط قاطع مزود معين.
- **وحدة حل النماذج (`src/routing.rs`)**:
  - فك السلاسل والأسماء المستعارة: `chain_alias` أو صيغة `provider/model`.
  - تخطي المزودين المفتوحة قواطعهم تلقائياً ووضعهم في ذيل قائمة المرشحين.
  - التحويل الاحتياطي الذكي: أخطاء الشبكة، والانتهاء الزمني، ورموز HTTP القابلة للاسترداد (`429`, `500`, `502`, `503`, `504`) تؤدي لمحاولة المرشح التالي مباشرة.
  - ترويسات تشخيصية مضافة للاستجابة:
    - `x-gateway-provider`: اسم المزود الفعلي الذي عالج الطلب بنجاح.
    - `x-gateway-model`: اسم النموذج الأصلي الممرر للمزود.
    - `x-gateway-fallback-attempts`: عدد المحاولات المنفذة حتى نجاح الطلب.
- **البث الحي ومزود Manus**:
  - تفعيل الانتقال التلقائي بين عناصر السلسلة قبل ضخ أول دفعة (`chunk`) في طلبات SSE.
  - دعم مزود Manus كعنصر احتياطي متكامل ضمن أي سلسلة.

### و. واجهة المراقبة وإدارة قواطع الدائرة والسلاسل (`edge-frontend`)
- **لوحة قواطع الدائرة (Circuit Breakers Tab)**:
  - عرض حي للحالة بترميز بصري ملون ومميز:
    - `Closed` (أخضر): يعمل بشكل طبيعي وسليم.
    - `Open` (أحمر نابض): مفصول مؤقتاً بسبب تكرار الأخطاء، مع توضيح وقت الفتح وزمن التبريد المتبقي.
    - `HalfOpen` (أصفر): قيد الفحص التجريبي الاستكشافي.
  - عدادات تفصيلية لعدد مرات الفشل المتتالي مقارنة بعتبة الفشل (`failureThreshold`) وعدد محاولات الفحص المسموحة.
  - زر **إعادة ضبط الكل (`Reset All`)**: استدعاء `POST /api/circuit/reset` مع تغذية راجعة فورية.
  - زر **إعادة ضبط فردي (`Reset`)**: استدعاء `DELETE /api/circuit/:id` لكل مزود على حدة مع ترميز الـ URL.
- **لوحة سلاسل الاحتياط (Fallback Chains Tab)**:
  - تفكيك السلاسل وعرض عناصرها ومسارات التوجيه بالأولوية مع استراتيجية التوجيه (`round_robin`, `weighted`...).
  - إشارات بصرية توضح تلقائياً العناصر التي سيتم تخطيها في السلسلة بسبب فتح قاطع الدائرة.
- **التحديث التلقائي والدوري (Auto-refresh)**:
  - إمكانية تفعيل الاستطلاع الدوري (كل 3 أو 5 أو 10 ثوانٍ) مع زر إيقاف فوري لتجنب إجهاد البوابة.
  - دعم تجربة البث الحي والموديلات مع إظهار الترويسات التشخيصية (`x-gateway-provider`, `x-gateway-model`, `x-gateway-fallback-attempts`).
- **لوحة مراقبة الكاش والأداء (Cache & Rate Limiting Dashboard)**:
  - بطاقة تشخيصية حية للتخزين المؤقت تعرض (`Hits`, `Misses`, `Hit Rate %`, `Cached Entries`) مع حساب آمن لنسبة الإصابة وحماية من القسمة على صفر.
  - زر مخصص: **«تفريغ الكاش (Clear Cache)»** يستدعي `POST /api/cache/clear` مع مؤشر تحميل دوّار وإشعار نجاح فوري وتحديث للإحصاءات.
  - دعم تلقائي ومرن لبوابة Python: عند استلام `404` لنقطة `/api/cache`، تظهر شارة محايدة توضح أن ميزة الكاش غير مفعّلة في المحرك الحالي دون أي كسر للواجهة.
  - عرض حالة تحديد المعدل (`Rate Limiting`) وإظهار شارة الاستجابة الفعلية `x-gateway-cache: HIT/MISS` في الـ Playground جنباً إلى جنب مع الترويسات التشخيصية الأخرى.

### ز. حزمة اختبارات التكامل مع خوادم وهمية (`Mock Upstreams`)
تحتوي `edge-gateway/tests/fallback_and_circuit_tests.rs` على بيئة اختبارات تكامل كاملة ومستقلة تماماً عن أي شبكة خارجية:
- تشغيل خوادم وهمية `axum` محلية على منافذ عشوائية (`127.0.0.1:0`) تحاكي استجابات الـ OpenAI API مع تحكم كامل بالاستجابة (`MockResponseMode`) وعداد دقيق للطلبات المستلمة (`AtomicUsize`).
- **السيناريوهات الستة المغطاة**:
  1. `test_scenario_1_fallback_on_429_and_503`: التحويل التلقائي عند `429` و `503` ونجاح الطلب مع الترويسات التشخيصية.
  2. `test_scenario_2_no_fallback_on_client_error_400`: منع التحويل الاحتياطي عند أخطاء مدخلات العميل `400 Bad Request`.
  3. `test_scenario_3_circuit_breaker_opens_and_skips_provider`: فتح قاطع الدائرة بعد الفشل المتكرر وتخطي المزود تلقائياً في الطلبات اللاحقة دون إرسال طلبات له.
  4. `test_scenario_4_manual_circuit_reset_via_api`: إعادة ضبط قاطع الدائرة يدوياً عبر واجهة REST (`DELETE /api/circuit/:id`).
  5. `test_scenario_5_fallback_in_sse_streaming`: الانتقال الاحتياطي السلس في البث الحي (`SSE`) قبل بدء تدفق البيانات.
  6. `test_scenario_6_all_fallbacks_exhausted`: إرجاع خطأ موحد بصيغة OpenAI عند استنفاد جميع المرشحين.

### ح. اختبارات التوافق والمقارنة الآلية بين Python و Rust (`tests/parity_python_vs_rust.py`)
سكربت متكامل ومستقل لا يعتمد على أي مكتبات خارجية (يستخدم مكتبات بايثون القياسية فقط `http.server`, `urllib`, `json`) لمقارنة استجابات وسلوك البوابتين بالتفصيل:
- **المسارات المشمولة بالمقارنة**:
  1. `GET /v1/models`: مقارنة رمز الحالة وبنية كائن `list` ومصفوفة الموديلات.
  2. `POST /v1/chat/completions (stream: false)`: مقارنة بنية OpenAI والتأكد من وجود ترويسات Rust التشخيصية (`x-gateway-provider`, `x-gateway-model`, `x-gateway-fallback-attempts`).
  3. `POST /v1/chat/completions (stream: true)`: التحقق من تدفق `text/event-stream` وانتهاء البث بـ `data: [DONE]`.
  4. المسارات الإدارية: `/api/info` و `/api/providers` و `/api/chains` و `/api/circuit`.
  5. معالجة الأخطاء: مقارنة ردود استدعاء نماذج غير موجودة (`404` وبنية كائن `error`).
- **خادم وهمي مدمج (`MockUpstreamServer`)**: يتيح التحقق الذاتي دون أي اعتماد على مزودات خارجية أو اتصال بالإنترنت عبر الخيار `--mock-only`.
- **تصدير تقرير JSON**: خيار `--report <path>` لتصدير تقرير مفصل بنتائج الفحص وأزمنة الاستجابة لأتمتة فحوصات الجودة و CI/CD.

### ط. تدوير مفاتيح API المتعددة وسياسة الأمان (`API Key Rotation & Masking`)
- **وحدة تدوير المفاتيح (`src/key_rotation.rs`)**:
  - **توافق 100% في `gateway-config.json`**: قراءة المفتاح المفرد (`api_key` أو `apiKey`) أو قائمة المفاتيح (`api_keys` أو `apiKeys`)، مع دمجها وتطبيعها تلقائياً بدون تكرار.
  - **استراتيجية التدوير الدائري (`Round-Robin`)**: توزيع الطلبات المتتالية بعدالة بين المفاتيح المتاحة عبر `AtomicUsize`.
  - **التبديل الفوري والتبريد عند الفشل (`Failover & Cooldown`)**:
    - عند استلام `429 Too Many Requests` أو `401 Unauthorized` أو `403 Forbidden` على مفتاح معين، يتم وضعه فوراً في حالة تهدئة مؤقتة (`cooldown` افتراضياً 60 ثانية).
    - محاولة المفتاح التالي فوراً في نفس الطلب دون إرجاع خطأ للمستخدم طالما يوجد مفتاح بديل سليم.
    - استعادة المفتاح تلقائياً للخدمة فور انتهاء مدة التهدئة.
  - **حظر تسريب المفاتيح (Zero Key Leakage)**:
    - جميع نقاط الـ API (`/api/providers`, السجلات, والترويسات) تقتصر على عرض المفاتيح المقنّعة (`sk-1…cdef`).
    - إضافة ترويسة تشخيصية `x-gateway-key-masked` توضح بصمة المفتاح المستخدم لمعالجة الطلب دون كشف قيمته الحقيقية.
  - **نقطة إعادة الضبط اليدوي للمفاتيح**:
    - `POST /api/providers/:id/keys/reset`: تصفير فترات التهدئة ودورة المفاتيح لمزود معين فورياً.

### ي. استراتيجية البناء والتشغيل دون إنترنت (`Offline Build & Vendoring`)
تم تجهيز المشروع بالكامل للعمل في البيئات المنعزلة أو المقيدة دون الحاجة للاتصال بالإنترنت:

1. **محرك Rust (`edge-gateway/`)**:
   - **تجهيز الحزم محلياً (Vendoring)**:
     - عند توفر الإنترنت، يتم تنزيل جميع اعتمادات المشروع محلياً إلى `edge-gateway/vendor/` عبر الأمر:
       ```bash
       cargo vendor vendor/
       ```
     - تم توفير ملف إعداد جاهز `.cargo/config.offline.toml` يفعّل `source.crates-io.replace-with = "vendored-sources"` و `offline = true`.
     - عند توفر مجلد `vendor/`، يعمل البناء والاختبارات كلياً دون اتصال:
       ```bash
       cargo check --offline
       cargo test --offline
       cargo build --release --offline
       ```
   - **ملف `.gitignore`**: يستثني `target/` و `vendor/` المؤقتة لتفادي تضخيم مستودع Git.

2. **واجهة Next.js (`edge-frontend/`)**:
   - لا تعتمد الواجهة على أي خطوط خارجية محجوبة (مثل Google Fonts)؛ وتعتمد على خطوط النظام المحلية الصريحة و Tailwind CSS وأيقونات Lucide React المضمّنة محلياً.
   - سكربتات فحص وبناء الإنتاج المتاحة في `package.json`:
     - `npm run typecheck` (`tsc --noEmit`): فحص خلو الأنواع من أي أخطاء.
     - `npm run build`: بناء الإنتاج الكامل محلياً داخل المجلد المنعزل.

3. **سكربت التحقق الموحد (`verify-build.ps1` و `verify-build.bat`)**:
   - سكربت فحص آلي يدعم خيارات واضحة:
     ```bash
     # 1. عند توفر الاتصال بالإنترنت لتجهيز الكاش محلياً:
     .\verify-build.ps1 -Vendor

     # 2. للفحص الشامل دون إنترنت في أي وقت:
     .\verify-build.ps1 -Offline
     ```
   - يطبع تقريراً ملوناً يلخص نجاح كل خطوة ويرجع كود خروج قياسي (`exit code 0/1`).

### ك. حماية المزودات وتسريع الأداء: تحديد المعدل والتخزين المؤقت (`Rate Limiting & Response Caching`)
1. **تحديد المعدل (`Rate Limiting` عبر `src/rate_limiter.rs`)**:
   - خوارزمية سريعة غير حاجزة قائمة على **Token Bucket**:
     - تجديد مستمر للرموز (`refill_rate_per_sec`) مع دعم استيعاب الدفعات المفاجئة (`burst_capacity`).
     - تحديد وتتبع مستقل لكل عميل أو رمز توثيق دون أي قفل حرج على خيوط `tokio`.
     - عند تجاوز الحد المسموح: إرجاع استجابة `429 Too Many Requests` فورية بصيغة OpenAI القياسية متضمنة ترويسة `Retry-After` بالثواني، وحجب الطلب محلياً دون إجهاد المزودات الخلفية ودون فتح قاطع الدائرة للمزود.
   - معطلة افتراضياً (`enabled: false`) في `gateway-config.json` للتوافق التام بدون أي تأثير مفاجئ، وتُفعّل باختيار المستخدم.

2. **التخزين المؤقت للاستجابات (`Response Caching` عبر `src/cache.rs`)**:
   - ذاكرة مؤقتة في الذاكرة (`In-Memory Cache`) مع إدارة صلاحية زمنية (`TTL`) وسياسة إخلاء `LRU` عند بلوغ السعة القصوى (`max_entries`).
   - **توليد مفتاح حتمي (`Deterministic Key`)**: يعتمد على النموذج والرسائل وإعدادات التوليد (`temperature`, `max_tokens`, `top_p`).
   - **قواعد السلامة وعدم التشويه**:
     - استثناء تلقائي لطلبات البث الحي (`stream: true`) لتجنب تشويه تدفق الـ SSE.
     - استثناء الطلبات العشوائية التي تتجاوز عتبة الـ `max_temperature` (افتراضياً 0.7).
   - **الترويسات التشخيصية**:
     - `x-gateway-cache: MISS`: في الطلب الأول أو عند انتهاء صلاحية الكاش.
     - `x-gateway-cache: HIT`: عند إعادة استخدام الاستجابة المخزنة فوراً دون استدعاء المزود الخلفي.
   - **نقاط الإدارة**:
     - `GET /api/cache`: جلب إحصاءات الكاش (`hits`, `misses`, `entries_count`, `ttl_secs`).
     - `POST /api/cache/clear`: مسح وتفريغ الكاش فورياً.

### ل. سجل الطلبات الأخيرة وتتبع إحصاءات الاستهلاك (`Telemetry & Request Metrics`)
- **وحدة القياس والتسجيل (`src/telemetry.rs`)**:
  - **حلقة دائرية للطلبات الأخيرة (`Recent Requests Ring Buffer`)**: تحفظ آخر 100 طلب بأمان تزامني (`RwLock`) تتضمن:
    - `timestamp`, `path`, `requested_model`, `resolved_provider`, `resolved_model`, `masked_key`.
    - `cache_status` (`HIT`/`MISS`/`BYPASS`), `status_code`, `latency_ms`, وإجمالي الـ tokens (`input_tokens`, `output_tokens`, `total_tokens`).
  - **عدادات إجمالية ولكل مزود**: إجمالي الطلبات الناجحة والفاشلة، إجمالي الكمون، إجمالي الـ tokens المستهلكة، وعدد إصابات/إخفاقات الكاش.
  - **حظر تسجيل المحتوى الخاص**: لا يتم تسجيل محتوى الرسائل أو المفاتيح الخام إطلاقاً.
  - **نقاط الإدارة**:
    - `GET /api/telemetry`: إرجاع ملخص الاستهلاك وسجل الطلبات الأخيرة.
    - `POST /api/telemetry/reset`: مسح السجلات وتصفير العدادات فورياً.

### ن. إعادة التحميل الساخنة للإعدادات (`Hot Config Reload`)
- **نقطة النهاية**: `POST /api/config/reload` في `edge-gateway`:
  1. **التحقق قبل التبديل (`Validate-Before-Swap`)**:
     - يقرأ `gateway-config.json` ويتحقق من صياغة JSON وبنية `GatewayConfig` بالكامل قبل لمس أي حالة حية.
     - تحقق دلالي إضافي: منع معرفات المزودين المكررة أو الفارغة (`400`/`422` مع `config_duplicate_provider` / `config_invalid_json`).
     - عند فشل التحقق: يُرجع رسالة خطأ مفصلة وتُبقى الإعدادات النشطة سليمة 100% دون أي تغيير.
  2. **التبديل الحي الآمن (`Atomic Live Swap`)**:
     - استبدال التكوين تحت `RwLock` بحيث ترى الطلبات الجديدة التغييرات فوراً دون إيقاف الخادم أو فقدان الطلبات الجارية.
     - إعادة مزامنة الهياكل المرتبطة: قواطع الدائرة، تحديد المعدل، الكاش، ودورات المفاتيح (إضافة/تحديث/حذف مجموعات المفاتيح تلقائياً حسب قائمة المزودين الجديدة).
  3. **استجابة `200 OK`** تتضمن عدد المزودين والسلاسل المحمّلة وقائمة تحذيرات (مثل مزود بدون baseUrl أو مفتاح، أو سلسلة تشير لمزود مجهول).
- **تكامل الواجهة**: زر **«إعادة تحميل الإعدادات»** في شريط لوحة التحكم يستدعي المسار ويعرض إشعار نجاح بعدد المزودين/السلاسل والتحذيرات، أو رسالة خطأ واضحة، مع رسالة مهذبة `404` عند تشغيل بوابة Python.

### س. تتبع الكمون التناقصي والتوجيه حسب الأسرع (`EMA Latency Routing`)
- **وحدة القياس (`src/latency.rs`)**:
  - متتبع EMA آمن التزامن لكل مزود: `ema_latency_ms`, `samples`, `last_latency_ms`.
  - المعادلة القياسية: `ema = alpha * sample + (1 - alpha) * prev_ema` والعينة الأولى تزرع القيمة.
  - **نجاح فقط**: تُسجّل عينات الطلبات الناجحة فقط حتى لا يُفضّل مزود يفشل بسرعة؛ الفشل يُعالج بقواطع الدائرة.
  - إعدادات اختيارية `latency` في `gateway-config.json` (متوافقة عكسياً): `alpha` (افتراضي `0.3`) و`explorationMinSamples` (افتراضي `3`).
- **استراتيجيات السلاسل (`routing_strategy` / `strategy`)**:
  - `ordered` (افتراضي؛ يقبل `sequential` و`round_robin` للتوافق): الترتيب كما في الإعداد.
  - `fastest` / `latency`: ترتيب المرشحين المتاحين تصاعدياً حسب `ema_latency_ms`؛ المرشحون غير المقيسين (عينات أقل من الحد) يأخذون موقعاً استكشافياً عادلاً أولاً ثم يُرتبون بالكمون.
  - `priority`: الترتيب حسب خريطة `weights` (الأقل = أولى؛ افتراضي 100)، والتعادل يُفصل بالكمون ثم ترتيب السلسلة.
  - دعم `alpha` اختياري لكل سلسلة يتجاوز الإعداد العام.
  - قواطع الدائرة المفتوحة تُرحّل دائماً للذيل بغض النظر عن الاستراتيجية.
- **التشخيص**: `/api/telemetry` يتضمن `latencyTracking` (alpha، explorationMinSamples، ومقاييس EMA لكل مزود)، ويعرض في لوحة التحكم ضمن تبويب «إحصاءات الاستهلاك» وبجانب عناصر السلاسل.

### م. سكربتات التشغيل والمراقبة والإيقاف على Windows (`Windows Process Management`)
تم توفير منظومة سكربتات متكاملة لإدارة ومراقبة المنظومة على Windows دون ترك عمليات عالقة أو تعارضات على المنافذ (`8787` و `3000`):

1. **مدير العمليات المركزي (`scripts/windows/manage.ps1` و `manage.bat`)**:
   - يتحقق من توفر المنافذ قبل الإقلاع.
   - يدعم تشغيل محرك Rust (الأولوية لـ `target/release/edge-gateway.exe` ثم `target/debug` ثم `cargo run`) أو محرك Python (`ai-gateway.py`).
   - يدعم تشغيل Next.js في وضع الإنتاج (`npm run start` إذا كان `.next` مبنياً) أو وضع التطوير (`npm run dev`).
   - يحفظ معرّفات العمليات (`PIDs`) في `.run/` ويوجه السجلات إلى `logs/`.
   - **أوامر الإدارة المتاحة**:
     ```powershell
     .\scripts\windows\manage.ps1 start -Target all -GatewayEngine rust
     .\scripts\windows\manage.ps1 stop -Target all
     .\scripts\windows\manage.ps1 restart -Target all
     .\scripts\windows\manage.ps1 status
     .\scripts\windows\manage.ps1 watch -Target all
     ```

2. **سكربتات الدخول السريع في جذر المشروع (Batch Launchers)**:
   - `start-stack.bat`: تشغيل شامل للمحرك والواجهة مع فحص الجاهزية.
   - `stop-stack.bat`: إيقاف نظيف لجميع العمليات المحجوزة للمشروع وتحرير المنافذ.
   - `restart-stack.bat`: إعادة تشغيل نظيفة وتحديث الاستجابة.
   - `status-stack.bat`: فحص فوري لحالة المحرك والواجهة وصحة الـ HTTP.
   - `watch-stack.bat`: وضع الحارس (`Watchdog Supervisor`) يعيد تشغيل الخدمات تلقائياً عند السقوط المفاجئ مع حماية من الحلقات اللانهائية (`MaxRestarts: 5`).

3. **التشغيل التلقائي عند بدء التشغيل في Windows (Startup Task Scheduler)**:
   - لتسجيل البوابة للعمل تلقائياً في الخلفية عند تسجيل دخول المستخدم:
     ```powershell
     .\scripts\windows\manage.ps1 register-startup
     ```
   - لإلغاء المهمة في أي وقت:
     ```powershell
     .\scripts\windows\manage.ps1 unregister-startup
     ```

---

## 3. إرشادات التشغيل والتوافق

### تشغيل سكربت اختبارات التوافق (Python vs. Rust Parity):
```bash
# تشغيل المقارنة بين البوابتين (الافتراضي: Python على 8787، Rust على 8788)
python tests/parity_python_vs_rust.py

# مع حفظ تقرير JSON وتحديد العناوين يدوياً:
python tests/parity_python_vs_rust.py --py-url http://127.0.0.1:8787 --rust-url http://127.0.0.1:8788 --report parity-report.json

# فحص الـ Mock الداخلي فقط:
python tests/parity_python_vs_rust.py --mock-only
```

### تشغيل اختبارات التكامل (Integration Tests):
عند توفر الاتصال بـ `crates.io` أو توفر الـ cache:
```bash
cd edge-gateway
cargo test --test fallback_and_circuit_tests
```

### تشغيل واجهة Next.js:
انقر على `start-edge-stack.bat` أو نفذ:
```bash
cd edge-frontend
npm run dev
```

### تشغيل البوابة:
- **مع بوابة Python الحالية**:
  ```bash
  python ai-gateway.py
  ```
- **أو مع محرك Rust**:
  ```bash
  cd edge-gateway
  cargo run --release
  ```
كلا المحركين يتشاركان نفس ملف `gateway-config.json` ونفس المنفذ `8787` دون أي تعارض في الواجهة الأمامية.
