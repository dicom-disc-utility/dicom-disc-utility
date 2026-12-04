@echo off
rem Double-click to install or update DICOM Disc Utility. No administrator rights needed.
set DDU_PAUSE=1
powershell -NoProfile -ExecutionPolicy Bypass -File "%~dp0install.ps1" %*
