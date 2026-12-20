#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
WinTools - instalar/configurar ferramentas estilo Windows no Linux.

Instala e repara:
  * Win+H       -> ditado voz -> texto (nerd-dictation + VOSK, offline)
  * Win+Shift+T -> selecionar area -> OCR -> area de transferencia
  * Win+Shift+S -> captura de tela (print/recorte), como no Windows
  * Win+V       -> historico da area de transferencia (CopyQ)

Suporta: apt (Ubuntu/Debian/Zorin/Mint/Pop), dnf (Fedora/RHEL),
pacman (Arch/CachyOS/Manjaro/Endeavour) e zypper (openSUSE).

Uso:
  python3 wintools.py            abre a interface grafica
  python3 wintools.py --tab=N    abre diretamente na aba N (0=Painel, 1=Como usar, 2=Sobre)
  python3 wintools.py --check    verifica o estado (sem GUI)
  python3 wintools.py --install  instala/repara (sem GUI)
  python3 wintools.py --version  mostra a versao (-V)
"""

from __future__ import annotations

import os
import re
import shlex
import shutil
import subprocess
import sys
import threading
import time
import zipfile
from dataclasses import dataclass, field
from pathlib import Path
from urllib.request import Request, urlopen

VERSION = "1.0.0"
HOME = Path.home()
DATA = HOME / ".local" / "share" / "wintools"
BIN = HOME / ".local" / "bin"
MODEL_DIR = DATA / "vosk" / "model"
ND_SRC = DATA / "nerd-dictation-src"
VENV = DATA / "nerd-dictation-venv"

MODEL_URL = "https://alphacephei.com/vosk/models/vosk-model-small-pt-0.3.zip"
MODEL_ZIP_NAME = "vosk-model-small-pt-0.3.zip"
ND_REPO = "https://github.com/ideasman42/nerd-dictation.git"

KB_DICT = "dictation-toggle"
KB_OCR = "ocr-area"
KB_CLIP = "clipboard"
KB_SCHEMA = "org.gnome.settings-daemon.plugins.media-keys.custom-keybinding"
KB_BASE = "/org/gnome/settings-daemon/plugins/media-keys/custom-keybindings/"


# ---------------------------------------------------------------------------
# Deteccao do sistema
# ---------------------------------------------------------------------------
def parse_os_release() -> dict[str, str]:
    out: dict[str, str] = {}
    for path in ("/etc/os-release", "/usr/lib/os-release"):
        try:
            for line in Path(path).read_text(encoding="utf-8", errors="ignore").splitlines():
                if "=" in line and not line.strip().startswith("#"):
                    k, v = line.split("=", 1)
                    out[k.strip()] = v.strip().strip('"')
            if out:
                break
        except OSError:
            pass
    return out


@dataclass
class SystemInfo:
    osrel: dict[str, str] = field(default_factory=parse_os_release)
    pm: str = ""
    pm_label: str = ""
    de: str = ""
    session: str = ""

    def __post_init__(self) -> None:
        ident = self.osrel.get("ID", "").lower()
        like = self.osrel.get("ID_LIKE", "").lower().split()
        ids = [ident] + like

        if any(x in ids for x in ("arch", "manjaro", "cachyos", "endeavouros", "artix")) \
                or ident in ("arch", "cachyos", "manjaro"):
            self.pm, self.pm_label = "pacman", "pacman (Arch)"
        elif ident in ("fedora", "rhel", "centos", "rocky", "almalinux", "nobara") \
                or "fedora" in ids or "rhel" in ids:
            self.pm, self.pm_label = "dnf", "dnf (Fedora/RHEL)"
        elif any(x in ids for x in ("debian", "ubuntu", "zorin", "linuxmint", "pop", "elementary", "raspbian")) \
                or ident in ("ubuntu", "debian", "zorin"):
            self.pm, self.pm_label = "apt", "apt (Debian/Ubuntu)"
        elif ident in ("opensuse", "sles", "opensuse-leap", "opensuse-tumbleweed") or "suse" in ids:
            self.pm, self.pm_label = "zypper", "zypper (openSUSE)"

        if not self.pm:
            for name, key in (("apt-get", "apt"), ("dnf", "dnf"), ("pacman", "pacman"), ("zypper", "zypper")):
                if shutil.which(name):
                    self.pm, self.pm_label = key, name
                    break
        if not self.pm:
            self.pm, self.pm_label = "unknown", "desconhecido"

        cur = (os.environ.get("XDG_CURRENT_DESKTOP") or "").lower()
        if "gnome" in cur or "zorin" in cur:
            self.de = "GNOME"
        elif "kde" in cur or "plasma" in cur:
            self.de = "KDE Plasma"
        elif "xfce" in cur:
            self.de = "XFCE"
        elif "cinnamon" in cur:
            self.de = "Cinnamon"
        else:
            self.de = cur or "desconhecido"

        self.session = os.environ.get("XDG_SESSION_TYPE", "") or (
            "wayland" if os.environ.get("WAYLAND_DISPLAY") else "x11")

    @property
    def pretty_name(self) -> str:
        return self.osrel.get("PRETTY_NAME", self.osrel.get("NAME", "Linux"))

    @property
    def is_gnome(self) -> bool:
        return self.de == "GNOME"


SYSTEM = SystemInfo()


# ---------------------------------------------------------------------------
# Pacotes por distro
# ---------------------------------------------------------------------------
PACKAGES: dict[str, dict[str, list[str]]] = {
    "apt": {
        "ocr": ["tesseract-ocr", "tesseract-ocr-por", "tesseract-ocr-eng", "python3-gi-cairo", "wl-clipboard", "xclip"],
        "clipboard": ["copyq", "wl-clipboard", "xclip"],
        "dictation": ["sox", "ydotool", "python3-venv", "python3-pip", "git"],
    },
    "dnf": {
        "ocr": ["tesseract", "tesseract-langpack-por", "tesseract-langpack-eng", "python3-cairo", "wl-clipboard", "xclip"],
        "clipboard": ["copyq", "wl-clipboard", "xclip"],
        "dictation": ["sox", "ydotool", "python3-pip", "git"],
    },
    "pacman": {
        "ocr": ["tesseract", "tesseract-data-por", "tesseract-data-eng", "python-cairo", "wl-clipboard", "xclip"],
        "clipboard": ["copyq", "wl-clipboard", "xclip"],
        "dictation": ["sox", "ydotool", "python", "git"],
    },
    "zypper": {
        "ocr": ["tesseract", "tesseract-ocr-por", "tesseract-ocr-eng", "python3-cairo", "wl-clipboard", "xclip"],
        "clipboard": ["copyq", "wl-clipboard", "xclip"],
        "dictation": ["sox", "ydotool", "python3-pip", "git"],
    },
    "unknown": {"ocr": [], "clipboard": [], "dictation": []},
}

FEATURES = {
    "dictation": "Ditado (Win+H)",
    "ocr": "OCR da tela (Win+Shift+T)",
    "clipboard": "Histórico (Win+V)",
}


def pm_install_cmd(pkgs: list[str]) -> tuple[list[str], list[str]]:
    """Retorna (comando_com_pkexec, comando_para_terminal)."""
    if not pkgs:
        return [], []
    if SYSTEM.pm == "apt":
        core = ["apt-get", "install", "-y"] + pkgs
        pre = [["apt-get", "update", "-qq"]]
    elif SYSTEM.pm == "dnf":
        core = ["dnf", "install", "-y"] + pkgs
        pre = []
    elif SYSTEM.pm == "pacman":
        core = ["pacman", "-S", "--needed", "--noconfirm"] + pkgs
        pre = []
    elif SYSTEM.pm == "zypper":
        core = ["zypper", "--non-interactive", "install"] + pkgs
        pre = []
    else:
        return [], []
    priv = []
    for p in pre:
        priv.append(["pkexec"] + p)
    priv.append(["pkexec"] + core)
    term = []
    for p in pre:
        term.append("sudo " + " ".join(p))
    term.append("sudo " + " ".join(core))
    return priv, term


# ---------------------------------------------------------------------------
# Scripts embarcados
# ---------------------------------------------------------------------------
DICTATION_SCRIPT = r'''#!/usr/bin/env bash
# WinTools - ditado voz -> texto (gerado automaticamente)
set -euo pipefail
export PATH="@BIN@:/usr/local/bin:/usr/bin:/bin"
export XDG_RUNTIME_DIR="${XDG_RUNTIME_DIR:-/run/user/$(id -u)}"

MODEL="@MODEL@"
ND="@ND@"
PYBIN="@PYBIN@"
SIMTOOL="@SIMTOOL@"
INPUTMETHOD="@INPUTMETHOD@"
LOG="$HOME/.cache/wintools-dictation.log"

notify() {
  command -v notify-send >/dev/null 2>&1 && \
    notify-send -a WinTools "Ditado (Win+H)" "$1" || true
}

mkdir -p "$HOME/.cache"

# Descobre o socket do ydotool (varia entre distros)
if [ "$SIMTOOL" = "YDOTOOL" ]; then
  for s in /run/ydotool/socket /tmp/.ydotool_socket; do
    [ -S "$s" ] && export YDOTOOL_SOCKET="$s"
  done
  if [ -z "${YDOTOOL_SOCKET:-}" ] || [ ! -S "${YDOTOOL_SOCKET}" ]; then
    systemctl --user start ydotoold.service >/dev/null 2>&1 || true
    sleep 0.4
  fi
fi

if [ ! -x "$PYBIN" ] || [ ! -f "$ND" ]; then
  notify "Ditado nao instalado. Rode o WinTools > Instalar/Reparar."
  exit 1
fi
if [ ! -d "$MODEL" ] || [ ! -f "$MODEL/final.mdl" ]; then
  notify "Modelo de voz PT-BR ausente. Rode o WinTools > Instalar/Reparar."
  exit 1
fi

if pgrep -f "[n]erd-dictation begin" >/dev/null 2>&1; then
  "$PYBIN" "$ND" end >>"$LOG" 2>&1 || true
  notify "Ditado parado. Texto inserido no campo ativo."
  exit 0
fi

notify "Ouvindo... fale agora. Pressione Win+H de novo para parar."
nohup "$PYBIN" "$ND" begin \
  --vosk-model-dir="$MODEL" \
  --input="$INPUTMETHOD" \
  --output=SIMULATE_INPUT \
  --simulate-input-tool="$SIMTOOL" \
  --timeout=4 \
  --idle-time=0.1 \
  --full-sentence \
  >>"$LOG" 2>&1 &
disown || true
'''

OCR_SCRIPT = r'''#!/usr/bin/env python3
# WinTools - seleciona area (multi-monitor) -> OCR -> clipboard (gerado automaticamente)
import os
import shutil
import subprocess
import sys
import tempfile
import time

DEST = "org.freedesktop.portal.Desktop"
PATH = "/org/freedesktop/portal/desktop"
IFACE = "org.freedesktop.portal.Screenshot"
REQUEST_IFACE = "org.freedesktop.portal.Request"


def is_wayland():
    sess = os.environ.get("XDG_SESSION_TYPE", "").lower()
    if sess == "x11":
        return False
    return sess == "wayland" or bool(os.environ.get("WAYLAND_DISPLAY"))


def notify(msg):
    try:
        subprocess.run(
            ["notify-send", "-a", "WinTools", "Extrair texto da tela", msg],
            check=False, timeout=3,
        )
    except Exception:
        pass


def copy_to_clipboard(text):
    data = text.encode("utf-8")
    if is_wayland():
        cmds = (
            ["wl-copy"],
            ["xclip", "-selection", "clipboard"],
            ["xsel", "-b", "-i"],
        )
    else:
        cmds = (
            ["xclip", "-selection", "clipboard"],
            ["xsel", "-b", "-i"],
            ["wl-copy"],
        )
    for cmd in cmds:
        if not shutil.which(cmd[0]):
            continue
        try:
            r = subprocess.run(
                cmd,
                input=data,
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
                check=False,
                timeout=5,
            )
            if r.returncode == 0:
                return True
        except Exception:
            continue
    return False


def ocr_file(image_path):
    base = tempfile.mktemp(prefix="wintools-ocr-", dir="/tmp")
    txt = base + ".txt"
    langs = "por+eng"
    try:
        out = subprocess.run(["tesseract", "--list-langs"], capture_output=True,
                             text=True, timeout=5, check=False).stdout
        if "por" not in out:
            langs = "eng"
    except Exception:
        langs = "eng"

    ok = False
    for extra in (["--psm", "6"], []):
        try:
            r = subprocess.run(["tesseract", image_path, base, "-l", langs] + extra,
                               capture_output=True, text=True, timeout=30, check=False)
            if r.returncode == 0 and os.path.isfile(txt):
                ok = True
                break
        except Exception:
            pass

    if not ok or not os.path.isfile(txt):
        notify("Falha no OCR (tesseract).")
        return False

    try:
        with open(txt, "r", encoding="utf-8", errors="ignore") as fh:
            text = fh.read().strip()
    finally:
        try:
            os.remove(txt)
        except OSError:
            pass

    if not text:
        notify("Nenhum texto detectado na imagem.")
        return False

    if not copy_to_clipboard(text):
        notify("Texto reconhecido, mas falhou ao copiar para a area de transferencia.")
        return False

    preview = text[:140].replace("\n", " ")
    notify("Texto copiado. Cole com Ctrl+V: " + preview)
    return True


def try_clipboard_image(image_path):
    if is_wayland():
        cmds = (
            ["wl-paste", "--type", "image/png"],
            ["xclip", "-selection", "clipboard", "-t", "image/png", "-o"],
        )
    else:
        cmds = (
            ["xclip", "-selection", "clipboard", "-t", "image/png", "-o"],
            ["wl-paste", "--type", "image/png"],
        )
    for cmd in cmds:
        if not shutil.which(cmd[0]):
            continue
        try:
            with open(image_path, "wb") as fh:
                r = subprocess.run(cmd, stdout=fh, stderr=subprocess.DEVNULL,
                                   check=False, timeout=5)
            if r.returncode == 0 and os.path.getsize(image_path) > 0:
                return True
        except Exception:
            continue
    return False


def capture_via_portal(image_path):
    import gi
    gi.require_version("Gio", "2.0")
    from gi.repository import Gio, GLib

    bus = Gio.bus_get_sync(Gio.BusType.SESSION, None)
    loop = GLib.MainLoop()
    result = {"uri": None, "code": None}
    token = "ocr_%d_%d" % (int(time.time() * 1000), os.getpid())

    options = GLib.Variant("a{sv}", {
        "interactive": GLib.Variant("b", True),
        "handle_token": GLib.Variant("s", token),
    })

    def on_response(conn, sender, obj_path, iface, signal, params, *user_data):
        try:
            code, results = params.unpack()
            result["code"] = code
            if code == 0 and "uri" in results:
                value = results["uri"]
                result["uri"] = (value.get_string() if hasattr(value, "get_string")
                                 else str(value))
        except Exception:
            pass
        loop.quit()

    res = bus.call_sync(
        DEST, PATH, IFACE, "Screenshot",
        GLib.Variant("(sa{sv})", ("", options)),
        GLib.VariantType("(o)"), Gio.DBusCallFlags.NONE, -1, None,
    )
    handle = res.unpack()[0]
    bus.signal_subscribe(
        DEST, REQUEST_IFACE, "Response", handle, None,
        Gio.DBusSignalFlags.NONE, on_response,
    )
    GLib.timeout_add(60000, loop.quit)
    loop.run()

    uri = result["uri"]
    if uri:
        src = GLib.filename_from_uri(uri)[0]
        shutil.copyfile(src, image_path)
        return True
    return False


def capture_full_desktop_x11(full_path):
    for cmd in (
        ["gnome-screenshot", "-f", full_path],
        ["scrot", full_path],
        ["import", "-window", "root", full_path],
    ):
        if not shutil.which(cmd[0]):
            continue
        try:
            r = subprocess.run(cmd, stdout=subprocess.DEVNULL,
                               stderr=subprocess.DEVNULL, check=False, timeout=20)
            if r.returncode == 0 and os.path.isfile(full_path) and os.path.getsize(full_path) > 0:
                return True
        except Exception:
            continue

    try:
        import gi
        gi.require_version("Gdk", "3.0")
        from gi.repository import Gdk
        screen = Gdk.Screen.get_default()
        root = screen.get_root_window() if screen is not None else None
        if root is not None:
            pb = Gdk.pixbuf_get_from_window(root, 0, 0, root.get_width(), root.get_height())
            if pb is not None:
                pb.savev(full_path, "png", [], [])
                return os.path.isfile(full_path) and os.path.getsize(full_path) > 0
    except Exception:
        pass
    return False


def capture_via_x11_multimonitor(image_path, tmp_dir):
    import cairo
    import gi
    gi.require_version("Gtk", "3.0")
    gi.require_version("Gdk", "3.0")
    gi.require_version("GdkPixbuf", "2.0")
    from gi.repository import Gdk, GdkPixbuf, GLib, Gtk

    full_path = os.path.join(tmp_dir, "full.png")
    if not capture_full_desktop_x11(full_path):
        return False

    full_pb = GdkPixbuf.Pixbuf.new_from_file(full_path)
    img_w = full_pb.get_width()
    img_h = full_pb.get_height()

    display = Gdk.Display.get_default()
    if display is None:
        return False

    monitors = []
    n_mon = display.get_n_monitors()
    for i in range(n_mon):
        mon = display.get_monitor(i)
        geom = mon.get_geometry()
        monitors.append((i, geom.x, geom.y, geom.width, geom.height))

    if not monitors:
        screen = Gdk.Screen.get_default()
        root = screen.get_root_window()
        monitors.append((0, 0, 0, root.get_width(), root.get_height()))

    min_x = min(m[1] for m in monitors)
    min_y = min(m[2] for m in monitors)
    max_x = max(m[1] + m[3] for m in monitors)
    max_y = max(m[2] + m[4] for m in monitors)
    total_w = max(1, max_x - min_x)
    total_h = max(1, max_y - min_y)
    scale_x = img_w / float(total_w)
    scale_y = img_h / float(total_h)

    state = {
        "start": None,
        "end": None,
        "cancelled": False,
        "done": False,
        "windows": [],
        "grabbed_seat": None,
    }

    def finish(cancelled=False):
        if state["done"]:
            return
        state["done"] = True
        state["cancelled"] = cancelled
        seat = state.get("grabbed_seat")
        if seat is not None:
            try:
                seat.ungrab()
            except Exception:
                pass
        for win in state["windows"]:
            try:
                win.hide()
                win.destroy()
            except Exception:
                pass
        Gtk.main_quit()

    def redraw_all():
        for win in state["windows"]:
            win.queue_draw()

    class MonitorOverlay(Gtk.Window):
        def __init__(self, idx, gx, gy, gw, gh, mon_pb):
            super().__init__(type=Gtk.WindowType.POPUP)
            self.idx = idx
            self.gx = gx
            self.gy = gy
            self.gw = gw
            self.gh = gh
            self.mon_pb = mon_pb

            self.set_decorated(False)
            self.set_app_paintable(True)
            self.set_keep_above(True)
            self.set_accept_focus(True)
            self.set_default_size(gw, gh)
            self.set_size_request(gw, gh)
            self.move(gx, gy)
            self.resize(gw, gh)

            self.add_events(
                Gdk.EventMask.BUTTON_PRESS_MASK
                | Gdk.EventMask.BUTTON_RELEASE_MASK
                | Gdk.EventMask.POINTER_MOTION_MASK
                | Gdk.EventMask.KEY_PRESS_MASK
            )
            self.connect("realize", self.on_realize)
            self.connect("draw", self.on_draw)
            self.connect("button-press-event", self.on_press)
            self.connect("motion-notify-event", self.on_motion)
            self.connect("button-release-event", self.on_release)
            self.connect("key-press-event", self.on_key)

        def on_realize(self, widget):
            gdk_win = widget.get_window()
            if gdk_win is not None:
                try:
                    cursor = Gdk.Cursor.new_for_display(display, Gdk.CursorType.CROSSHAIR)
                except Exception:
                    cursor = Gdk.Cursor(Gdk.CursorType.CROSSHAIR)
                gdk_win.set_cursor(cursor)

        def on_draw(self, widget, cr):
            if self.mon_pb is not None:
                Gdk.cairo_set_source_pixbuf(cr, self.mon_pb, 0, 0)
                cr.paint()

            cr.save()
            cr.set_fill_rule(cairo.FILL_RULE_EVEN_ODD)
            cr.rectangle(0, 0, self.gw, self.gh)

            sel = None
            if state["start"] is not None and state["end"] is not None:
                gx1 = min(state["start"][0], state["end"][0])
                gy1 = min(state["start"][1], state["end"][1])
                gx2 = max(state["start"][0], state["end"][0])
                gy2 = max(state["start"][1], state["end"][1])
                lx1 = max(0.0, gx1 - self.gx)
                ly1 = max(0.0, gy1 - self.gy)
                lx2 = min(float(self.gw), gx2 - self.gx)
                ly2 = min(float(self.gh), gy2 - self.gy)
                if lx2 > lx1 and ly2 > ly1:
                    sel = (lx1, ly1, lx2 - lx1, ly2 - ly1, int(gx2 - gx1), int(gy2 - gy1))
                    cr.rectangle(lx1, ly1, lx2 - lx1, ly2 - ly1)

            cr.set_source_rgba(0.0, 0.0, 0.0, 0.45)
            cr.fill()
            cr.restore()

            if sel is not None:
                lx, ly, lw, lh, total_sw, total_sh = sel
                cr.set_source_rgba(0.23, 0.51, 0.96, 0.98)
                cr.set_line_width(2.0)
                cr.rectangle(lx + 1, ly + 1, max(1.0, lw - 2), max(1.0, lh - 2))
                cr.stroke()

                label = "%d x %d" % (total_sw, total_sh)
                cr.select_font_face("Sans", cairo.FONT_SLANT_NORMAL, cairo.FONT_WEIGHT_BOLD)
                cr.set_font_size(12.0)
                ext = cr.text_extents(label)
                pad_x, pad_y = 8.0, 4.0
                bw = ext.width + pad_x * 2
                bh = ext.height + pad_y * 2
                bx = max(4.0, min(self.gw - bw - 4.0, lx))
                by = ly - bh - 6.0 if ly - bh - 6.0 >= 4.0 else ly + 6.0
                cr.set_source_rgba(0.06, 0.08, 0.12, 0.88)
                cr.rectangle(bx, by, bw, bh)
                cr.fill()
                cr.set_source_rgba(0.95, 0.97, 1.0, 0.98)
                cr.move_to(bx + pad_x, by + bh - pad_y - 1.0)
                cr.show_text(label)
            return False

        def on_press(self, widget, event):
            if event.button == 3:
                finish(cancelled=True)
                return True
            if event.button == 1:
                pt = (float(event.x_root), float(event.y_root))
                state["start"] = pt
                state["end"] = pt
                redraw_all()
                return True
            return False

        def on_motion(self, widget, event):
            if state["start"] is not None:
                state["end"] = (float(event.x_root), float(event.y_root))
                redraw_all()
                return True
            return False

        def on_release(self, widget, event):
            if event.button == 1 and state["start"] is not None:
                state["end"] = (float(event.x_root), float(event.y_root))
                finish(cancelled=False)
                return True
            return False

        def on_key(self, widget, event):
            if event.keyval == Gdk.KEY_Escape:
                finish(cancelled=True)
                return True
            return False

    for idx, gx, gy, gw, gh in monitors:
        px = max(0, min(img_w - 1, int(round((gx - min_x) * scale_x))))
        py = max(0, min(img_h - 1, int(round((gy - min_y) * scale_y))))
        pw = max(1, min(img_w - px, int(round(gw * scale_x))))
        ph = max(1, min(img_h - py, int(round(gh * scale_y))))
        mon_pb = full_pb.new_subpixbuf(px, py, pw, ph)
        if pw != gw or ph != gh:
            mon_pb = mon_pb.scale_simple(gw, gh, GdkPixbuf.InterpType.BILINEAR)
        win = MonitorOverlay(idx, gx, gy, gw, gh, mon_pb)
        state["windows"].append(win)
        win.show_all()
        win.move(gx, gy)
        win.resize(gw, gh)

    def grab_keyboard():
        try:
            seat = display.get_default_seat()
            if seat is not None and state["windows"]:
                gdk_win = state["windows"][0].get_window()
                if gdk_win is not None:
                    seat.grab(gdk_win, Gdk.SeatCapabilities.KEYBOARD, False, None, None, None)
                    state["grabbed_seat"] = seat
        except Exception:
            pass
        return False

    GLib.idle_add(grab_keyboard)
    GLib.timeout_add(120000, lambda: (finish(cancelled=True), False)[1])
    Gtk.main()

    if state["cancelled"]:
        return "cancelled"
    if state["start"] is None or state["end"] is None:
        return "cancelled"

    gx1 = min(state["start"][0], state["end"][0])
    gy1 = min(state["start"][1], state["end"][1])
    gx2 = max(state["start"][0], state["end"][0])
    gy2 = max(state["start"][1], state["end"][1])
    if (gx2 - gx1) < 5 or (gy2 - gy1) < 5:
        return "cancelled"

    px1 = max(0, min(img_w - 1, int(round((gx1 - min_x) * scale_x))))
    py1 = max(0, min(img_h - 1, int(round((gy1 - min_y) * scale_y))))
    px2 = max(px1 + 1, min(img_w, int(round((gx2 - min_x) * scale_x))))
    py2 = max(py1 + 1, min(img_h, int(round((gy2 - min_y) * scale_y))))

    sub = full_pb.new_subpixbuf(px1, py1, px2 - px1, py2 - py1)
    if sub.get_height() < 100 or sub.get_width() < 200:
        sub = sub.scale_simple(
            sub.get_width() * 2,
            sub.get_height() * 2,
            GdkPixbuf.InterpType.BILINEAR,
        )
    sub.savev(image_path, "png", [], [])
    return os.path.isfile(image_path) and os.path.getsize(image_path) > 0


def main():
    tmp_dir = tempfile.mkdtemp(prefix="wintools-ocr-", dir="/tmp")
    image_path = os.path.join(tmp_dir, "selection.png")
    try:
        captured = False
        if is_wayland():
            notify("Selecione a area com o texto em qualquer monitor (ESC cancela).")
            try:
                captured = capture_via_portal(image_path)
            except Exception as exc:
                notify("Nao foi possivel abrir a selecao: " + str(exc))
        else:
            try:
                captured = capture_via_x11_multimonitor(image_path, tmp_dir)
            except Exception as exc:
                notify("Erro no seletor multi-monitor: " + str(exc))
                try:
                    captured = capture_via_portal(image_path)
                except Exception:
                    captured = False

        if captured == "cancelled":
            notify("Captura cancelada.")
            return 0

        if not captured or not os.path.isfile(image_path) or os.path.getsize(image_path) == 0:
            if try_clipboard_image(image_path):
                notify("Usei a imagem que ja estava na area de transferencia.")
            else:
                notify("Captura cancelada.")
                return 0

        ocr_file(image_path)
        return 0
    finally:
        shutil.rmtree(tmp_dir, ignore_errors=True)


if __name__ == "__main__":
    sys.exit(main())
'''

YDOTOOLD_UNIT = """[Unit]
Description=ydotoold (WinTools)
After=graphical-session.target

