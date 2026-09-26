import sys
from pathlib import Path

from PyInstaller.utils.hooks import collect_data_files, copy_metadata

root = Path(SPECPATH)
datas = [(str(root / 'matpilot' / 'static'), 'matpilot/static')]
datas += collect_data_files('pymatgen')
datas += collect_data_files('webview')
for package in ['fastmcp', 'pymatgen', 'ase', 'scipy', 'fastapi', 'uvicorn', 'pywebview']:
    datas += copy_metadata(package, recursive=True)

excluded = ['pytest', 'IPython', 'jupyter', 'tkinter', 'cefpython3']
if sys.platform == 'win32':
    excluded += ['PyQt5', 'PyQt6', 'PySide2', 'PySide6', 'gi', 'qtpy']
elif sys.platform == 'darwin':
    excluded += ['PyQt5', 'PyQt6', 'PySide2', 'PySide6', 'gi', 'qtpy']
else:
    excluded += ['PyQt5', 'PySide2', 'PySide6', 'gi']

analysis = Analysis(
    [str(root / 'desktop_entry.py')], pathex=[str(root)], datas=datas,
    hiddenimports=['uvicorn.logging', 'uvicorn.loops.auto',
                   'matplotlib.backends.backend_svg',
                   'ase.io.extxyz', 'ase.io.lammpsdata', 'ase.io.espresso',
                   'uvicorn.protocols.http.auto', 'uvicorn.protocols.websockets.auto',
                   'uvicorn.lifespan.on'],
    excludes=excluded,
)
pyz = PYZ(analysis.pure)
gui = EXE(pyz, analysis.scripts, [], exclude_binaries=True,
          name='MatPilotDesktop', debug=False, bootloader_ignore_signals=False,
          strip=False, upx=False, console=False)
cli = EXE(pyz, analysis.scripts, [], exclude_binaries=True,
          name='MatPilot', debug=False, bootloader_ignore_signals=False,
          strip=False, upx=False, console=True)
collection = COLLECT(gui, cli, analysis.binaries, analysis.datas,
                     strip=False, upx=False, name='MatPilotDesktop')
if sys.platform == 'darwin':
    app = BUNDLE(collection, name='MatPilot.app',
                 bundle_identifier='org.matpilot.desktop',
                 info_plist={'CFBundleShortVersionString': '1.3.0',
                             'NSHighResolutionCapable': True})
