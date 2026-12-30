# -*- mode: python ; coding: utf-8 -*-
from PyInstaller.utils.hooks import collect_data_files, collect_dynamic_libs, collect_submodules

yt_dlp_hiddenimports = collect_submodules('yt_dlp')
yt_dlp_datas = collect_data_files('yt_dlp')
# Local AI subtitle translation (models are downloaded at runtime into AIModels/).
subtitle_datas = collect_data_files('opencc')
subtitle_binaries = collect_dynamic_libs('ctranslate2') + collect_dynamic_libs('sentencepiece')
subtitle_hiddenimports = ['ctranslate2', 'sentencepiece', 'opencc']

a = Analysis(
    ['japp.py'],
    pathex=[],
    binaries=subtitle_binaries,
    datas=[
        ('index.html', '.'),
        ('style.css', '.'),
        ('script.js', '.'),
        ('../THIRD_PARTY_NOTICES.md', '.'),
        ('vendor/hls.min.js', 'vendor'),
        ('vendor/plyr.polyfilled.min.js', 'vendor'),
        ('vendor/plyr.min.css', 'vendor'),
        ('vendor/plyr.svg', 'vendor'),
        *yt_dlp_datas,
        *subtitle_datas,
    ],
    hiddenimports=yt_dlp_hiddenimports + subtitle_hiddenimports,
    hookspath=[],
    hooksconfig={},
    runtime_hooks=[],
    excludes=['torch', 'transformers', 'tensorflow', 'scipy', 'pandas', 'matplotlib', 'sklearn', 'IPython', 'jupyter', 'notebook', 'PyQt5', 'PyQt6', 'PySide6', 'tkinter.test'],
    noarchive=False,
    optimize=0,
)
pyz = PYZ(a.pure)

exe = EXE(
    pyz,
    a.scripts,
    exclude_binaries=True,
    name='JApp',
    debug=False,
    bootloader_ignore_signals=False,
    strip=False,
    upx=True,
    console=False,
    disable_windowed_traceback=False,
    argv_emulation=False,
    target_arch=None,
    codesign_identity=None,
    entitlements_file=None,
)

coll = COLLECT(
    exe,
    a.binaries,
    a.zipfiles,
    a.datas,
    strip=False,
    upx=True,
    upx_exclude=[],
    name='JApp',
)

# Custom post-build step to copy Favorites.json next to JApp.exe (as required by get_data_path)
import shutil
import os
try:
    dest_fav = os.path.join('dist', 'JApp', 'Favorites.json')
    if os.path.exists(dest_fav):
        print(">>> spec post-build: Favorites.json already exists in dist/JApp/. Skipping copy to avoid overwriting user database.")
    else:
        # Search candidate source paths
        src_candidates = [
            'Favorites.json',
            os.path.join('dist', 'JApp', 'Favorites.json.tmp'),
            'Favorites.json.tmp',
            'Favorites.json.corrupted.bak'
        ]
        copied = False
        for src in src_candidates:
            if os.path.exists(src):
                os.makedirs(os.path.dirname(dest_fav), exist_ok=True)
                shutil.copy2(src, dest_fav)
                print(f">>> spec post-build: Copied {src} to {dest_fav} successfully!")
                copied = True
                break
        if not copied:
            print(">>> spec post-build WARNING: No source Favorites.json found to copy.")
except Exception as e:
    print(">>> spec post-build ERROR: Failed to copy Favorites.json:", e)
