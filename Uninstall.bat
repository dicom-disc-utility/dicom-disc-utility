@echo off
rem Double-click to remove DICOM Disc Utility (your settings folder is kept).
set DDU_PAUSE=1
powershell -NoProfile -ExecutionPolicy Bypass -File "%~dp0install.ps1" -Uninstall
