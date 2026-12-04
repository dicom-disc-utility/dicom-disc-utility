@echo off
cd /d "%~dp0"
set "PY=py"
where py >nul 2>&1 || set "PY=%LocalAppData%\Programs\Python\Python312\python.exe"
set "PYW=pyw"
where pyw >nul 2>&1 || set "PYW=%LocalAppData%\Programs\Python\Python312\pythonw.exe"
powershell -NoProfile -ExecutionPolicy Bypass -File "tests\burner_diag.ps1" > burner_diag.txt 2>&1
echo -- same check through the program >> burner_diag.txt
"%PY%" -m cdtool drives >> burner_diag.txt 2>&1
type burner_diag.txt
echo.
echo Done. You can close this window.
pause
