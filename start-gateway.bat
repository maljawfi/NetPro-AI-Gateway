@echo off
REM تشغيل بوابة الذكاء الاصطناعي v2.1 على ويندوز
REM بنقرة مزدوجة على هذا الملف تبدأ البوابة (في نافذة طرفية) وتفتح واجهة الإدارة تلقائيًا.
REM للتشغيل الصامت في الخلفية بدون نافذة، استعمل start-gateway-silent.vbs
REM لتغيير المضيف/المنفذ: start-gateway.bat 0.0.0.0 9000

cd /d "%~dp0"

echo ============================================================
echo   AI Gateway v2.1 - بوابة موحدة لمزودي الذكاء الاصطناعي
echo ============================================================
echo.

REM محاولة العثور على python في المسار
where python >nul 2>nul
if %errorlevel%==0 (
    set PY=python
) else (
    where py >nul 2>nul
    if %errorlevel%==0 (
        set PY=py
    ) else (
        echo  خطأ: لم يُعثر على Python. ثبّت Python 3 من https://python.org
        pause
        exit /b 1
    )
)

REM دعم وسائط المضيف/المنفذ (افتراضي 127.0.0.1:8787)
set GW_HOST=127.0.0.1
set GW_PORT=8787
if not "%~1"=="" set GW_HOST=%~1
if not "%~2"=="" set GW_PORT=%~2

echo  يتم تشغيل البوابة على http://%GW_HOST%:%GW_PORT%
echo  واجهة الإدارة: http://%GW_HOST%:%GW_PORT%/
echo  نقطة OpenAI:  http://%GW_HOST%:%GW_PORT%/v1
echo  المفتاح المحلي: anykey (أو مفتاح مُهيّأ من تبويب الأمان)
echo.
echo  الميزات: مزودون متعددون، سلاسل احتياط، استهلاك، سجلات، موازنة أحمال،
echo            قواطع دوائر، playground، ذاكرة مؤقتة، وأمان كامل (IP/rate/crawlers).
echo.
echo  اضغط Ctrl+C لإيقاف البوابة.
echo.

REM فتح المتصفح بعد ثانيتين
start "" timeout /t 2 /nobreak >nul ^& start "" http://%GW_HOST%:%GW_PORT%/

%PY% ai-gateway.py --host %GW_HOST% --port %GW_PORT%

pause
