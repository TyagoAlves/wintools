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
VERSION = "2.0.0"
BUILD_TS = int(time.time())
MAINTAINER = "TyagoAlves <wintools@users.noreply.github.com>"
DESC = "Ferramentas estilo Windows 11 no Linux: Win+H (ditado Whisper), Win+Shift+S (captura), Win+Shift+T (OCR) e Win+V (historico nativo)"

SHIM = '#!/bin/sh\nexec python3 /usr/lib/wintools/wintools.py "$@"\n'
DESKTOP = """[Desktop Entry]
Type=Application
Name=WinTools
Comment=Instalar ferramentas estilo Windows (Win+H, Win+Shift+S, Win+Shift+T, Win+V)
Exec=wintools
Icon=wintools
Terminal=false
Categories=System;Settings;
"""


def stage_files(base: Path) -> list[Path]:
    """Cria a arvore usr/... dentro de base e devolve os arquivos criados."""
    lib = base / "usr/lib/wintools"
    bind = base / "usr/bin"
    apps = base / "usr/share/applications"
    doc = base / "usr/share/doc/wintools"
    icons = base / "usr/share/icons/hicolor/256x256/apps"
    for d in (lib, bind, apps, doc, doc / "screenshots", icons):
        d.mkdir(parents=True, exist_ok=True)
    files: list[Path] = []

    def put(dst: Path, content: bytes, mode: int) -> None:
        dst.write_bytes(content)
        dst.chmod(mode)
        files.append(dst)

    put(lib / "wintools.py", (ROOT / "wintools.py").read_bytes(), 0o644)
    if (ROOT / "wintools.png").is_file():
        icon_bytes = (ROOT / "wintools.png").read_bytes()
        put(lib / "wintools.png", icon_bytes, 0o644)
        put(icons / "wintools.png", icon_bytes, 0o644)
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
Depends: python3 (>= 3.10), python3-gi, python3-gi-cairo, gir1.2-gtk-3.0, tesseract-ocr, tesseract-ocr-por, tesseract-ocr-eng, wl-clipboard, xclip, xdotool, x11-utils, sox, ydotool, python3-venv, python3-pip, git, curl, unzip
Description: {DESC}
 App grafico para instalar/reparar ditado por voz (Win+H), print/recorte
 (Win+Shift+S), OCR da tela (Win+Shift+T) e historico da area de transferencia (Win+V) no Linux.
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
    for name in ("wintools.py", "wintools.png", "README.md", "LICENSE", "abrir-wintools.sh"):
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
    depends = ["python", "python-gobject", "python-cairo", "gtk3", "tesseract", "tesseract-data-por",
               "tesseract-data-eng", "xdotool", "wl-clipboard", "xclip", "sox",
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


def _make_tar(entries: list[tuple[str, bytes | None, int]], checksums: bool = False) -> bytes:
    """Monta um tar (PAX) a partir de (nome, conteudo|None=dir, modo).

    Com checksums=True, cada arquivo ganha o header pax
    APK-TOOLS.checksum.SHA1 (exigido pelo apk-tools 3 em pacotes v2).
    """
    buf = io.BytesIO()
    with tarfile.open(fileobj=buf, mode="w", format=tarfile.PAX_FORMAT) as tf:
        for name, data, mode in entries:
            info = tarfile.TarInfo(name)
            info.mode = mode
            info.mtime = BUILD_TS
            info.uname = info.gname = "root"
            info.uid = info.gid = 0
            info.pax_headers = {"atime": "0", "ctime": "0"}
            if checksums and data is not None:
                info.pax_headers["APK-TOOLS.checksum.SHA1"] = (
                    hashlib.sha1(data).hexdigest())
            if data is None:
                info.type = tarfile.DIRTYPE
                info.size = 0
                tf.addfile(info)
            else:
                info.size = len(data)
                tf.addfile(info, io.BytesIO(data))
    return buf.getvalue()


def _cut_tar(raw: bytes) -> bytes:
    """Remove o marcador de fim (blocos zero) do tar, como o abuild-tar --cut."""
    off = 0
    while off + 512 <= len(raw):
        blk = raw[off:off + 512]
        if not blk.strip(b"\x00"):
            break
        size = int(blk[124:136].split(b"\x00")[0].strip() or b"0", 8)
        off += 512 + ((size + 511) // 512) * 512
    return raw[:off]


def _gzip(data: bytes) -> bytes:
    out = io.BytesIO()
    with gzip.GzipFile(filename="", mode="wb", fileobj=out,
                       compresslevel=9, mtime=BUILD_TS) as gz:
        gz.write(data)
    return out.getvalue()


def build_apk() -> Path:
    # Formato v2: dois fluxos gzip concatenados (controle + dados), sem assinatura.
    # O datahash no .PKGINFO e o SHA-256 do fluxo de dados (data.tar.gz).
    stage = DIST / "_stage-apk"
    shutil.rmtree(stage, ignore_errors=True)
    files = stage_files(stage)
    total = sum(f.stat().st_size for f in files)
    depends = ["python3", "py3-gobject", "py3-cairo", "gtk+3.0", "tesseract-ocr", "tesseract-ocr-por",
               "tesseract-ocr-eng", "xdotool", "wl-clipboard", "xclip", "sox",
               "ydotool", "git", "curl", "unzip", "py3-pip"]
    dirs: set[str] = set()
    file_entries: list[tuple[str, bytes | None, int]] = []
    for f in files:
        rel = f.relative_to(stage).as_posix()
        for parent in Path(rel).parents:
            if str(parent) != ".":
                dirs.add(parent.as_posix())
        file_entries.append((rel, f.read_bytes(), f.stat().st_mode & 0o777))
    data_entries = sorted(
        [(d + "/", None, 0o755) for d in dirs] + file_entries, key=lambda e: e[0])
    data_gz = _gzip(_make_tar(data_entries, checksums=True))
    datahash = hashlib.sha256(data_gz).hexdigest()
    pkginfo = "\n".join([
        "pkgname = wintools",
        f"pkgver = {VERSION}-r0",
        f"pkgdesc = {DESC}",
        "url = https://github.com/TyagoAlves/wintools",
        f"builddate = {BUILD_TS}",
        f"packager = {MAINTAINER}",
        f"size = {total}",
        "arch = noarch",
        "origin = wintools",
        "license = MIT",
        *[f"depend = {d}" for d in depends],
        f"datahash = {datahash}",
        "",
    ])
    control_gz = _gzip(_cut_tar(_make_tar([(".PKGINFO", pkginfo.encode(), 0o644)])))
    out = DIST / f"wintools-{VERSION}-r0.apk"
    out.write_bytes(control_gz + data_gz)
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
