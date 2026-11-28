# PyInstaller recipe for the packaged app.  Build from the repository root:
#
#     pip install -r requirements.txt pyinstaller
#     pyinstaller packaging/vera.spec
#
# The result is dist/Vera/: Vera.exe (Vera on macOS/Linux) plus an _internal folder.
# It must be built on the system it's for: Windows for the .exe.
# .github/workflows/release.yml does that and attaches the zip to a GitHub release.
from pathlib import Path

from PyInstaller.utils.hooks import collect_all, copy_metadata

ROOT = Path(SPECPATH).parent
# Vera's own modules. app.py is run by Streamlit from its file, and the helpers are
# started as scripts, so each is shipped as a .py file as well as compiled in.
MODULES = ["app", "workspace", "lean", "stats", "gpu_queue", "setup_agents", "seed_demo", "launch"]

datas = [(str(ROOT / f"{m}.py"), ".") for m in MODULES]
datas += [(str(ROOT / "agent_rules.md"), "."), (str(ROOT / "skills"), "skills"),
          (str(ROOT / ".streamlit" / "config.toml"), ".streamlit")]
binaries, hiddenimports = [], list(MODULES)
for package in ("streamlit", "altair"):
    d, b, h = collect_all(package)
    datas, binaries, hiddenimports = datas + d, binaries + b, hiddenimports + h
datas += copy_metadata("streamlit")

a = Analysis(
    [str(ROOT / "packaging" / "vera_entry.py")],
    pathex=[str(ROOT)],
    datas=datas,
    binaries=binaries,
    hiddenimports=hiddenimports,
    excludes=["tkinter", "matplotlib", "IPython", "pytest", "torch"],
)
pyz = PYZ(a.pure)
exe = EXE(
    pyz,
    a.scripts,
    [("X utf8_mode=1", None, "OPTION")],  # UTF-8 everywhere, as on macOS/Linux
    exclude_binaries=True,
    name="Vera",
    console=True,  # the window shows that Vera is running; closing it stops Vera
    icon=str(ROOT / "packaging" / "vera.ico"),
)
coll = COLLECT(exe, a.binaries, a.datas, name="Vera")
