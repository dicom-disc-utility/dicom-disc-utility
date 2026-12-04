@echo off
cd /d "%~dp0"
set "PY=py"
where py >nul 2>&1 || set "PY=%LocalAppData%\Programs\Python\Python312\python.exe"
set "PYW=pyw"
where pyw >nul 2>&1 || set "PYW=%LocalAppData%\Programs\Python\Python312\pythonw.exe"
echo ==== start (show errors) %date% %time% > start_log.txt
echo -- modules >> start_log.txt
"%PY%" -c "import pydicom; print(\"pydicom\", pydicom.__version__)" >> start_log.txt 2>&1
"%PY%" -c "import pynetdicom; print(\"pynetdicom\", pynetdicom.__version__)" >> start_log.txt 2>&1
"%PY%" -c "import pycdlib; print(\"pycdlib ok\")" >> start_log.txt 2>&1
"%PY%" -c "import webview; print(\"pywebview ok\")" >> start_log.txt 2>&1
"%PY%" -c "import win32com.client; print(\"pywin32 ok\")" >> start_log.txt 2>&1
echo -- starting the program (close its window to finish) >> start_log.txt
type start_log.txt
echo.
echo If a program window opens, use it, then close it to come back here.
"%PY%" -m cdtool.start >> start_log.txt 2>&1
echo -- program ended, exit code %errorlevel% >> start_log.txt
echo.
type start_log.txt
echo.
echo Done. You can close this window.
pause
