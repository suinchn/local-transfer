# build.spec —— PyInstaller 打包配置（正式版）
# 用法：pyinstaller build.spec
# 输出：dist\文本文件传输工具.exe（目标机无需预装 Python）
# 正式版：console=False（无黑窗口），启动后弹出 tkinter 状态窗显示地址/退出。
# 调试时把 console 改回 True 即可看日志。
import os

block_cipher = None

a = Analysis(
    ["main.py"],
    pathex=[os.getcwd()],
    binaries=[],
    datas=[
        ("socketio.min.js", "."),
    ],
    hiddenimports=[
        "engineio",
        "engineio.async_drivers",
        "engineio.async_drivers.threading",
        "flask_socketio",
        "flask",
        "socketio",
        "socketio.async_client",
        "simple_websocket",
        "qrcode",
        "qrcode.image.svg",
        "tkinter",
    ],
    hookspath=[],
    hooksconfig={},
    runtime_hooks=[],
    excludes=[],
    win_no_prefer_redirects=False,
    win_private_assemblies=False,
    cipher=block_cipher,
)
pyz = PYZ(a.pure, a.zipped_data, cipher=block_cipher)

exe = EXE(
    pyz,
    a.scripts,
    a.binaries,
    a.zipfiles,
    a.datas,
    [],
    name="local",
    debug=False,
    bootloader_ignore_signals=False,
    strip=False,
    upx=True,
    upx_exclude=[],
    runtime_tmpdir=".",  # 解压到 EXE 同目录，不依赖 %TEMP%（受控/精简环境更稳）
    console=False,  # 正式版：无黑窗口，状态信息走 tkinter 窗口
    disable_windowed_traceback=False,
    argv_emulation=False,
    target_arch=None,
    codesign_identity=None,
    entitlements_file=None,
)
