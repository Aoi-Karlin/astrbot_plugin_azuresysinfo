"""打包插件 zip（只带运行需要的文件）。"""

import zipfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
OUT = ROOT / "dist"
OUT.mkdir(exist_ok=True)
TARGET = OUT / "astrbot_plugin_azuresysinfo.zip"

FILES = [
    "main.py",
    "metadata.yaml",
    "_conf_schema.json",
    "requirements.txt",
    "README.md",
]
GLOBS = ["core/*.py", "docs/*.png", "docs/*.jpg", "templates/*.html", "assets/*.jpg", "assets/*.png"]

with zipfile.ZipFile(TARGET, "w", zipfile.ZIP_DEFLATED) as zf:
    for name in FILES:
        path = ROOT / name
        if path.is_file():
            zf.write(path, f"astrbot_plugin_azuresysinfo/{name}")
        else:
            print(f"missing: {name}")
    for pattern in GLOBS:
        for path in sorted(ROOT.glob(pattern)):
            if "__pycache__" in path.parts:
                continue
            zf.write(path, f"astrbot_plugin_azuresysinfo/{path.relative_to(ROOT).as_posix()}")

print(f"{TARGET} ({TARGET.stat().st_size / 1024:.1f} KB)")
with zipfile.ZipFile(TARGET) as zf:
    for info in zf.infolist():
        print(f"  {info.file_size:>8}  {info.filename}")

