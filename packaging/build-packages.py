#!/usr/bin/env python3
"""Constroi os instalaveis do WinTools: .deb, .rpm, .pkg.tar.zst e .apk.

Uso (na raiz do repo):
    python3 packaging/build-packages.py

Saída: pasta dist/ com os pacotes prontos para publicar numa Release.
Requer: dpkg-deb, rpmbuild, tar, gzip e zstd instalados.
O .apk gerado nao e assinado: instale com `apk add --allow-untrusted`.
Para versoes assinadas no Arch/Alpine, use o PKGBUILD/APKBUILD desta pasta.
"""
from __future__ import annotations

import gzip
import hashlib
import io
import os
import shutil
import subprocess
import tarfile
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
DIST = ROOT / "dist"
VERSION = "1.0.0"
BUILD_TS = int(time.time())
MAINTAINER = "TyagoAlves <wintools@users.noreply.github.com>"
DESC = "Ferramentas estilo Windows no Linux: Win+H (ditado), Win+Shift+S (OCR) e Win+V (historico)"

SHIM = '#!/bin/sh\nexec python3 /usr/lib/wintools/wintools.py "$@"\n'
DESKTOP = """[Desktop Entry]
Type=Application
Name=WinTools
Comment=Instalar ferramentas estilo Windows (Win+H, Win+Shift+S, Win+V)
Exec=wintools
Icon=preferences-system
Terminal=false
Categories=System;Settings;
"""


def stage_files(base: Path) -> list[Path]:
    """Cria a arvore usr/... dentro de base e devolve os arquivos criados."""
    lib = base / "usr/lib/wintools"
    bind = base / "usr/bin"
    apps = base / "usr/share/applications"
    doc = base / "usr/share/doc/wintools"
    for d in (lib, bind, apps, doc, doc / "screenshots"):
        d.mkdir(parents=True, exist_ok=True)
    files: list[Path] = []

    def put(dst: Path, content: bytes, mode: int) -> None:
        dst.write_bytes(content)
        dst.chmod(mode)
        files.append(dst)

    put(lib / "wintools.py", (ROOT / "wintools.py").read_bytes(), 0o644)
    put(bind / "wintools", SHIM.encode(), 0o755)
    put(apps / "wintools.desktop", DESKTOP.encode(), 0o644)
    put(doc / "README.md", (ROOT / "README.md").read_bytes(), 0o644)
    put(doc / "LICENSE", (ROOT / "LICENSE").read_bytes(), 0o644)
    for png in sorted((ROOT / "screenshots").glob("*.png")):
        put(doc / "screenshots" / png.name, png.read_bytes(), 0o644)
    return files


def tar_add(tf: tarfile.TarFile, arcname: str, data: bytes, mode: int, mtime: int) -> None:
    info = tarfile.TarInfo(arcname)
    info.size = len(data)
    info.mode = mode
    info.mtime = mtime
    info.uname = info.gname = "root"
    info.uid = info.gid = 0
    tf.addfile(info, io.BytesIO(data))


def gz_tar(members: list[tuple[str, bytes, int]]) -> bytes:
    raw = io.BytesIO()
    with tarfile.open(fileobj=raw, mode="w") as tf:
        for name, data, mode in members:
            tar_add(tf, name, data, mode, BUILD_TS)
    out = io.BytesIO()
    with gzip.GzipFile(filename="", mode="wb", fileobj=out, mtime=BUILD_TS) as gz:
        gz.write(raw.getvalue())
    return out.getvalue()


def build_deb() -> Path:
    stage = DIST / "_stage-deb"
    shutil.rmtree(stage, ignore_errors=True)
    stage_files(stage)
    ctrl = stage / "DEBIAN"
    ctrl.mkdir(parents=True)
    (ctrl / "control").write_text(f"""Package: wintools
Version: {VERSION}
Section: utils
Priority: optional
Architecture: all
Maintainer: {MAINTAINER}
Depends: python3 (>= 3.10), python3-gi, gir1.2-gtk-3.0, tesseract-ocr, tesseract-ocr-por, tesseract-ocr-eng, copyq, wl-clipboard, xclip, sox, ydotool, python3-venv, python3-pip, git, curl, unzip
Description: {DESC}
 App grafico para instalar/reparar ditado por voz (Win+H), OCR da tela
 (Win+Shift+S) e historico da area de transferencia (Win+V) no Linux.
""", encoding="utf-8")
    out = DIST / f"wintools_{VERSION}_all.deb"
    subprocess.run(["dpkg-deb", "--root-owner-group", "--build", str(stage), str(out)],
                   check=True, capture_output=True, text=True)
    shutil.rmtree(stage, ignore_errors=True)
    return out


def build_rpm() -> Path:
    import tempfile
    # rpmbuild nao tolera espacos no caminho do _topdir (ex.: "Projeto Padrão")
    top = Path(tempfile.mkdtemp(prefix="wintools-rpmbuild-"))
    for sub in ("BUILD", "RPMS/noarch", "SOURCES", "SPECS", "SRPMS"):
        (top / sub).mkdir(parents=True, exist_ok=True)
    src = top / "_src" / f"wintools-{VERSION}"
    shutil.rmtree(top / "_src", ignore_errors=True)
    src.mkdir(parents=True)
    for name in ("wintools.py", "README.md", "LICENSE", "abrir-wintools.sh"):
        shutil.copy2(ROOT / name, src / name)
    shots = src / "screenshots"
    shots.mkdir()
    for png in sorted((ROOT / "screenshots").glob("*.png")):
        shutil.copy2(png, shots / png.name)
    tarball = top / "SOURCES" / f"wintools-{VERSION}.tar.gz"
    with tarfile.open(tarball, "w:gz") as tf:
        tf.add(src, arcname=f"wintools-{VERSION}")
    spec_src = ROOT / "packaging" / "wintools.spec"
    subprocess.run(["rpmbuild", "--define", f"_topdir {top}", "-bb", str(spec_src)],
                   check=True, capture_output=True, text=True)
    shutil.rmtree(top / "_src", ignore_errors=True)
    rpms = list((top / "RPMS" / "noarch").glob("wintools-*.noarch.rpm"))
    out = DIST / rpms[0].name
    shutil.copy2(rpms[0], out)
    return out


