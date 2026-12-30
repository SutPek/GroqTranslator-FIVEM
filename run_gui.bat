@echo off
rem Desktop control panel (OCR overlay + voice captions) for Groq Translator.
rem Works from the source checkout and from dist\GroqTranslator.
setlocal
cd /d "%~dp0"
if exist "%~dp0GroqTranslator.exe" (
  start "" "%~dp0GroqTranslator.exe" --gui %*
  exit /b 0
)
where pythonw >nul 2>nul
if not errorlevel 1 (
  start "" pythonw "%~dp0main.py" --gui %*
) else (
  python "%~dp0main.py" --gui %*
)
