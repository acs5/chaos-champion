@echo off
rem Builds dist\ChaosChampion.exe: the app compiled to native code with Nuitka
rem (no readable Python inside), packed into a single file.
rem Needs Visual Studio's C++ build tools.
cd /d "%~dp0"
rem Optional first argument: output folder (default: dist).
set "OUT=%~1"
if "%OUT%"=="" set "OUT=dist"
if not exist ".venv\Scripts\python.exe" (
    py -3 -m venv .venv || goto :error
)
".venv\Scripts\python.exe" -m pip install --disable-pip-version-check -q -r requirements.txt nuitka zstandard ordered-set || goto :error

".venv\Scripts\python.exe" -m nuitka app.py ^
    --onefile ^
    --onefile-tempdir-spec="{CACHE_DIR}/ChaosChampion/app-{VERSION}" ^
    --windows-console-mode=disable ^
    --python-flag=no_docstrings ^
    --enable-plugin=tk-inter ^
    --include-package=winrt ^
    --include-data-files=assets/icon.ico=assets/icon.ico ^
    --windows-icon-from-ico=assets/icon.ico ^
    --company-name="Alex Carlton" ^
    --product-name="Chaos Champion" ^
    --file-description="Chaos Champion - PoE2 craft stopper, made by Alex Carlton" ^
    --copyright="Made by Alex Carlton" ^
    --file-version=1.4.3.0 ^
    --product-version=1.4.3.0 ^
    --msvc=latest ^
    --assume-yes-for-downloads ^
    --remove-output ^
    --output-dir=%OUT% ^
    --output-filename=ChaosChampion.exe || goto :error

echo.
echo Built %OUT%\ChaosChampion.exe
exit /b 0

:error
echo Build failed.
exit /b 1