def build_arch() -> Path:
    stage = DIST / "_stage-arch"
    shutil.rmtree(stage, ignore_errors=True)
    files = stage_files(stage)
    total = sum(f.stat().st_size for f in files)
    depends = ["python", "python-gobject", "gtk3", "tesseract", "tesseract-data-por",
               "tesseract-data-eng", "copyq", "wl-clipboard", "xclip", "sox",
               "ydotool", "git", "curl", "unzip", "python-pip"]
    pkginfo = "\n".join([
        "pkgname = wintools",
        "pkgbase = wintools",
        f"pkgver = {VERSION}-1",
        f"pkgdesc = {DESC}",
        "url = https://github.com/TyagoAlves/wintools",
        f"builddate = {BUILD_TS}",
        f"packager = {MAINTAINER}",
        f"size = {total}",
        "arch = any",
        "license = MIT",
        *[f"depend = {d}" for d in depends],
        "",
    ])
    buildinfo = "\n".join([
        "format = 2",
        "builduser = TyagoAlves",
        f"builddate = {BUILD_TS}",
        f"packager = {MAINTAINER}",
        "",
    ])
    lines = ["#mtree"]
    dirs: set[Path] = set()
    for f in files:
        rel = f.relative_to(stage)
        for parent in rel.parents:
            if str(parent) != ".":
                dirs.add(parent)
    for d in sorted(dirs, key=lambda p: (len(p.parts), str(p))):
        lines.append(f"./{d.as_posix()} time={BUILD_TS}.0 type=dir mode=0755")
    for f in sorted(files, key=lambda p: str(p)):
        rel = f.relative_to(stage).as_posix()
        data = f.read_bytes()
        mode = oct(f.stat().st_mode & 0o777)[2:].zfill(3)
        lines.append(
            f"./{rel} time={BUILD_TS}.0 type=file mode={mode} size={len(data)} "
            f"md5digest={hashlib.md5(data).hexdigest()} "
            f"sha256digest={hashlib.sha256(data).hexdigest()}")
    (stage / ".PKGINFO").write_text(pkginfo, encoding="utf-8")
    (stage / ".BUILDINFO").write_text(buildinfo, encoding="utf-8")
    (stage / ".MTREE").write_text("\n".join(lines) + "\n", encoding="utf-8")
    out = DIST / f"wintools-{VERSION}-1-any.pkg.tar.zst"
    proc = subprocess.Popen(
        ["tar", "--sort=name", f"--mtime=@{BUILD_TS}", "--owner=0", "--group=0",
         "--numeric-owner", "-cf", "-", "-C", str(stage), "."],
        stdout=subprocess.PIPE)
    assert proc.stdout is not None
    with open(out, "wb") as fh:
        subprocess.run(["zstd", "-q", "-19"], stdin=proc.stdout, stdout=fh, check=True)
    proc.wait()
    if proc.returncode != 0:
        raise RuntimeError("tar falhou ao gerar o pacote Arch")
    shutil.rmtree(stage, ignore_errors=True)
    return out


def build_apk() -> Path:
    stage = DIST / "_stage-apk"
    shutil.rmtree(stage, ignore_errors=True)
    files = stage_files(stage)
    total = sum(f.stat().st_size for f in files)
    depends = ["python3", "py3-gobject", "gtk+3.0", "tesseract-ocr", "tesseract-ocr-por",
               "tesseract-ocr-eng", "copyq", "wl-clipboard", "xclip", "sox",
               "ydotool", "git", "curl", "unzip", "py3-pip"]
    pkginfo = "\n".join([
        "pkgname = wintools",
        f"pkgver = {VERSION}-r0",
        f"pkgdesc = {DESC}",
        "url = https://github.com/TyagoAlves/wintools",
        f"builddate = {BUILD_TS}",
        f"packager = {MAINTAINER}",
        f"size = {total}",
        "arch = noarch",
        "license = MIT",
        *[f"depend = {d}" for d in depends],
        "",
    ])
    control = gz_tar([(".PKGINFO", pkginfo.encode(), 0o644)])
    data_members = []
    for f in sorted(files, key=lambda p: str(p)):
        rel = f.relative_to(stage).as_posix()
        data_members.append((rel, f.read_bytes(), f.stat().st_mode & 0o777))
    data = gz_tar(data_members)
    outer = io.BytesIO()
    with tarfile.open(fileobj=outer, mode="w") as tf:
        tar_add(tf, "control.tar.gz", control, 0o644, BUILD_TS)
        tar_add(tf, "data.tar.gz", data, 0o644, BUILD_TS)
    out = DIST / f"wintools-{VERSION}-r0.apk"
    with gzip.GzipFile(filename=str(out), mode="wb", mtime=BUILD_TS) as gz:
        gz.write(outer.getvalue())
    shutil.rmtree(stage, ignore_errors=True)
    return out


def main() -> int:
    DIST.mkdir(exist_ok=True)
    for builder in (build_deb, build_rpm, build_arch, build_apk):
        out = builder()
        print(f"OK  {out.relative_to(ROOT)}  ({out.stat().st_size} bytes)")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
