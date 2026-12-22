# NetPro AI Gateway — إعداد الإصدار

هذا الملف يشرح كيفية إنتاج حزمة إصدار جاهزة للرفع إلى GitHub Releases.

## المتطلبات

- Python 3.10+
- Rust (stable) + Cargo
- Node.js 18+ و npm

## بناء نسخة الإنتاج يدوياً

```powershell
# 1) نسخ الإعداد المرجعي (لا تضع مفاتيح حقيقية في المستودع)
copy gateway-config.example.json gateway-config.json

# 2) بناء محرك Rust
cd edge-gateway
cargo build --release --locked
cd ..

# 3) بناء واجهة Next.js (وضع المتصفح)
cd edge-frontend
npm ci
npm run build
cd ..

# 4) (اختياري) بناء واجهة سطح المكتب كملفات ثابتة
cd edge-frontend
$env:NETPRO_DESKTOP = "1"
npm run build
Remove-Item Env:NETPRO_DESKTOP
cd ..

# 5) تجميع حزمة الإصدار في dist/
.\scripts\build-release.ps1 -SkipBuild
```

## ما تحتويه الحزمة (`dist/NetPro-AI-Gateway-<version>-win64.zip`)

- `NetPro-AI-Gateway/`
  - `ai-gateway.py` — بوابة Python (توافق عكسي + لوحة مدمجة).
  - `edge-gateway/edge-gateway.exe` — محرك Rust (نسخة release).
  - `edge-frontend/` — واجهة Next.js مبنية + ملفات `package.json` للتشغيل.
  - `scripts/windows/manage.ps1` وملفات `.bat` للتشغيل والإيقاف.
  - `gateway-config.example.json` (بدون مفاتيح حقيقية).
  - `README.md`, `RUNBOOK.md`, `ARCHITECTURE.md`, `LICENSE`, `NOTICE`, `CHANGELOG.md`.
- `SHA256SUMS.txt` — بصمات الملفات للتحقق من السلامة.

## الرفع إلى GitHub Releases

1. تأكد من أن المستودع نظيف وأن `dist/` مستبعد من Git (هو مستبعد عبر `.gitignore`).
2. أنشئ وسم الإصدار:
   ```powershell
   git tag -a v3.0.0 -m "NetPro AI Gateway v3.0.0"
   git push origin master --tags
   ```
3. سير عمل `.github/workflows/release.yml` يعمل تلقائياً على وسم `v*` ويبني ويرفع ملفات
   `dist/*.zip` كأصول إصدار (Release assets).
4. أو ارفع الحزمة يدوياً من واجهة GitHub: Releases → Draft a new release → أرفق ملف الـ zip.

## ملاحظات

- لا تُدرج ملفات `gateway-config.json` أو `gateway-users.json` أو السجلات في الحزمة.
- راجع [RELEASING.md](docs/RELEASING.md) لخطوات الإصدار التفصيلية.
