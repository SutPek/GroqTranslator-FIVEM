@echo off
rem Voice captions for FiveM: loopback audio -> Whisper -> Groq -> overlay.
rem Works from the source checkout and from dist\GroqTranslator.
setlocal
cd /d "%~dp0"
if exist "%~dp0GroqTranslator.exe" (
  "%~dp0GroqTranslator.exe" --config "%~dp0config.fivem.json" --voice %*
) else (
  python "%~dp0main.py" --config "%~dp0config.fivem.json" --voice %*
)
