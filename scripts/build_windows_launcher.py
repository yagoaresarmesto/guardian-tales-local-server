# SPDX-License-Identifier: Apache-2.0
"""Package a Windows x64 CPython installation, runtime extras and the local CLI."""

import argparse
import os
import shutil
import subprocess
import sys
import zipfile
from importlib.metadata import distribution
from pathlib import Path

from packaging.requirements import Requirement
from packaging.version import Version

ROOT = Path(__file__).resolve().parents[1]
EXTRAS = ("Pillow", "UnityPy", "xxhash", "lz4", "cryptography", "certifi")
VC_RUNTIME = ("msvcp140.dll", "vcruntime140.dll", "vcruntime140_1.dll")


def find_vc_crt():
    """Find the x64 redistributable CRT from the installed Visual Studio toolset."""
    installer = Path(os.environ["ProgramFiles(x86)"]) / "Microsoft Visual Studio/Installer"
    vswhere = installer / "vswhere.exe"
    if vswhere.is_file():
        matches = subprocess.check_output(
            [
                vswhere,
                "-latest",
                "-products",
                "*",
                "-requires",
                "Microsoft.VisualStudio.Component.VC.Tools.x86.x64",
                "-find",
                r"VC\Redist\MSVC\14.*\x64\Microsoft.VC*.CRT\msvcp140.dll",
                "-utf8",
            ],
            encoding="utf-8-sig",
        ).splitlines()
        if matches:
            return max(
                (Path(match).parent for match in matches),
                key=lambda path: Version(path.parents[1].name),
            )
    raise ValueError("Install Visual Studio C++ x64 build tools or specify --vc-crt-dir.")


def bundle_modules(target):
    pending = list(EXTRAS)
    seen = set()
    while pending:
        dist = distribution(pending.pop())
        name = dist.metadata["Name"].lower()
        if name in seen:
            continue
        seen.add(name)
        base = Path(dist.locate_file("")).resolve()
        for member in dist.files or []:
            src = Path(dist.locate_file(member)).resolve()
            if src.is_relative_to(base) and src.is_file() and src.suffix != ".pyc":
                dest = target / src.relative_to(base)
                dest.parent.mkdir(parents=True, exist_ok=True)
                shutil.copyfile(src, dest)
        for text in dist.requires or ():
            req = Requirement(text)
            if req.marker is None or req.marker.evaluate({"extra": ""}):
                pending.append(req.name)


def build(output, git_prefix, build_number=0, release_version=None, vc_crt_dir=None):
    if output.exists():
        raise ValueError(
            "Choose a new output directory; an existing preview may contain player data."
        )
    if sys.platform != "win32" or sys.maxsize < 2**32:
        raise ValueError("Build with Windows x64 CPython.")
    crt = vc_crt_dir or find_vc_crt()
    for name in VC_RUNTIME:
        if not (crt / name).is_file():
            raise ValueError(f"Missing x64 Visual C++ redistributable file: {crt / name}")
    output.mkdir(parents=True)
    rt = output / "Application"
    rt.mkdir()
    (rt / "launcher-build.txt").write_text(str(build_number), encoding="ascii")
    if release_version:
        (rt / "launcher-version.txt").write_text(release_version, encoding="ascii")
    base = Path(sys.base_prefix)
    for name in ("python.exe", "pythonw.exe", "LICENSE.txt"):
        shutil.copy2(base / name, rt / name)
    for src in base.glob("python*.dll"):
        shutil.copy2(src, rt)
    for name in VC_RUNTIME:
        shutil.copy2(crt / name, rt / name)
    ignore = shutil.ignore_patterns(
        "__pycache__", "*.pyc", "*.pdb", "test", "tests", "site-packages", "idlelib", "ensurepip"
    )
    for folder in ("DLLs", "Lib", "tcl"):
        shutil.copytree(base / folder, rt / folder, ignore=ignore)
    site = rt / "Lib/site-packages"
    bundle_modules(site)
    shutil.copytree(
        ROOT / "guardian_tales",
        site / "guardian_tales",
        ignore=shutil.ignore_patterns("__pycache__", "*.pyc"),
    )
    (rt / f"python{sys.version_info.major}{sys.version_info.minor}._pth").write_text(
        ".\nDLLs\nLib\nLib/site-packages\n", encoding="ascii"
    )
    ssl_dir = rt / "openssl"
    ssl_dir.mkdir()
    for name in ("openssl.exe", "libcrypto-3-x64.dll", "libssl-3-x64.dll"):
        shutil.copy2(git_prefix / "bin" / name, ssl_dir)
    for name in (
        "zlib1.dll",
        "libwinpthread-1.dll",
        "libzstd.dll",
        "libbrotlicommon.dll",
        "libbrotlidec.dll",
        "libbrotlienc.dll",
    ):
        dependency = git_prefix / "bin" / name
        if dependency.is_file():
            shutil.copy2(dependency, ssl_dir)
    shutil.copy2(git_prefix / "etc/ssl/openssl.cnf", ssl_dir)
    for pkg in ("openssl", "zlib", "zstd", "brotli", "winpthreads"):
        licenses = git_prefix / "share/licenses" / pkg
        if licenses.is_dir():
            shutil.copytree(licenses, ssl_dir / ("licenses-" + pkg))
    subprocess.run(
        [ssl_dir / "openssl.exe", "version"],
        cwd=ssl_dir,
        check=True,
        timeout=15,
        env=dict(
            os.environ,
            PATH=os.environ["SystemRoot"] + "/System32",
            OPENSSL_CONF=str(ssl_dir / "openssl.cnf"),
        ),
    )
    for name in ("LICENSE", "NOTICE"):
        shutil.copy2(ROOT / name, output)
    compiler = Path(os.environ["WINDIR"]) / "Microsoft.NET/Framework64/v4.0.30319/csc.exe"
    subprocess.run(
        [
            compiler,
            "/nologo",
            "/target:winexe",
            "/win32icon:" + str(ROOT / "guardian_tales/launcher/launcher.ico"),
            "/reference:System.Windows.Forms.dll",
            "/out:" + str(output / "Launcher.exe"),
            ROOT / "scripts/WindowsLauncher.cs",
        ],
        check=True,
    )
    archive = output.with_name(output.name + ".zip")
    with zipfile.ZipFile(archive, "x", compression=zipfile.ZIP_DEFLATED, compresslevel=5) as z:
        for file in sorted(rt.rglob("*")):
            if file.is_file():
                z.write(file, file.relative_to(output))
        for filename in ("Launcher.exe", "LICENSE", "NOTICE"):
            z.write(output / filename, filename)
    return archive


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("output", type=Path)
    parser.add_argument("--build-number", type=int, default=0, help="Internal update sequence")
    parser.add_argument("--release-version", help="Public release version, for example 1.0")
    parser.add_argument(
        "--git-prefix", type=Path, help="Override the Git for Windows architecture prefix"
    )
    parser.add_argument(
        "--vc-crt-dir", type=Path, help="Path to the x64 Microsoft.VC*.CRT redist directory"
    )
    args = parser.parse_args()
    prefix = (
        args.git_prefix
        or Path(subprocess.check_output(["git", "--exec-path"], text=True).strip()).parents[1]
    )
    print(
        build(
            args.output.resolve(), prefix, args.build_number, args.release_version, args.vc_crt_dir
        )
    )
