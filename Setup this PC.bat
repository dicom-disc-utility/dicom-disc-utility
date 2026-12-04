@echo off
rem One-time set-up for a new Windows PC: Python 3.12, Git, the Python modules, then a burner check.
rem Uses winget (built into Windows 10/11). Run it twice if the first run installs Python.
cd /d "%~dp0"
echo ==== set-up %date% %time% > setup_log.txt
echo Setting up this PC for the disc utility. This can take several minutes...
where winget >> setup_log.txt 2>&1
echo -- installing Python 3.12 (if missing) >> setup_log.txt
winget install -e --id Python.Python.3.12 --scope user --accept-package-agreements --accept-source-agreements >> setup_log.txt 2>&1
echo -- installing Git (if missing; Windows may ask for permission) >> setup_log.txt
winget install -e --id Git.Git --accept-package-agreements --accept-source-agreements >> setup_log.txt 2>&1
set "PY=py"
where py >nul 2>&1 || set "PY=%LocalAppData%\Programs\Python\Python312\python.exe"
set "PYW=pyw"
where pyw >nul 2>&1 || set "PYW=%LocalAppData%\Programs\Python\Python312\pythonw.exe"
echo -- python >> setup_log.txt
"%PY%" --version >> setup_log.txt 2>&1
echo -- modules >> setup_log.txt
"%PY%" -m pip install -r requirements.txt >> setup_log.txt 2>&1
"%PY%" -c "import pydicom, pynetdicom, pycdlib, webview, win32com.client; print(\"all five modules ok\")" >> setup_log.txt 2>&1
echo -- burner (read only) >> setup_log.txt
"%PY%" -m cdtool drives >> setup_log.txt 2>&1
echo -- end >> setup_log.txt
type setup_log.txt
echo.
echo Done. If Python was installed just now and the lines after it show errors, run this file once more.
pause
