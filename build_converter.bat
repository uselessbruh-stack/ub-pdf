@echo off
echo ============================================
echo  Building PDF Converter (Optimized Build)
echo ============================================
echo.

cd /d "%~dp0python_converter"

:: Clean old build artifacts to start fresh
echo [1/4] Cleaning old build artifacts...
if exist build rmdir /s /q build
if exist dist rmdir /s /q dist
if exist __pycache__ rmdir /s /q __pycache__
echo       Done.
echo.

:: Install only the required packages
echo [2/4] Installing required Python packages...
pip install -r requirements_lite.txt --quiet
pip install pyinstaller --quiet
echo       Done.
echo.

:: Build using the optimized spec file (excludes heavy unused libraries)
echo [3/4] Building converter executable...
echo       This uses the optimized .spec file to exclude unnecessary libraries.
echo       (tensorflow, torch, pandas, scipy, matplotlib, tkinter, etc.)
echo.
pyinstaller converter_lite.spec --distpath ../executables --clean --noconfirm
echo.

:: Verify
echo [4/4] Verifying build...
if exist "..\executables\converter64.exe" (
    echo.
    echo  SUCCESS! Converter built at: executables\converter64.exe
    for %%A in ("..\executables\converter64.exe") do echo  Size: %%~zA bytes
) else (
    echo.
    echo  ERROR: Build failed - converter64.exe not found!
    echo  Check the output above for errors.
)

echo.
echo ============================================
pause
