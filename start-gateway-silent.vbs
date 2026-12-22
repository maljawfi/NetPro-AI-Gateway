' ============================================================
'  AI Gateway — تشغيل صامت في الخلفية (بدون نافذة طرفية)
'  انقر نقرًا مزدوجًا على هذا الملف لتشغيل البوابة صامتة.
'  لإيقافها: افتح مدير المهام وأنهِ python.exe،
'  أو شغّل stop-gateway.bat
'  لتغيير المضيف/المنفذ: مرّرها كوسائط: wscript start-gateway-silent.vbs 0.0.0.0 9000
' ============================================================
Set WshShell = CreateObject("WScript.Shell")
Set fso = CreateObject("Scripting.FileSystemObject")
strDir = fso.GetParentFolderName(WScript.ScriptFullName)

' وسائط اختيارية للمضيف/المنفذ (افتراضي 127.0.0.1:8787)
gwHost = "127.0.0.1"
gwPort = "8787"
If WScript.Arguments.Count >= 1 Then gwHost = WScript.Arguments(0)
If WScript.Arguments.Count >= 2 Then gwPort = WScript.Arguments(1)

' ابحث عن python في المسار
On Error Resume Next
pythonPath = WshShell.RegRead("HKLM\SOFTWARE\Python\PythonCore\InstallPath\")
If Err.Number <> 0 Or pythonPath = "" Then
    ' جرّب مسار المستخدم
    pythonPath = WshShell.RegRead("HKCU\SOFTWARE\Python\PythonCore\InstallPath\")
    Err.Clear
End If
On Error GoTo 0

Dim cmd
If pythonPath <> "" And Right(pythonPath, 1) <> "\" Then
    pythonPath = pythonPath & "\"
End If

If pythonPath <> "" Then
    cmd = Chr(34) & pythonPath & "python.exe" & Chr(34) & " " & Chr(34) & strDir & "\ai-gateway.py" & Chr(34) & " --host " & gwHost & " --port " & gwPort
Else
    cmd = "python " & Chr(34) & strDir & "\ai-gateway.py" & Chr(34) & " --host " & gwHost & " --port " & gwPort
End If

' شغّل صامتًا (نمط 0 = مخفي) وانتظر حتى يبدأ
WshShell.Run cmd, 0, False

' انتظر قليلًا ثم افتح المتصفح
WScript.Sleep 2000
WshShell.Run "http://" & gwHost & ":" & gwPort & "/"

' رسالة تأكيد
MsgBox "تم تشغيل AI Gateway في الخلفية." & vbCrLf & vbCrLf & _
       "واجهة الإدارة: http://" & gwHost & ":" & gwPort & "/" & vbCrLf & _
       "نقطة OpenAI:   http://" & gwHost & ":" & gwPort & "/v1" & vbCrLf & _
       "المفتاح: anykey (أو مفتاح مُهيّأ من تبويب الأمان)" & vbCrLf & vbCrLf & _
       "لإيقافها: شغّل stop-gateway.bat", _
       vbInformation, "AI Gateway v2.1"
