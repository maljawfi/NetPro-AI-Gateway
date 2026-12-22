# 🚀 دليل الإصدار والنشر (Releasing)

يشرح هذا الدليل كيف تجهّز نسخة إنتاج نظيفة وترفعها كإصدار (Release) على GitHub.

## 1. التحقق قبل الإصدار

```powershell
# فحص شامل (Python + Rust + Next.js)
.\verify-build.ps1

# اختبارات Python
python -m unittest discover -s tests -p "test_*.py" -v

# اختبارات Rust
cd edge-gateway; cargo test --locked; cd ..

# فحص وبناء الواجهة
cd edge-frontend; npm ci; npm run lint; npm run typecheck; npm run build; cd ..
```

## 2. التأكد من نظافة المستودع من الأسرار

```powershell
git status --short
git ls-files | Select-String -Pattern "gateway-config.json|gateway-users|gateway-usage|gateway-requests"
```

يجب ألا يظهر أي ملف بيانات تشغيل أو مفاتيح حقيقية. جميعها مستبعدة في `.gitignore`.

## 3. بناء حزمة الإنتاج

```powershell
.\scripts\build-release.ps1 -Version 3.0.0
```

يُنتج:
- `dist/NetPro-AI-Gateway-3.0.0-win64.zip`
- يحتوي على: بوابة Python، محرك Rust (release)، واجهة Next.js مبنية، سكربتات التشغيل،
  الوثائق والترخيص، و`SHA256SUMS.txt` للتحقق من السلامة.

## 4. رفع الكود إلى GitHub (أول مرة)

```powershell
git init                       # إن لم يكن مستودعاً بعد
git add .
git commit -m "chore: prepare open-source release v3.0.0"
git branch -M main
git remote add origin https://github.com/<USER>/<REPO>.git
git push -u origin main
```

## 5. إنشاء إصدار (Release) على GitHub

### الطريقة الآلية (موصى بها)

```powershell
git tag -a v3.0.0 -m "NetPro AI Gateway v3.0.0"
git push origin v3.0.0
```

عند رفع الوسم `v*` يشغّل GitHub Actions سير العمل `.github/workflows/release.yml`
الذي يبني الحزمة ويرفع ملف `dist/*.zip` كأصول للإصدار تلقائياً.

### الطريقة اليدوية

1. افتح المستودع → **Releases** → **Draft a new release**.
2. اختر الوسم `v3.0.0` (أو أنشئه).
3. أرفق الملف `dist/NetPro-AI-Gateway-3.0.0-win64.zip`.
4. انسخ ملاحظات الإصدار من `CHANGELOG.md`.
5. اضغط **Publish release**.

## 6. تحقق المستخدم من السلامة

```powershell
Get-FileHash .\NetPro-AI-Gateway-3.0.0-win64.zip -Algorithm SHA256
Expand-Archive .\NetPro-AI-Gateway-3.0.0-win64.zip -DestinationPath .
# قارن البصمات داخل SHA256SUMS.txt
```

## 7. بعد الإصدار

- حدّث `CHANGELOG.md` وأضف قسم الإصدار الجديد.
- أضف ملاحظة الإسناد: المشروع مبني على **NetPro AI Gateway** (رخصة MIT).
- راجع `NOTICE` عند إضافة أي مكوّن خارجي جديد.