[Service]
ExecStart=/usr/bin/ydotoold
Restart=on-failure

[Install]
WantedBy=default.target
"""

COPYQ_DESKTOP = """[Desktop Entry]
Type=Application
Name=WinTools - CopyQ (historico)
Exec=copyq --start-server
Icon=copyq
Terminal=false
X-GNOME-Autostart-enabled=true
"""


def sim_tool() -> str:
    if SYSTEM.session == "wayland":
        return "YDOTOOL"
    return "XDOTOOL" if shutil.which("xdotool") else "YDOTOOL"


def input_method() -> str:
    return "SOX" if shutil.which("sox") else "PW-CAT"


def render_script(template: str) -> str:
    return (template
            .replace("@BIN@", str(BIN))
            .replace("@MODEL@", str(MODEL_DIR))
            .replace("@ND@", str(ND_SRC / "nerd-dictation"))
            .replace("@PYBIN@", str(VENV / "bin" / "python"))
            .replace("@SIMTOOL@", sim_tool())
            .replace("@INPUTMETHOD@", input_method()))


# ---------------------------------------------------------------------------
# Utilitarios
# ---------------------------------------------------------------------------
class Runner:
    """Executa comandos com log em tempo real e suporte a cancelamento."""

    def __init__(self, log=None, stop=None):
        self.log = log or (lambda s: print(s, flush=True))
        self.stop = stop or (lambda: False)

    def run(self, cmd: list[str], check: bool = True, quiet: bool = False) -> subprocess.CompletedProcess:
        if not quiet:
            self.log("$ " + " ".join(str(c) for c in cmd))
        try:
            p = subprocess.Popen(cmd, stdout=subprocess.PIPE,
                                 stderr=subprocess.STDOUT, text=True,
                                 bufsize=1, errors="replace")
        except FileNotFoundError as exc:
            if check:
                raise RuntimeError(f"Comando nao encontrado: {cmd[0]}") from exc
            return subprocess.CompletedProcess(cmd, 127, "", str(exc))
        assert p.stdout is not None
        for line in p.stdout:
            if not quiet:
                self.log(line.rstrip("\n"))
        p.wait()
        cp = subprocess.CompletedProcess(cmd, p.returncode, "", "")
        if check and p.returncode != 0:
            raise RuntimeError(f"Comando falhou ({p.returncode}): {' '.join(cmd)}")
        return cp


def gsettings(schema: str, key: str, value: str | None = None, runner: Runner | None = None):
    r = runner or Runner()
    cmd = ["gsettings", "get", schema, key] if value is None else ["gsettings", "set", schema, key, value]
    return r.run(cmd, check=False, quiet=True)


def terminal_cmd(command: str) -> bool:
    script = f'{command}\necho\necho "Pressione ENTER para fechar."\nread -r _'
    for term, args in (
        ("gnome-terminal", ["--", "bash", "-c", script]),
        ("konsole", ["-e", "bash", "-c", script]),
        ("xfce4-terminal", ["-x", "bash", "-c", script]),
        ("tilix", ["-e", "bash", "-c", script]),
        ("kitty", ["bash", "-c", script]),
        ("xterm", ["-e", "bash", "-c", script]),
    ):
        exe = shutil.which(term)
        if exe:
            try:
                subprocess.Popen([exe] + args, start_new_session=True)
                return True
            except OSError:
                continue
    return False


# ---------------------------------------------------------------------------
# Etapas de instalacao
# ---------------------------------------------------------------------------
def ensure_dirs() -> None:
    for d in (BIN, DATA, DATA / "vosk", HOME / ".config" / "autostart",
              HOME / ".config" / "systemd" / "user"):
        d.mkdir(parents=True, exist_ok=True)


def package_installed(pkg: str) -> bool:
    """Verifica se o pacote ja esta instalado, para evitar pedir senha sem necessidade."""
    if SYSTEM.pm in ("apt", "dnf", "zypper"):
        cmd = ["dpkg", "-s", pkg] if SYSTEM.pm == "apt" else ["rpm", "-q", pkg]
    elif SYSTEM.pm == "pacman":
        cmd = ["pacman", "-Q", pkg]
    else:
        return False
    try:
        return subprocess.run(cmd, capture_output=True).returncode == 0
    except OSError:
        return False


def install_packages(selected: list[str], r: Runner) -> None:
    wanted: list[str] = []
    for feat in selected:
        wanted += PACKAGES.get(SYSTEM.pm, {}).get(feat, [])
    wanted += ["curl", "unzip"]  # dependencias comuns
    wanted = list(dict.fromkeys(wanted))
    if not wanted:
        r.log("! Gerenciador de pacotes nao identificado; instale manualmente os componentes.")
        return
    pkgs = [p for p in wanted if not package_installed(p)]
    if not pkgs:
        r.log("==> Todos os pacotes necessarios ja estao instalados.")
        return
    r.log(f"==> Pacotes a instalar ({SYSTEM.pm_label}): " + ", ".join(pkgs))
    priv, term = pm_install_cmd(pkgs)
    if not priv:
        return
    ok = True
    for cmd in priv:
        if shutil.which("pkexec"):
            try:
                cp = r.run(cmd, check=False)
                if cp.returncode == 0:
                    continue
                r.log("! pkexec falhou/foi cancelado; abrindo terminal para instalar.")
            except RuntimeError:
                pass
        ok = False
        break
    if not ok:
        joined = " && ".join(term)
        if terminal_cmd(joined):
            r.log("==> Terminal aberto. Digite sua senha e aguarde a instalacao terminar.")
            r.log("==> Quando terminar, clique em Instalar/Reparar novamente.")
            raise RuntimeError("Instalacao de pacotes requer senha (feita no terminal).")
        r.log("! Nao foi possivel abrir terminal. Rode manualmente:")
        r.log("  " + joined)
        raise RuntimeError("Instalacao de pacotes requer senha.")


def install_nerd_dictation(r: Runner) -> None:
    ND_SRC.parent.mkdir(parents=True, exist_ok=True)
    if (ND_SRC / "nerd-dictation").exists():
        r.log("==> nerd-dictation ja presente.")
        return
    r.log("==> Baixando nerd-dictation...")
    if shutil.which("git"):
        r.run(["git", "clone", "--depth", "1", ND_REPO, str(ND_SRC)], check=False)
    if not (ND_SRC / "nerd-dictation").exists():
        zip_path = DATA / "nerd-dictation.zip"
        req = Request("https://codeload.github.com/ideasman42/nerd-dictation/zip/refs/heads/master",
                      headers={"User-Agent": "WinTools"})
        with urlopen(req, timeout=60) as resp, open(zip_path, "wb") as fh:
            fh.write(resp.read())
        tmp = DATA / "_nd_unzip"
        shutil.rmtree(tmp, ignore_errors=True)
        with zipfile.ZipFile(zip_path) as zf:
            zf.extractall(tmp)
        roots = list(tmp.glob("nerd-dictation-*"))
        if not roots:
            raise RuntimeError("Falha ao obter nerd-dictation.")
        shutil.move(str(roots[0]), str(ND_SRC))
    nd = ND_SRC / "nerd-dictation"
    nd.chmod(0o755)
    r.log("==> nerd-dictation instalado.")


def patch_nerd_dictation(r: Runner) -> None:
    """ydotool antigo (0.1.x) usa --key-delay; versoes novas usam --next-delay."""
    nd = ND_SRC / "nerd-dictation"
    if not nd.exists() or not shutil.which("ydotool"):
        return
    cp = subprocess.run(["ydotool", "type", "--help"], capture_output=True, text=True)
    if "--next-delay" in (cp.stdout + cp.stderr):
        return
    text = nd.read_text(encoding="utf-8", errors="ignore")
    if '"--next-delay"' in text:
        nd.write_text(text.replace('"--next-delay"', '"--key-delay"'), encoding="utf-8")
        nd.chmod(0o755)
        r.log("==> Patch de compatibilidade ydotool aplicado (--key-delay).")


def install_vosk(r: Runner) -> None:
    py = VENV / "bin" / "python"
    if not py.exists():
        r.log("==> Criando ambiente virtual...")
        r.run([sys.executable, "-m", "venv", "--system-site-packages", str(VENV)], check=True)
    r.log("==> Instalando modulo VOSK...")
    r.run([str(VENV / "bin" / "pip"), "install", "--quiet", "--upgrade", "vosk"], check=True)
    cp = r.run([str(py), "-c", "import vosk; print(vosk.__version__)"], check=False, quiet=True)
    if cp.returncode != 0:
        r.run([str(VENV / "bin" / "pip"), "install", "--quiet", "--break-system-packages", "vosk"], check=False)
    r.log("==> VOSK pronto.")


def download_model(r: Runner, progress=None) -> None:
    if (MODEL_DIR / "final.mdl").exists():
        r.log("==> Modelo PT-BR ja instalado.")
        return
    zip_path = DATA / MODEL_ZIP_NAME
    if not zip_path.exists() or zip_path.stat().st_size < 1_000_000:
        r.log("==> Baixando modelo VOSK PT-BR (~31 MB)...")
        req = Request(MODEL_URL, headers={"User-Agent": "WinTools"})
        last = [0]
        with urlopen(req, timeout=180) as resp, open(zip_path, "wb") as fh:
            total = int(resp.headers.get("Content-Length", 0))
            while True:
                chunk = resp.read(65536)
                if not chunk:
                    break
                fh.write(chunk)
                if progress and total:
                    pct = min(100, int(fh.tell() * 100 / total))
                    if pct != last[0]:
                        last[0] = pct
                        progress(pct)
    tmp = DATA / "_model_unzip"
    shutil.rmtree(tmp, ignore_errors=True)
    with zipfile.ZipFile(zip_path) as zf:
        zf.extractall(tmp)
    roots = list(tmp.glob("vosk-model-*"))
    if not roots:
        raise RuntimeError("Falha ao descompactar modelo VOSK.")
    shutil.rmtree(MODEL_DIR, ignore_errors=True)
    shutil.move(str(roots[0]), str(MODEL_DIR))
    r.log("==> Modelo instalado em " + str(MODEL_DIR))


def write_scripts(r: Runner) -> None:
    (BIN / "dictation-toggle").write_text(render_script(DICTATION_SCRIPT), encoding="utf-8")
    (BIN / "ocr-area").write_text(OCR_SCRIPT, encoding="utf-8")
    for name in ("dictation-toggle", "ocr-area"):
        (BIN / name).chmod(0o755)
    unit = HOME / ".config" / "systemd" / "user" / "ydotoold.service"
    unit.write_text(YDOTOOLD_UNIT, encoding="utf-8")
    (HOME / ".config" / "autostart" / "wintools-copyq.desktop").write_text(
        COPYQ_DESKTOP, encoding="utf-8")
    r.log("==> Scripts e servicos de usuario escritos.")


def install_launcher(r: Runner) -> None:
    """Cria entrada no menu de aplicativos apontando para este arquivo."""
    apps = HOME / ".local" / "share" / "applications"
    apps.mkdir(parents=True, exist_ok=True)
    script = Path(__file__).resolve()
    desktop = apps / "wintools.desktop"
    desktop.write_text(
        "[Desktop Entry]\n"
        "Type=Application\n"
        "Name=WinTools\n"
        "Comment=Instalar ferramentas estilo Windows (Win+H, Win+Shift+T, Win+Shift+S, Win+V)\n"
        f"Exec=python3 {shlex.quote(str(script))}\n"
        "Icon=preferences-system\n"
        "Terminal=false\n"
        "Categories=System;Settings;\n",
        encoding="utf-8")
    r.log("==> Lancador criado: " + str(desktop))


def setup_services(r: Runner) -> None:
    r.run(["systemctl", "--user", "daemon-reload"], check=False, quiet=True)
    r.run(["systemctl", "--user", "enable", "--now", "ydotoold.service"], check=False, quiet=True)
    if shutil.which("copyq"):
        r.run(["pgrep", "-f", "copyq -s"], check=False, quiet=True)
        cp = r.run(["pgrep", "-f", "[c]opyq -s"], check=False, quiet=True)
        if cp.returncode != 0:
            subprocess.Popen(["copyq", "--start-server"], start_new_session=True,
                             stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
            time.sleep(1.2)
    r.log("==> Servicos de usuario iniciados.")


def setup_keybindings(r: Runner) -> None:
    if not SYSTEM.is_gnome:
        r.log("! Ambiente nao-GNOME: atalhos devem ser definidos manualmente nas configuracoes do DE.")
        return
    if not shutil.which("gsettings"):
        r.log("! gsettings indisponivel; atalhos nao configurados.")
        return
    r.log("==> Configurando atalhos no GNOME...")

    # Win+H nao pode minimizar a janela
    gsettings("org.gnome.desktop.wm.keybindings", "minimize", "[]", r)

    # Win+Shift+S = captura de tela (print/recorte), como no Windows
    gsettings("org.gnome.shell.keybindings", "show-screenshot-ui",
              "['Print', '<Super><Shift>s']", r)

    # Win+V era usado pela bandeja de mensagens
    tray = gsettings("org.gnome.shell.keybindings", "toggle-message-tray", runner=r).stdout.strip()
    if "<Super>v" in tray:
        gsettings("org.gnome.shell.keybindings", "toggle-message-tray", "['<Super>m']", r)

    cur = gsettings("org.gnome.settings-daemon.plugins.media-keys",
                    "custom-keybindings", runner=r).stdout.strip()
    paths: list[str] = []
    if cur.startswith("[") and cur.endswith("]"):
        paths = [p.strip().strip("'") for p in cur[1:-1].split(",") if p.strip()]
    ours = {f"/org/gnome/settings-daemon/plugins/media-keys/custom-keybindings/{k}/"
            for k in (KB_DICT, KB_OCR, KB_CLIP)}
    paths = [p for p in paths if p not in ours and "screenshot-snip" not in p]
    for k in (KB_DICT, KB_OCR, KB_CLIP):
        paths.append(f"/org/gnome/settings-daemon/plugins/media-keys/custom-keybindings/{k}/")
    gsettings("org.gnome.settings-daemon.plugins.media-keys", "custom-keybindings",
              "[" + ", ".join("'" + p + "'" for p in paths) + "]", r)

    entries = [
        (KB_DICT, "Ditado (Win+H)", str(BIN / "dictation-toggle"), "<Super>h"),
        (KB_OCR, "Extrair texto da tela (Win+Shift+T)", str(BIN / "ocr-area"), "<Super><Shift>t"),
        (KB_CLIP, "Historico da area de transferencia (Win+V)", "copyq toggle", "<Super>v"),
    ]
    for key, name, command, binding in entries:
        schema_path = KB_SCHEMA + ":" + KB_BASE + key + "/"
        gsettings(schema_path, "name", f"'{name}'", r)
        gsettings(schema_path, "command", f"'{command}'", r)
        gsettings(schema_path, "binding", f"'{binding}'", r)
    r.log("==> Atalhos: Win+H / Win+Shift+T (OCR) / Win+Shift+S (print) / Win+V.")


def cleanup_old(r: Runner) -> None:
    """Remove sobras das tentativas anteriores (seguro)."""
    for p in (HOME / ".config" / "autostart" / "voz-rapida.desktop", HOME / 'te"'):
        if p.exists():
            try:
                p.unlink()
                r.log("==> Removido: " + str(p))
            except OSError:
                pass


def install_all(selected: list[str], r: Runner, progress=None, stop=None) -> None:
    if stop is None:
        stop = lambda: False
    ensure_dirs()
    cleanup_old(r)
    if stop():
        return
    install_packages(selected, r)
    if stop():
        return
    if "dictation" in selected:
        install_nerd_dictation(r)
        patch_nerd_dictation(r)
        install_vosk(r)
        download_model(r, progress)
    if stop():
        return
    if "ocr" in selected or "dictation" in selected or "clipboard" in selected:
        write_scripts(r)
        setup_services(r)
    install_launcher(r)
    setup_keybindings(r)
    r.log("==> Concluido. Use --check para confirmar.")


# ---------------------------------------------------------------------------
# Verificacao
# ---------------------------------------------------------------------------
def check_all() -> list[tuple[str, bool, str]]:
    items: list[tuple[str, bool, str]] = []

    def item(label: str, ok: bool, detail: str = "") -> None:
        items.append((label, ok, detail))

    item("Gerenciador de pacotes", SYSTEM.pm != "unknown", SYSTEM.pm_label)
    item("Sistema / sessao", True, f"{SYSTEM.pretty_name} | {SYSTEM.de} | {SYSTEM.session}")

    tess = shutil.which("tesseract")
    langs = ""
    if tess:
        cp = subprocess.run([tess, "--list-langs"], capture_output=True, text=True)
        langs = " ".join(cp.stdout.split())
    short = ", ".join(x for x in langs.split() if x in ("por", "eng", "osd")) or (
        "instalado" if tess else "ausente")
    item("Tesseract + idioma PT", bool(tess and "por" in langs), short)
    item("CopyQ", bool(shutil.which("copyq")), shutil.which("copyq") or "ausente")
    cpq = subprocess.run(["pgrep", "-f", "[c]opyq -s"], capture_output=True)
    item("CopyQ em execucao", cpq.returncode == 0, "servidor ativo" if cpq.returncode == 0 else "servidor parado")
    item("Sox / ydotool", bool(shutil.which("sox") and shutil.which("ydotool")),
         f"sox={bool(shutil.which('sox'))} ydotool={bool(shutil.which('ydotool'))}")

    nd = ND_SRC / "nerd-dictation"
    py = VENV / "bin" / "python"
    item("nerd-dictation", nd.exists(), str(nd))
    vosk_ok = False
    if py.exists():
        cp = subprocess.run([str(py), "-c", "import vosk"], capture_output=True)
        vosk_ok = cp.returncode == 0
    item("Modulo VOSK", vosk_ok, "ok" if vosk_ok else "ausente")
    item("Modelo PT-BR", (MODEL_DIR / "final.mdl").exists(), str(MODEL_DIR))

    for name in ("dictation-toggle", "ocr-area"):
        p = BIN / name
        item("Script " + name, p.exists() and os.access(p, os.X_OK), str(p))

    sock = any(os.path.exists(s) for s in ("/run/ydotool/socket", "/tmp/.ydotool_socket"))
    item("ydotoold (digitar no Wayland)", sock, "socket ativo" if sock else "socket ausente")

    if SYSTEM.is_gnome:
        for key, expected, label in (
            (KB_DICT, "<Super>h", "Atalho Win+H"),
            (KB_OCR, "<Super><Shift>t", "Atalho Win+Shift+T (OCR)"),
            (KB_CLIP, "<Super>v", "Atalho Win+V"),
        ):
            cp = subprocess.run(["gsettings", "get",
                                 KB_SCHEMA + ":" + KB_BASE + key + "/", "binding"],
                                capture_output=True, text=True)
            val = cp.stdout.strip().strip("'")
            item(label, val == expected, val or "nao definido")
        shot = subprocess.run(
            ["gsettings", "get", "org.gnome.shell.keybindings", "show-screenshot-ui"],
            capture_output=True, text=True,
        ).stdout
        item("Atalho Win+Shift+S (print)",
             "<Super><Shift>s" in shot or "<Shift><Super>s" in shot, shot.strip())
        cp = subprocess.run(["gsettings", "get", "org.gnome.desktop.wm.keybindings", "minimize"],
                            capture_output=True, text=True)
        item("Win+H livre (nao minimiza)", "h" not in cp.stdout.lower(), cp.stdout.strip())
    else:
        item("Atalhos", False, "configuracao manual necessaria em " + SYSTEM.de)
    return items


def print_check() -> int:
    items = check_all()
    fails = 0
    for label, ok, detail in items:
        print(f"[{'OK ' if ok else 'FALTA'}] {label}" + (f" - {detail}" if detail else ""))
        if not ok:
            fails += 1
    print(f"\n{len(items) - fails}/{len(items)} itens OK")
    return 0


def cli_install() -> int:
    r = Runner()
    try:
        install_all(list(FEATURES), r)
    except RuntimeError as exc:
        print("ERRO: " + str(exc), file=sys.stderr)
        return 1
    return print_check()


# ---------------------------------------------------------------------------
# Interface grafica (GTK3)
# ---------------------------------------------------------------------------
def build_gui(tab: int = 1) -> int:
    import gi  # noqa: PLC0415
    gi.require_version("Gtk", "3.0")
    from gi.repository import Gtk, GLib, Pango  # noqa: PLC0415

    class App(Gtk.Window):
        def __init__(self):
            super().__init__(title=f"WinTools {VERSION} - ferramentas Windows no Linux")
            self.set_default_size(880, 680)
            self.set_border_width(16)
            self.stop_flag = False
            self.busy = False
            self.worker: threading.Thread | None = None

            head = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=8)
            self.add(head)

            title = Gtk.Label()
            title.set_markup("<b>WinTools</b>  -  Win+H / Win+Shift+T / Win+Shift+S / Win+V")
            title.set_xalign(0)
            head.pack_start(title, False, False, 0)

            info = Gtk.Label(label=(f"Distro: {SYSTEM.pretty_name}  |  Pacotes: {SYSTEM.pm_label}"
                                    f"  |  Ambiente: {SYSTEM.de}  |  Sessao: {SYSTEM.session}"))
            info.set_xalign(0)
            info.set_line_wrap(True)
            head.pack_start(info, False, False, 0)

            nb = Gtk.Notebook()
            head.pack_start(nb, True, True, 8)

            # --- Painel ---
            panel = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=10)
            nb.append_page(panel, Gtk.Label(label="Painel"))

            frame = Gtk.Frame(label="O que instalar / reparar")
            box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=4)
            box.set_border_width(10)
            frame.add(box)
            self.checks: dict[str, Gtk.CheckButton] = {}
            for key, label in FEATURES.items():
                cb = Gtk.CheckButton(label=label)
                cb.set_active(True)
                box.pack_start(cb, False, False, 0)
                self.checks[key] = cb
            panel.pack_start(frame, False, False, 0)

            btns = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=8)
            self.btn_check = Gtk.Button(label="Verificar")
            self.btn_install = Gtk.Button(label="Instalar / Reparar")
            self.btn_test = Gtk.Button(label="Testar microfone (5s)")
            self.btn_stop = Gtk.Button(label="Parar")
            self.btn_stop.set_sensitive(False)
            self.btn_check.connect("clicked", lambda *_: self.start(self._task_check))
            self.btn_install.connect("clicked", lambda *_: self.start(self._task_install))
            self.btn_test.connect("clicked", lambda *_: self.start(self._task_test))
            self.btn_stop.connect("clicked", self.on_stop)
            for b in (self.btn_check, self.btn_install, self.btn_test, self.btn_stop):
                btns.pack_start(b, False, False, 0)
            panel.pack_start(btns, False, False, 0)

            self.progress = Gtk.ProgressBar()
            panel.pack_start(self.progress, False, False, 0)

            sw = Gtk.ScrolledWindow()
            sw.set_hexpand(True)
            sw.set_vexpand(True)
            self.store = Gtk.ListStore(str, str, str)
            self.tree = Gtk.TreeView(model=self.store)
            for i, (col, title) in enumerate((("0", "OK"), ("1", "Item"), ("2", "Detalhe"))):
                renderer = Gtk.CellRendererText()
                if i == 0:
                    renderer.set_property("foreground", "#1a7f37")
                column = Gtk.TreeViewColumn(title, renderer, text=i)
                column.set_resizable(True)
                self.tree.append_column(column)
            sw.add(self.tree)
            panel.pack_start(sw, True, True, 0)

            logframe = Gtk.Frame(label="Log")
            logbox = Gtk.Box(orientation=Gtk.Orientation.VERTICAL)
            self.logview = Gtk.TextView()
            self.logview.set_editable(False)
            self.logview.set_monospace(True)
            self.logview.set_wrap_mode(Gtk.WrapMode.WORD_CHAR)
            self.logbuf = self.logview.get_buffer()
            logbox.pack_start(self.logview, True, True, 0)
            logframe.add(logbox)
            logframe.set_size_request(-1, 170)
            panel.pack_start(logframe, False, False, 0)

            # --- Como usar ---
            how = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=10)
            how.set_border_width(12)
            nb.append_page(how, Gtk.Label(label="Como usar"))
            lbl = Gtk.Label()
            lbl.set_markup("""<b>1) Ditado - Win+H</b>
