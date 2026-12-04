@echo off
cd /d "%~dp0"
set "PY=py"
where py >nul 2>&1 || set "PY=%LocalAppData%\Programs\Python\Python312\python.exe"
set "PYW=pyw"
where pyw >nul 2>&1 || set "PYW=%LocalAppData%\Programs\Python\Python312\pythonw.exe"
echo ==== burner check %date% %time% > burner_check.txt
echo -- python >> burner_check.txt
where py >> burner_check.txt 2>&1
"%PY%" --version >> burner_check.txt 2>&1
echo -- modules >> burner_check.txt
"%PY%" -c "import pydicom; print(\"pydicom\", pydicom.__version__)" >> burner_check.txt 2>&1
"%PY%" -c "import pynetdicom; print(\"pynetdicom\", pynetdicom.__version__)" >> burner_check.txt 2>&1
"%PY%" -c "import webview; print(\"pywebview ok\")" >> burner_check.txt 2>&1
"%PY%" -c "import win32com.client; print(\"pywin32 ok\")" >> burner_check.txt 2>&1
echo -- drives >> burner_check.txt
"%PY%" -m cdtool drives >> burner_check.txt 2>&1
echo -- end >> burner_check.txt
type burner_check.txt
echo.
echo Done. You can close this window.
pause
