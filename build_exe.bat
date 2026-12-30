@echo off
setlocal
cd /d "%~dp0"
python -m pip install --disable-pip-version-check -q pyinstaller
python -m PyInstaller --noconfirm --clean GroqTranslator.spec
if errorlevel 1 exit /b 1
echo.
echo Built: dist\GroqTranslator\GroqTranslator.exe
