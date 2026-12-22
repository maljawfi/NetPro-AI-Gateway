# 🤝 دليل المساهمة (Contributing)

نرحب بكل تحميل أو Fork أو تطوير لهذا المشروع. بإسهامك فإنك توافق على أن تُنشر
مساهمتك تحت ترخيص **MIT** الخاص بهذا المستودع.

## قبل البدء

1. اقرأ [README.md](README.md) و[RUNBOOK.md](RUNBOOK.md) و[ARCHITECTURE.md](ARCHITECTURE.md).
2. تأكد من عدم وجود ملفات بيانات محلية أو مفاتيح API في التغييرات التي ستُرسلها.
3. افتح Issue للنقاش قبل إضافة ميزة كبيرة أو تغيير معماري.

## بيئة التطوير

- Python 3.10+ (البوابة الكلاسيكية `ai-gateway.py`)
- Rust 1.75+ (محرك `edge-gateway`)
- Node.js 18+ و npm 9+ (واجهة `edge-frontend`)

```powershell
# 1) نسخ الإعداد المرجعي (بدون مفاتيح حقيقية)
copy gateway-config.example.json gateway-config.json

# 2) تجهيز الحزم
cd edge-gateway; cargo build
cd ..\edge-frontend; npm install
```

## معايير الكود

- اتبع أسلوب الملف الموجود وحافظ على التوافق العكسي مع `gateway-config.json`.
- لا تضف مفاتيح API أو أسراراً أو عناوين خاصة أو بيانات مستخدمين.
- أضف تعليقات/docstrings واضحة للميزات الجديدة (بالعربية أو الإنجليزية).
- أي تغيير في واجهات API يجب توثيقه في `README.md` و`ARCHITECTURE.md`.
- التزم بـ `SPDX-License-Identifier: MIT` في رأس الملفات المصدرية الجديدة.

## الاختبارات والتحقق

```powershell
# اختبارات Python
python -m unittest discover -s tests -p "test_*.py" -v

# اختبارات Rust
cd edge-gateway; cargo test

# فحص الواجهة
cd edge-frontend; npm run lint; npm run typecheck; npm run build

# فحص شامل موحد
.\verify-build.ps1
```

## الـ Pull Requests

- اجعل كل PR محصوراً في غرض واحد مع وصف واضح لما تغيّر وكيف تم التحقق منه.
- أرفق لقطات شاشة لتغييرات الواجهة إن أمكن.
- تأكد من نجاح الاختبارات والبناء قبل طلب المراجعة.
- لا ترفع ملفات `gateway-config.json` أو `gateway-users.json` أو السجلات أو `dist/`.

## الإبلاغ عن المشاكل

استخدم قالب Issue في المستودع (Bug report / Feature request) واذكر:
- نظام التشغيل وإصدار Python/Rust/Node.
- خطوات إعادة إنتاج المشكلة.
- السجلات ذات الصلة **بعد حذف أي مفاتيح أو بيانات خاصة**.
