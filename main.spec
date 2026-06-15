# -*- mode: python ; coding: utf-8 -*-
# PyInstaller spec file for 宠物项圈自检软件

import os
import sys
from PyInstaller.utils.hooks import collect_all

block_cipher = None

# 收集 matplotlib 的所有数据文件、二进制和隐藏导入
mpl_datas, mpl_binaries, mpl_hiddenimports = collect_all('matplotlib')

# 项目根目录
PROJECT_DIR = os.path.abspath('.')

a = Analysis(
    ['main.py'],
    pathex=[PROJECT_DIR],
    binaries=[
        # DLL外置，不打包进exe
    ],
    datas=[
        # 图标打包进exe
        ('icon.ico', '.'),
        # 其余资源（CONFIG/, voice/, current/, mainwindow.ui）保持目录结构外置
    ] + mpl_datas,
    hiddenimports=[
        'PyQt5',
        'PyQt5.QtWidgets',
        'PyQt5.QtCore',
        'PyQt5.QtGui',
        'serial',
        'serial.tools',
        'serial.tools.list_ports',
        'requests',
        'pyloudnorm',
        'soundfile',
        'numpy',
        'scipy',
        'scipy.signal',
    ] + mpl_hiddenimports,
    hookspath=[],
    hooksconfig={},
    runtime_hooks=[],
    excludes=[
        'tkinter',
        'pandas',
        'IPython',
        'notebook',
        'pytest',
        'sphinx',
        'docutils',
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
    name='PetCollarSelfCheck',
    debug=False,
    bootloader_ignore_signals=False,
    strip=False,
    upx=True,
    console=False,  # 无控制台窗口（GUI程序）
    disable_windowed_traceback=False,
    argv_emulation=False,
    target_arch=None,
    codesign_identity=None,
    entitlements_file=None,
    icon='icon.ico',
)
