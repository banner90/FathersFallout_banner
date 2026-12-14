"""Compile and run a single in-memory fixture in a temporary directory inside the repository."""
import os
from pathlib import Path
import subprocess
import tempfile

root = Path(__file__).resolve().parents[1]


def run_check(cpp, prefix):
    if not __debug__:
        raise RuntimeError("Run without -O")
    if not prefix.replace("-", "").isalnum():
        raise ValueError("Invalid check prefix")
    if "VCToolsInstallDir" in os.environ:
        vc = Path(os.environ["VCToolsInstallDir"])
    else:
        vswhere = Path(os.environ["ProgramFiles(x86)"]) / "Microsoft Visual Studio/Installer/vswhere.exe"
        vs = subprocess.check_output([vswhere, "-latest", "-products", "*", "-requires",
            "Microsoft.VisualStudio.Component.VC.Tools.x86.x64", "-property", "installationPath"],
            cwd=root, text=True).strip()
        vc = max((Path(vs) / "VC/Tools/MSVC").glob("14.*"), key=lambda p: tuple(map(int, p.name.split("."))))
    sdk = Path(os.environ["ProgramFiles(x86)"]) / "Windows Kits/10"
    ver = max((p.name for p in (sdk / "Include").glob("10.*") if (sdk / "Lib" / p.name / "um/x64/kernel32.lib").is_file()),
              key=lambda v: tuple(map(int, v.split("."))))
    with tempfile.TemporaryDirectory(prefix=prefix, dir=root) as td:
        work = Path(td)
        assert work.parent == root and work.resolve() == work and not work.is_symlink()
        env = dict(os.environ, TEMP=td, TMP=td,
                   INCLUDE=";".join(map(str, [vc / "include", *(sdk / "Include" / ver / k for k in ["ucrt","um","shared"])])),
                   LIB=";".join(map(str, [vc / "lib/x64", *(sdk / "Lib" / ver / k / "x64" for k in ["ucrt","um"])])))
        (work / "test.cpp").write_text(cpp, encoding="utf-8")
        try:
            subprocess.run([vc / "bin/Hostx64/x64/cl.exe", "/nologo", "/std:c++20", "/EHsc", "/utf-8", "/MT",
                            "test.cpp", "/link", "/incremental:no"], cwd=work, env=env, check=True)
            subprocess.run([work / "test.exe"], cwd=work, env=env, check=True)
        finally:
            print("Rebuildable test bytes in", work, sum(p.stat().st_size for p in work.iterdir()))
