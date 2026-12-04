@echo off
cd /d "%~dp0"
set "PY=py"
where py >nul 2>&1 || set "PY=%LocalAppData%\Programs\Python\Python312\python.exe"
set "PYW=pyw"
where pyw >nul 2>&1 || set "PYW=%LocalAppData%\Programs\Python\Python312\pythonw.exe"
start "" "%PYW%" -m cdtool.start
