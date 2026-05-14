# -*- mode: python ; coding: utf-8 -*-

block_cipher = None

a = Analysis(
    ['converter.py'],
    pathex=[],
    binaries=[],
    datas=[],
    hiddenimports=['pdf2docx','docx','fitz','reportlab','openpyxl','pptx','PIL','numpy','pdfplumber','fonttools','cv2','fire'],
    hookspath=[],
    hooksconfig={},
    runtime_hooks=[],
    excludes=['tensorflow','torch','pandas','scipy','matplotlib','sklearn','tkinter'],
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
    name='converter',
    debug=False,
    bootloader_ignore_signals=False,
    strip=False,
    upx=True,
    upx_exclude=[],
    runtime_tmpdir=None,
    console=True,
)
