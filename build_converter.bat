@echo off
echo Building PDF Converter Executable...
echo.

cd python_converter

echo Installing required Python packages...
pip install -r requirements_lite.txt
pip install pyinstaller

echo.
echo Building converter for 64-bit systems...
pyinstaller converter_lite.py --name converter64 --distpath ../executables --onefile --clean

echo.
echo Build complete! Converter executable created at: executables\converter64.exe
echo.
pause
