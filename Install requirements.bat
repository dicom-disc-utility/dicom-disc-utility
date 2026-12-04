@echo off
cd /d "%~dp0"
set "PY=py"
where py >nul 2>&1 || set "PY=%LocalAppData%\Programs\Python\Python312\python.exe"
set "PYW=pyw"
where pyw >nul 2>&1 || set "PYW=%LocalAppData%\Programs\Python\Python312\pythonw.exe"
echo Installing the Python modules the Disc Utility needs (from pypi.org)...
"%PY%" -m pip install -r requirements.txt
echo.
"%PY%" -c "import pydicom, pynetdicom, webview, win32com.client; print(\"All four modules are installed.\")"
pause