Abra um campo de texto (Bloco de Notas, navegador, etc).
Pressione <b>Win+H</b>: aparece "Ouvindo...". Fale.
Pressione <b>Win+H</b> de novo: o texto é digitado no campo ativo.
Se nada aparecer, clique no campo de texto antes de pressionar Win+H.

<b>2) Extrair texto da tela - Win+Shift+T</b>
Pressione <b>Win+Shift+T</b>, selecione a área com o mouse.
O texto reconhecido é copiado: cole com <b>Ctrl+V</b>.

<b>3) Print / recorte - Win+Shift+S</b>
Pressione <b>Win+Shift+S</b> (ou <b>Print</b>) para recortar a tela, como no Windows.

<b>4) Histórico - Win+V</b>
Pressione <b>Win+V</b> para abrir o histórico do CopyQ.
Clique em um item para recolocá-lo na área de transferência.

<b>Dicas</b>
- Use "Verificar" para ver o que falta.
- Use "Testar microfone (5s)" para conferir reconhecimento sem digitar.
- Se um atalho não responder, faça logoff/login uma vez.
- O modelo PT é offline: seus áudios não saem do computador.
""")
            lbl.set_line_wrap(True)
            lbl.set_xalign(0)
            lbl.set_selectable(True)
            how.pack_start(lbl, False, False, 0)

            btn_shortcuts = Gtk.Button(label="Abrir configurações de atalhos do sistema")
            btn_shortcuts.connect("clicked", self.on_open_shortcuts)
            how.pack_start(btn_shortcuts, False, False, 0)

            # --- Sobre ---
            about = Gtk.Label()
            about.set_markup(f"""<b>WinTools {VERSION}</b>\n\n
