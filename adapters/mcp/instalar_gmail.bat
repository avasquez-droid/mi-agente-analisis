@echo off
chcp 65001 >nul
cd /d "%~dp0..\.."
set "TOKEN=%USERPROFILE%\Documents\census-credenciales\gmail_token.json"
if not exist "%TOKEN%" set "TOKEN=%USERPROFILE%\OneDrive\Documentos\census-credenciales\gmail_token.json"
where python >nul 2>nul
if %errorlevel%==0 (
  python adapters\mcp\instalar_claude_desktop.py --gmail --token "%TOKEN%"
) else (
  py -3 adapters\mcp\instalar_claude_desktop.py --gmail --token "%TOKEN%"
)
if errorlevel 9009 (
  echo No se encontro Python. Instalelo desde python.org y vuelva a intentar.
  pause
)
