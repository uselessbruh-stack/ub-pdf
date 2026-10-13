# -*- mode: python ; coding: utf-8 -*-
# Optimized spec for converter_lite.py — excludes all heavy/unnecessary libraries
# to produce a smaller, faster-building executable.

block_cipher = None

a = Analysis(
    ['converter_lite.py'],
    pathex=[],
    binaries=[],
    datas=[],
    hiddenimports=[
        # Only the libraries actually imported by converter_lite.py
        'pdf2docx',
        'docx',
        'docx.oxml.ns',
        'docx.enum.text',
        'fitz',
        'reportlab',
        'reportlab.platypus',
        'reportlab.lib',
        'reportlab.lib.pagesizes',
        'reportlab.lib.styles',
        'reportlab.lib.units',
        'reportlab.lib.colors',
        'reportlab.lib.enums',
        'openpyxl',
        'openpyxl.styles',
        'pptx',
        'pptx.util',
        'pptx.enum.shapes',
        'pptx.dml.color',
        'pptx.enum.text',
    ],
    hookspath=[],
    hooksconfig={},
    runtime_hooks=[],
    excludes=[
        # ---- Heavy ML / scientific libraries (NOT needed) ----
        'tensorflow', 'torch', 'torchvision', 'torchaudio',
        'pandas', 'scipy', 'matplotlib', 'sklearn', 'scikit-learn',
        'numpy.testing', 'numpy.distutils',
        'cv2', 'opencv-python',
        'PIL.ImageTk',
        'fire',

        # ---- GUI frameworks (NOT needed — this is a CLI tool) ----
        'tkinter', '_tkinter', 'Tkinter',
        'PyQt5', 'PyQt6', 'PySide2', 'PySide6',
        'wx', 'pyglet', 'pygame',

        # ---- Testing / dev tools ----
        'pytest', 'unittest', 'test', '_pytest',
        'setuptools', 'distutils', 'pip', 'pkg_resources',
        'IPython', 'ipykernel', 'jupyter', 'notebook',

        # ---- Network / web frameworks (NOT needed) ----
        'flask', 'django', 'fastapi', 'uvicorn', 'starlette',
        'requests', 'urllib3', 'httpx', 'aiohttp',
        'socket', 'http.server',

        # ---- Database (NOT needed) ----
        'sqlite3', 'sqlalchemy',

        # ---- Other heavy unused modules ----
        'multiprocessing.popen_spawn_win32',
        'multiprocessing.popen_forkserver',
        'multiprocessing.popen_fork',
        'asyncio',
        'concurrent',
        'curses',
        'lib2to3',
        'pydoc',
        'doctest',
        'pdb',
        'profile',
        'cProfile',
        'trace',
        'ensurepip',
        'venv',
        'turtledemo',
        'turtle',
        'idlelib',

        # ---- pdfplumber no longer used (replaced by PyMuPDF) ----
        'pdfplumber',
        'pdfminer',
        'pdfminer.six',
    ],
    win_no_prefer_redirects=False,
    win_private_assemblies=False,
    cipher=block_cipher,
    noarchive=False,
)

pyz = PYZ(a.pure, a.zipped_data, cipher=block_cipher)

exe = EXE(
    pyz,
    a.scripts,
    a.binaries,
    a.zipfiles,
    a.datas,
    [],
    name='converter64',
    debug=False,
    bootloader_ignore_signals=False,
    strip=True,
    upx=True,
    upx_exclude=[],
    runtime_tmpdir=None,
    console=True,
    icon=None,
)
