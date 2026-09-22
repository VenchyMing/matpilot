from pathlib import Path

from PyInstaller.utils.hooks import collect_data_files, copy_metadata

root = Path(SPECPATH)
datas = [(str(root / 'matpilot' / 'static'), 'matpilot/static')]
datas += collect_data_files('pymatgen')
for package in ['fastmcp', 'pymatgen', 'ase', 'scipy', 'fastapi', 'uvicorn']:
    datas += copy_metadata(package, recursive=True)

analysis = Analysis(
    [str(root / 'launch.py')], pathex=[str(root)], datas=datas,
    hiddenimports=['uvicorn.logging', 'uvicorn.loops.auto',
                   'matplotlib.backends.backend_svg',
                   'ase.io.extxyz', 'ase.io.lammpsdata',
                   'uvicorn.protocols.http.auto', 'uvicorn.protocols.websockets.auto',
                   'uvicorn.lifespan.on'],
    excludes=['pytest', 'IPython', 'jupyter', 'tkinter'],
)
pyz = PYZ(analysis.pure)
exe = EXE(pyz, analysis.scripts, [], exclude_binaries=True,
          name='MatPilot', debug=False, bootloader_ignore_signals=False,
          strip=False, upx=False, console=True)
collection = COLLECT(exe, analysis.binaries, analysis.datas,
                     strip=False, upx=False, name='MatPilot')