Instalador/reparador das ferramentas estilo Windows para GNOME em
Ubuntu/Debian/Zorin (apt), Fedora (dnf), Arch/CachyOS/Manjaro (pacman)
e openSUSE (zypper).\n\n
Componentes: nerd-dictation + VOSK (offline), Tesseract OCR e CopyQ.\n\n
Código: <b>{GLib.markup_escape_text(str(Path(__file__).resolve()))}</b>""")
            about.set_line_wrap(True)
            about.set_xalign(0)
            nb.append_page(about, Gtk.Label(label="Sobre"))

            self.nb = nb
            self.connect("destroy", Gtk.main_quit)
            self.refresh()

        # --- log / status ---
        def log(self, text: str) -> None:
            GLib.idle_add(self._append_log, str(text).rstrip("\n"))

        def _append_log(self, text: str) -> None:
            end = self.logbuf.get_end_iter()
            self.logbuf.insert(end, text + "\n")
            mark = self.logbuf.get_insert()
            self.logbuf.place_cursor(self.logbuf.get_end_iter())
            self.logview.scroll_to_mark(mark, 0.0, False, 0.0, 0.0)

        def set_progress(self, pct: int) -> None:
            GLib.idle_add(self.progress.set_fraction, min(1.0, max(0.0, pct / 100.0)))

        def refresh(self) -> None:
            self.store.clear()
            for label, ok, detail in check_all():
                self.store.append(("OK" if ok else "!", label, detail))

        def set_busy(self, busy: bool) -> None:
            self.busy = busy
            for b in (self.btn_check, self.btn_install, self.btn_test):
                b.set_sensitive(not busy)
            self.btn_stop.set_sensitive(busy)

        def start(self, target) -> None:
            if self.busy:
                return
            self.stop_flag = False
            self.set_busy(True)
            self.log("--- " + target.__name__ + " ---")
            self.worker = threading.Thread(target=self._wrap, args=(target,), daemon=True)
            self.worker.start()

        def _wrap(self, target) -> None:
            try:
                target()
            except Exception as exc:  # noqa: BLE001
                self.log("ERRO: " + str(exc))
            finally:
                GLib.idle_add(self.set_busy, False)
                GLib.idle_add(self.refresh)
                GLib.idle_add(self.progress.set_fraction, 0.0)

        def selected(self) -> list[str]:
            return [k for k, cb in self.checks.items() if cb.get_active()]

        def _task_check(self) -> None:
            self.log("Verificacao concluida. Veja a tabela acima.")

        def _task_install(self) -> None:
            r = Runner(log=self.log, stop=lambda: self.stop_flag)
            install_all(self.selected(), r, progress=self.set_progress,
                        stop=lambda: self.stop_flag)

        def _task_test(self) -> None:
            py = VENV / "bin" / "python"
            nd = ND_SRC / "nerd-dictation"
            if not py.exists() or not nd.exists():
                self.log("Instale/repare o ditado antes de testar.")
                return
            self.log("Fale algo durante 5 segundos (reconhecimento aparecera aqui)...")
            model = str(MODEL_DIR)
            cmd = [str(py), str(nd), "begin", "--vosk-model-dir=" + model,
                   "--input=" + input_method(), "--output=STDOUT",
                   "--defer-output", "--timeout=5", "--verbose=1"]
            try:
                p = subprocess.Popen(cmd, stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                                     text=True, bufsize=1, errors="replace")
                assert p.stdout is not None
                deadline = time.time() + 9
                for line in p.stdout:
                    self.log(line.rstrip("\n"))
                    if time.time() > deadline:
                        p.terminate()
                        break
            except Exception as exc:  # noqa: BLE001
                self.log("ERRO no teste: " + str(exc))

        def on_stop(self, *_args) -> None:
            self.stop_flag = True
            self.log("Cancelamento solicitado...")

        def on_open_shortcuts(self, *_args) -> None:
            for exe, args in (("gnome-control-center", ["keyboard"]),
                              ("systemsettings5", []),
                              ("xfce4-settings-manager", [])):
                if shutil.which(exe):
                    subprocess.Popen([exe] + args, start_new_session=True,
                                     stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
                    return
            self.log("Nao foi possivel abrir as configuracoes de atalhos deste ambiente.")

    try:
        win = App()
        win.show_all()
        win.nb.set_current_page(max(0, min(tab - 1, win.nb.get_n_pages() - 1)))
    except Exception as exc:  # noqa: BLE001
        print("ERRO ao abrir interface: " + str(exc), file=sys.stderr)
        return 1
    Gtk.main()
    return 0


# ---------------------------------------------------------------------------
def main() -> int:
    args = sys.argv[1:]
    if "--check" in args:
        return print_check()
    if "--install" in args:
        return cli_install()
    if "--version" in args or "-V" in args:
        print(VERSION)
        return 0
    tab = 1
    for arg in args:
        if arg.startswith("--tab="):
            try:
                tab = int(arg.split("=", 1)[1])
            except ValueError:
                pass
    if "--help" in args or "-h" in args:
        print(__doc__)
        return 0
    return build_gui(tab)


if __name__ == "__main__":
    raise SystemExit(main())
