@echo off
rem Builds the program as one .exe in dist\<version>\<program name>.exe
rem   Build exe.bat            the brand in cdtool\brands\default.txt, or neutral
rem   Build exe.bat neutral    DICOM Disc Utility
rem   Build exe.bat <brand>    any brand pack in cdtool\brands\<brand>
cd /d "%~dp0"
set "PY=py"
where py >nul 2>&1 || set "PY=%LocalAppData%\Programs\Python\Python312\python.exe"
set "BRAND=%~1"
if "%BRAND%"=="" if exist cdtool\brands\default.txt set /p BRAND=<cdtool\brands\default.txt
if "%BRAND%"=="" set "BRAND=neutral"
if not exist "cdtool\brands\%BRAND%\brand.json" (
  echo There is no brand pack called %BRAND% in cdtool\brands.
  pause
  exit /b 1
)
for /f "usebackq delims=" %%P in (`"%PY%" tools\brand_info.py %BRAND% product`) do set "PRODUCT=%%P"
echo %BRAND%> cdtool\brands\active.txt
echo Building "%PRODUCT%.exe" (brand %BRAND%) - this takes a few minutes...
echo ==== build %date% %time% brand %BRAND% > build_log.txt
"%PY%" -m pip install --upgrade pyinstaller >> build_log.txt 2>&1
set "VER=unknown"
for /f "tokens=2 delims==" %%V in ('findstr /b __version__ cdtool\__init__.py') do set "VER=%%V"
set "VER=%VER:"=%"
set "VER=%VER: =%"
if not exist cdtool\keys\support_code.key echo NOTE: no support code key - this build cannot switch on direct retrieval. >> build_log.txt
if not exist cdtool\keys\support_key.pub echo NOTE: no support public key - this build cannot make support files. >> build_log.txt
echo Version %VER% - output goes to dist\%VER% >> build_log.txt
"%PY%" -m PyInstaller --noconfirm --clean --onefile --windowed --distpath "dist\%VER%" --name "%PRODUCT%" --icon "cdtool\brands\%BRAND%\app.ico" --add-data "cdtool\ui;cdtool\ui" --add-data "cdtool\disc_assets;cdtool\disc_assets" --add-data "cdtool\keys;cdtool\keys" --add-data "cdtool\brands\%BRAND%;cdtool\brands\%BRAND%" --add-data "cdtool\brands\neutral;cdtool\brands\neutral" --add-data "cdtool\brands\active.txt;cdtool\brands" --collect-submodules cryptography --collect-submodules pynetdicom --collect-submodules pydicom --collect-submodules webview --collect-submodules pylibjpeg --collect-all openjpeg --collect-all libjpeg --copy-metadata pylibjpeg --copy-metadata pylibjpeg-openjpeg --copy-metadata pylibjpeg-libjpeg --copy-metadata pydicom --hidden-import PIL.Image --hidden-import numpy --hidden-import win32com.client --hidden-import pythoncom --hidden-import pycdlib run_disc_utility.py >> build_log.txt 2>&1
echo -- PyInstaller exit code %errorlevel% >> build_log.txt
del cdtool\brands\active.txt >nul 2>&1
if exist "dist\%VER%\%PRODUCT%.exe" (
  echo BUILT OK >> build_log.txt
  dir "dist\%VER%\%PRODUCT%.exe" >> build_log.txt
  echo.
  echo Built: dist\%VER%\%PRODUCT%.exe
) else (
  echo BUILD FAILED >> build_log.txt
  echo.
  echo The build FAILED. The reason is in build_log.txt.
)
echo.
pause
