@echo off
rem Launch the translator with the FiveM preset (chat/NUI tuning).
rem Works from the source checkout and from dist\GroqTranslator.
setlocal
cd /d "%~dp0"
if exist "%~dp0GroqTranslator.exe" (
  "%~dp0GroqTranslator.exe" --config "%~dp0config.fivem.json" %*
) else (
  python "%~dp0main.py" --config "%~dp0config.fivem.json" %*
)
