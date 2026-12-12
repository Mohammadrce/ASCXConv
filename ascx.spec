import os
from importlib.metadata import PackageNotFoundError, distribution
from pathlib import Path

from PyInstaller.building.api import EXE, PYZ
from PyInstaller.building.build_main import Analysis
from PyInstaller.utils.hooks import collect_data_files

licenses = []
for package in (
    "Pillow",
    "numpy",
    "platformdirs",
    "pyfiglet",
    "rich",
    "Pygments",
    "markdown-it-py",
    "mdurl",
    "pyinstaller",
):
    try:
        metadata = distribution(package)
    except PackageNotFoundError:
        continue
    for file in metadata.files or ():
        if ".dist-info" in str(file) and (
            "licenses" in file.parts
            or file.name.upper().startswith(("LICENSE", "COPYING"))
        ):
            target = Path("licenses", package, *file.parts[1:-1])
            licenses.append((str(metadata.locate_file(file)), str(target)))

fonts = (
    "banner",
    "big",
    "block",
    "bubble",
    "digital",
    "ivrit",
    "lean",
    "mini",
    "script",
    "shadow",
    "slant",
    "small",
    "smscript",
    "smshadow",
    "smslant",
    "standard",
    "term",
)

a = Analysis(
    ["src/ascxconv/__main__.py"],
    pathex=["src"],
    excludes=["numpy.f2py"],
    datas=collect_data_files(
        "pyfiglet", includes=[f"fonts/{name}.flf" for name in fonts]
    )
    + [
        ("LICENSE", "."),
        ("docs/licenses/CPython.txt", "licenses"),
        ("docs/licenses/FIGlet.txt", "licenses"),
    ]
    + licenses,
    binaries=[("src/ascxconv/startup/console.exe", "ascxconv/startup")]
    if os.name == "nt"
    else [],
)
pyz = PYZ(a.pure)
exe = EXE(
    pyz,
    a.scripts,
    a.binaries,
    a.datas,
    name="ascx",
    console=True,
    upx=False,
    icon="docs/icon.ico" if os.name == "nt" else None,
)
