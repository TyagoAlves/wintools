#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
WinTools - instalar/configurar ferramentas estilo Windows no Linux.

Instala e repara:
  * Win+H       -> ditado voz -> texto (faster-whisper offline + janela flutuante)
  * Win+Shift+S -> captura estilo Windows 11 (retangular, janela, tela inteira, livre, OCR)
  * Win+Shift+T -> extrator de texto interativo (OCR por+eng)
  * Win+V       -> historico da area de transferencia (janela flutuante estilo Windows 11)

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

VERSION = "2.0.0"
HOME = Path.home()
DATA = HOME / ".local" / "share" / "wintools"
BIN = HOME / ".local" / "bin"
MODEL_DIR = DATA / "vosk" / "model"
ND_SRC = DATA / "nerd-dictation-src"
VENV = DATA / "nerd-dictation-venv"

WHISPER_DIR = DATA / "whisper-models"
WHISPER_DEFAULT_MODEL = "small"
CONFIG_DIR = HOME / ".config" / "wintools"
DICT_CONFIG = CONFIG_DIR / "dictation.json"
CLIP_DIR = DATA / "clipboard"
ICON_FILE = HOME / ".local" / "share" / "icons" / "hicolor" / "256x256" / "apps" / "wintools.png"


def find_icon_path() -> Path | None:
    """Localiza o icone oficial PNG do WinTools."""
    for candidate in (
        Path(__file__).resolve().parent / "wintools.png",
        ICON_FILE,
        Path("/usr/share/icons/hicolor/256x256/apps/wintools.png"),
    ):
        if candidate.is_file():
            return candidate
    return None

KB_DICT = "dictation-toggle"
KB_SNIP = "wintools-snip"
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
        "ocr": ["tesseract-ocr", "tesseract-ocr-por", "tesseract-ocr-eng", "python3-gi-cairo", "wl-clipboard", "xclip", "x11-utils"],
        "clipboard": ["python3-gi-cairo", "xdotool", "ydotool", "wl-clipboard", "xclip", "x11-utils"],
        "dictation": ["sox", "xdotool", "ydotool", "xclip", "wl-clipboard", "python3-gi-cairo", "python3-venv", "python3-pip"],
    },
    "dnf": {
        "ocr": ["tesseract", "tesseract-langpack-por", "tesseract-langpack-eng", "python3-cairo", "wl-clipboard", "xclip"],
        "clipboard": ["python3-cairo", "xdotool", "ydotool", "wl-clipboard", "xclip"],
        "dictation": ["sox", "xdotool", "ydotool", "xclip", "wl-clipboard", "python3-cairo", "python3-pip"],
    },
    "pacman": {
        "ocr": ["tesseract", "tesseract-data-por", "tesseract-data-eng", "python-cairo", "wl-clipboard", "xclip"],
        "clipboard": ["python-cairo", "xdotool", "ydotool", "wl-clipboard", "xclip"],
        "dictation": ["sox", "xdotool", "ydotool", "xclip", "wl-clipboard", "python-cairo", "python"],
    },
    "zypper": {
        "ocr": ["tesseract", "tesseract-ocr-por", "tesseract-ocr-eng", "python3-cairo", "wl-clipboard", "xclip"],
        "clipboard": ["python3-cairo", "xdotool", "ydotool", "wl-clipboard", "xclip"],
        "dictation": ["sox", "xdotool", "ydotool", "xclip", "wl-clipboard", "python3-cairo", "python3-pip"],
    },
    "unknown": {"ocr": [], "clipboard": [], "dictation": []},
}

FEATURES = {
    "dictation": "Ditado (Win+H)",
    "ocr": "Captura e OCR (Win+Shift+S / Win+Shift+T)",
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
DICTATION_APP_SCRIPT = r'''#!@PYBIN@
# -*- coding: utf-8 -*-
"""WinTools - ditado por voz offline (faster-whisper + Silero VAD + janela flutuante Win+H)."""
from __future__ import annotations

import collections
import json
import math
import os
import queue
import re
import shutil
import signal
import socket
import subprocess
import sys
import threading
import time
from pathlib import Path

os.environ.setdefault("LANG", "pt_BR.UTF-8")
os.environ.setdefault("LC_CTYPE", os.environ["LANG"])

import cairo
import gi
import numpy as np

gi.require_version("Gtk", "3.0")
gi.require_version("Gdk", "3.0")
gi.require_version("Pango", "1.0")
gi.require_version("PangoCairo", "1.0")
from gi.repository import Gdk, GLib, Gtk, Pango, PangoCairo  # noqa: E402

SAMPLE_RATE = 16000
FRAME_SAMPLES = 512  # 32 ms @ 16 kHz (nativo do Silero VAD v6)
FRAME_BYTES = FRAME_SAMPLES * 2
CONTEXT_SAMPLES = 64
PREROLL_FRAMES = 10  # ~320 ms
ONSET_FRAMES = 2
MIN_SPEECH_SEC = 0.30
PAUSE_COMMIT_SEC = 0.60
LONG_SPEECH_SEC = 4.50
LONG_PAUSE_SEC = 0.22
MAX_SPEECH_SEC = 8.00
AUTO_PAUSE_SEC = 15.0
IDLE_EXIT_SEC = 600  # 10 min oculto -> libera RAM

WHISPER_DIR = Path("@WHISPER_DIR@")
WINTOOLS_PY = Path("@WINTOOLS_PY@")
CONFIG_PATH = Path.home() / ".config" / "wintools" / "dictation.json"
LOG_PATH = Path.home() / ".cache" / "wintools-dictation.log"
RUNTIME_DIR = Path(os.environ.get("XDG_RUNTIME_DIR") or f"/run/user/{os.getuid()}")
SOCK_PATH = RUNTIME_DIR / "wintools-dictation.sock"

MODEL_CHOICES = (
    ("base", "Rápido (Base — ~145 MB)"),
    ("small", "Equilibrado (Small — ~484 MB)"),
    ("turbo", "Alta precisão (Turbo — ~1,6 GB)"),
)

DEFAULT_CONFIG = {
    "model": "small",
    "auto_punct": True,
    "language": "pt",
}

HALLUCINATION_RE = re.compile(
    r"^\s*("
    r"obrigad[oa]s?\s+por\s+assistir[.!]*|"
    r"legendas?\s+pel[ao]\s+comunidade.*|"
    r"inscreva-?se\s+no\s+canal.*|"
    r"deixe\s+seu\s+like.*|"
    r"amara\.org.*|"
    r"subtitles?\s+by.*|"
    r"transcri[cç][aã]o\s+e\s+legendas?.*|"
    r"m[uú]sica"
    r")\s*$",
    re.IGNORECASE,
)

MODERN_TERMINALS = (
    "gnome-terminal", "konsole", "xfce4-terminal", "tilix", "kitty",
    "alacritty", "terminator", "wezterm", "ghostty", "sakura", "guake",
    "tilda", "rio", "contour", "foot", "tabby", "hyper",
)
LEGACY_TERMINALS = ("xterm", "urxvt", "rxvt", "st-256color")


def log_line(msg: str) -> None:
    try:
        LOG_PATH.parent.mkdir(parents=True, exist_ok=True)
        ts = time.strftime("%Y-%m-%d %H:%M:%S")
        with open(LOG_PATH, "a", encoding="utf-8") as fh:
            fh.write(f"[{ts}] {msg}\n")
    except OSError:
        pass


def load_config() -> dict:
    cfg = dict(DEFAULT_CONFIG)
    try:
        data = json.loads(CONFIG_PATH.read_text(encoding="utf-8"))
        if isinstance(data, dict):
            if data.get("model") in {m for m, _ in MODEL_CHOICES}:
                cfg["model"] = data["model"]
            if isinstance(data.get("auto_punct"), bool):
                cfg["auto_punct"] = data["auto_punct"]
            if isinstance(data.get("language"), str) and data["language"].strip():
                cfg["language"] = data["language"].strip()
    except Exception:
        pass
    return cfg


def save_config(cfg: dict) -> None:
    try:
        CONFIG_PATH.parent.mkdir(parents=True, exist_ok=True)
        CONFIG_PATH.write_text(json.dumps(cfg, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    except OSError:
        pass


def is_wayland() -> bool:
    sess = (os.environ.get("XDG_SESSION_TYPE") or "").lower()
    if sess == "x11":
        return False
    return sess == "wayland" or bool(os.environ.get("WAYLAND_DISPLAY"))


def detect_audio_cmd() -> tuple[str, list[str]]:
    if shutil.which("pw-cat") and (RUNTIME_DIR / "pipewire-0").exists():
        return "PW-CAT", [
            "pw-cat", "--record", "--format=s16",
            "--rate", str(SAMPLE_RATE), "--channels=1",
            "--latency=30ms", "-",
        ]
    if shutil.which("parec"):
        return "PAREC", [
            "parec", "--record",
            f"--rate={SAMPLE_RATE}", "--channels=1",
            "--format=s16ne", "--latency-msec=30",
        ]
    if shutil.which("pw-cat"):
        return "PW-CAT", [
            "pw-cat", "--record", "--format=s16",
            "--rate", str(SAMPLE_RATE), "--channels=1",
            "--latency=30ms", "-",
        ]
    return "SOX", [
        "sox", "-q", "-V1", "-d", "--buffer", "1000",
        "-r", str(SAMPLE_RATE), "-b", "16", "-e", "signed-integer",
        "-c", "1", "-t", "raw", "-L", "-",
    ]


def ensure_ydotoold_socket() -> None:
    for s in ("/run/ydotool/socket", "/tmp/.ydotool_socket"):
        if os.path.exists(s):
            os.environ["YDOTOOL_SOCKET"] = s
            return
    subprocess.run(
        ["systemctl", "--user", "start", "ydotoold.service"],
        stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, check=False,
    )
    time.sleep(0.4)
    for s in ("/run/ydotool/socket", "/tmp/.ydotool_socket"):
        if os.path.exists(s):
            os.environ["YDOTOOL_SOCKET"] = s
            return


CLIP_SOCK_PATH = RUNTIME_DIR / "wintools-clipboard.sock"


def _clip_daemon_pause(paused: bool) -> None:
    """Pausa ou retoma o monitoramento do historico Win+V via socket Unix."""
    if not CLIP_SOCK_PATH.exists():
        return
    try:
        s = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
        s.settimeout(0.3)
        try:
            s.connect(str(CLIP_SOCK_PATH))
            s.sendall((b"pause\n" if paused else b"resume\n"))
            s.recv(64)
        finally:
            s.close()
    except OSError:
        pass


def insert_text(text: str) -> None:
    """Insere texto UTF-8 preservando acentos PT-BR sem poluir o historico Win+V."""
    if not text:
        return

    if not is_wayland():
        if shutil.which("xclip") and shutil.which("xdotool"):
            wclass = ""
            try:
                wid_cp = subprocess.run(["xdotool", "getactivewindow"], capture_output=True, text=True, timeout=1.0)
                wid = wid_cp.stdout.strip()
                if wid and shutil.which("xprop"):
                    xp = subprocess.run(["xprop", "-id", wid, "WM_CLASS"], capture_output=True, text=True, timeout=1.0)
                    wclass = xp.stdout.lower()
            except Exception:
                pass

            if any(t in wclass for t in LEGACY_TERMINALS):
                subprocess.run(
                    ["xdotool", "type", "--clearmodifiers", "--delay", "12", "--", text],
                    stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, check=False,
                )
                return

            prev_bytes: bytes | None = None
            _clip_daemon_pause(True)
            try:
                tgt = subprocess.run(
                    ["xclip", "-selection", "clipboard", "-o", "-t", "TARGETS"],
                    capture_output=True, timeout=1.0, check=False,
                )
                tgt_txt = tgt.stdout.decode("utf-8", "ignore") if tgt.returncode == 0 else ""
                if ("UTF8_STRING" in tgt_txt or "text/plain" in tgt_txt) and "image/" not in tgt_txt:
                    old = subprocess.run(
                        ["xclip", "-selection", "clipboard", "-o", "-t", "UTF8_STRING"],
                        capture_output=True, timeout=1.0, check=False,
                    )
                    if old.returncode != 0:
                        old = subprocess.run(
                            ["xclip", "-selection", "clipboard", "-o"],
                            capture_output=True, timeout=1.0, check=False,
                        )
                    if old.returncode == 0:
                        prev_bytes = old.stdout

                # SEMPRE redirecionar stdout/stderr para DEVNULL: xclip faz fork de daemon
                subprocess.run(
                    ["xclip", "-selection", "clipboard", "-i"],
                    input=text.encode("utf-8"),
                    stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                    close_fds=True, timeout=2.0, check=False,
                )
                time.sleep(0.06)
                shortcut = "ctrl+shift+v" if any(t in wclass for t in MODERN_TERMINALS) else "ctrl+v"
                subprocess.run(
                    ["xdotool", "key", "--clearmodifiers", shortcut],
                    stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                    timeout=2.0, check=False,
                )
                time.sleep(0.28)
                if prev_bytes is not None:
                    subprocess.run(
                        ["xclip", "-selection", "clipboard", "-i"],
                        input=prev_bytes,
                        stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                        close_fds=True, timeout=2.0, check=False,
                    )
            finally:
                time.sleep(0.08)
                _clip_daemon_pause(False)
            return

        if shutil.which("xdotool"):
            subprocess.run(
                ["xdotool", "type", "--clearmodifiers", "--delay", "12", "--", text],
                stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, check=False,
            )
            return
    else:
        ensure_ydotoold_socket()
        if shutil.which("wl-copy") and shutil.which("ydotool"):
            prev_bytes = None
            _clip_daemon_pause(True)
            try:
                if shutil.which("wl-paste"):
                    lt = subprocess.run(["wl-paste", "--list-types"], capture_output=True, timeout=1.0, check=False)
                    lt_txt = lt.stdout.decode("utf-8", "ignore") if lt.returncode == 0 else ""
                    if "text/plain" in lt_txt and "image/" not in lt_txt:
                        old = subprocess.run(["wl-paste", "--no-newline"], capture_output=True, timeout=1.0, check=False)
                        if old.returncode == 0:
                            prev_bytes = old.stdout

                subprocess.run(
                    ["wl-copy"],
                    input=text.encode("utf-8"),
                    stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                    close_fds=True, timeout=2.0, check=False,
                )
                time.sleep(0.06)
                help_cp = subprocess.run(["ydotool", "key", "--help"], capture_output=True, text=True, timeout=1.0)
                if "--repeat" in (help_cp.stdout + help_cp.stderr):
                    cmd = ["ydotool", "key", "--delay", "0", "ctrl+v"]
                else:
                    cmd = ["ydotool", "key", "29:1", "47:1", "47:0", "29:0"]
                subprocess.run(cmd, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, timeout=2.0, check=False)
                time.sleep(0.28)
                if prev_bytes is not None:
                    subprocess.run(
                        ["wl-copy"],
                        input=prev_bytes,
                        stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                        close_fds=True, timeout=2.0, check=False,
                    )
            finally:
                time.sleep(0.08)
                _clip_daemon_pause(False)
            return

        if shutil.which("ydotool"):
            subprocess.run(
                ["ydotool", "type", "--key-delay", "5", "--", text],
                stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, check=False,
            )
            return

    log_line("warn: nenhuma ferramenta de insercao disponivel")


def _norm_compare(s: str) -> str:
    return re.sub(r"[^\w]+", " ", s.lower()).strip()


def clean_transcription(raw: str, prev_prompt: str, auto_punct: bool) -> str:
    text = re.sub(r"\s+", " ", raw.replace("\r", " ").replace("\n", " ")).strip()
    if not text:
        return ""
    if HALLUCINATION_RE.match(text):
        return ""
    norm = _norm_compare(text)
    if not norm:
        return ""
    if prev_prompt and norm == _norm_compare(prev_prompt):
        return ""
    if not auto_punct:
        text = re.sub(r"[.,!?;:…]+", "", text)
        text = re.sub(r"\s+", " ", text).strip()
    return text


class StreamingSileroVAD:
    """Wrapper streaming do Silero VAD v6 embutido no faster-whisper, com fallback RMS."""

    def __init__(self) -> None:
        self._vad = None
        self._noise_floor = 0.008
        self.reset()
        try:
            from faster_whisper import vad as fw_vad
            self._vad = fw_vad.get_vad_model()
        except Exception as exc:
            log_line(f"warn: SileroVAD indisponivel, usando fallback RMS: {exc}")
            self._vad = None

    def reset(self) -> None:
        self._h = np.zeros((1, 1, 128), dtype="float32")
        self._c = np.zeros((1, 1, 128), dtype="float32")
        self._context = np.zeros((1, CONTEXT_SAMPLES), dtype="float32")

    def is_speech(self, frame: np.ndarray, rms: float) -> tuple[bool, float]:
        if self._vad is not None:
            try:
                x = np.concatenate([self._context, frame.reshape(1, FRAME_SAMPLES)], axis=1)
                out, self._h, self._c = self._vad.session.run(
                    None, {"input": x, "h": self._h, "c": self._c}
                )
                self._context = frame[-CONTEXT_SAMPLES:].reshape(1, CONTEXT_SAMPLES).astype("float32", copy=True)
                prob = float(np.asarray(out).reshape(-1)[0])
                return prob >= 0.45, prob
            except Exception as exc:
                log_line(f"warn: falha no SileroVAD, alternando para RMS: {exc}")
                self._vad = None

        # Fallback adaptativo por energia RMS
        if rms < self._noise_floor * 1.8:
            self._noise_floor = self._noise_floor * 0.96 + rms * 0.04
        thr = max(0.018, self._noise_floor * 2.8)
        return rms >= thr, min(1.0, rms / (thr * 2.0))


class DictationEngine:
    def __init__(self, on_state, on_preview, on_level) -> None:
        self.on_state = on_state
        self.on_preview = on_preview
        self.on_level = on_level

        self.cfg = load_config()
        self.lock = threading.Lock()
        self.model = None
        self.model_name_loaded = ""
        self.model_loading = False
        self.model_gen = 0

        self.state = "hidden"  # hidden | loading | listening | transcribing | paused
        self.want_listen = False
        self.session_has_text = False
        self.last_prompt = ""
        self.pending_jobs = 0

        self.audio_queue: queue.Queue = queue.Queue()
        self.capture_stop = threading.Event()
        self.capture_thread: threading.Thread | None = None
        self.capture_proc: subprocess.Popen | None = None

        self.worker_thread = threading.Thread(target=self._transcribe_loop, daemon=True)
        self.worker_thread.start()

    def _set_state(self, new_state: str) -> None:
        with self.lock:
            self.state = new_state
        self.on_state(new_state)

    def ensure_model_loaded(self, force_model: str | None = None) -> None:
        target = force_model or self.cfg["model"]
        with self.lock:
            if self.model is not None and self.model_name_loaded == target and not self.model_loading:
                return
            if self.model_loading and self.model_name_loaded == target:
                return
            self.model_gen += 1
            gen = self.model_gen
            self.model_loading = True
            self.model_name_loaded = target
            self.model = None

        if self.want_listen:
            self._set_state("loading")

        def _load() -> None:
            t0 = time.monotonic()
            log_line(f"loading whisper model={target} int8 dir={WHISPER_DIR}")
            try:
                WHISPER_DIR.mkdir(parents=True, exist_ok=True)
                from faster_whisper import WhisperModel
                threads = max(2, min(6, os.cpu_count() or 4))
                m = WhisperModel(
                    target,
                    device="cpu",
                    compute_type="int8",
                    cpu_threads=threads,
                    download_root=str(WHISPER_DIR),
                )
                elapsed = (time.monotonic() - t0) * 1000
                with self.lock:
                    if gen != self.model_gen:
                        return
                    self.model = m
                    self.model_loading = False
                    should_start = self.want_listen
                log_line(f"whisper ready model={target} ({elapsed:.0f} ms, threads={threads})")
                if should_start:
                    self._start_capture_internal()
                else:
                    self._set_state("paused" if self.state == "loading" else self.state)
            except Exception as exc:
                log_line(f"error loading model={target}: {exc}")
                with self.lock:
                    if gen == self.model_gen:
                        self.model_loading = False
                        self.model = None
                self.on_preview("Erro ao carregar modelo", 4.0)
                self._set_state("paused")

        threading.Thread(target=_load, daemon=True).start()

    def set_model(self, model_name: str) -> None:
        if model_name not in {m for m, _ in MODEL_CHOICES}:
            return
        if model_name == self.cfg["model"] and self.model is not None:
            return
        self.cfg["model"] = model_name
        save_config(self.cfg)
        was_listening = self.want_listen
        self._stop_capture_internal(flush=True)
        self.want_listen = was_listening
        self.on_preview(f"Carregando {model_name}…", 2.0)
        self.ensure_model_loaded(force_model=model_name)

    def set_auto_punct(self, enabled: bool) -> None:
        self.cfg["auto_punct"] = bool(enabled)
        save_config(self.cfg)

    def start_listening(self, new_session: bool = False) -> None:
        if new_session:
            self.session_has_text = False
            self.last_prompt = ""
        self.want_listen = True
        with self.lock:
            ready = (self.model is not None and self.model_name_loaded == self.cfg["model"])
        if not ready:
            self._set_state("loading")
            self.ensure_model_loaded()
            return
        self._start_capture_internal()

    def pause_listening(self, flush: bool = True) -> None:
        self.want_listen = False
        self._stop_capture_internal(flush=flush)
        with self.lock:
            busy = self.pending_jobs > 0
        self._set_state("transcribing" if busy else "paused")

    def hide_and_stop(self) -> None:
        self.want_listen = False
        self._stop_capture_internal(flush=True)
        self.on_level(0.0, False)
        self._set_state("hidden")

    def _start_capture_internal(self) -> None:
        if self.capture_thread is not None and self.capture_thread.is_alive():
            self._set_state("listening")
            return
        self.capture_stop.clear()
        self._set_state("listening")
        self.capture_thread = threading.Thread(target=self._capture_loop, daemon=True)
        self.capture_thread.start()

    def _stop_capture_internal(self, flush: bool = True) -> None:
        self.capture_stop.set()
        proc = self.capture_proc
        if proc is not None and proc.poll() is None:
            try:
                proc.terminate()
                proc.wait(timeout=0.6)
            except Exception:
                try:
                    proc.kill()
                except Exception:
                    pass
        t = self.capture_thread
        if t is not None and t.is_alive() and t is not threading.current_thread():
            t.join(timeout=1.2)
        self.capture_thread = None
        self.capture_proc = None
        if not flush:
            while not self.audio_queue.empty():
                try:
                    self.audio_queue.get_nowait()
                except queue.Empty:
                    break
        self.on_level(0.0, False)

    def _enqueue_segment(self, frames: list[np.ndarray]) -> None:
        if not frames:
            return
        audio = np.concatenate(frames).astype(np.float32, copy=False)
        dur = len(audio) / SAMPLE_RATE
        if dur < 0.25:
            return
        with self.lock:
            self.pending_jobs += 1
        self.audio_queue.put(audio)
        if self.want_listen:
            self._set_state("transcribing")

    def _capture_loop(self) -> None:
        backend, cmd = detect_audio_cmd()
        log_line(f"capture start backend={backend} rate={SAMPLE_RATE}")
        try:
            proc = subprocess.Popen(
                cmd,
                stdout=subprocess.PIPE,
                stderr=subprocess.DEVNULL,
                bufsize=0,
            )
            self.capture_proc = proc
        except Exception as exc:
            log_line(f"capture error: {exc}")
            self.on_preview("Erro no microfone", 3.5)
            self._set_state("paused")
            return

        vad = StreamingSileroVAD()
        preroll: collections.deque = collections.deque(maxlen=PREROLL_FRAMES)
        speech_frames: list[np.ndarray] = []
        in_speech = False
        onset_count = 0
        speech_sec = 0.0
        silence_sec = 0.0
        idle_sec = 0.0
        smoothed_rms = 0.0
        frame_sec = FRAME_SAMPLES / SAMPLE_RATE
        raw_buf = bytearray()
        auto_paused = False

        try:
            assert proc.stdout is not None
            while not self.capture_stop.is_set():
                chunk = proc.stdout.read(FRAME_BYTES)
                if not chunk:
                    break
                raw_buf.extend(chunk)
                while len(raw_buf) >= FRAME_BYTES and not self.capture_stop.is_set():
                    frame_bytes = bytes(raw_buf[:FRAME_BYTES])
                    del raw_buf[:FRAME_BYTES]
                    pcm = np.frombuffer(frame_bytes, dtype="<i2").astype(np.float32) / 32768.0
                    rms = float(np.sqrt(np.mean(pcm * pcm))) if pcm.size else 0.0
                    # Curva suave e responsiva para o halo azul do microfone
                    norm_level = min(1.0, max(0.0, (rms - 0.008) / 0.14))
                    smoothed_rms = smoothed_rms * 0.68 + norm_level * 0.32

                    is_sp, _prob = vad.is_speech(pcm, rms)
                    self.on_level(smoothed_rms, in_speech or is_sp)

                    if not in_speech:
                        preroll.append(pcm)
                        idle_sec += frame_sec
                        if is_sp:
                            onset_count += 1
                            if onset_count >= ONSET_FRAMES:
                                in_speech = True
                                onset_count = 0
                                speech_frames = list(preroll)
                                preroll.clear()
                                speech_sec = len(speech_frames) * frame_sec
                                silence_sec = 0.0
                                idle_sec = 0.0
                        else:
                            onset_count = 0
                            if idle_sec >= AUTO_PAUSE_SEC:
                                auto_paused = True
                                self.capture_stop.set()
                                break
                    else:
                        speech_frames.append(pcm)
                        speech_sec += frame_sec
                        idle_sec = 0.0
                        if is_sp:
                            silence_sec = 0.0
                        else:
                            silence_sec += frame_sec

                        should_commit = (
                            (speech_sec >= MIN_SPEECH_SEC and silence_sec >= PAUSE_COMMIT_SEC)
                            or (speech_sec >= LONG_SPEECH_SEC and silence_sec >= LONG_PAUSE_SEC)
                            or (speech_sec >= MAX_SPEECH_SEC)
                        )
                        if should_commit:
                            self._enqueue_segment(speech_frames)
                            speech_frames = []
                            in_speech = False
                            onset_count = 0
                            speech_sec = 0.0
                            silence_sec = 0.0
                            vad.reset()
        except Exception as exc:
            if not self.capture_stop.is_set():
                log_line(f"capture loop error: {exc}")
        finally:
            if in_speech and speech_frames and speech_sec >= 0.25:
                self._enqueue_segment(speech_frames)
            if proc.poll() is None:
                try:
                    proc.terminate()
                    proc.wait(timeout=0.5)
                except Exception:
                    try:
                        proc.kill()
                    except Exception:
                        pass
            self.capture_proc = None
            self.on_level(0.0, False)
            log_line(f"capture stop auto_paused={auto_paused}")
            if auto_paused:
                self.want_listen = False
                with self.lock:
                    busy = self.pending_jobs > 0
                self._set_state("transcribing" if busy else "paused")

    def _transcribe_loop(self) -> None:
        while True:
            audio = self.audio_queue.get()
            if audio is None:
                return
            try:
                with self.lock:
                    model = self.model
                    lang = self.cfg["language"]
                    auto_punct = self.cfg["auto_punct"]
                    prev_prompt = self.last_prompt
                if model is None:
                    continue

                t0 = time.monotonic()
                segments, _info = model.transcribe(
                    audio,
                    language=lang,
                    beam_size=2,
                    best_of=1,
                    temperature=0.0,
                    vad_filter=True,
                    vad_parameters={
                        "threshold": 0.35,
                        "min_speech_duration_ms": 120,
                        "min_silence_duration_ms": 280,
                        "speech_pad_ms": 180,
                    },
                    condition_on_previous_text=False,
                    no_speech_threshold=0.6,
                    log_prob_threshold=-1.0,
                    compression_ratio_threshold=2.2,
                    initial_prompt=prev_prompt or None,
                )
                raw = " ".join(seg.text.strip() for seg in segments if seg.text)
                elapsed_ms = (time.monotonic() - t0) * 1000
                text = clean_transcription(raw, prev_prompt, auto_punct)
                if text:
                    with self.lock:
                        need_space = self.session_has_text and not re.match(r"^[,.;:!?)\]]", text)
                        to_type = (" " + text) if need_space else text
                        self.session_has_text = True
                        tail = (prev_prompt + " " + text).strip()
                        self.last_prompt = tail[-60:]
                    log_line(f"[{elapsed_ms:.0f}ms] {text}")
                    insert_text(to_type)
                    snippet = text if len(text) <= 28 else "…" + text[-27:]
                    self.on_preview(snippet, 1.5)
                else:
                    log_line(f"[{elapsed_ms:.0f}ms] (vazio/filtrado)")
            except Exception as exc:
                log_line(f"transcribe error: {exc}")
            finally:
                with self.lock:
                    self.pending_jobs = max(0, self.pending_jobs - 1)
                    still_busy = self.pending_jobs > 0
                    wl = self.want_listen
                    st = self.state
                if not still_busy and st != "hidden":
                    self._set_state("listening" if wl else "paused")

    def shutdown(self) -> None:
        self.hide_and_stop()
        self.audio_queue.put(None)


def _rounded_rect(cr: cairo.Context, x: float, y: float, w: float, h: float, r: float) -> None:
    r = min(r, w / 2.0, h / 2.0)
    cr.new_sub_path()
    cr.arc(x + w - r, y + r, r, -math.pi / 2.0, 0.0)
    cr.arc(x + w - r, y + h - r, r, 0.0, math.pi / 2.0)
    cr.arc(x + r, y + h - r, r, math.pi / 2.0, math.pi)
    cr.arc(x + r, y + r, r, math.pi, 3.0 * math.pi / 2.0)
    cr.close_path()


class DictationOverlay(Gtk.Window):
    WIN_W = 248
    WIN_H = 174
    CARD_W = 208
    CARD_H = 104
    CARD_X = (WIN_W - CARD_W) / 2.0
    CARD_Y = 56.0
    HEADER_H = 30.0
    BUBBLE_Y = 8.0
    BUBBLE_H = 32.0
    CARET_H = 7.0

    def __init__(self) -> None:
        super().__init__(type=Gtk.WindowType.TOPLEVEL)
        self.set_title("WinTools Ditado")
        self.set_decorated(False)
        self.set_resizable(False)
        self.set_app_paintable(True)
        self.set_keep_above(True)
        self.set_accept_focus(False)
        self.set_focus_on_map(False)
        self.set_skip_taskbar_hint(True)
        self.set_skip_pager_hint(True)
        self.set_type_hint(Gdk.WindowTypeHint.UTILITY)
        self.set_size_request(self.WIN_W, self.WIN_H)
        self.set_default_size(self.WIN_W, self.WIN_H)
        self.stick()

        screen = self.get_screen()
        if screen is not None:
            visual = screen.get_rgba_visual()
            if visual is not None and screen.is_composited():
                self.set_visual(visual)

        self.add_events(
            Gdk.EventMask.BUTTON_PRESS_MASK
            | Gdk.EventMask.BUTTON_RELEASE_MASK
            | Gdk.EventMask.POINTER_MOTION_MASK
            | Gdk.EventMask.LEAVE_NOTIFY_MASK
        )
        self.connect("draw", self.on_draw)
        self.connect("button-press-event", self.on_button_press)
        self.connect("motion-notify-event", self.on_motion)
        self.connect("leave-notify-event", self.on_leave)
        self.connect("delete-event", lambda *_: (self.hide_overlay(), True)[1])

        self._state = "hidden"
        self._bubble_override = ""
        self._bubble_until = 0.0
        self._level = 0.0
        self._target_level = 0.0
        self._speaking = False
        self._phase = 0.0
        self._hover: str | None = None
        self._anim_id = 0
        self._idle_exit_id = 0
        self._user_pos: tuple[int, int] | None = None
        self._menu_open = False

        self.btn_close = (self.CARD_X + self.CARD_W - 19.0, self.CARD_Y + 15.0, 12.0)
        self.btn_gear = (self.CARD_X + 36.0, self.CARD_Y + 67.0, 18.0)
        self.btn_mic = (self.CARD_X + self.CARD_W / 2.0, self.CARD_Y + 67.0, 26.0)
        self.btn_help = (self.CARD_X + self.CARD_W - 36.0, self.CARD_Y + 67.0, 18.0)

        self.engine = DictationEngine(
            on_state=lambda s: GLib.idle_add(self._apply_state, s),
            on_preview=lambda t, d: GLib.idle_add(self._show_preview, t, d),
            on_level=self._update_level_from_thread,
        )

    def _update_level_from_thread(self, level: float, speaking: bool) -> None:
        self._target_level = level
        self._speaking = speaking

    def _apply_state(self, new_state: str) -> bool:
        self._state = new_state
        if new_state == "hidden":
            self._stop_anim()
            self.hide()
            self._schedule_idle_exit()
        else:
            self._cancel_idle_exit()
            self._ensure_anim()
            self.queue_draw()
        return False

    def _show_preview(self, text: str, duration: float) -> bool:
        self._bubble_override = text
        self._bubble_until = time.monotonic() + duration
        self.queue_draw()
        return False

    def _schedule_idle_exit(self) -> None:
        self._cancel_idle_exit()
        self._idle_exit_id = GLib.timeout_add_seconds(IDLE_EXIT_SEC, self._on_idle_exit)

    def _cancel_idle_exit(self) -> None:
        if self._idle_exit_id:
            GLib.source_remove(self._idle_exit_id)
            self._idle_exit_id = 0

    def _on_idle_exit(self) -> bool:
        self._idle_exit_id = 0
        if self._state == "hidden":
            log_line("idle exit (liberando RAM)")
            self.quit_app()
        return False

    def _ensure_anim(self) -> None:
        if not self._anim_id:
            self._anim_id = GLib.timeout_add(33, self._on_tick)

    def _stop_anim(self) -> None:
        if self._anim_id:
            GLib.source_remove(self._anim_id)
            self._anim_id = 0

    def _on_tick(self) -> bool:
        if self._state == "hidden":
            self._anim_id = 0
            return False
        self._phase += 0.14
        self._level = self._level * 0.72 + self._target_level * 0.28
        if self._bubble_override and time.monotonic() > self._bubble_until:
            self._bubble_override = ""
        self.queue_draw()
        return True

    def _position_window(self) -> None:
        if self._user_pos is not None:
            self.move(*self._user_pos)
            return
        display = Gdk.Display.get_default()
        geom = None
        if display is not None:
            try:
                seat = display.get_default_seat()
                if seat is not None:
                    ptr = seat.get_pointer()
                    if ptr is not None:
                        _scr, px, py = ptr.get_position()
                        mon = display.get_monitor_at_point(px, py)
                        if mon is not None:
                            geom = mon.get_workarea()
            except Exception:
                pass
            if geom is None and display.get_n_monitors() > 0:
                geom = display.get_monitor(0).get_workarea()
        if geom is not None:
            x = geom.x + (geom.width - self.WIN_W) // 2
            y = geom.y + geom.height - self.WIN_H - 42
        else:
            x, y = 400, 600
        self.move(int(x), int(y))

    def show_and_listen(self, new_session: bool = True) -> None:
        self._cancel_idle_exit()
        self._bubble_override = ""
        self._position_window()
        self.show_all()
        self._position_window()
        self.set_keep_above(True)
        self._ensure_anim()
        self.engine.start_listening(new_session=new_session)

    def hide_overlay(self) -> None:
        if self.get_visible():
            try:
                self._user_pos = self.get_position()
            except Exception:
                pass
        self._bubble_override = ""
        self.engine.hide_and_stop()

    def handle_toggle(self) -> None:
        if not self.get_visible() or self._state == "hidden":
            self.show_and_listen(new_session=True)
        elif self._state == "paused":
            self.engine.start_listening(new_session=False)
        else:
            self.hide_overlay()

    def quit_app(self) -> None:
        self._stop_anim()
        self._cancel_idle_exit()
        self.engine.shutdown()
        try:
            if SOCK_PATH.exists():
                SOCK_PATH.unlink()
        except OSError:
            pass
        Gtk.main_quit()

    def _hit_circle(self, x: float, y: float, c: tuple[float, float, float]) -> bool:
        return (x - c[0]) ** 2 + (y - c[1]) ** 2 <= c[2] ** 2

    def _hit_zone(self, x: float, y: float) -> str | None:
        if self._hit_circle(x, y, self.btn_close):
            return "close"
        if self._hit_circle(x, y, self.btn_gear):
            return "gear"
        if self._hit_circle(x, y, self.btn_mic):
            return "mic"
        if self._hit_circle(x, y, self.btn_help):
            return "help"
        return None

    def on_motion(self, _widget, event) -> bool:
        zone = self._hit_zone(event.x, event.y)
        if zone != self._hover:
            self._hover = zone
            gdk_win = self.get_window()
            if gdk_win is not None:
                display = gdk_win.get_display()
                ctype = Gdk.CursorType.HAND2 if zone else Gdk.CursorType.ARROW
                gdk_win.set_cursor(Gdk.Cursor.new_for_display(display, ctype))
            self.queue_draw()
        return False

    def on_leave(self, _widget, _event) -> bool:
        if self._hover is not None:
            self._hover = None
            self.queue_draw()
        return False

    def on_button_press(self, _widget, event) -> bool:
        if event.button != 1:
            return False
        zone = self._hit_zone(event.x, event.y)
        if zone == "close":
            self.hide_overlay()
            return True
        if zone == "mic":
            if self._state == "paused":
                self.engine.start_listening(new_session=False)
            elif self._state in ("listening", "transcribing", "loading"):
                self.engine.pause_listening(flush=True)
            return True
        if zone == "gear":
            self._open_settings_menu(event)
            return True
        if zone == "help":
            self._show_preview("Win+H: falar/parar • Arraste a barra", 3.8)
            return True

        # Arrasta o card ao clicar em qualquer area livre do card
        if (self.CARD_X <= event.x <= self.CARD_X + self.CARD_W
                and self.CARD_Y <= event.y <= self.CARD_Y + self.CARD_H):
            self.begin_move_drag(event.button, int(event.x_root), int(event.y_root), event.time)
            return True
        return False

    def _open_settings_menu(self, event) -> None:
        menu = Gtk.Menu()
        cur_model = self.engine.cfg["model"]
        group = None
        for key, label in MODEL_CHOICES:
            item = Gtk.RadioMenuItem.new_with_label(group, label)
            if group is None:
                group = item.get_group()
            item.set_active(key == cur_model)
            item.connect("toggled", self._on_model_selected, key)
            menu.append(item)

        menu.append(Gtk.SeparatorMenuItem())
        punct = Gtk.CheckMenuItem.new_with_label("Pontuação automática")
        punct.set_active(bool(self.engine.cfg["auto_punct"]))
        punct.connect("toggled", lambda w: self.engine.set_auto_punct(w.get_active()))
        menu.append(punct)

        if WINTOOLS_PY.exists():
            menu.append(Gtk.SeparatorMenuItem())
            open_wt = Gtk.MenuItem.new_with_label("Abrir WinTools")
            open_wt.connect(
                "activate",
                lambda *_: subprocess.Popen(
                    ["python3", str(WINTOOLS_PY)],
                    start_new_session=True,
                    stdout=subprocess.DEVNULL,
                    stderr=subprocess.DEVNULL,
                ),
            )
            menu.append(open_wt)

        close_item = Gtk.MenuItem.new_with_label("Fechar ditado")
        close_item.connect("activate", lambda *_: self.hide_overlay())
        menu.append(close_item)

        menu.show_all()
        menu.popup_at_pointer(event)

    def _on_model_selected(self, item, model_key: str) -> None:
        if item.get_active():
            self.engine.set_model(model_key)

    def _current_bubble_text(self) -> str:
        if self._bubble_override and time.monotonic() <= self._bubble_until:
            return self._bubble_override
        if self._state == "loading":
            return "Carregando…"
        if self._state == "transcribing":
            return "Transcrevendo…"
        if self._state == "paused":
            return "Pausado"
        return "Ouvindo…"

    def _draw_text_centered(
        self, cr: cairo.Context, text: str, cx: float, cy: float, size_pt: float = 9.5, bold: bool = False
    ) -> tuple[float, float]:
        layout = PangoCairo.create_layout(cr)
        desc = Pango.FontDescription(f"Sans {'Medium ' if bold else ''}{size_pt}")
        layout.set_font_description(desc)
        layout.set_text(text, -1)
        _ink, logical = layout.get_pixel_extents()
        tw, th = logical.width, logical.height
        cr.move_to(cx - tw / 2.0, cy - th / 2.0)
        PangoCairo.show_layout(cr, layout)
        return float(tw), float(th)

    def _draw_gear_icon(self, cr: cairo.Context, cx: float, cy: float) -> None:
        cr.save()
        cr.translate(cx, cy)
        teeth = 8
        r_outer = 8.4
        r_inner = 6.3
        cr.new_path()
        for i in range(teeth * 2):
            ang = (i * math.pi) / teeth
            r = r_outer if i % 2 == 0 else r_inner
            px = math.cos(ang - 0.16) * r
            py = math.sin(ang - 0.16) * r
            if i == 0:
                cr.move_to(px, py)
            else:
                cr.line_to(px, py)
            px2 = math.cos(ang + 0.16) * r
            py2 = math.sin(ang + 0.16) * r
            cr.line_to(px2, py2)
        cr.close_path()
        cr.set_line_width(1.45)
        cr.set_line_join(cairo.LINE_JOIN_ROUND)
        cr.set_source_rgba(0.90, 0.93, 0.97, 0.88)
        cr.stroke()
        cr.arc(0, 0, 2.9, 0, math.tau)
        cr.stroke()
        cr.restore()

    def _draw_help_icon(self, cr: cairo.Context, cx: float, cy: float) -> None:
        cr.save()
        cr.set_source_rgba(0.90, 0.93, 0.97, 0.88)
        cr.set_line_width(1.45)
        cr.arc(cx, cy, 8.6, 0, math.tau)
        cr.stroke()
        self._draw_text_centered(cr, "?", cx, cy + 0.3, size_pt=9.5, bold=True)
        cr.restore()

    def _draw_mic_icon(self, cr: cairo.Context, cx: float, cy: float, dark: bool, muted: bool) -> None:
        cr.save()
        cr.translate(cx, cy)
        if dark:
            cr.set_source_rgba(0.06, 0.11, 0.18, 0.96)
        else:
            cr.set_source_rgba(0.95, 0.97, 1.0, 0.94)
        cr.set_line_cap(cairo.LINE_CAP_ROUND)
        cr.set_line_join(cairo.LINE_JOIN_ROUND)

        # Capsula
        _rounded_rect(cr, -3.5, -10.5, 7.0, 12.0, 3.5)
        cr.fill()
        # Berco
        cr.set_line_width(1.85)
        cr.arc(0, -1.8, 6.6, 0.12 * math.pi, 0.88 * math.pi)
        cr.stroke()
        # Haste + base
        cr.move_to(0, 4.9)
        cr.line_to(0, 8.5)
        cr.stroke()
        cr.move_to(-3.8, 8.7)
        cr.line_to(3.8, 8.7)
        cr.stroke()

        if muted:
            cr.set_line_width(2.0)
            cr.move_to(-8.2, -7.8)
            cr.line_to(8.2, 7.6)
            cr.stroke()
        cr.restore()

    def on_draw(self, _widget, cr: cairo.Context) -> bool:
        cr.set_operator(cairo.OPERATOR_SOURCE)
        cr.set_source_rgba(0, 0, 0, 0)
        cr.paint()
        cr.set_operator(cairo.OPERATOR_OVER)

        cx = self.WIN_W / 2.0

        # 1) Balao flutuante superior ("Ouvindo..." + seta triangular)
        bubble_txt = self._current_bubble_text()
        layout = PangoCairo.create_layout(cr)
        layout.set_font_description(Pango.FontDescription("Sans Medium 9.5"))
        layout.set_text(bubble_txt, -1)
        _ink, logical = layout.get_pixel_extents()
        bw = max(96.0, min(self.WIN_W - 18.0, logical.width + 32.0))
        bx = cx - bw / 2.0
        by = self.BUBBLE_Y
        bh = self.BUBBLE_H

        # Sombra suave do balao
        cr.save()
        _rounded_rect(cr, bx, by + 2.0, bw, bh, 7.5)
        cr.set_source_rgba(0, 0, 0, 0.28)
        cr.fill()
        cr.restore()

        # Corpo + seta triangular
        cr.save()
        r = 7.5
        cw = 6.5
        cr.new_sub_path()
        cr.arc(bx + bw - r, by + r, r, -math.pi / 2.0, 0.0)
        cr.arc(bx + bw - r, by + bh - r, r, 0.0, math.pi / 2.0)
        cr.line_to(cx + cw, by + bh)
        cr.line_to(cx, by + bh + self.CARET_H)
        cr.line_to(cx - cw, by + bh)
        cr.arc(bx + r, by + bh - r, r, math.pi / 2.0, math.pi)
        cr.arc(bx + r, by + r, r, math.pi, 3.0 * math.pi / 2.0)
        cr.close_path()

        cr.set_source_rgba(0.09, 0.14, 0.22, 0.94)
        cr.fill_preserve()
        cr.set_source_rgba(1.0, 1.0, 1.0, 0.13)
        cr.set_line_width(1.0)
        cr.stroke()

        cr.set_source_rgba(0.96, 0.98, 1.0, 0.96)
        layout.set_ellipsize(Pango.EllipsizeMode.START)
        layout.set_width(int((bw - 20.0) * Pango.SCALE))
        _ink2, log2 = layout.get_pixel_extents()
        cr.move_to(cx - log2.width / 2.0, by + (bh - log2.height) / 2.0)
        PangoCairo.show_layout(cr, layout)
        cr.restore()

        # 2) Sombra suave do card principal
        for expand, alpha in ((5.0, 0.09), (2.5, 0.16)):
            _rounded_rect(
                cr,
                self.CARD_X - expand,
                self.CARD_Y - expand + 4.0,
                self.CARD_W + expand * 2,
                self.CARD_H + expand * 2,
                10.0 + expand * 0.6,
            )
            cr.set_source_rgba(0, 0, 0, alpha)
            cr.fill()

        # 3) Card escuro estilo Windows 11 Win+H
        grad = cairo.LinearGradient(0, self.CARD_Y, 0, self.CARD_Y + self.CARD_H)
        grad.add_color_stop_rgba(0.0, 0.11, 0.165, 0.245, 0.93)
        grad.add_color_stop_rgba(1.0, 0.075, 0.115, 0.175, 0.94)
        _rounded_rect(cr, self.CARD_X, self.CARD_Y, self.CARD_W, self.CARD_H, 10.0)
        cr.set_source(grad)
        cr.fill_preserve()
        cr.set_source_rgba(1.0, 1.0, 1.0, 0.14)
        cr.set_line_width(1.0)
        cr.stroke()

        # 4) Barra de arraste + botao fechar (X)
        grip_w, grip_h = 36.0, 3.6
        _rounded_rect(cr, cx - grip_w / 2.0, self.CARD_Y + 13.2, grip_w, grip_h, 1.8)
        cr.set_source_rgba(0.82, 0.86, 0.92, 0.62)
        cr.fill()

        # Linha divisoria sutil
        cr.move_to(self.CARD_X + 1.0, self.CARD_Y + self.HEADER_H)
        cr.line_to(self.CARD_X + self.CARD_W - 1.0, self.CARD_Y + self.HEADER_H)
        cr.set_source_rgba(1.0, 1.0, 1.0, 0.08)
        cr.set_line_width(1.0)
        cr.stroke()

        clx, cly, _ = self.btn_close
        if self._hover == "close":
            cr.arc(clx, cly, 10.5, 0, math.tau)
            cr.set_source_rgba(1.0, 1.0, 1.0, 0.14)
            cr.fill()
        cr.save()
        cr.set_source_rgba(0.90, 0.93, 0.97, 0.88)
        cr.set_line_width(1.5)
        cr.set_line_cap(cairo.LINE_CAP_ROUND)
        cr.move_to(clx - 4.4, cly - 4.4)
        cr.line_to(clx + 4.4, cly + 4.4)
        cr.move_to(clx + 4.4, cly - 4.4)
        cr.line_to(clx - 4.4, cly + 4.4)
        cr.stroke()
        cr.restore()

        # 5) Botao configuracoes (engrenagem)
        gx, gy, _ = self.btn_gear
        if self._hover == "gear":
            cr.arc(gx, gy, 17.0, 0, math.tau)
            cr.set_source_rgba(1.0, 1.0, 1.0, 0.11)
            cr.fill()
        self._draw_gear_icon(cr, gx, gy)

        # 6) Botao ajuda (?)
        hx, hy, _ = self.btn_help
        if self._hover == "help":
            cr.arc(hx, hy, 17.0, 0, math.tau)
            cr.set_source_rgba(1.0, 1.0, 1.0, 0.11)
            cr.fill()
        self._draw_help_icon(cr, hx, hy)

        # 7) Botao central do microfone + halo reativo a voz
        mx, my, _ = self.btn_mic
        if self._state in ("listening", "transcribing"):
            breath = 0.5 + 0.5 * math.sin(self._phase * 0.9)
            halo_r = 25.5 + breath * 2.5 + self._level * 8.5
            halo_a = 0.24 + self._level * 0.22
            cr.arc(mx, my, halo_r, 0, math.tau)
            cr.set_source_rgba(0.298, 0.761, 1.0, halo_a)
            cr.fill()

            if self._speaking or self._level > 0.15:
                cr.arc(mx, my, halo_r + 3.5, 0, math.tau)
                cr.set_source_rgba(0.298, 0.761, 1.0, min(0.18, self._level * 0.22))
                cr.fill()

            cr.arc(mx, my, 23.0, 0, math.tau)
            if self._hover == "mic":
                cr.set_source_rgba(0.39, 0.81, 1.0, 1.0)
            else:
                cr.set_source_rgba(0.298, 0.761, 1.0, 1.0)
            cr.fill()

            if self._state == "transcribing":
                cr.save()
                cr.set_line_width(2.4)
                cr.set_line_cap(cairo.LINE_CAP_ROUND)
                cr.set_source_rgba(0.95, 0.99, 1.0, 0.92)
                ang = self._phase * 1.4
                cr.arc(mx, my, 25.0, ang, ang + 1.45)
                cr.stroke()
                cr.restore()

            self._draw_mic_icon(cr, mx, my, dark=True, muted=False)
        elif self._state == "loading":
            breath = 0.5 + 0.5 * math.sin(self._phase * 1.2)
            cr.arc(mx, my, 24.5 + breath * 3.0, 0, math.tau)
            cr.set_source_rgba(0.22, 0.68, 0.96, 0.20 + breath * 0.12)
            cr.fill()

            cr.arc(mx, my, 23.0, 0, math.tau)
            cr.set_source_rgba(0.17, 0.36, 0.54, 0.95)
            cr.fill()

            cr.save()
            cr.set_line_width(2.5)
            cr.set_line_cap(cairo.LINE_CAP_ROUND)
            cr.set_source_rgba(0.45, 0.84, 1.0, 0.95)
            ang = self._phase * 1.6
            cr.arc(mx, my, 23.0, ang, ang + 1.7)
            cr.stroke()
            cr.restore()

            self._draw_mic_icon(cr, mx, my, dark=False, muted=False)
        else:
            cr.arc(mx, my, 23.0, 0, math.tau)
            if self._hover == "mic":
                cr.set_source_rgba(0.35, 0.42, 0.52, 0.88)
            else:
                cr.set_source_rgba(0.25, 0.31, 0.40, 0.82)
            cr.fill_preserve()
            cr.set_source_rgba(1.0, 1.0, 1.0, 0.16)
            cr.set_line_width(1.0)
            cr.stroke()
            self._draw_mic_icon(cr, mx, my, dark=False, muted=True)

        return False


def start_ipc_server(app: DictationOverlay) -> socket.socket:
    try:
        if SOCK_PATH.exists():
            SOCK_PATH.unlink()
    except OSError:
        pass
    srv = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
    srv.bind(str(SOCK_PATH))
    os.chmod(SOCK_PATH, 0o600)
    srv.listen(8)

    def _dispatch(cmd: str) -> str:
        c = cmd.strip().lower()
        if c == "toggle":
            GLib.idle_add(app.handle_toggle)
            return "ok\n"
        if c in ("show", "start"):
            GLib.idle_add(app.show_and_listen, True)
            return "ok\n"
        if c in ("hide", "stop"):
            GLib.idle_add(app.hide_overlay)
            return "ok\n"
        if c == "quit":
            GLib.idle_add(app.quit_app)
            return "ok\n"
        if c == "status":
            return f"state={app._state} model={app.engine.cfg['model']}\n"
        return "err\n"

    def _serve() -> None:
        while True:
            try:
                conn, _ = srv.accept()
            except OSError:
                return
            try:
                conn.settimeout(1.0)
                data = conn.recv(128).decode("utf-8", "ignore")
                reply = _dispatch(data)
                conn.sendall(reply.encode("utf-8"))
            except Exception:
                pass
            finally:
                try:
                    conn.close()
                except OSError:
                    pass

    threading.Thread(target=_serve, daemon=True).start()
    return srv


def send_ipc(cmd: str) -> str | None:
    if not SOCK_PATH.exists():
        return None
    s = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
    s.settimeout(0.5)
    try:
        s.connect(str(SOCK_PATH))
        s.sendall((cmd + "\n").encode("utf-8"))
        return s.recv(128).decode("utf-8", "ignore").strip()
    except OSError:
        return None
    finally:
        s.close()


def main() -> int:
    args = sys.argv[1:]
    if "--toggle" in args:
        if send_ipc("toggle") is not None:
            return 0
    if "--quit" in args:
        send_ipc("quit")
        return 0
    if "--status" in args:
        res = send_ipc("status")
        if res is not None:
            print(res)
            return 0
        print("state=stopped")
        return 1

    # Garante instancia unica
    if send_ipc("toggle" if "--toggle" in args else "show") is not None:
        return 0

    app = DictationOverlay()
    srv = start_ipc_server(app)

    signal.signal(signal.SIGTERM, lambda *_: GLib.idle_add(app.quit_app))
    signal.signal(signal.SIGINT, lambda *_: GLib.idle_add(app.quit_app))

    if "--daemon" in args:
        app._schedule_idle_exit()
    else:
        GLib.idle_add(app.show_and_listen, True)

    try:
        Gtk.main()
    finally:
        try:
            srv.close()
        except OSError:
            pass
        try:
            if SOCK_PATH.exists():
                SOCK_PATH.unlink()
        except OSError:
            pass
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
'''

DICTATION_SCRIPT = r'''#!/usr/bin/env bash
# WinTools - alterna ditado flutuante estilo Windows (Win+H)
set -euo pipefail
export PATH="@BIN@:/usr/local/bin:/usr/bin:/bin"
export XDG_RUNTIME_DIR="${XDG_RUNTIME_DIR:-/run/user/$(id -u)}"
export LANG="${LANG:-pt_BR.UTF-8}"
export LC_CTYPE="${LC_CTYPE:-$LANG}"

PYBIN="@PYBIN@"
APP="@BIN@/wintools-dictation"
SOCK="$XDG_RUNTIME_DIR/wintools-dictation.sock"
LOG="$HOME/.cache/wintools-dictation.log"

mkdir -p "$HOME/.cache"

if [ ! -x "$PYBIN" ] || [ ! -x "$APP" ]; then
  command -v notify-send >/dev/null 2>&1 && \
    notify-send -a WinTools "Ditado (Win+H)" "Ditado nao instalado. Rode o WinTools > Instalar/Reparar." || true
  exit 1
fi

if [ -S "$SOCK" ]; then
  if python3 - "$SOCK" <<'PY' 2>/dev/null
import socket, sys
s = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
s.settimeout(0.4)
try:
    s.connect(sys.argv[1])
    s.sendall(b"toggle\n")
    resp = s.recv(64)
    sys.exit(0 if resp else 1)
finally:
    s.close()
PY
  then
    exit 0
  fi
  rm -f "$SOCK"
fi

nohup "$PYBIN" "$APP" --start </dev/null >>"$LOG" 2>&1 &
disown || true
'''

SNIP_SCRIPT = r'''#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""WinTools - captura de tela estilo Windows 11 (Win+Shift+S / Win+Shift+T).

Modos:
  * rect       (1 / R) - Recorte retangular com dimensoes e proporcao ao vivo
  * window     (2 / W) - Captura de janela em 1 clique (recorta sombras GTK)
  * fullscreen (3 / F) - Tela inteira do monitor sob o cursor
  * freeform   (4 / L) - Recorte livre (fundo transparente fora do contorno)
  * ocr        (5 / T) - Extrator de texto interativo (Tesseract TSV por+eng)
"""
from __future__ import annotations

import fcntl
import math
import os
import re
import shutil
import subprocess
import sys
import tempfile
import threading
import time
from pathlib import Path

DEST = "org.freedesktop.portal.Desktop"
PATH = "/org/freedesktop/portal/desktop"
IFACE = "org.freedesktop.portal.Screenshot"
REQUEST_IFACE = "org.freedesktop.portal.Request"
LOCK_PATH = "/tmp/wintools-snip.lock"
VALID_MODES = ("rect", "window", "fullscreen", "freeform", "ocr")


def is_wayland() -> bool:
    sess = (os.environ.get("XDG_SESSION_TYPE") or "").lower()
    if sess == "x11":
        return False
    return sess == "wayland" or bool(os.environ.get("WAYLAND_DISPLAY"))


def notify(title: str, msg: str, icon: str | None = None) -> None:
    if not shutil.which("notify-send"):
        return
    cmd = ["notify-send", "-a", "WinTools"]
    if icon and os.path.isfile(icon):
        cmd += ["-i", icon]
    cmd += [title, msg]
    try:
        subprocess.run(cmd, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, check=False, timeout=3)
    except Exception:
        pass


def format_aspect(w: int, h: int) -> str:
    if w <= 0 or h <= 0:
        return ""
    ratio = w / float(h)
    for rw, rh in (
        (16, 9), (16, 10), (4, 3), (3, 2), (21, 9), (1, 1),
        (9, 16), (10, 16), (3, 4), (2, 3), (5, 4), (4, 5),
    ):
        target = rw / float(rh)
        if abs(ratio - target) / target <= 0.025:
            return f"{rw}:{rh}"
    g = math.gcd(w, h)
    sw, sh = w // g, h // g
    if sw <= 32 and sh <= 32:
        return f"{sw}:{sh}"
    return f"{ratio:.2f}:1"


def screenshots_dir() -> Path:
    base = None
    if shutil.which("xdg-user-dir"):
        try:
            out = subprocess.run(["xdg-user-dir", "PICTURES"], capture_output=True, text=True, timeout=2).stdout.strip()
            if out and os.path.isdir(out):
                base = Path(out)
        except Exception:
            pass
    if base is None:
        for cand in (Path.home() / "Imagens", Path.home() / "Pictures", Path.home()):
            if cand.exists():
                base = cand
                break
    if base is None:
        base = Path.home()
    for name in ("Capturas de tela", "Screenshots"):
        p = base / name
        if p.exists():
            return p
    folder = base / ("Capturas de tela" if base.name == "Imagens" else "Screenshots")
    folder.mkdir(parents=True, exist_ok=True)
    return folder


def next_screenshot_path() -> str:
    folder = screenshots_dir()
    stamp = time.strftime("Captura_%Y-%m-%d_%H-%M-%S")
    cand = folder / f"{stamp}.png"
    if not cand.exists():
        return str(cand)
    for idx in range(2, 100):
        cand = folder / f"{stamp}_{idx:02d}.png"
        if not cand.exists():
            return str(cand)
    return str(folder / f"{stamp}_{os.getpid()}.png")


def copy_image_to_clipboard(png_path: str) -> bool:
    if is_wayland():
        cmds = (
            (["wl-copy", "--type", "image/png"], True),
            (["xclip", "-selection", "clipboard", "-t", "image/png", "-i", png_path], False),
        )
    else:
        cmds = (
            (["xclip", "-selection", "clipboard", "-t", "image/png", "-i", png_path], False),
            (["wl-copy", "--type", "image/png"], True),
        )
    for cmd, use_stdin in cmds:
        if not shutil.which(cmd[0]):
            continue
        try:
            if use_stdin:
                with open(png_path, "rb") as fh:
                    r = subprocess.run(
                        cmd, stdin=fh,
                        stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                        close_fds=True, check=False, timeout=5,
                    )
            else:
                r = subprocess.run(
                    cmd,
                    stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                    close_fds=True, check=False, timeout=5,
                )
            if r.returncode == 0:
                return True
        except Exception:
            continue
    return False


def copy_text_to_clipboard(text: str) -> bool:
    data = text.encode("utf-8")
    if is_wayland():
        cmds = (
            ["wl-copy"],
            ["xclip", "-selection", "clipboard", "-i"],
            ["xsel", "-b", "-i"],
        )
    else:
        cmds = (
            ["xclip", "-selection", "clipboard", "-i"],
            ["xsel", "-b", "-i"],
            ["wl-copy"],
        )
    for cmd in cmds:
        if not shutil.which(cmd[0]):
            continue
        try:
            r = subprocess.run(
                cmd, input=data,
                stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                close_fds=True, check=False, timeout=5,
            )
            if r.returncode == 0:
                return True
        except Exception:
            continue
    return False


def tesseract_langs() -> str:
    try:
        out = subprocess.run(["tesseract", "--list-langs"], capture_output=True, text=True, timeout=4).stdout
        if "por" in out and "eng" in out:
            return "por+eng"
        if "por" in out:
            return "por"
    except Exception:
        pass
    return "eng"


def run_ocr_tsv(image_path: str, psm: int = 6) -> list[dict]:
    """Executa Tesseract em modo TSV e retorna palavras com bounding boxes no espaco da imagem."""
    langs = tesseract_langs()
    words: list[dict] = []
    r = subprocess.run(
        ["tesseract", image_path, "stdout", "-l", langs, "--psm", str(psm), "tsv"],
        capture_output=True, text=True, timeout=45, check=False,
    )
    if r.returncode != 0:
        return words
    for line in r.stdout.splitlines()[1:]:
        parts = line.split("\t")
        if len(parts) < 12:
            continue
        if parts[0] != "5":
            continue
        txt = parts[11].strip()
        if not txt:
            continue
        try:
            conf = float(parts[10])
            left = int(parts[6])
            top = int(parts[7])
            width = int(parts[8])
            height = int(parts[9])
            blk = int(parts[2])
            par = int(parts[3])
            ln = int(parts[4])
            wnum = int(parts[5])
        except ValueError:
            continue
        if conf < 10 or width <= 0 or height <= 0:
            continue
        words.append({
            "text": txt,
            "conf": conf,
            "left": left,
            "top": top,
            "width": width,
            "height": height,
            "key": (blk, par, ln, wnum),
            "line_key": (blk, par, ln),
            "par_key": (blk, par),
        })
    words.sort(key=lambda w: w["key"])
    return words


def build_ocr_text(words: list[dict], selected_indices: set[int] | None = None, remove_newlines: bool = False) -> str:
    chosen = [w for i, w in enumerate(words) if selected_indices is None or i in selected_indices]
    if not chosen:
        return ""
    if remove_newlines:
        return " ".join(w["text"] for w in chosen)
    out_parts: list[str] = []
    prev_line = None
    prev_par = None
    line_buf: list[str] = []
    for w in chosen:
        if prev_line is None:
            line_buf.append(w["text"])
        elif w["line_key"] == prev_line:
            line_buf.append(w["text"])
        else:
            out_parts.append(" ".join(line_buf))
            if w["par_key"] != prev_par:
                out_parts.append("")
            line_buf = [w["text"]]
        prev_line = w["line_key"]
        prev_par = w["par_key"]
    if line_buf:
        out_parts.append(" ".join(line_buf))
    return "\n".join(out_parts)


def capture_full_desktop_x11():
    """Captura todo o desktop virtual antes de mapear qualquer overlay (instantaneo via GDK)."""
    import gi
    gi.require_version("Gdk", "3.0")
    gi.require_version("GdkPixbuf", "2.0")
    from gi.repository import Gdk, GdkPixbuf

    try:
        screen = Gdk.Screen.get_default()
        root = screen.get_root_window() if screen is not None else None
        if root is not None:
            pb = Gdk.pixbuf_get_from_window(root, 0, 0, root.get_width(), root.get_height())
            if pb is not None and pb.get_width() > 0 and pb.get_height() > 0:
                return pb
    except Exception:
        pass

    tmp_path = tempfile.mktemp(prefix="wintools-full-", suffix=".png", dir="/tmp")
    try:
        for cmd in (
            ["gnome-screenshot", "-f", tmp_path],
            ["scrot", tmp_path],
            ["import", "-window", "root", tmp_path],
        ):
            if not shutil.which(cmd[0]):
                continue
            try:
                r = subprocess.run(cmd, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, check=False, timeout=20)
                if r.returncode == 0 and os.path.isfile(tmp_path) and os.path.getsize(tmp_path) > 0:
                    return GdkPixbuf.Pixbuf.new_from_file(tmp_path)
            except Exception:
                continue
    finally:
        try:
            if os.path.exists(tmp_path):
                os.remove(tmp_path)
        except OSError:
            pass
    return None


def enumerate_windows_x11(bounds: tuple[int, int, int, int] | None = None) -> list[dict]:
    """Lista janelas visiveis em ordem Z (topo -> fundo) aparando _GTK_FRAME_EXTENTS."""
    if not shutil.which("xprop") or not shutil.which("xwininfo"):
        return []
    try:
        out = subprocess.check_output(
            ["xprop", "-root", "_NET_CLIENT_LIST_STACKING"],
            text=True, stderr=subprocess.DEVNULL, timeout=3,
        )
    except Exception:
        return []
    ids = re.findall(r"0x[0-9a-fA-F]+", out)
    wins: list[dict] = []
    for wid in reversed(ids):
        try:
            props = subprocess.run(
                ["xprop", "-id", wid, "_NET_WM_NAME", "WM_NAME", "_NET_WM_STATE", "_GTK_FRAME_EXTENTS", "_NET_WM_WINDOW_TYPE"],
                capture_output=True, text=True, timeout=1.5, check=False,
            ).stdout
            if "_NET_WM_STATE_HIDDEN" in props:
                continue
            if any(t in props for t in (
                "_NET_WM_WINDOW_TYPE_DESKTOP",
                "_NET_WM_WINDOW_TYPE_DOCK",
                "_NET_WM_WINDOW_TYPE_NOTIFICATION",
            )):
                continue
            if "_NET_WM_STATE_SKIP_TASKBAR" in props and "_NET_WM_STATE_SKIP_PAGER" in props:
                continue
            nm_m = re.search(r'_NET_WM_NAME\([^)]*\)\s*=\s*"(.*)"', props) or re.search(r'WM_NAME\([^)]*\)\s*=\s*"(.*)"', props)
            title = nm_m.group(1) if nm_m else ""
            low = title.lower()
            if "desktop icons" in low or low == "wintools ditado":
                continue

            geom = subprocess.run(
                ["xwininfo", "-id", wid],
                capture_output=True, text=True, timeout=1.5, check=False,
            ).stdout
            if "IsViewable" not in geom:
                continue
            ax = int(re.search(r"Absolute upper-left X:\s*(-?\d+)", geom).group(1))
            ay = int(re.search(r"Absolute upper-left Y:\s*(-?\d+)", geom).group(1))
            ww = int(re.search(r"Width:\s*(\d+)", geom).group(1))
            hh = int(re.search(r"Height:\s*(\d+)", geom).group(1))
            ext = re.search(r"_GTK_FRAME_EXTENTS\([^)]*\)\s*=\s*(\d+),\s*(\d+),\s*(\d+),\s*(\d+)", props)
            if ext:
                l, r, t, b = map(int, ext.groups())
                ax += l
                ay += t
                ww -= (l + r)
                hh -= (t + b)
            if bounds is not None:
                bx1, by1, bx2, by2 = bounds
                x1 = max(bx1, ax)
                y1 = max(by1, ay)
                x2 = min(bx2, ax + ww)
                y2 = min(by2, ay + hh)
                ax, ay, ww, hh = x1, y1, x2 - x1, y2 - y1
            if ww < 24 or hh < 24:
                continue
            wins.append({"id": wid, "x": ax, "y": ay, "w": ww, "h": hh, "title": title})
        except Exception:
            continue
    return wins


def save_freeform_png(full_pb, pts: list[tuple[float, float]], min_x: int, min_y: int, scale_x: float, scale_y: float, out_path: str) -> tuple[int, int] | None:
    import cairo
    import gi
    gi.require_version("Gdk", "3.0")
    from gi.repository import Gdk

    if len(pts) < 3:
        return None
    img_w = full_pb.get_width()
    img_h = full_pb.get_height()
    gx1 = max(min_x, math.floor(min(p[0] for p in pts)) - 2)
    gy1 = max(min_y, math.floor(min(p[1] for p in pts)) - 2)
    gx2 = math.ceil(max(p[0] for p in pts)) + 2
    gy2 = math.ceil(max(p[1] for p in pts)) + 2
    px1 = max(0, min(img_w - 1, int(round((gx1 - min_x) * scale_x))))
    py1 = max(0, min(img_h - 1, int(round((gy1 - min_y) * scale_y))))
    px2 = max(px1 + 1, min(img_w, int(round((gx2 - min_x) * scale_x))))
    py2 = max(py1 + 1, min(img_h, int(round((gy2 - min_y) * scale_y))))
    pw, ph = px2 - px1, py2 - py1
    if pw < 5 or ph < 5:
        return None

    sub = full_pb.new_subpixbuf(px1, py1, pw, ph)
    surf = cairo.ImageSurface(cairo.FORMAT_ARGB32, pw, ph)
    cr = cairo.Context(surf)
    cr.set_operator(cairo.OPERATOR_CLEAR)
    cr.paint()
    cr.set_operator(cairo.OPERATOR_OVER)

    cr.move_to((pts[0][0] - min_x) * scale_x - px1, (pts[0][1] - min_y) * scale_y - py1)
    for px, py in pts[1:]:
        cr.line_to((px - min_x) * scale_x - px1, (py - min_y) * scale_y - py1)
    cr.close_path()
    cr.clip()
    Gdk.cairo_set_source_pixbuf(cr, sub, 0, 0)
    cr.paint()
    surf.write_to_png(out_path)
    return int(round(pw / scale_x)), int(round(ph / scale_y))


def save_rect_png(full_pb, gx1: float, gy1: float, gx2: float, gy2: float, min_x: int, min_y: int, scale_x: float, scale_y: float, out_path: str, upscale_small: bool = False) -> tuple[int, int, int, int, float]:
    import gi
    gi.require_version("GdkPixbuf", "2.0")
    from gi.repository import GdkPixbuf

    img_w = full_pb.get_width()
    img_h = full_pb.get_height()
    px1 = max(0, min(img_w - 1, int(round((gx1 - min_x) * scale_x))))
    py1 = max(0, min(img_h - 1, int(round((gy1 - min_y) * scale_y))))
    px2 = max(px1 + 1, min(img_w, int(round((gx2 - min_x) * scale_x))))
    py2 = max(py1 + 1, min(img_h, int(round((gy2 - min_y) * scale_y))))
    sub = full_pb.new_subpixbuf(px1, py1, px2 - px1, py2 - py1)
    upscale = 1.0
    if upscale_small and (sub.get_width() < 400 or sub.get_height() < 150):
        upscale = 2.0
        sub = sub.scale_simple(
            sub.get_width() * 2, sub.get_height() * 2, GdkPixbuf.InterpType.BILINEAR
        )
    sub.savev(out_path, "png", [], [])
    return px1, py1, px2 - px1, py2 - py1, upscale


def capture_via_portal(image_path: str) -> bool:
    import gi
    gi.require_version("Gio", "2.0")
    from gi.repository import Gio, GLib

    bus = Gio.bus_get_sync(Gio.BusType.SESSION, None)
    loop = GLib.MainLoop()
    result = {"uri": None}
    token = "snip_%d_%d" % (int(time.time() * 1000), os.getpid())
    options = GLib.Variant("a{sv}", {
        "interactive": GLib.Variant("b", True),
        "handle_token": GLib.Variant("s", token),
    })

    def on_response(conn, sender, obj_path, iface, signal, params, *user_data):
        try:
            code, results = params.unpack()
            if code == 0 and "uri" in results:
                v = results["uri"]
                result["uri"] = v.get_string() if hasattr(v, "get_string") else str(v)
        except Exception:
            pass
        loop.quit()

    res = bus.call_sync(
        DEST, PATH, IFACE, "Screenshot",
        GLib.Variant("(sa{sv})", ("", options)),
        GLib.VariantType("(o)"), Gio.DBusCallFlags.NONE, -1, None,
    )
    handle = res.unpack()[0]
    bus.signal_subscribe(DEST, REQUEST_IFACE, "Response", handle, None, Gio.DBusSignalFlags.NONE, on_response)
    GLib.timeout_add(60000, loop.quit)
    loop.run()
    if result["uri"]:
        src = GLib.filename_from_uri(result["uri"])[0]
        shutil.copyfile(src, image_path)
        return True
    return False


def run_wayland_fallback(mode: str) -> int:
    tmp_dir = tempfile.mkdtemp(prefix="wintools-snip-", dir="/tmp")
    tmp_png = os.path.join(tmp_dir, "capture.png")
    try:
        if mode == "ocr":
            notify("Extrair texto", "Selecione a área com o texto (ESC cancela).")
        if not capture_via_portal(tmp_png):
            return 0
        if mode == "ocr":
            words = run_ocr_tsv(tmp_png, psm=6)
            text = build_ocr_text(words)
            if not text:
                notify("Extrair texto", "Nenhum texto detectado.")
                return 0
            if copy_text_to_clipboard(text):
                notify("Texto copiado", text[:140].replace("\n", " "))
            else:
                notify("Extrair texto", "Falha ao copiar para a área de transferência.")
            return 0
        out_path = next_screenshot_path()
        shutil.copyfile(tmp_png, out_path)
        copied = copy_image_to_clipboard(out_path)
        msg = ("Copiada e salva em " if copied else "Salva em ") + out_path
        notify("Captura de tela", msg, icon=out_path)
        return 0
    finally:
        shutil.rmtree(tmp_dir, ignore_errors=True)


def rounded_rect(cr, x: float, y: float, w: float, h: float, r: float) -> None:
    r = min(r, w / 2.0, h / 2.0)
    cr.new_sub_path()
    cr.arc(x + w - r, y + r, r, -math.pi / 2.0, 0.0)
    cr.arc(x + w - r, y + h - r, r, 0.0, math.pi / 2.0)
    cr.arc(x + r, y + h - r, r, math.pi / 2.0, math.pi)
    cr.arc(x + r, y + r, r, math.pi, 3.0 * math.pi / 2.0)
    cr.close_path()


def run_overlay_x11(initial_mode: str) -> int:
    import cairo
    import gi
    gi.require_version("Gtk", "3.0")
    gi.require_version("Gdk", "3.0")
    gi.require_version("GdkPixbuf", "2.0")
    gi.require_version("Pango", "1.0")
    gi.require_version("PangoCairo", "1.0")
    from gi.repository import Gdk, GdkPixbuf, GLib, Gtk, Pango, PangoCairo

    full_pb = capture_full_desktop_x11()
    if full_pb is None:
        return run_wayland_fallback(initial_mode)

    img_w = full_pb.get_width()
    img_h = full_pb.get_height()
    display = Gdk.Display.get_default()
    if display is None:
        return 1

    monitors: list[tuple[int, int, int, int, int]] = []
    for i in range(display.get_n_monitors()):
        g = display.get_monitor(i).get_geometry()
        monitors.append((i, g.x, g.y, g.width, g.height))
    if not monitors:
        root = Gdk.Screen.get_default().get_root_window()
        monitors.append((0, 0, 0, root.get_width(), root.get_height()))

    min_x = min(m[1] for m in monitors)
    min_y = min(m[2] for m in monitors)
    max_x = max(m[1] + m[3] for m in monitors)
    max_y = max(m[2] + m[4] for m in monitors)
    total_w = max(1, max_x - min_x)
    total_h = max(1, max_y - min_y)
    scale_x = img_w / float(total_w)
    scale_y = img_h / float(total_h)

    # Monitor ativo sob o cursor (barra flutuante nasce nele)
    active_mon_idx = 0
    try:
        seat = display.get_default_seat()
        ptr = seat.get_pointer() if seat else None
        if ptr:
            _scr, px, py = ptr.get_position()
            for idx, gx, gy, gw, gh in monitors:
                if gx <= px < gx + gw and gy <= py < gy + gh:
                    active_mon_idx = idx
                    break
    except Exception:
        pass

    windows_list = enumerate_windows_x11((min_x, min_y, max_x, max_y))
    tmp_dir = tempfile.mkdtemp(prefix="wintools-snip-", dir="/tmp")

    state = {
        "mode": initial_mode if initial_mode in VALID_MODES else "rect",
        "start": None,
        "end": None,
        "freeform_pts": [],
        "hover_win": None,
        "hover_mon": active_mon_idx,
        "hover_item": None,
        "hover_action": None,
        "hover_ocr_pill": None,
        "ocr_region": None,  # (gx1, gy1, gx2, gy2)
        "ocr_words": [],     # dicts com gx, gy, gw, gh, text, line_key, par_key, key
        "ocr_selected": set(),
        "ocr_busy": False,
        "ocr_gen": 0,
        "ocr_status": "Arraste sobre o texto ou clique em Ler esta tela",
        "ocr_remove_nl": False,
        "ocr_drag_mode": None,  # None | 'region' | 'word_linear' | 'word_box'
        "ocr_anchor_idx": None,
        "ocr_drag_start": None,
        "ocr_drag_end": None,
        "active_mon": active_mon_idx,
        "done": False,
        "windows": [],
        "grabbed_seat": None,
        "bar_items": {},     # mon_idx -> list of (id, x, y, w, h, tooltip)
        "ocr_pill_items": {},  # mon_idx -> list of (id, x, y, w, h)
        "action_items": [],  # list of (id, gx, gy, w, h)
        "post_action": None,  # ('image', path, w, h) | ('freeform', path, w, h) | ('text', txt)
    }

    def redraw_all() -> None:
        for w in state["windows"]:
            w.queue_draw()

    def set_mode(new_mode: str) -> None:
        if new_mode not in VALID_MODES or state["mode"] == new_mode:
            return
        state["mode"] = new_mode
        state["start"] = None
        state["end"] = None
        state["freeform_pts"] = []
        state["ocr_gen"] += 1
        state["ocr_busy"] = False
        state["ocr_region"] = None
        state["ocr_words"] = []
        state["ocr_selected"] = set()
        state["ocr_drag_mode"] = None
        state["action_items"] = []
        state["ocr_status"] = "Arraste sobre o texto ou clique em Ler esta tela"
        redraw_all()

    def finish(post_action=None) -> None:
        if state["done"]:
            return
        state["done"] = True
        state["post_action"] = post_action
        state["ocr_gen"] += 1
        seat = state.get("grabbed_seat")
        if seat is not None:
            try:
                seat.ungrab()
            except Exception:
                pass
        for w in state["windows"]:
            try:
                w.hide()
                w.destroy()
            except Exception:
                pass
        Gtk.main_quit()

    def capture_and_finish_rect(gx1: float, gy1: float, gx2: float, gy2: float, label: str = "Captura de tela") -> None:
        if (gx2 - gx1) < 5 or (gy2 - gy1) < 5:
            return
        out_path = next_screenshot_path()
        _px1, _py1, pw, ph, _up = save_rect_png(full_pb, gx1, gy1, gx2, gy2, min_x, min_y, scale_x, scale_y, out_path)
        w_log = int(round(pw / scale_x))
        h_log = int(round(ph / scale_y))
        finish(("image", out_path, w_log, h_log, label))

    def capture_and_finish_freeform() -> None:
        pts = state["freeform_pts"]
        if len(pts) < 4:
            state["freeform_pts"] = []
            redraw_all()
            return
        out_path = next_screenshot_path()
        res = save_freeform_png(full_pb, pts, min_x, min_y, scale_x, scale_y, out_path)
        if res is None:
            state["freeform_pts"] = []
            redraw_all()
            return
        finish(("freeform", out_path, res[0], res[1], "Recorte livre"))

    def start_ocr_on_region(gx1: float, gy1: float, gx2: float, gy2: float, psm: int = 6) -> None:
        if (gx2 - gx1) < 10 or (gy2 - gy1) < 10:
            return
        state["ocr_gen"] += 1
        gen = state["ocr_gen"]
        state["ocr_region"] = (gx1, gy1, gx2, gy2)
        state["ocr_words"] = []
        state["ocr_selected"] = set()
        state["ocr_busy"] = True
        state["ocr_status"] = "Analisando texto…"
        state["action_items"] = []
        crop_path = os.path.join(tmp_dir, f"ocr_{gen}.png")
        px1, py1, _pw, _ph, upscale = save_rect_png(
            full_pb, gx1, gy1, gx2, gy2, min_x, min_y, scale_x, scale_y, crop_path, upscale_small=True
        )
        redraw_all()

        def _worker() -> None:
            try:
                raw_words = run_ocr_tsv(crop_path, psm=psm)
                mapped = []
                for w in raw_words:
                    wx = min_x + (px1 + w["left"] / upscale) / scale_x
                    wy = min_y + (py1 + w["top"] / upscale) / scale_y
                    ww = (w["width"] / upscale) / scale_x
                    wh = (w["height"] / upscale) / scale_y
                    mapped.append({
                        "text": w["text"],
                        "gx": wx,
                        "gy": wy,
                        "gw": ww,
                        "gh": wh,
                        "key": w["key"],
                        "line_key": w["line_key"],
                        "par_key": w["par_key"],
                    })
                err = ""
            except Exception as exc:
                mapped = []
                err = str(exc)

            def _apply() -> bool:
                if state["done"] or state["ocr_gen"] != gen:
                    return False
                state["ocr_busy"] = False
                state["ocr_words"] = mapped
                if err:
                    state["ocr_status"] = "Erro no OCR: " + err[:40]
                elif mapped:
                    state["ocr_status"] = f"{len(mapped)} palavras • arraste para selecionar ou Enter copia tudo"
                else:
                    state["ocr_status"] = "Nenhum texto encontrado nessa área"
                redraw_all()
                return False

            GLib.idle_add(_apply)

        threading.Thread(target=_worker, daemon=True).start()

    def ocr_copy_and_exit(only_selected: bool) -> None:
        words = state["ocr_words"]
        if not words:
            return
        sel = state["ocr_selected"] if (only_selected and state["ocr_selected"]) else None
        txt = build_ocr_text(words, sel, remove_newlines=state["ocr_remove_nl"])
        if txt:
            finish(("text", txt, 0, 0, "Texto extraído"))

    def find_word_at(gx: float, gy: float) -> int | None:
        for i, w in enumerate(state["ocr_words"]):
            if w["gx"] - 2 <= gx <= w["gx"] + w["gw"] + 2 and w["gy"] - 2 <= gy <= w["gy"] + w["gh"] + 2:
                return i
        return None

    def find_nearest_word(gx: float, gy: float) -> int | None:
        best_i = None
        best_d = 1e18
        for i, w in enumerate(state["ocr_words"]):
            cx = w["gx"] + w["gw"] / 2.0
            cy = w["gy"] + w["gh"] / 2.0
            d = (cx - gx) ** 2 + (cy - gy) ** 2
            if d < best_d:
                best_d = d
                best_i = i
        return best_i

    def draw_text(cr, text: str, x: float, y: float, size_pt: float = 9.0, weight: str = "Medium", rgba=(0.95, 0.97, 1.0, 0.96), center: bool = False):
        layout = PangoCairo.create_layout(cr)
        layout.set_font_description(Pango.FontDescription(f"Sans {weight} {size_pt}"))
        layout.set_text(text, -1)
        _ink, log = layout.get_pixel_extents()
        tw, th = float(log.width), float(log.height)
        cr.set_source_rgba(*rgba)
        if center:
            cr.move_to(x - tw / 2.0, y - th / 2.0)
        else:
            cr.move_to(x, y)
        PangoCairo.show_layout(cr, layout)
        return tw, th

    def draw_badge(cr, text: str, cx: float, top_y: float, mon_w: int, mon_h: int) -> None:
        layout = PangoCairo.create_layout(cr)
        layout.set_font_description(Pango.FontDescription("Sans Medium 9.0"))
        layout.set_text(text, -1)
        _ink, log = layout.get_pixel_extents()
        pad_x, pad_y = 9.0, 4.5
        bw = log.width + pad_x * 2
        bh = log.height + pad_y * 2
        bx = max(8.0, min(mon_w - bw - 8.0, cx - bw / 2.0))
        by = max(72.0, min(mon_h - bh - 8.0, top_y))
        rounded_rect(cr, bx, by, bw, bh, 6.0)
        cr.set_source_rgba(0.06, 0.09, 0.14, 0.90)
        cr.fill_preserve()
        cr.set_source_rgba(1.0, 1.0, 1.0, 0.14)
        cr.set_line_width(1.0)
        cr.stroke()
        cr.set_source_rgba(0.95, 0.97, 1.0, 0.96)
        cr.move_to(bx + pad_x, by + pad_y)
        PangoCairo.show_layout(cr, layout)

    def draw_mode_icon(cr, kind: str, cx: float, cy: float, color) -> None:
        cr.save()
        cr.translate(cx, cy)
        cr.set_source_rgba(*color)
        cr.set_line_width(1.65)
        cr.set_line_cap(cairo.LINE_CAP_ROUND)
        cr.set_line_join(cairo.LINE_JOIN_ROUND)
        if kind == "rect":
            cr.set_dash([3.2, 2.2])
            rounded_rect(cr, -8.5, -7.0, 17.0, 14.0, 2.0)
            cr.stroke()
            cr.set_dash([])
            cr.move_to(5.0, 5.5)
            cr.line_to(10.0, 5.5)
            cr.move_to(7.5, 3.0)
            cr.line_to(7.5, 8.0)
            cr.stroke()
        elif kind == "window":
            rounded_rect(cr, -9.0, -7.2, 18.0, 14.4, 2.0)
            cr.stroke()
            cr.move_to(-9.0, -3.0)
            cr.line_to(9.0, -3.0)
            cr.stroke()
            cr.arc(-5.6, -5.1, 0.9, 0, math.tau)
            cr.fill()
            cr.arc(-2.7, -5.1, 0.9, 0, math.tau)
            cr.fill()
        elif kind == "fullscreen":
            for sx, sy in ((-1, -1), (1, -1), (1, 1), (-1, 1)):
                cr.move_to(sx * 9.0, sy * 3.0)
                cr.line_to(sx * 9.0, sy * 7.2)
                cr.line_to(sx * 4.5, sy * 7.2)
            cr.stroke()
        elif kind == "freeform":
            cr.set_dash([2.8, 2.2])
            cr.move_to(-6.0, -6.5)
            cr.curve_to(4.0, -10.5, 10.5, -3.5, 7.5, 3.0)
            cr.curve_to(5.0, 9.0, -4.5, 9.5, -8.0, 3.5)
            cr.curve_to(-10.5, -1.0, -9.0, -5.0, -6.0, -6.5)
            cr.stroke()
            cr.set_dash([])
        elif kind == "ocr":
            for sx, sy in ((-1, -1), (1, -1), (1, 1), (-1, 1)):
                cr.move_to(sx * 8.5, sy * 3.8)
                cr.line_to(sx * 8.5, sy * 7.2)
                cr.line_to(sx * 4.8, sy * 7.2)
            cr.stroke()
            cr.move_to(-4.5, -2.5)
            cr.line_to(4.5, -2.5)
            cr.move_to(-4.5, 0.8)
            cr.line_to(4.5, 0.8)
            cr.move_to(-4.5, 4.1)
            cr.line_to(1.8, 4.1)
            cr.stroke()
        elif kind == "close":
            cr.move_to(-5.2, -5.2)
            cr.line_to(5.2, 5.2)
            cr.move_to(5.2, -5.2)
            cr.line_to(-5.2, 5.2)
            cr.stroke()
        cr.restore()

    def build_bar_layout(mon_w: int):
        btn_w, btn_h, gap, pad = 38.0, 34.0, 4.0, 7.0
        sep_w = 13.0
        items_spec = [
            ("rect", "Recorte retangular (1 / R)"),
            ("window", "Captura de janela (2 / W)"),
            ("fullscreen", "Tela inteira (3 / F)"),
            ("freeform", "Recorte livre (4 / L)"),
            ("sep", ""),
            ("ocr", "Extrator de texto — OCR (5 / T)"),
            ("sep", ""),
            ("close", "Fechar (Esc)"),
        ]
        total_w = pad * 2
        for kind, _tip in items_spec:
            total_w += sep_w if kind == "sep" else btn_w
        total_w += gap * (len(items_spec) - 1)
        bar_h = 46.0
        bx = (mon_w - total_w) / 2.0
        by = 14.0
        cur_x = bx + pad
        layout = []
        for kind, tip in items_spec:
            if kind == "sep":
                layout.append(("sep", cur_x, by + 10.0, sep_w, bar_h - 20.0, ""))
                cur_x += sep_w + gap
            else:
                layout.append((kind, cur_x, by + (bar_h - btn_h) / 2.0, btn_w, btn_h, tip))
                cur_x += btn_w + gap
        return bx, by, total_w, bar_h, layout

    class SnipOverlay(Gtk.Window):
        def __init__(self, idx: int, gx: int, gy: int, gw: int, gh: int, mon_pb):
            super().__init__(type=Gtk.WindowType.POPUP)
            self.idx = idx
            self.gx = gx
            self.gy = gy
            self.gw = gw
            self.gh = gh
            self.mon_pb = mon_pb
            self._last_cursor = None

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
            self.connect("realize", lambda w: self._set_cursor(Gdk.CursorType.CROSSHAIR))
            self.connect("draw", self.on_draw)
            self.connect("button-press-event", self.on_press)
            self.connect("motion-notify-event", self.on_motion)
            self.connect("button-release-event", self.on_release)
            self.connect("key-press-event", self.on_key)

        def _set_cursor(self, ctype) -> None:
            if self._last_cursor == ctype:
                return
            gdk_win = self.get_window()
            if gdk_win is None:
                return
            try:
                cur = Gdk.Cursor.new_for_display(display, ctype)
            except Exception:
                cur = Gdk.Cursor(ctype)
            gdk_win.set_cursor(cur)
            self._last_cursor = ctype

        def _hit_bar(self, lx: float, ly: float):
            for kind, ix, iy, iw, ih, _tip in state["bar_items"].get(self.idx, []):
                if kind != "sep" and ix <= lx <= ix + iw and iy <= ly <= iy + ih:
                    return kind
            return None

        def _hit_ocr_pill(self, lx: float, ly: float):
            for kind, ix, iy, iw, ih in state["ocr_pill_items"].get(self.idx, []):
                if ix <= lx <= ix + iw and iy <= ly <= iy + ih:
                    return kind
            return None

        def _hit_action(self, gx: float, gy: float):
            for kind, ix, iy, iw, ih in state["action_items"]:
                if ix <= gx <= ix + iw and iy <= gy <= iy + ih:
                    return kind
            return None

        def _update_cursor(self, lx: float, ly: float, gx: float, gy: float) -> None:
            if self._hit_bar(lx, ly) or self._hit_ocr_pill(lx, ly) or self._hit_action(gx, gy):
                self._set_cursor(Gdk.CursorType.HAND2)
                return
            mode = state["mode"]
            if mode in ("window", "fullscreen"):
                self._set_cursor(Gdk.CursorType.LEFT_PTR)
            elif mode == "ocr" and state["ocr_words"] and find_word_at(gx, gy) is not None:
                self._set_cursor(Gdk.CursorType.XTERM)
            else:
                self._set_cursor(Gdk.CursorType.CROSSHAIR)

        def on_draw(self, _widget, cr: cairo.Context) -> bool:
            if self.mon_pb is not None:
                Gdk.cairo_set_source_pixbuf(cr, self.mon_pb, 0, 0)
                cr.paint()

            mode = state["mode"]
            # Camada escura com recorte limpo da area ativa
            cr.save()
            cr.set_fill_rule(cairo.FILL_RULE_EVEN_ODD)
            cr.rectangle(0, 0, self.gw, self.gh)

            highlight_rect = None
            highlight_label = None
            if mode == "rect" and state["start"] and state["end"]:
                gx1 = min(state["start"][0], state["end"][0])
                gy1 = min(state["start"][1], state["end"][1])
                gx2 = max(state["start"][0], state["end"][0])
                gy2 = max(state["start"][1], state["end"][1])
                lx1, ly1 = max(0.0, gx1 - self.gx), max(0.0, gy1 - self.gy)
                lx2, ly2 = min(float(self.gw), gx2 - self.gx), min(float(self.gh), gy2 - self.gy)
                if lx2 > lx1 and ly2 > ly1:
                    cr.rectangle(lx1, ly1, lx2 - lx1, ly2 - ly1)
                    tw, th = max(1, int(gx2 - gx1)), max(1, int(gy2 - gy1))
                    highlight_rect = (lx1, ly1, lx2 - lx1, ly2 - ly1)
                    highlight_label = f"{tw} × {th}  •  {format_aspect(tw, th)}"
            elif mode == "window" and state["hover_win"]:
                hw = state["hover_win"]
                lx1, ly1 = max(0.0, hw["x"] - self.gx), max(0.0, hw["y"] - self.gy)
                lx2 = min(float(self.gw), hw["x"] + hw["w"] - self.gx)
                ly2 = min(float(self.gh), hw["y"] + hw["h"] - self.gy)
                if lx2 > lx1 and ly2 > ly1:
                    cr.rectangle(lx1, ly1, lx2 - lx1, ly2 - ly1)
                    highlight_rect = (lx1, ly1, lx2 - lx1, ly2 - ly1)
                    short_t = hw["title"][:34] + ("…" if len(hw["title"]) > 34 else "")
                    highlight_label = f"{short_t}  •  {hw['w']} × {hw['h']}  •  {format_aspect(hw['w'], hw['h'])}" if short_t else f"{hw['w']} × {hw['h']}  •  {format_aspect(hw['w'], hw['h'])}"
            elif mode == "fullscreen" and state["hover_mon"] == self.idx:
                cr.rectangle(0, 0, self.gw, self.gh)
                highlight_rect = (2.0, 2.0, self.gw - 4.0, self.gh - 4.0)
                highlight_label = f"Monitor {self.idx + 1}  •  {self.gw} × {self.gh}  •  {format_aspect(self.gw, self.gh)}"
            elif mode == "freeform" and len(state["freeform_pts"]) >= 2:
                pts = state["freeform_pts"]
                cr.new_sub_path()
                cr.move_to(pts[0][0] - self.gx, pts[0][1] - self.gy)
                for px, py in pts[1:]:
                    cr.line_to(px - self.gx, py - self.gy)
                cr.close_path()
            elif mode == "ocr":
                reg = state["ocr_region"]
                if state["ocr_drag_mode"] == "region" and state["start"] and state["end"]:
                    reg = (
                        min(state["start"][0], state["end"][0]),
                        min(state["start"][1], state["end"][1]),
                        max(state["start"][0], state["end"][0]),
                        max(state["start"][1], state["end"][1]),
                    )
                if reg is not None:
                    lx1, ly1 = max(0.0, reg[0] - self.gx), max(0.0, reg[1] - self.gy)
                    lx2, ly2 = min(float(self.gw), reg[2] - self.gx), min(float(self.gh), reg[3] - self.gy)
                    if lx2 > lx1 and ly2 > ly1:
                        cr.rectangle(lx1, ly1, lx2 - lx1, ly2 - ly1)
                        highlight_rect = (lx1, ly1, lx2 - lx1, ly2 - ly1)

            cr.set_source_rgba(0.0, 0.0, 0.0, 0.42)
            cr.fill()
            cr.restore()

            # Borda azul + badge dimensoes/proporcao
            if highlight_rect is not None:
                lx, ly, lw, lh = highlight_rect
                cr.set_source_rgba(0.298, 0.761, 1.0, 0.96)
                cr.set_line_width(2.2)
                cr.rectangle(lx + 1, ly + 1, max(1.0, lw - 2), max(1.0, lh - 2))
                cr.stroke()
                if highlight_label:
                    by = ly - 32.0 if ly - 32.0 >= 72.0 else ly + 10.0
                    draw_badge(cr, highlight_label, lx + lw / 2.0, by, self.gw, self.gh)

            # Contorno do recorte livre
            if mode == "freeform" and len(state["freeform_pts"]) >= 2:
                pts = state["freeform_pts"]
                cr.save()
                cr.move_to(pts[0][0] - self.gx, pts[0][1] - self.gy)
                for px, py in pts[1:]:
                    cr.line_to(px - self.gx, py - self.gy)
                cr.set_source_rgba(0.298, 0.761, 1.0, 0.96)
                cr.set_line_width(2.2)
                cr.set_line_cap(cairo.LINE_CAP_ROUND)
                cr.set_line_join(cairo.LINE_JOIN_ROUND)
                cr.stroke()
                cr.restore()
                gx1 = min(p[0] for p in pts)
                gy1 = min(p[1] for p in pts)
                gx2 = max(p[0] for p in pts)
                gy2 = max(p[1] for p in pts)
                tw, th = max(1, int(gx2 - gx1)), max(1, int(gy2 - gy1))
                draw_badge(cr, f"Livre  •  {tw} × {th}  •  {format_aspect(tw, th)}", (gx1 + gx2) / 2.0 - self.gx, gy1 - self.gy - 32.0, self.gw, self.gh)

            # Palavras detectadas e selecionadas no modo OCR
            if mode == "ocr" and state["ocr_words"]:
                for i, w in enumerate(state["ocr_words"]):
                    wx = w["gx"] - self.gx
                    wy = w["gy"] - self.gy
                    if wx + w["gw"] < 0 or wx > self.gw or wy + w["gh"] < 0 or wy > self.gh:
                        continue
                    rounded_rect(cr, wx - 1.5, wy - 1.0, w["gw"] + 3.0, w["gh"] + 2.0, 2.5)
                    if i in state["ocr_selected"]:
                        cr.set_source_rgba(0.298, 0.761, 1.0, 0.44)
                        cr.fill_preserve()
                        cr.set_source_rgba(0.298, 0.761, 1.0, 0.92)
                        cr.set_line_width(1.2)
                        cr.stroke()
                    else:
                        cr.set_source_rgba(1.0, 1.0, 1.0, 0.14)
                        cr.fill_preserve()
                        cr.set_source_rgba(0.298, 0.761, 1.0, 0.42)
                        cr.set_line_width(0.8)
                        cr.stroke()

                if state["ocr_drag_mode"] == "word_box" and state["ocr_drag_start"] and state["ocr_drag_end"]:
                    x1 = min(state["ocr_drag_start"][0], state["ocr_drag_end"][0]) - self.gx
                    y1 = min(state["ocr_drag_start"][1], state["ocr_drag_end"][1]) - self.gy
                    x2 = max(state["ocr_drag_start"][0], state["ocr_drag_end"][0]) - self.gx
                    y2 = max(state["ocr_drag_start"][1], state["ocr_drag_end"][1]) - self.gy
                    cr.set_source_rgba(0.298, 0.761, 1.0, 0.18)
                    cr.rectangle(x1, y1, x2 - x1, y2 - y1)
                    cr.fill_preserve()
                    cr.set_source_rgba(0.298, 0.761, 1.0, 0.9)
                    cr.set_line_width(1.2)
                    cr.stroke()

            # Barra flutuante de captura (no monitor ativo)
            if self.idx == state["active_mon"]:
                bx, by, bw, bh, layout = build_bar_layout(self.gw)
                state["bar_items"][self.idx] = layout

                rounded_rect(cr, bx, by + 3.0, bw, bh, 12.0)
                cr.set_source_rgba(0.0, 0.0, 0.0, 0.34)
                cr.fill()

                rounded_rect(cr, bx, by, bw, bh, 12.0)
                cr.set_source_rgba(0.094, 0.133, 0.204, 0.94)
                cr.fill_preserve()
                cr.set_source_rgba(1.0, 1.0, 1.0, 0.14)
                cr.set_line_width(1.0)
                cr.stroke()

                hover_tip = ""
                for kind, ix, iy, iw, ih, tip in layout:
                    if kind == "sep":
                        cr.move_to(ix + iw / 2.0, iy)
                        cr.line_to(ix + iw / 2.0, iy + ih)
                        cr.set_source_rgba(1.0, 1.0, 1.0, 0.15)
                        cr.set_line_width(1.0)
                        cr.stroke()
                        continue
                    is_active = (kind == mode)
                    is_hover = (state["hover_item"] == kind)
                    if is_active:
                        rounded_rect(cr, ix, iy, iw, ih, 8.0)
                        cr.set_source_rgba(0.298, 0.761, 1.0, 0.96)
                        cr.fill()
                        col = (0.05, 0.10, 0.16, 0.98)
                    elif is_hover:
                        rounded_rect(cr, ix, iy, iw, ih, 8.0)
                        cr.set_source_rgba(1.0, 1.0, 1.0, 0.12)
                        cr.fill()
                        col = (0.97, 0.98, 1.0, 0.98)
                    else:
                        col = (0.88, 0.92, 0.97, 0.88)
                    draw_mode_icon(cr, kind, ix + iw / 2.0, iy + ih / 2.0, col)
                    if is_hover and tip:
                        hover_tip = tip

                # Pilula secundaria do modo OCR
                if mode == "ocr":
                    py = by + bh + 8.0
                    btn_scan_w = 108.0
                    btn_nl_w = 106.0
                    status_layout = PangoCairo.create_layout(cr)
                    status_layout.set_font_description(Pango.FontDescription("Sans 8.5"))
                    status_layout.set_text(state["ocr_status"], -1)
                    _i, slog = status_layout.get_pixel_extents()
                    pw = min(self.gw - 24.0, btn_scan_w + btn_nl_w + slog.width + 44.0)
                    px = (self.gw - pw) / 2.0
                    ph = 32.0
                    rounded_rect(cr, px, py, pw, ph, 9.0)
                    cr.set_source_rgba(0.08, 0.12, 0.19, 0.92)
                    cr.fill_preserve()
                    cr.set_source_rgba(1.0, 1.0, 1.0, 0.12)
                    cr.set_line_width(1.0)
                    cr.stroke()

                    scan_rect = ("scan_monitor", px + 6.0, py + 4.0, btn_scan_w, 24.0)
                    nl_rect = ("toggle_nl", px + 12.0 + btn_scan_w, py + 4.0, btn_nl_w, 24.0)
                    state["ocr_pill_items"][self.idx] = [scan_rect, nl_rect]

                    for kind, rx, ry, rw, rh in (scan_rect, nl_rect):
                        rounded_rect(cr, rx, ry, rw, rh, 6.0)
                        if kind == "toggle_nl" and state["ocr_remove_nl"]:
                            cr.set_source_rgba(0.298, 0.761, 1.0, 0.92)
                            cr.fill()
                            tcol = (0.05, 0.10, 0.16, 0.98)
                        elif state["hover_ocr_pill"] == kind:
                            cr.set_source_rgba(1.0, 1.0, 1.0, 0.16)
                            cr.fill()
                            tcol = (0.96, 0.98, 1.0, 0.98)
                        else:
                            cr.set_source_rgba(1.0, 1.0, 1.0, 0.08)
                            cr.fill()
                            tcol = (0.92, 0.95, 0.99, 0.92)
                        lbl = "Ler esta tela" if kind == "scan_monitor" else ("✓ Sem quebras" if state["ocr_remove_nl"] else "Sem quebras")
                        draw_text(cr, lbl, rx + rw / 2.0, ry + rh / 2.0, size_pt=8.4, rgba=tcol, center=True)

                    draw_text(
                        cr, state["ocr_status"],
                        px + btn_scan_w + btn_nl_w + 26.0, py + ph / 2.0 - slog.height / 2.0,
                        size_pt=8.5, weight="", rgba=(0.82, 0.87, 0.94, 0.90),
                    )
                else:
                    state["ocr_pill_items"][self.idx] = []
                    if hover_tip:
                        draw_badge(cr, hover_tip, self.gw / 2.0, by + bh + 8.0, self.gw, self.gh)
            else:
                state["bar_items"][self.idx] = []
                state["ocr_pill_items"][self.idx] = []

            # Barra flutuante de acoes OCR (Copiar selecao / Copiar tudo / Limpar)
            if mode == "ocr" and state["ocr_words"] and state["ocr_region"] is not None:
                rx1, ry1, rx2, ry2 = state["ocr_region"]
                ac_cx = (rx1 + rx2) / 2.0
                ac_y = ry2 + 10.0
                mon_hit = (self.gx <= ac_cx < self.gx + self.gw and self.gy <= min(self.gy + self.gh - 50, max(self.gy + 105, ac_y)) < self.gy + self.gh)
                if mon_hit:
                    n_sel = len(state["ocr_selected"])
                    btns = []
                    if n_sel > 0:
                        btns.append(("copy_sel", f"Copiar seleção ({n_sel})", True))
                    btns.append(("copy_all", f"Copiar tudo ({len(state['ocr_words'])})", n_sel == 0))
                    btns.append(("clear_ocr", "Limpar", False))
                    widths = [max(74.0, len(lbl) * 7.0 + 22.0) for _, lbl, _ in btns]
                    abw = sum(widths) + 8.0 * (len(btns) - 1) + 14.0
                    abh = 36.0
                    agx = max(self.gx + 10.0, min(self.gx + self.gw - abw - 10.0, ac_cx - abw / 2.0))
                    agy = ac_y if ac_y + abh < self.gy + self.gh - 12.0 else max(self.gy + 106.0, ry1 - abh - 10.0)
                    alx, aly = agx - self.gx, agy - self.gy
                    rounded_rect(cr, alx, aly, abw, abh, 9.0)
                    cr.set_source_rgba(0.08, 0.12, 0.19, 0.95)
                    cr.fill_preserve()
                    cr.set_source_rgba(1.0, 1.0, 1.0, 0.16)
                    cr.set_line_width(1.0)
                    cr.stroke()
                    cur_gx = agx + 7.0
                    new_actions = []
                    for (kind, lbl, primary), w in zip(btns, widths):
                        lx_b, ly_b = cur_gx - self.gx, aly + 5.0
                        rounded_rect(cr, lx_b, ly_b, w, 26.0, 6.0)
                        if primary:
                            cr.set_source_rgba(0.298, 0.761, 1.0, 0.96 if state["hover_action"] != kind else 1.0)
                            cr.fill()
                            tcol = (0.05, 0.10, 0.16, 0.98)
                        elif state["hover_action"] == kind:
                            cr.set_source_rgba(1.0, 1.0, 1.0, 0.18)
                            cr.fill()
                            tcol = (0.97, 0.98, 1.0, 0.98)
                        else:
                            cr.set_source_rgba(1.0, 1.0, 1.0, 0.09)
                            cr.fill()
                            tcol = (0.93, 0.96, 1.0, 0.94)
                        draw_text(cr, lbl, lx_b + w / 2.0, ly_b + 13.0, size_pt=8.4, rgba=tcol, center=True)
                        new_actions.append((kind, cur_gx, agy + 5.0, w, 26.0))
                        cur_gx += w + 8.0
                    state["action_items"] = new_actions

            return False

        def on_press(self, _widget, event) -> bool:
            if event.button == 3:
                finish(None)
                return True
            if event.button != 1:
                return False

            lx, ly = float(event.x), float(event.y)
            gx, gy = float(event.x_root), float(event.y_root)
            state["active_mon"] = self.idx

            bar_hit = self._hit_bar(lx, ly)
            if bar_hit is not None:
                if bar_hit == "close":
                    finish(None)
                else:
                    set_mode(bar_hit)
                return True

            pill_hit = self._hit_ocr_pill(lx, ly)
            if pill_hit == "scan_monitor":
                start_ocr_on_region(self.gx, self.gy, self.gx + self.gw, self.gy + self.gh, psm=3)
                return True
            if pill_hit == "toggle_nl":
                state["ocr_remove_nl"] = not state["ocr_remove_nl"]
                redraw_all()
                return True

            act_hit = self._hit_action(gx, gy)
            if act_hit == "copy_sel":
                ocr_copy_and_exit(only_selected=True)
                return True
            if act_hit == "copy_all":
                ocr_copy_and_exit(only_selected=False)
                return True
            if act_hit == "clear_ocr":
                state["ocr_gen"] += 1
                state["ocr_busy"] = False
                state["ocr_region"] = None
                state["ocr_words"] = []
                state["ocr_selected"] = set()
                state["action_items"] = []
                state["ocr_status"] = "Arraste sobre o texto ou clique em Ler esta tela"
                redraw_all()
                return True

            mode = state["mode"]
            if mode == "rect":
                state["start"] = (gx, gy)
                state["end"] = (gx, gy)
                redraw_all()
                return True
            if mode == "window":
                hw = state["hover_win"]
                if hw:
                    capture_and_finish_rect(hw["x"], hw["y"], hw["x"] + hw["w"], hw["y"] + hw["h"], "Captura de janela")
                return True
            if mode == "fullscreen":
                capture_and_finish_rect(self.gx, self.gy, self.gx + self.gw, self.gy + self.gh, "Tela inteira")
                return True
            if mode == "freeform":
                state["freeform_pts"] = [(gx, gy)]
                redraw_all()
                return True
            if mode == "ocr":
                widx = find_word_at(gx, gy)
                if event.type == Gdk.EventType._2BUTTON_PRESS and widx is not None:
                    state["ocr_selected"] = {widx}
                    redraw_all()
                    return True
                if widx is not None:
                    state["ocr_drag_mode"] = "word_linear"
                    state["ocr_anchor_idx"] = widx
                    state["ocr_selected"] = {widx}
                    redraw_all()
                    return True
                reg = state["ocr_region"]
                if state["ocr_words"] and reg and reg[0] <= gx <= reg[2] and reg[1] <= gy <= reg[3]:
                    state["ocr_drag_mode"] = "word_box"
                    state["ocr_drag_start"] = (gx, gy)
                    state["ocr_drag_end"] = (gx, gy)
                    state["ocr_selected"] = set()
                    redraw_all()
                    return True
                state["ocr_drag_mode"] = "region"
                state["ocr_gen"] += 1
                state["ocr_busy"] = False
                state["ocr_region"] = None
                state["ocr_words"] = []
                state["ocr_selected"] = set()
                state["action_items"] = []
                state["start"] = (gx, gy)
                state["end"] = (gx, gy)
                redraw_all()
                return True
            return False

        def on_motion(self, _widget, event) -> bool:
            lx, ly = float(event.x), float(event.y)
            gx, gy = float(event.x_root), float(event.y_root)

            bar_hit = self._hit_bar(lx, ly)
            pill_hit = self._hit_ocr_pill(lx, ly)
            act_hit = self._hit_action(gx, gy)
            changed = (
                bar_hit != state["hover_item"]
                or pill_hit != state["hover_ocr_pill"]
                or act_hit != state["hover_action"]
                or self.idx != state["hover_mon"]
            )
            state["hover_item"] = bar_hit
            state["hover_ocr_pill"] = pill_hit
            state["hover_action"] = act_hit
            state["hover_mon"] = self.idx

            mode = state["mode"]
            if mode == "rect" and state["start"]:
                state["end"] = (gx, gy)
                changed = True
            elif mode == "window":
                found = None
                for w in windows_list:
                    if w["x"] <= gx <= w["x"] + w["w"] and w["y"] <= gy <= w["y"] + w["h"]:
                        found = w
                        break
                if found != state["hover_win"]:
                    state["hover_win"] = found
                    changed = True
            elif mode == "freeform" and state["freeform_pts"]:
                prev = state["freeform_pts"][-1]
                if (gx - prev[0]) ** 2 + (gy - prev[1]) ** 2 >= 9.0:
                    state["freeform_pts"].append((gx, gy))
                    changed = True
            elif mode == "ocr":
                dm = state["ocr_drag_mode"]
                if dm == "region" and state["start"]:
                    state["end"] = (gx, gy)
                    changed = True
                elif dm == "word_linear" and state["ocr_anchor_idx"] is not None:
                    cur = find_word_at(gx, gy)
                    if cur is None:
                        cur = find_nearest_word(gx, gy)
                    if cur is not None:
                        lo, hi = min(state["ocr_anchor_idx"], cur), max(state["ocr_anchor_idx"], cur)
                        new_sel = set(range(lo, hi + 1))
                        if new_sel != state["ocr_selected"]:
                            state["ocr_selected"] = new_sel
                            changed = True
                elif dm == "word_box" and state["ocr_drag_start"]:
                    state["ocr_drag_end"] = (gx, gy)
                    x1 = min(state["ocr_drag_start"][0], gx)
                    y1 = min(state["ocr_drag_start"][1], gy)
                    x2 = max(state["ocr_drag_start"][0], gx)
                    y2 = max(state["ocr_drag_start"][1], gy)
                    state["ocr_selected"] = {
                        i for i, w in enumerate(state["ocr_words"])
                        if x1 <= w["gx"] + w["gw"] / 2.0 <= x2 and y1 <= w["gy"] + w["gh"] / 2.0 <= y2
                    }
                    changed = True

            self._update_cursor(lx, ly, gx, gy)
            if changed:
                redraw_all()
            return True

        def on_release(self, _widget, event) -> bool:
            if event.button != 1:
                return False
            gx, gy = float(event.x_root), float(event.y_root)
            mode = state["mode"]
            if mode == "rect" and state["start"]:
                gx1 = min(state["start"][0], gx)
                gy1 = min(state["start"][1], gy)
                gx2 = max(state["start"][0], gx)
                gy2 = max(state["start"][1], gy)
                state["start"] = None
                state["end"] = None
                if (gx2 - gx1) >= 6 and (gy2 - gy1) >= 6:
                    capture_and_finish_rect(gx1, gy1, gx2, gy2)
                else:
                    redraw_all()
                return True
            if mode == "freeform" and state["freeform_pts"]:
                capture_and_finish_freeform()
                return True
            if mode == "ocr":
                dm = state["ocr_drag_mode"]
                state["ocr_drag_mode"] = None
                state["ocr_drag_start"] = None
                state["ocr_drag_end"] = None
                if dm == "region" and state["start"]:
                    gx1 = min(state["start"][0], gx)
                    gy1 = min(state["start"][1], gy)
                    gx2 = max(state["start"][0], gx)
                    gy2 = max(state["start"][1], gy)
                    state["start"] = None
                    state["end"] = None
                    if (gx2 - gx1) >= 12 and (gy2 - gy1) >= 12:
                        start_ocr_on_region(gx1, gy1, gx2, gy2, psm=6)
                    else:
                        redraw_all()
                else:
                    redraw_all()
                return True
            return False

        def on_key(self, _widget, event) -> bool:
            kv = event.keyval
            ctrl = bool(event.state & Gdk.ModifierType.CONTROL_MASK)
            if kv == Gdk.KEY_Escape:
                finish(None)
                return True
            if ctrl and kv in (Gdk.KEY_c, Gdk.KEY_C) and state["mode"] == "ocr" and state["ocr_words"]:
                ocr_copy_and_exit(only_selected=bool(state["ocr_selected"]))
                return True
            if ctrl and kv in (Gdk.KEY_a, Gdk.KEY_A) and state["mode"] == "ocr" and state["ocr_words"]:
                state["ocr_selected"] = set(range(len(state["ocr_words"])))
                redraw_all()
                return True
            if kv in (Gdk.KEY_Return, Gdk.KEY_KP_Enter) and state["mode"] == "ocr" and state["ocr_words"]:
                ocr_copy_and_exit(only_selected=bool(state["ocr_selected"]))
                return True
            key_map = {
                Gdk.KEY_1: "rect", Gdk.KEY_r: "rect", Gdk.KEY_R: "rect",
                Gdk.KEY_2: "window", Gdk.KEY_w: "window", Gdk.KEY_W: "window",
                Gdk.KEY_3: "fullscreen", Gdk.KEY_f: "fullscreen", Gdk.KEY_F: "fullscreen",
                Gdk.KEY_4: "freeform", Gdk.KEY_l: "freeform", Gdk.KEY_L: "freeform",
                Gdk.KEY_5: "ocr", Gdk.KEY_t: "ocr", Gdk.KEY_T: "ocr",
            }
            if kv in key_map:
                set_mode(key_map[kv])
                return True
            return False

    try:
        for idx, gx, gy, gw, gh in monitors:
            px = max(0, min(img_w - 1, int(round((gx - min_x) * scale_x))))
            py = max(0, min(img_h - 1, int(round((gy - min_y) * scale_y))))
            pw = max(1, min(img_w - px, int(round(gw * scale_x))))
            ph = max(1, min(img_h - py, int(round(gh * scale_y))))
            mon_pb = full_pb.new_subpixbuf(px, py, pw, ph)
            if pw != gw or ph != gh:
                mon_pb = mon_pb.scale_simple(gw, gh, GdkPixbuf.InterpType.BILINEAR)
            win = SnipOverlay(idx, gx, gy, gw, gh, mon_pb)
            state["windows"].append(win)
            win.show_all()
            win.move(gx, gy)
            win.resize(gw, gh)

        def grab_keyboard() -> bool:
            try:
                seat = display.get_default_seat()
                if seat and state["windows"]:
                    gw0 = state["windows"][active_mon_idx].get_window()
                    if gw0:
                        seat.grab(gw0, Gdk.SeatCapabilities.KEYBOARD, False, None, None, None)
                        state["grabbed_seat"] = seat
            except Exception:
                pass
            return False

        GLib.idle_add(grab_keyboard)
        GLib.timeout_add(180000, lambda: (finish(None), False)[1])
        Gtk.main()
    finally:
        shutil.rmtree(tmp_dir, ignore_errors=True)

    act = state["post_action"]
    if not act:
        return 0
    kind, payload, w_log, h_log, title = act
    if kind in ("image", "freeform"):
        copied = copy_image_to_clipboard(payload)
        asp = format_aspect(w_log, h_log)
        desc = f"{w_log} × {h_log} ({asp})" if asp else f"{w_log} × {h_log}"
        msg = f"{desc} — {'copiada e salva' if copied else 'salva'} em {Path(payload).name}"
        notify(title, msg, icon=payload)
    elif kind == "text":
        if copy_text_to_clipboard(payload):
            preview = payload[:140].replace("\n", " ")
            notify("Texto copiado (Ctrl+V)", preview)
        else:
            notify("Extrair texto", "Falha ao copiar para a área de transferência.")
    return 0


def run_self_test() -> int:
    import gi
    gi.require_version("Gdk", "3.0")
    from gi.repository import Gdk

    print("=== wintools-snip --self-test ===")
    # 1. Monitores
    disp = Gdk.Display.get_default()
    assert disp is not None, "Gdk.Display indisponivel"
    n_mon = disp.get_n_monitors()
    assert n_mon >= 1, "Nenhum monitor detectado"
    mons = [disp.get_monitor(i).get_geometry() for i in range(n_mon)]
    min_x = min(g.x for g in mons)
    min_y = min(g.y for g in mons)
    max_x = max(g.x + g.width for g in mons)
    max_y = max(g.y + g.height for g in mons)
    print(f"[OK] Monitores: {n_mon} ({max_x - min_x}x{max_y - min_y})")

    # 2. Captura desktop
    t0 = time.monotonic()
    pb = capture_full_desktop_x11()
    assert pb is not None and pb.get_width() > 0, "Falha na captura GDK"
    sx = pb.get_width() / float(max(1, max_x - min_x))
    sy = pb.get_height() / float(max(1, max_y - min_y))
    print(f"[OK] Captura desktop: {pb.get_width()}x{pb.get_height()} em {(time.monotonic()-t0)*1000:.0f} ms")

    # 3. Janelas X11 visiveis
    t1 = time.monotonic()
    wins = enumerate_windows_x11((min_x, min_y, max_x, max_y))
    print(f"[OK] Janelas visiveis: {len(wins)} em {(time.monotonic()-t1)*1000:.0f} ms")
    for w in wins[:5]:
        print(f"     - ({w['x']},{w['y']} {w['w']}x{w['h']} {format_aspect(w['w'], w['h'])}) {w['title'][:45]!r}")

    # 4. Recorte livre ARGB PNG
    tmp_dir = tempfile.mkdtemp(prefix="wintools-selftest-", dir="/tmp")
    try:
        ff_path = os.path.join(tmp_dir, "freeform.png")
        pts = [(120.0, 120.0), (260.0, 130.0), (250.0, 260.0), (140.0, 240.0)]
        res = save_freeform_png(pb, pts, min_x, min_y, sx, sy, ff_path)
        assert res is not None and os.path.isfile(ff_path)
        with open(ff_path, "rb") as fh:
            assert fh.read(8) == b"\x89PNG\r\n\x1a\n", "Header PNG invalido"
        print(f"[OK] Recorte livre PNG alfa: {res[0]}x{res[1]} ({os.path.getsize(ff_path)} bytes)")

        # 5. OCR TSV interativo
        ocr_path = os.path.join(tmp_dir, "ocr.png")
        save_rect_png(pb, min_x + 40, min_y + 40, min_x + min(900, max_x - min_x), min_y + min(520, max_y - min_y), min_x, min_y, sx, sy, ocr_path, upscale_small=True)
        t2 = time.monotonic()
        words = run_ocr_tsv(ocr_path, psm=6)
        txt = build_ocr_text(words, remove_newlines=False)
        print(f"[OK] Tesseract TSV: {len(words)} palavras em {(time.monotonic()-t2)*1000:.0f} ms (amostra={txt[:60].replace(chr(10), ' ')!r})")
    finally:
        shutil.rmtree(tmp_dir, ignore_errors=True)

    # 6. Proporcoes
    for w, h, expected in ((1920, 1080, "16:9"), (1600, 900, "16:9"), (800, 600, "4:3"), (500, 500, "1:1")):
        got = format_aspect(w, h)
        assert got == expected, f"Proporcao invalida para {w}x{h}: {got} != {expected}"
    print("[OK] Proporcoes: 16:9, 4:3, 1:1 verificadas")
    print("=== SELF-TEST OK ===")
    return 0


def main() -> int:
    args = sys.argv[1:]
    if "--self-test" in args:
        return run_self_test()

    mode = "rect"
    for a in args:
        if a.startswith("--mode="):
            cand = a.split("=", 1)[1].strip().lower()
            if cand in VALID_MODES:
                mode = cand

    lock_fh = open(LOCK_PATH, "w")
    try:
        fcntl.flock(lock_fh.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
    except BlockingIOError:
        return 0

    try:
        if is_wayland():
            return run_wayland_fallback(mode)
        return run_overlay_x11(mode)
    finally:
        try:
            fcntl.flock(lock_fh.fileno(), fcntl.LOCK_UN)
            lock_fh.close()
        except Exception:
            pass


if __name__ == "__main__":
    raise SystemExit(main())
'''

OCR_SCRIPT = r'''#!/usr/bin/env bash
# WinTools - abre o extrator de texto (OCR) diretamente (Win+Shift+T)
set -euo pipefail
exec "@BIN@/wintools-snip" --mode=ocr "$@"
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

CLIPBOARD_APP_SCRIPT = r'''#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""WinTools - historico da area de transferencia estilo Windows 11 (Win+V)."""
from __future__ import annotations

import hashlib
import json
import math
import os
import shutil
import signal
import socket
import subprocess
import sys
import threading
import time
import uuid
from pathlib import Path

os.environ.setdefault("LANG", "pt_BR.UTF-8")
os.environ.setdefault("LC_CTYPE", os.environ["LANG"])

import cairo
import gi

gi.require_version("Gtk", "3.0")
gi.require_version("Gdk", "3.0")
gi.require_version("GdkPixbuf", "2.0")
from gi.repository import Gdk, GdkPixbuf, GLib, Gtk, Pango  # noqa: E402

RUNTIME_DIR = Path(os.environ.get("XDG_RUNTIME_DIR") or f"/run/user/{os.getuid()}")
SOCK_PATH = RUNTIME_DIR / "wintools-clipboard.sock"
LOG_PATH = Path.home() / ".cache" / "wintools-clipboard.log"
CLIP_DIR = Path.home() / ".local" / "share" / "wintools" / "clipboard"

MAX_UNPINNED = 25
MAX_TEXT_BYTES = 512 * 1024
MAX_IMAGE_BYTES = 15 * 1024 * 1024

MODERN_TERMINALS = (
    "gnome-terminal", "konsole", "xfce4-terminal", "tilix", "kitty",
    "alacritty", "terminator", "wezterm", "ghostty", "sakura", "guake",
    "tilda", "rio", "contour", "foot", "tabby", "hyper",
)
LEGACY_TERMINALS = ("xterm", "urxvt", "rxvt", "st-256color")

EMOJIS = [
    "😀", "😃", "😄", "😁", "😆", "😅", "🤣", "😂",
    "🙂", "😉", "😊", "😇", "🥰", "😍", "🤩", "😘",
    "😋", "😜", "🤪", "🤨", "🧐", "🤓", "😎", "🥳",
    "😏", "😒", "😔", "😴", "🤯", "😳", "🥺", "😢",
    "😭", "😤", "😠", "🤔", "🤫", "🤭", "🫡", "🤗",
    "👍", "👎", "👏", "🙌", "🤝", "🙏", "✌️", "🤞",
    "👌", "🤌", "💪", "👋", "🫶", "❤️", "🧡", "💛",
    "💚", "💙", "💜", "🖤", "🤍", "🔥", "✨", "⭐",
    "🌟", "⚡", "💯", "🎉", "🎊", "🚀", "💡", "📌",
    "📎", "📝", "📁", "📂", "💻", "🖥️", "⌨️", "🖱️",
    "🐧", "🪟", "🔍", "⚙️", "🔒", "🔑", "✅", "❌",
    "⚠️", "ℹ️", "❓", "❗", "⏰", "📅", "☕", "🎯",
]

KAOMOJIS = [
    r"¯\_(ツ)_/¯", "(╯°□°)╯︵ ┻━┻", "┬─┬ ノ( ゜-゜ノ)", "(づ｡◕‿‿◕｡)づ",
    "ʕ•ᴥ•ʔ", "(☞ﾟヮﾟ)☞", "☜(ﾟヮﾟ☜)", "ಠ_ಠ",
    "(✿◠‿◠)", "(ง •̀_•́)ง", "(¬_¬)", "(•_•)",
    "(>‿◠)✌", "(^‿^)", "(ಥ_ಥ)", "(°o°)",
    "(づ￣ ³￣)づ", "ヾ(⌐■_■)ノ♪", "(｡♥‿♥｡)", "(ᵔᴥᵔ)",
    "UwU", "OwO", "(・∀・)", "٩(◕‿◕｡)۶",
]

SYMBOLS = [
    "R$", "€", "£", "¥", "¢", "₿", "%", "‰",
    "±", "×", "÷", "≠", "≈", "≤", "≥", "∞",
    "√", "π", "Δ", "Σ", "Ω", "μ", "α", "β",
    "←", "↑", "→", "↓", "↔", "↕", "⇐", "⇒",
    "⇑", "⇓", "⇔", "↩", "↪", "↻", "↺", "↗",
    "—", "–", "…", "«", "»", "•", "·", "°",
    "©", "®", "™", "§", "¶", "†", "‡", "✓",
    "✔", "✕", "✖", "★", "☆", "♥", "♦", "♣",
]

WIN_CSS = b"""
window.wintools-clip-win,
window.wintools-clip-win > box {
    background-color: transparent;
    background-image: none;
}

.clip-root {
    background-color: transparent;
    background-image: none;
}

.clip-drag-area {
    background-color: transparent;
    background-image: none;
}

/* ---- Tema Claro (Windows 11 Light) ---- */
.theme-light .clip-title {
    color: #1f1f1f;
    font-family: "Segoe UI", "Inter", "Cantarell", "Noto Sans", sans-serif;
    font-size: 14.5px;
    font-weight: 600;
    background-image: none;
}

.theme-light .clip-section-title {
    color: #1f1f1f;
    font-family: "Segoe UI", "Inter", "Cantarell", "Noto Sans", sans-serif;
    font-size: 14px;
    font-weight: 600;
}

.theme-light .clip-clear-btn {
    background-color: #fbfbfb;
    background-image: none;
    color: #1f1f1f;
    border: 1px solid #d6d6d6;
    border-radius: 5px;
    padding: 4px 12px;
    font-family: "Segoe UI", "Inter", "Cantarell", "Noto Sans", sans-serif;
    font-size: 12px;
    font-weight: 500;
    box-shadow: 0 1px 1px rgba(0, 0, 0, 0.04);
    min-height: 0;
}

.theme-light .clip-clear-btn:hover {
    background-color: #f0f0f0;
    border-color: #c8c8c8;
}

.theme-light .clip-clear-btn:active {
    background-color: #e5e5e5;
}

.theme-light .clip-clear-btn:disabled {
    background-color: #f3f3f3;
    color: #9e9e9e;
    border-color: #e2e2e2;
    box-shadow: none;
}

.theme-light .clip-tab-btn {
    background-color: transparent;
    background-image: none;
    border: none;
    border-radius: 6px;
    padding: 0;
    min-width: 44px;
    min-height: 36px;
    box-shadow: none;
}

.theme-light .clip-tab-btn:hover {
    background-color: rgba(0, 0, 0, 0.055);
}

.theme-light .clip-card {
    background-color: #ffffff;
    background-image: none;
    border: 1px solid #e3e3e3;
    border-radius: 6px;
    box-shadow: 0 1px 2px rgba(0, 0, 0, 0.045);
}

.theme-light .clip-card:hover {
    background-color: #fafafa;
    border-color: #cfcfcf;
}

.theme-light .clip-card.selected {
    background-color: #ffffff;
    border: 1.5px solid #1f1f1f;
    box-shadow: 0 1px 3px rgba(0, 0, 0, 0.08);
}

.theme-light .clip-text {
    color: #1f1f1f;
    font-family: "Segoe UI", "Inter", "Cantarell", "Noto Sans", sans-serif;
    font-size: 13px;
    background-image: none;
}

.theme-light .clip-meta {
    color: #666666;
    font-family: "Segoe UI", "Inter", "Cantarell", "Noto Sans", sans-serif;
    font-size: 11px;
    background-image: none;
}

.theme-light .clip-icon-btn,
.theme-light .clip-close-btn {
    background-color: transparent;
    background-image: none;
    border: none;
    border-radius: 4px;
    padding: 0;
    box-shadow: none;
}

.theme-light .clip-icon-btn {
    min-width: 26px;
    min-height: 26px;
}

.theme-light .clip-close-btn {
    min-width: 24px;
    min-height: 22px;
}

.theme-light .clip-icon-btn:hover,
.theme-light .clip-close-btn:hover {
    background-color: rgba(0, 0, 0, 0.07);
}

.theme-light .clip-emoji-btn,
.theme-light .clip-symbol-btn,
.theme-light .clip-kao-btn {
    background-color: transparent;
    background-image: none;
    border: 1px solid transparent;
    border-radius: 6px;
    box-shadow: none;
    color: #1f1f1f;
    min-height: 0;
    min-width: 0;
}

.theme-light .clip-emoji-btn:hover,
.theme-light .clip-symbol-btn:hover,
.theme-light .clip-kao-btn:hover {
    background-color: rgba(0, 0, 0, 0.06);
    border-color: rgba(0, 0, 0, 0.08);
}

.theme-light .clip-emoji-btn {
    font-size: 19px;
    padding: 4px 2px;
}

.theme-light .clip-symbol-btn {
    font-family: "Segoe UI", "Noto Sans", "DejaVu Sans", sans-serif;
    font-size: 15px;
    padding: 6px 2px;
}

.theme-light .clip-kao-btn {
    font-family: "Segoe UI", "Noto Sans", "DejaVu Sans", sans-serif;
    font-size: 12px;
    padding: 8px 6px;
}

.theme-light .clip-empty-title {
    color: #333333;
    font-family: "Segoe UI", "Inter", "Cantarell", "Noto Sans", sans-serif;
    font-size: 13.5px;
    font-weight: 600;
}

.theme-light .clip-empty-sub {
    color: #6e6e6e;
    font-family: "Segoe UI", "Inter", "Cantarell", "Noto Sans", sans-serif;
    font-size: 12px;
}

.theme-light .clip-scroll scrollbar slider {
    background-color: rgba(110, 110, 110, 0.55);
    background-image: none;
    border-radius: 4px;
    min-width: 3px;
    min-height: 28px;
    margin: 2px 1px;
    border: none;
}

.theme-light .clip-scroll scrollbar slider:hover {
    background-color: rgba(80, 80, 80, 0.8);
}

/* ---- Tema Escuro (Windows 11 Dark) ---- */
.theme-dark .clip-title {
    color: #f3f3f3;
    font-family: "Segoe UI", "Inter", "Cantarell", "Noto Sans", sans-serif;
    font-size: 14.5px;
    font-weight: 600;
    background-image: none;
}

.theme-dark .clip-section-title {
    color: #f3f3f3;
    font-family: "Segoe UI", "Inter", "Cantarell", "Noto Sans", sans-serif;
    font-size: 14px;
    font-weight: 600;
}

.theme-dark .clip-clear-btn {
    background-color: #323236;
    background-image: none;
    color: #f3f3f3;
    border: 1px solid #48484f;
    border-radius: 5px;
    padding: 4px 12px;
    font-family: "Segoe UI", "Inter", "Cantarell", "Noto Sans", sans-serif;
    font-size: 12px;
    font-weight: 500;
    box-shadow: none;
    min-height: 0;
}

.theme-dark .clip-clear-btn:hover {
    background-color: #3e3e44;
    border-color: #5a5a63;
}

.theme-dark .clip-clear-btn:active {
    background-color: #2b2b2f;
}

.theme-dark .clip-clear-btn:disabled {
    background-color: #2a2a2e;
    color: #707078;
    border-color: #38383d;
}

.theme-dark .clip-tab-btn {
    background-color: transparent;
    background-image: none;
    border: none;
    border-radius: 6px;
    padding: 0;
    min-width: 44px;
    min-height: 36px;
    box-shadow: none;
}

.theme-dark .clip-tab-btn:hover {
    background-color: rgba(255, 255, 255, 0.08);
}

.theme-dark .clip-card {
    background-color: #2d2d30;
    background-image: none;
    border: 1px solid #3c3c42;
    border-radius: 6px;
    box-shadow: 0 1px 2px rgba(0, 0, 0, 0.28);
}

.theme-dark .clip-card:hover {
    background-color: #35353a;
    border-color: #4f4f58;
}

.theme-dark .clip-card.selected {
    background-color: #323237;
    border: 1.5px solid #e6e6e6;
    box-shadow: 0 1px 4px rgba(0, 0, 0, 0.36);
}

.theme-dark .clip-text {
    color: #f3f3f3;
    font-family: "Segoe UI", "Inter", "Cantarell", "Noto Sans", sans-serif;
    font-size: 13px;
    background-image: none;
}

.theme-dark .clip-meta {
    color: #a6a6ae;
    font-family: "Segoe UI", "Inter", "Cantarell", "Noto Sans", sans-serif;
    font-size: 11px;
    background-image: none;
}

.theme-dark .clip-icon-btn,
.theme-dark .clip-close-btn {
    background-color: transparent;
    background-image: none;
    border: none;
    border-radius: 4px;
    padding: 0;
    box-shadow: none;
}

.theme-dark .clip-icon-btn {
    min-width: 26px;
    min-height: 26px;
}

.theme-dark .clip-close-btn {
    min-width: 24px;
    min-height: 22px;
}

.theme-dark .clip-icon-btn:hover,
.theme-dark .clip-close-btn:hover {
    background-color: rgba(255, 255, 255, 0.10);
}

.theme-dark .clip-emoji-btn,
.theme-dark .clip-symbol-btn,
.theme-dark .clip-kao-btn {
    background-color: transparent;
    background-image: none;
    border: 1px solid transparent;
    border-radius: 6px;
    box-shadow: none;
    color: #f3f3f3;
    min-height: 0;
    min-width: 0;
}

.theme-dark .clip-emoji-btn:hover,
.theme-dark .clip-symbol-btn:hover,
.theme-dark .clip-kao-btn:hover {
    background-color: rgba(255, 255, 255, 0.09);
    border-color: rgba(255, 255, 255, 0.12);
}

.theme-dark .clip-emoji-btn {
    font-size: 19px;
    padding: 4px 2px;
}

.theme-dark .clip-symbol-btn {
    font-family: "Segoe UI", "Noto Sans", "DejaVu Sans", sans-serif;
    font-size: 15px;
    padding: 6px 2px;
}

.theme-dark .clip-kao-btn {
    font-family: "Segoe UI", "Noto Sans", "DejaVu Sans", sans-serif;
    font-size: 12px;
    padding: 8px 6px;
}

.theme-dark .clip-empty-title {
    color: #e6e6e6;
    font-family: "Segoe UI", "Inter", "Cantarell", "Noto Sans", sans-serif;
    font-size: 13.5px;
    font-weight: 600;
}

.theme-dark .clip-empty-sub {
    color: #a6a6ae;
    font-family: "Segoe UI", "Inter", "Cantarell", "Noto Sans", sans-serif;
    font-size: 12px;
}

.theme-dark .clip-scroll scrollbar slider {
    background-color: rgba(190, 190, 200, 0.45);
    background-image: none;
    border-radius: 4px;
    min-width: 3px;
    min-height: 28px;
    margin: 2px 1px;
    border: none;
}

.theme-dark .clip-scroll scrollbar slider:hover {
    background-color: rgba(220, 220, 230, 0.72);
}

/* ---- Regras comuns ---- */
.clip-scroll,
.clip-scroll > viewport,
.clip-scroll viewport,
.clip-list-box {
    background-color: transparent;
    background-image: none;
    border: none;
}

.clip-scroll scrollbar,
.clip-scroll scrollbar trough {
    background-color: transparent;
    background-image: none;
    border: none;
    min-width: 6px;
}
"""


def detect_system_dark() -> bool:
    """Detecta se o tema do sistema (GNOME/Zorin/GTK) esta em modo escuro."""
    if shutil.which("gsettings"):
        try:
            cp = subprocess.run(
                ["gsettings", "get", "org.gnome.desktop.interface", "color-scheme"],
                capture_output=True, text=True, timeout=0.6,
            )
            val = cp.stdout.strip().strip("'").lower()
            if "prefer-dark" in val:
                return True
            if "prefer-light" in val:
                return False
        except Exception:
            pass
        try:
            cp = subprocess.run(
                ["gsettings", "get", "org.gnome.desktop.interface", "gtk-theme"],
                capture_output=True, text=True, timeout=0.6,
            )
            tname = cp.stdout.strip().strip("'").lower()
            if "dark" in tname:
                return True
            if "light" in tname:
                return False
        except Exception:
            pass
    try:
        settings = Gtk.Settings.get_default()
        if settings is not None:
            if settings.get_property("gtk-application-prefer-dark-theme"):
                return True
            tname = (settings.get_property("gtk-theme-name") or "").lower()
            if "dark" in tname:
                return True
    except Exception:
        pass
    return False


def log_line(msg: str) -> None:
    try:
        LOG_PATH.parent.mkdir(parents=True, exist_ok=True)
        ts = time.strftime("%Y-%m-%d %H:%M:%S")
        with open(LOG_PATH, "a", encoding="utf-8") as fh:
            fh.write(f"[{ts}] {msg}\n")
    except OSError:
        pass


def is_wayland() -> bool:
    sess = (os.environ.get("XDG_SESSION_TYPE") or "").lower()
    if sess == "x11":
        return False
    return sess == "wayland" or bool(os.environ.get("WAYLAND_DISPLAY"))


def ensure_ydotoold_socket() -> None:
    for s in ("/run/ydotool/socket", "/tmp/.ydotool_socket"):
        if os.path.exists(s):
            os.environ["YDOTOOL_SOCKET"] = s
            return
    subprocess.run(
        ["systemctl", "--user", "start", "ydotoold.service"],
        stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, check=False,
    )
    time.sleep(0.35)
    for s in ("/run/ydotool/socket", "/tmp/.ydotool_socket"):
        if os.path.exists(s):
            os.environ["YDOTOOL_SOCKET"] = s
            return


def _rounded_rect(cr: cairo.Context, x: float, y: float, w: float, h: float, r: float) -> None:
    r = max(0.0, min(r, w / 2.0, h / 2.0))
    cr.new_sub_path()
    cr.arc(x + w - r, y + r, r, -math.pi / 2.0, 0.0)
    cr.arc(x + w - r, y + h - r, r, 0.0, math.pi / 2.0)
    cr.arc(x + r, y + h - r, r, math.pi / 2.0, math.pi)
    cr.arc(x + r, y + r, r, math.pi, 3.0 * math.pi / 2.0)
    cr.close_path()


class HistoryStore:
    """Armazena historico persistente de textos e imagens em JSON + PNGs."""

    def __init__(self, base_dir: Path | None = None, max_unpinned: int = MAX_UNPINNED) -> None:
        self.base_dir = Path(base_dir) if base_dir is not None else CLIP_DIR
        self.images_dir = self.base_dir / "images"
        self.db_path = self.base_dir / "history.json"
        self.max_unpinned = max_unpinned
        self.items: list[dict] = []
        self._lock = threading.RLock()
        self.base_dir.mkdir(parents=True, exist_ok=True)
        self.images_dir.mkdir(parents=True, exist_ok=True)
        self.load()

    def load(self) -> None:
        with self._lock:
            loaded: list[dict] = []
            try:
                raw = json.loads(self.db_path.read_text(encoding="utf-8"))
                if isinstance(raw, list):
                    loaded = [x for x in raw if isinstance(x, dict) and x.get("id") and x.get("kind") in ("text", "image")]
            except Exception:
                loaded = []

            kept: list[dict] = []
            referenced: set[str] = set()
            for item in loaded:
                if item["kind"] == "image":
                    rel = item.get("path") or ""
                    p = self.base_dir / rel
                    if not rel or not p.is_file():
                        continue
                    referenced.add(p.name)
                kept.append(item)
            self.items = kept

            # Limpa PNGs orfaos
            try:
                for f in self.images_dir.glob("*.png"):
                    if f.name not in referenced:
                        try:
                            f.unlink()
                        except OSError:
                            pass
            except OSError:
                pass

            if len(kept) != len(loaded):
                self.save()

    def save(self) -> None:
        with self._lock:
            self.base_dir.mkdir(parents=True, exist_ok=True)
            tmp = self.db_path.with_suffix(".json.tmp")
            try:
                tmp.write_text(json.dumps(self.items, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
                os.replace(tmp, self.db_path)
            except OSError as exc:
                log_line(f"erro ao salvar history.json: {exc}")
                try:
                    if tmp.exists():
                        tmp.unlink()
                except OSError:
                    pass

    def _remove_file(self, item: dict) -> None:
        if item.get("kind") == "image" and item.get("path"):
            p = self.base_dir / item["path"]
            try:
                if p.exists():
                    p.unlink()
            except OSError:
                pass

    def _prune(self) -> None:
        unpinned_seen = 0
        kept: list[dict] = []
        for item in self.items:
            if item.get("pinned"):
                kept.append(item)
            elif unpinned_seen < self.max_unpinned:
                unpinned_seen += 1
                kept.append(item)
            else:
                self._remove_file(item)
        self.items = kept

    def add_text(self, text: str) -> tuple[bool, dict | None]:
        if not text or not text.strip():
            return False, None
        raw = text.encode("utf-8", errors="replace")
        if len(raw) > MAX_TEXT_BYTES:
            return False, None
        digest = hashlib.sha256(raw).hexdigest()
        now = time.time()
        with self._lock:
            for idx, existing in enumerate(self.items):
                if existing.get("kind") == "text" and existing.get("hash") == digest:
                    item = self.items.pop(idx)
                    item["ts"] = now
                    item["text"] = text
                    self.items.insert(0, item)
                    self.save()
                    return True, item

            item = {
                "id": uuid.uuid4().hex[:12],
                "kind": "text",
                "text": text,
                "hash": digest,
                "ts": now,
                "pinned": False,
            }
            self.items.insert(0, item)
            self._prune()
            self.save()
            return True, item

    def add_image_bytes(self, png_bytes: bytes, width: int = 0, height: int = 0) -> tuple[bool, dict | None]:
        if not png_bytes or len(png_bytes) > MAX_IMAGE_BYTES:
            return False, None
        digest = hashlib.sha256(png_bytes).hexdigest()
        now = time.time()
        with self._lock:
            for idx, existing in enumerate(self.items):
                if existing.get("kind") == "image" and existing.get("hash") == digest:
                    item = self.items.pop(idx)
                    item["ts"] = now
                    self.items.insert(0, item)
                    self.save()
                    return True, item

            item_id = uuid.uuid4().hex[:12]
            rel = f"images/{item_id}.png"
            self.images_dir.mkdir(parents=True, exist_ok=True)
            dest = self.base_dir / rel
            try:
                dest.write_bytes(png_bytes)
            except OSError as exc:
                log_line(f"erro ao gravar imagem {dest}: {exc}")
                return False, None

            item = {
                "id": item_id,
                "kind": "image",
                "path": rel,
                "width": int(width),
                "height": int(height),
                "hash": digest,
                "ts": now,
                "pinned": False,
            }
            self.items.insert(0, item)
            self._prune()
            self.save()
            return True, item

    def image_path(self, item: dict) -> Path:
        return self.base_dir / (item.get("path") or "")

    def toggle_pin(self, item_id: str) -> bool | None:
        with self._lock:
            for item in self.items:
                if item.get("id") == item_id:
                    item["pinned"] = not bool(item.get("pinned"))
                    self.save()
                    return bool(item["pinned"])
        return None

    def delete(self, item_id: str) -> bool:
        with self._lock:
            for idx, item in enumerate(self.items):
                if item.get("id") == item_id:
                    removed = self.items.pop(idx)
                    self._remove_file(removed)
                    self.save()
                    return True
        return False

    def clear_unpinned(self) -> int:
        with self._lock:
            kept: list[dict] = []
            removed = 0
            for item in self.items:
                if item.get("pinned"):
                    kept.append(item)
                else:
                    self._remove_file(item)
                    removed += 1
            self.items = kept
            if removed:
                self.save()
            return removed

    def has_unpinned(self) -> bool:
        with self._lock:
            return any(not i.get("pinned") for i in self.items)

    def get_all(self) -> list[dict]:
        with self._lock:
            return list(self.items)


def _draw_dots_icon(cr: cairo.Context, cx: float, cy: float, dark: bool = False) -> None:
    cr.save()
    color = (0.86, 0.86, 0.90, 0.92) if dark else (0.30, 0.30, 0.30, 0.92)
    cr.set_source_rgba(*color)
    for dx in (-4.8, 0.0, 4.8):
        cr.arc(cx + dx, cy, 1.35, 0, math.tau)
        cr.fill()
    cr.restore()


def _draw_pin_icon(cr: cairo.Context, cx: float, cy: float, pinned: bool, dark: bool = False) -> None:
    cr.save()
    cr.translate(cx, cy)
    cr.rotate(math.radians(40))
    cr.set_line_cap(cairo.LINE_CAP_ROUND)
    cr.set_line_join(cairo.LINE_JOIN_ROUND)

    # Corpo do alfinete
    cr.new_path()
    cr.move_to(-3.1, -6.2)
    cr.line_to(3.1, -6.2)
    cr.line_to(2.1, -2.0)
    cr.line_to(4.6, 1.2)
    cr.line_to(-4.6, 1.2)
    cr.line_to(-2.1, -2.0)
    cr.close_path()

    if pinned:
        if dark:
            cr.set_source_rgba(0.298, 0.761, 1.0, 1.0)
        else:
            cr.set_source_rgba(0.0, 0.404, 0.753, 1.0)
        cr.fill_preserve()
        cr.set_line_width(1.1)
        cr.stroke()
    else:
        cr.set_source_rgba(0.76, 0.76, 0.80, 0.90) if dark else cr.set_source_rgba(0.37, 0.37, 0.37, 0.92)
        cr.set_line_width(1.25)
        cr.stroke()

    # Agulha
    cr.set_line_width(1.3)
    cr.move_to(0.0, 1.2)
    cr.line_to(0.0, 6.2)
    cr.stroke()
    cr.restore()


def _draw_close_icon(cr: cairo.Context, cx: float, cy: float, dark: bool = False) -> None:
    cr.save()
    cr.set_source_rgba(0.90, 0.90, 0.93, 0.92) if dark else cr.set_source_rgba(0.22, 0.22, 0.22, 0.90)
    cr.set_line_width(1.35)
    cr.set_line_cap(cairo.LINE_CAP_ROUND)
    d = 4.2
    cr.move_to(cx - d, cy - d)
    cr.line_to(cx + d, cy + d)
    cr.move_to(cx + d, cy - d)
    cr.line_to(cx - d, cy + d)
    cr.stroke()
    cr.restore()


def _draw_tab_icon(cr: cairo.Context, kind: str, cx: float, cy: float, dark: bool, active: bool) -> None:
    cr.save()
    accent = (0.298, 0.761, 1.0, 1.0) if dark else (0.0, 0.404, 0.753, 1.0)
    fg = (0.94, 0.94, 0.96, 0.95) if (dark and active) else (
        (0.72, 0.72, 0.76, 0.90) if dark else (
            (0.12, 0.12, 0.12, 0.96) if active else (0.34, 0.34, 0.36, 0.88)
        )
    )
    cr.set_source_rgba(*fg)
    cr.set_line_width(1.35)
    cr.set_line_cap(cairo.LINE_CAP_ROUND)
    cr.set_line_join(cairo.LINE_JOIN_ROUND)

    if kind == "emoji":
        cr.arc(cx, cy - 1.5, 7.6, 0, math.tau)
        cr.stroke()
        cr.arc(cx - 2.6, cy - 3.0, 1.0, 0, math.tau)
        cr.fill()
        cr.arc(cx + 2.6, cy - 3.0, 1.0, 0, math.tau)
        cr.fill()
        cr.arc(cx, cy - 0.8, 3.6, 0.2 * math.pi, 0.8 * math.pi)
        cr.stroke()
    elif kind == "kaomoji":
        cr.select_font_face("Sans", cairo.FONT_SLANT_NORMAL, cairo.FONT_WEIGHT_BOLD)
        cr.set_font_size(11.0)
        ext = cr.text_extents(";-)")
        cr.move_to(cx - ext.width / 2.0 - ext.x_bearing, cy - 1.5 - ext.height / 2.0 - ext.y_bearing)
        cr.show_text(";-)")
    elif kind == "symbols":
        cr.select_font_face("Sans", cairo.FONT_SLANT_NORMAL, cairo.FONT_WEIGHT_BOLD)
        cr.set_font_size(8.2)
        for txt, dx, dy in (("%", -4.2, -2.5), ("&", 3.6, -2.5), ("Δ", -4.0, 4.8), ("+", 3.8, 4.8)):
            ext = cr.text_extents(txt)
            cr.move_to(cx + dx - ext.width / 2.0 - ext.x_bearing, cy - 2.2 + dy - ext.height / 2.0 - ext.y_bearing)
            cr.show_text(txt)
    elif kind == "clipboard":
        # Corpo da prancheta
        _rounded_rect(cr, cx - 5.8, cy - 7.0, 11.6, 13.6, 1.8)
        cr.stroke()
        # Presilha superior
        _rounded_rect(cr, cx - 2.8, cy - 8.7, 5.6, 3.0, 1.1)
        cr.set_source_rgba(*((0.145, 0.145, 0.153, 1.0) if dark else (0.953, 0.953, 0.953, 1.0)))
        cr.fill_preserve()
        cr.set_source_rgba(*fg)
        cr.stroke()
        # Linhas internas
        cr.set_line_width(1.2)
        for ly in (-2.5, 0.5, 3.5):
            cr.move_to(cx - 3.0, cy + ly)
            cr.line_to(cx + 3.0, cy + ly)
            cr.stroke()

    if active:
        _rounded_rect(cr, cx - 8.0, cy + 12.2, 16.0, 2.8, 1.4)
        cr.set_source_rgba(*accent)
        cr.fill()
    cr.restore()


class ClipboardOverlay(Gtk.Window):
    CARD_W = 364
    CARD_H = 472
    SHADOW = 14
    WIN_W = CARD_W + SHADOW * 2
    WIN_H = CARD_H + SHADOW * 2

    def __init__(self, store: HistoryStore) -> None:
        super().__init__(type=Gtk.WindowType.TOPLEVEL)
        self.store = store
        self.set_title("WinTools Área de transferência")
        self.set_decorated(False)
        self.set_resizable(False)
        self.set_app_paintable(True)
        self.set_keep_above(True)
        self.set_accept_focus(True)
        self.set_focus_on_map(True)
        self.set_skip_taskbar_hint(True)
        self.set_skip_pager_hint(True)
        self.set_type_hint(Gdk.WindowTypeHint.DIALOG)
        self.set_size_request(self.WIN_W, self.WIN_H)
        self.set_default_size(self.WIN_W, self.WIN_H)
        self.stick()
        self.get_style_context().add_class("wintools-clip-win")

        screen = self.get_screen()
        if screen is not None:
            visual = screen.get_rgba_visual()
            if visual is not None and screen.is_composited():
                self.set_visual(visual)
            css = Gtk.CssProvider()
            css.load_from_data(WIN_CSS)
            Gtk.StyleContext.add_provider_for_screen(
                screen, css, Gtk.STYLE_PROVIDER_PRIORITY_APPLICATION
            )

        self._dark = detect_system_dark()
        self._active_tab = "clipboard"
        self._tab_areas: dict[str, Gtk.DrawingArea] = {}
        self._selected_idx = 0
        self._card_widgets: list[tuple[dict, Gtk.EventBox]] = []
        self._monitoring_paused = False
        self._ignore_until = 0.0
        self._debounce_id = 0
        self._menu_open = False
        self._shown_at = 0.0
        self._dragging = False
        self._drag_offset = (0.0, 0.0)
        self._user_pos: tuple[int, int] | None = None
        self._current_card_h = self.CARD_H
        self._saved_wid = ""
        self._saved_wclass = ""
        self._wayland_stop = threading.Event()
        self._wayland_proc: subprocess.Popen | None = None

        self.clipboard = Gtk.Clipboard.get(Gdk.SELECTION_CLIPBOARD)
        self.clipboard.connect("owner-change", self._on_owner_change)

        self.connect("draw", self._on_draw_bg)
        self.connect("key-press-event", self._on_key_press)
        self.connect("focus-out-event", self._on_focus_out)
        self.connect("delete-event", lambda *_: (self.hide_popup(), True)[1])

        self._build_ui()
        self._apply_theme(self._dark)
        self.rebuild_list()

        # Captura estado inicial da area de transferencia
        GLib.timeout_add(120, self._initial_capture)
        if is_wayland() and shutil.which("wl-paste"):
            threading.Thread(target=self._wayland_watch_loop, daemon=True).start()

    def _apply_theme(self, dark: bool) -> None:
        self._dark = bool(dark)
        ctx = self.get_style_context()
        if self._dark:
            ctx.remove_class("theme-light")
            ctx.add_class("theme-dark")
        else:
            ctx.remove_class("theme-dark")
            ctx.add_class("theme-light")
        self.queue_draw()
        for area in self._tab_areas.values():
            area.queue_draw()
        if hasattr(self, "grip_area"):
            self.grip_area.queue_draw()
        if hasattr(self, "close_area"):
            self.close_area.queue_draw()

    def _build_drag_box(self, height: int = -1) -> Gtk.EventBox:
        eb = Gtk.EventBox()
        eb.set_visible_window(True)
        eb.get_style_context().add_class("clip-drag-area")
        if height > 0:
            eb.set_size_request(-1, height)
        eb.add_events(
            Gdk.EventMask.BUTTON_PRESS_MASK
            | Gdk.EventMask.BUTTON_RELEASE_MASK
            | Gdk.EventMask.POINTER_MOTION_MASK
            | Gdk.EventMask.ENTER_NOTIFY_MASK
            | Gdk.EventMask.LEAVE_NOTIFY_MASK
        )
        eb.connect("button-press-event", self._on_drag_press)
        eb.connect("motion-notify-event", self._on_drag_motion)
        eb.connect("button-release-event", self._on_drag_release)
        eb.connect("enter-notify-event", self._on_drag_enter)
        eb.connect("leave-notify-event", self._on_drag_leave)
        return eb

    def _build_ui(self) -> None:
        outer = Gtk.Box(orientation=Gtk.Orientation.VERTICAL)
        outer.get_style_context().add_class("clip-root")
        outer.set_margin_start(self.SHADOW)
        outer.set_margin_end(self.SHADOW)
        outer.set_margin_top(self.SHADOW)
        outer.set_margin_bottom(self.SHADOW)
        self.add(outer)

        # Barra superior (arraste + botao fechar)
        top_row = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL)
        top_row.set_size_request(-1, 28)

        grip_box = self._build_drag_box(28)
        self.grip_area = Gtk.DrawingArea()
        self.grip_area.set_size_request(-1, 28)
        self.grip_area.connect("draw", self._on_draw_grip)
        grip_box.add(self.grip_area)
        top_row.pack_start(grip_box, True, True, 0)

        close_btn = Gtk.Button()
        close_btn.set_relief(Gtk.ReliefStyle.NONE)
        close_btn.set_can_focus(False)
        close_btn.set_tooltip_text("Fechar (Esc)")
        close_btn.get_style_context().add_class("clip-close-btn")
        close_btn.set_valign(Gtk.Align.CENTER)
        close_btn.set_margin_end(8)
        close_btn.set_margin_top(2)
        self.close_area = Gtk.DrawingArea()
        self.close_area.set_size_request(24, 22)
        self.close_area.connect("draw", lambda _w, cr: (_draw_close_icon(cr, 12.0, 11.0, self._dark), False)[1])
        close_btn.add(self.close_area)
        close_btn.connect("clicked", lambda *_: self.hide_popup())
        top_row.pack_end(close_btn, False, False, 0)

        outer.pack_start(top_row, False, False, 0)

        # Barra de abas estilo Windows 11 (Emojis, Kaomojis, Simbolos, Area de transferencia)
        tabs_row = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=4)
        tabs_row.set_margin_start(14)
        tabs_row.set_margin_end(14)
        tabs_row.set_margin_top(2)
        tabs_row.set_margin_bottom(6)

        for key, tip in (
            ("emoji", "Emojis"),
            ("kaomoji", "Kaomojis ;-)"),
            ("symbols", "Símbolos %&Δ+"),
            ("clipboard", "Área de transferência"),
        ):
            btn = Gtk.Button()
            btn.set_relief(Gtk.ReliefStyle.NONE)
            btn.set_can_focus(False)
            btn.set_tooltip_text(tip)
            btn.get_style_context().add_class("clip-tab-btn")
            area = Gtk.DrawingArea()
            area.set_size_request(42, 34)
            area.connect(
                "draw",
                lambda _w, cr, k=key: (_draw_tab_icon(cr, k, 21.0, 17.0, self._dark, self._active_tab == k), False)[1],
            )
            btn.add(area)
            btn.connect("clicked", lambda _b, k=key: self._switch_tab(k))
            tabs_row.pack_start(btn, False, False, 0)
            self._tab_areas[key] = area

        # Area livre ao lado das abas tambem arrasta a janela
        tabs_drag = self._build_drag_box(34)
        tabs_row.pack_start(tabs_drag, True, True, 0)

        outer.pack_start(tabs_row, False, False, 0)

        # Stack com as 4 paginas
        self.stack = Gtk.Stack()
        self.stack.set_transition_type(Gtk.StackTransitionType.NONE)
        self.stack.set_homogeneous(False)
        outer.pack_start(self.stack, True, True, 0)

        # Pagina 1: Area de transferencia
        clip_page = Gtk.Box(orientation=Gtk.Orientation.VERTICAL)
        header_box = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=8)
        header_box.set_margin_start(16)
        header_box.set_margin_end(16)
        header_box.set_margin_top(4)
        header_box.set_margin_bottom(8)

        title_drag = self._build_drag_box()
        title = Gtk.Label(label="Área de transferência")
        title.set_xalign(0)
        title.get_style_context().add_class("clip-title")
        title_drag.add(title)
        header_box.pack_start(title_drag, True, True, 0)

        self.btn_clear = Gtk.Button(label="Limpar tudo")
        self.btn_clear.set_can_focus(False)
        self.btn_clear.get_style_context().add_class("clip-clear-btn")
        self.btn_clear.connect("clicked", self._on_clear_all)
        header_box.pack_end(self.btn_clear, False, False, 0)

        clip_page.pack_start(header_box, False, False, 0)

        self.scroll = self._make_scroll()
        self.list_box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=8)
        self.list_box.get_style_context().add_class("clip-list-box")
        self.list_box.set_margin_end(8)
        self.list_box.set_margin_top(2)
        self.list_box.set_margin_bottom(4)
        self.scroll.add(self.list_box)
        clip_page.pack_start(self.scroll, True, True, 0)
        self.stack.add_named(clip_page, "clipboard")

        # Pagina 2: Emojis
        self.stack.add_named(
            self._build_grid_page("Emojis", EMOJIS, cols=8, btn_class="clip-emoji-btn"),
            "emoji",
        )
        # Pagina 3: Kaomojis
        self.stack.add_named(
            self._build_grid_page("Kaomojis", KAOMOJIS, cols=2, btn_class="clip-kao-btn"),
            "kaomoji",
        )
        # Pagina 4: Simbolos
        self.stack.add_named(
            self._build_grid_page("Símbolos", SYMBOLS, cols=8, btn_class="clip-symbol-btn"),
            "symbols",
        )

    def _make_scroll(self) -> Gtk.ScrolledWindow:
        sw = Gtk.ScrolledWindow()
        sw.set_policy(Gtk.PolicyType.NEVER, Gtk.PolicyType.AUTOMATIC)
        sw.set_overlay_scrolling(True)
        sw.set_propagate_natural_height(False)
        sw.set_propagate_natural_width(False)
        sw.get_style_context().add_class("clip-scroll")
        sw.set_margin_start(14)
        sw.set_margin_end(8)
        sw.set_margin_bottom(14)
        return sw

    def _build_grid_page(self, heading: str, items: list[str], cols: int, btn_class: str) -> Gtk.Box:
        page = Gtk.Box(orientation=Gtk.Orientation.VERTICAL)
        hdr = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL)
        hdr.set_margin_start(16)
        hdr.set_margin_end(16)
        hdr.set_margin_top(4)
        hdr.set_margin_bottom(8)
        drag = self._build_drag_box()
        lbl = Gtk.Label(label=heading)
        lbl.set_xalign(0)
        lbl.get_style_context().add_class("clip-section-title")
        drag.add(lbl)
        hdr.pack_start(drag, True, True, 0)
        page.pack_start(hdr, False, False, 0)

        sw = self._make_scroll()
        grid = Gtk.Grid()
        grid.set_column_spacing(4)
        grid.set_row_spacing(4)
        grid.set_column_homogeneous(True)
        grid.set_margin_end(8)
        grid.set_margin_bottom(4)
        for idx, value in enumerate(items):
            btn = Gtk.Button(label=value)
            btn.set_relief(Gtk.ReliefStyle.NONE)
            btn.set_can_focus(False)
            btn.set_tooltip_text(f"Inserir {value}")
            btn.get_style_context().add_class(btn_class)
            btn.connect("clicked", lambda _b, v=value: self._paste_text_value(v))
            grid.attach(btn, idx % cols, idx // cols, 1, 1)
        sw.add(grid)
        page.pack_start(sw, True, True, 0)
        return page

    def _switch_tab(self, tab_name: str) -> None:
        self._active_tab = tab_name
        self.stack.set_visible_child_name(tab_name)
        for area in self._tab_areas.values():
            area.queue_draw()

    def _on_draw_bg(self, _widget, cr: cairo.Context) -> bool:
        cr.set_operator(cairo.OPERATOR_SOURCE)
        cr.set_source_rgba(0, 0, 0, 0)
        cr.paint()
        cr.set_operator(cairo.OPERATOR_OVER)

        alloc = self.get_allocation()
        sx = float(self.SHADOW)
        sy = float(self.SHADOW)
        cw = max(1.0, float(alloc.width) - self.SHADOW * 2)
        ch = max(1.0, float(alloc.height) - self.SHADOW * 2)

        # Sombra em camadas estilo Windows 11
        if self._dark:
            for expand, dy, alpha in ((10.0, 4.0, 0.14), (6.0, 3.0, 0.22), (3.0, 2.0, 0.30)):
                _rounded_rect(cr, sx - expand, sy - expand + dy, cw + expand * 2, ch + expand * 2, 10.0 + expand * 0.5)
                cr.set_source_rgba(0.0, 0.0, 0.0, alpha)
                cr.fill()
            _rounded_rect(cr, sx, sy, cw, ch, 10.0)
            cr.set_source_rgba(0.145, 0.145, 0.153, 0.975)
            cr.fill_preserve()
            cr.set_source_rgba(1.0, 1.0, 1.0, 0.12)
            cr.set_line_width(1.0)
            cr.stroke()
        else:
            for expand, dy, alpha in ((10.0, 4.0, 0.045), (6.0, 3.0, 0.075), (3.0, 2.0, 0.105)):
                _rounded_rect(cr, sx - expand, sy - expand + dy, cw + expand * 2, ch + expand * 2, 10.0 + expand * 0.5)
                cr.set_source_rgba(0.0, 0.0, 0.0, alpha)
                cr.fill()
            _rounded_rect(cr, sx, sy, cw, ch, 10.0)
            cr.set_source_rgba(0.953, 0.953, 0.953, 0.985)
            cr.fill_preserve()
            cr.set_source_rgba(0.0, 0.0, 0.0, 0.14)
            cr.set_line_width(1.0)
            cr.stroke()
        return False

    def _on_draw_grip(self, widget, cr: cairo.Context) -> bool:
        alloc = widget.get_allocation()
        gw, gh = 36.0, 3.5
        # Centraliza considerando o botao fechar a direita (~32px)
        gx = (alloc.width + 32.0 - gw) / 2.0
        gy = (alloc.height - gh) / 2.0 + 1.0
        _rounded_rect(cr, gx, gy, gw, gh, gh / 2.0)
        if self._dark:
            cr.set_source_rgba(0.75, 0.75, 0.80, 0.65)
        else:
            cr.set_source_rgba(0.43, 0.43, 0.43, 0.78)
        cr.fill()
        return False

    def _on_drag_enter(self, widget, _event) -> bool:
        win = widget.get_window()
        if win is not None:
            win.set_cursor(Gdk.Cursor.new_for_display(win.get_display(), Gdk.CursorType.FLEUR))
        return False

    def _on_drag_leave(self, widget, _event) -> bool:
        if not self._dragging:
            win = widget.get_window()
            if win is not None:
                win.set_cursor(None)
        return False

    def _on_drag_press(self, _widget, event) -> bool:
        if event.button != 1:
            return False
        if is_wayland():
            self._dragging = True
            self.begin_move_drag(event.button, int(event.x_root), int(event.y_root), event.time)
            GLib.timeout_add(450, lambda: setattr(self, "_dragging", False) or False)
            return True
        wx, wy = self.get_position()
        self._dragging = True
        self._drag_offset = (event.x_root - wx, event.y_root - wy)
        return True

    def _on_drag_motion(self, _widget, event) -> bool:
        if not self._dragging or is_wayland():
            return False
        nx = int(event.x_root - self._drag_offset[0])
        ny = int(event.y_root - self._drag_offset[1])
        geom = self._monitor_workarea_at(int(event.x_root), int(event.y_root))
        if geom is not None:
            win_h = self._current_card_h + self.SHADOW * 2
            min_x = geom.x - self.SHADOW
            max_x = geom.x + geom.width - self.WIN_W + self.SHADOW
            min_y = geom.y - self.SHADOW
            max_y = geom.y + geom.height - win_h + self.SHADOW
            nx = max(min_x, min(nx, max_x)) if max_x >= min_x else min_x
            ny = max(min_y, min(ny, max_y)) if max_y >= min_y else min_y
        self.move(nx, ny)
        return True

    def _on_drag_release(self, _widget, _event) -> bool:
        if self._dragging:
            self._dragging = False
            try:
                self._user_pos = self.get_position()
            except Exception:
                pass
        return True

    def _on_focus_out(self, _widget, _event) -> bool:
        if self._menu_open or self._dragging:
            return False
        now = time.monotonic()
        if (now - self._shown_at) < 0.25:
            return False
        self.hide_popup()
        return False

    def _on_key_press(self, _widget, event) -> bool:
        kv = event.keyval
        if kv == Gdk.KEY_Escape:
            self.hide_popup()
            return True
        if self._active_tab != "clipboard":
            return False
        if kv in (Gdk.KEY_Down, Gdk.KEY_Tab):
            if self._card_widgets:
                self._select_index((self._selected_idx + 1) % len(self._card_widgets))
            return True
        if kv in (Gdk.KEY_Up, Gdk.KEY_ISO_Left_Tab):
            if self._card_widgets:
                self._select_index((self._selected_idx - 1) % len(self._card_widgets))
            return True
        if kv in (Gdk.KEY_Return, Gdk.KEY_KP_Enter):
            item = self._current_item()
            if item is not None:
                self._paste_item(item)
            return True
        if kv in (Gdk.KEY_Delete, Gdk.KEY_BackSpace):
            item = self._current_item()
            if item is not None:
                self.store.delete(item["id"])
                self.rebuild_list()
            return True
        return False

    def _current_item(self) -> dict | None:
        if 0 <= self._selected_idx < len(self._card_widgets):
            return self._card_widgets[self._selected_idx][0]
        return None

    def _select_index(self, idx: int, ensure_visible: bool = True) -> None:
        if not self._card_widgets:
            self._selected_idx = 0
            return
        idx = max(0, min(idx, len(self._card_widgets) - 1))
        self._selected_idx = idx
        for i, (_item, eb) in enumerate(self._card_widgets):
            ctx = eb.get_style_context()
            if i == idx:
                ctx.add_class("selected")
            else:
                ctx.remove_class("selected")
        if ensure_visible:
            target = self._card_widgets[idx][1]
            GLib.idle_add(self._scroll_to_widget, target)

    def _scroll_to_widget(self, widget: Gtk.Widget) -> bool:
        try:
            vadj = self.scroll.get_vadjustment()
            if vadj is None:
                return False
            coords = widget.translate_coordinates(self.list_box, 0, 0)
            if coords is None:
                return False
            _x, wy = coords
            wh = widget.get_allocated_height()
            val = vadj.get_value()
            page = vadj.get_page_size()
            if wy < val:
                vadj.set_value(max(0.0, wy - 4))
            elif wy + wh > val + page:
                vadj.set_value(min(max(0.0, vadj.get_upper() - page), wy + wh - page + 6))
        except Exception:
            pass
        return False

    def rebuild_list(self) -> None:
        for child in self.list_box.get_children():
            self.list_box.remove(child)
        self._card_widgets = []

        items = self.store.get_all()
        self.btn_clear.set_sensitive(self.store.has_unpinned())

        if not items:
            empty = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=6)
            empty.set_valign(Gtk.Align.CENTER)
            empty.set_halign(Gtk.Align.CENTER)
            empty.set_margin_top(92)
            empty.set_margin_bottom(60)
            t1 = Gtk.Label(label="Sua área de transferência está vazia")
            t1.get_style_context().add_class("clip-empty-title")
            t2 = Gtk.Label(label="Copie textos ou imagens (Ctrl+C)\npara vê-los aqui.")
            t2.set_justify(Gtk.Justification.CENTER)
            t2.get_style_context().add_class("clip-empty-sub")
            empty.pack_start(t1, False, False, 0)
            empty.pack_start(t2, False, False, 0)
            self.list_box.pack_start(empty, True, True, 0)
            self.list_box.show_all()
            return

        if self._selected_idx >= len(items):
            self._selected_idx = len(items) - 1
        if self._selected_idx < 0:
            self._selected_idx = 0

        for idx, item in enumerate(items):
            card = self._build_card(idx, item)
            self.list_box.pack_start(card, False, False, 0)
            self._card_widgets.append((item, card))

        self._select_index(self._selected_idx, ensure_visible=False)
        self.list_box.show_all()

    def _build_card(self, idx: int, item: dict) -> Gtk.EventBox:
        eb = Gtk.EventBox()
        eb.get_style_context().add_class("clip-card")
        eb.add_events(Gdk.EventMask.BUTTON_PRESS_MASK | Gdk.EventMask.ENTER_NOTIFY_MASK)
        eb.connect("button-press-event", self._on_card_click, idx, item)

        row = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=8)
        row.set_margin_start(12)
        row.set_margin_end(6)
        row.set_margin_top(8)
        row.set_margin_bottom(8)
        eb.add(row)

        content = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=4)
        content.set_valign(Gtk.Align.START)
        row.pack_start(content, True, True, 0)

        if item.get("kind") == "image":
            img_path = self.store.image_path(item)
            try:
                pb = GdkPixbuf.Pixbuf.new_from_file_at_scale(str(img_path), 256, 108, True)
                img = Gtk.Image.new_from_pixbuf(pb)
                img.set_halign(Gtk.Align.START)
                content.pack_start(img, False, False, 0)
            except Exception:
                lbl_err = Gtk.Label(label="[Imagem indisponível]")
                lbl_err.set_xalign(0)
                lbl_err.get_style_context().add_class("clip-meta")
                content.pack_start(lbl_err, False, False, 0)

            w = item.get("width") or 0
            h = item.get("height") or 0
            meta_txt = f"{w}×{h} • Imagem" if (w and h) else "Imagem"
            meta = Gtk.Label(label=meta_txt)
            meta.set_xalign(0)
            meta.get_style_context().add_class("clip-meta")
            content.pack_start(meta, False, False, 0)
        else:
            raw_txt = (item.get("text") or "").replace("\r\n", "\n").replace("\r", "\n")
            display_txt = " ".join(line.strip() for line in raw_txt.split("\n") if line.strip())
            if not display_txt:
                display_txt = raw_txt.strip()
            if len(display_txt) > 360:
                display_txt = display_txt[:360] + "…"
            lbl = Gtk.Label(label=display_txt)
            lbl.set_xalign(0)
            lbl.set_yalign(0)
            lbl.set_line_wrap(True)
            lbl.set_line_wrap_mode(Pango.WrapMode.WORD_CHAR)
            lbl.set_lines(3)
            lbl.set_ellipsize(Pango.EllipsizeMode.END)
            lbl.set_max_width_chars(34)
            lbl.set_size_request(-1, 56)
            lbl.get_style_context().add_class("clip-text")
            content.pack_start(lbl, True, True, 0)

        # Coluna direita: menu "..." em cima, alfinete (pin) embaixo
        actions = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=0)
        actions.set_valign(Gtk.Align.FILL)
        row.pack_end(actions, False, False, 0)

        btn_menu = Gtk.Button()
        btn_menu.set_relief(Gtk.ReliefStyle.NONE)
        btn_menu.set_can_focus(False)
        btn_menu.set_tooltip_text("Mais opções")
        btn_menu.get_style_context().add_class("clip-icon-btn")
        dots = Gtk.DrawingArea()
        dots.set_size_request(26, 26)
        dots.connect("draw", lambda _w, cr: (_draw_dots_icon(cr, 13.0, 13.0, self._dark), False)[1])
        btn_menu.add(dots)
        btn_menu.connect("button-press-event", self._on_menu_btn_press, item)
        actions.pack_start(btn_menu, False, False, 0)

        spacer = Gtk.Box()
        actions.pack_start(spacer, True, True, 0)

        pinned = bool(item.get("pinned"))
        btn_pin = Gtk.Button()
        btn_pin.set_relief(Gtk.ReliefStyle.NONE)
        btn_pin.set_can_focus(False)
        btn_pin.set_tooltip_text("Desafixar" if pinned else "Fixar")
        btn_pin.get_style_context().add_class("clip-icon-btn")
        pin_area = Gtk.DrawingArea()
        pin_area.set_size_request(26, 26)
        pin_area.connect("draw", lambda _w, cr, p=pinned: (_draw_pin_icon(cr, 13.0, 13.0, p, self._dark), False)[1])
        btn_pin.add(pin_area)
        btn_pin.connect("button-press-event", self._on_pin_btn_press, item)
        actions.pack_end(btn_pin, False, False, 0)

        return eb

    def _on_card_click(self, _widget, event, idx: int, item: dict) -> bool:
        if event.button == 1:
            self._select_index(idx, ensure_visible=False)
            self._paste_item(item)
            return True
        if event.button == 3:
            self._select_index(idx, ensure_visible=False)
            self._open_item_menu(event, item)
            return True
        return False

    def _on_menu_btn_press(self, _widget, event, item: dict) -> bool:
        if event.button == 1:
            self._open_item_menu(event, item)
            return True
        return False

    def _on_pin_btn_press(self, _widget, event, item: dict) -> bool:
        if event.button == 1:
            self.store.toggle_pin(item["id"])
            self.rebuild_list()
            return True
        return False

    def _open_item_menu(self, event, item: dict) -> None:
        menu = Gtk.Menu()
        self._menu_open = True

        mi_paste = Gtk.MenuItem.new_with_label("Colar")
        mi_paste.connect("activate", lambda *_: self._paste_item(item))
        menu.append(mi_paste)

        mi_copy = Gtk.MenuItem.new_with_label("Copiar (sem colar)")
        mi_copy.connect("activate", lambda *_: (self._put_on_clipboard(item), self.hide_popup()))
        menu.append(mi_copy)

        menu.append(Gtk.SeparatorMenuItem())

        pin_label = "Desafixar" if item.get("pinned") else "Fixar"
        mi_pin = Gtk.MenuItem.new_with_label(pin_label)
        mi_pin.connect("activate", lambda *_: (self.store.toggle_pin(item["id"]), self.rebuild_list()))
        menu.append(mi_pin)

        mi_del = Gtk.MenuItem.new_with_label("Excluir")
        mi_del.connect("activate", lambda *_: (self.store.delete(item["id"]), self.rebuild_list()))
        menu.append(mi_del)

        def _on_deactivate(*_args) -> None:
            GLib.timeout_add(80, lambda: setattr(self, "_menu_open", False) or False)

        menu.connect("deactivate", _on_deactivate)
        menu.show_all()
        menu.popup_at_pointer(event)

    def _on_clear_all(self, *_args) -> None:
        self.store.clear_unpinned()
        self._selected_idx = 0
        self.rebuild_list()

    # --- Monitoramento da area de transferencia ---
    def _initial_capture(self) -> bool:
        self._trigger_capture()
        return False

    def _on_owner_change(self, _cb, _event) -> None:
        self._schedule_capture()

    def _schedule_capture(self) -> None:
        if self._monitoring_paused or time.monotonic() < self._ignore_until:
            return
        if self._debounce_id:
            GLib.source_remove(self._debounce_id)
        self._debounce_id = GLib.timeout_add(90, self._trigger_capture)

    def _trigger_capture(self) -> bool:
        self._debounce_id = 0
        if self._monitoring_paused or time.monotonic() < self._ignore_until:
            return False
        try:
            self.clipboard.request_targets(self._on_targets)
        except Exception as exc:
            log_line(f"request_targets erro: {exc}")
        return False

    def _on_targets(self, _cb, targets, _data=None) -> None:
        if self._monitoring_paused or time.monotonic() < self._ignore_until:
            return
        names = [t.name() for t in (targets or [])]
        if not names:
            return
        # Ignora gerenciadores de senha
        if any("passwordmanagerhint" in n.lower() for n in names):
            return
        has_image = any(n.startswith("image/") for n in names)
        has_text = any(n in ("UTF8_STRING", "text/plain", "text/plain;charset=utf-8", "STRING") for n in names)

        if has_image and not has_text:
            self.clipboard.request_image(self._on_image_received)
        elif has_text:
            self.clipboard.request_text(lambda c, txt, d=None: self._on_text_received(txt, fallback_image=has_image))
        elif has_image:
            self.clipboard.request_image(self._on_image_received)

    def _on_text_received(self, text: str | None, fallback_image: bool = False) -> None:
        if self._monitoring_paused or time.monotonic() < self._ignore_until:
            return
        if text and text.strip():
            changed, _ = self.store.add_text(text)
            if changed:
                self._selected_idx = 0
                if self.get_visible():
                    self.rebuild_list()
        elif fallback_image:
            self.clipboard.request_image(self._on_image_received)

    def _on_image_received(self, _cb, pixbuf, _data=None) -> None:
        if self._monitoring_paused or time.monotonic() < self._ignore_until:
            return
        if pixbuf is None:
            return
        try:
            ok, buf = pixbuf.save_to_bufferv("png", [], [])
            if ok and buf:
                changed, _ = self.store.add_image_bytes(buf, pixbuf.get_width(), pixbuf.get_height())
                if changed:
                    self._selected_idx = 0
                    if self.get_visible():
                        self.rebuild_list()
        except Exception as exc:
            log_line(f"erro ao salvar pixbuf: {exc}")

    def _wayland_watch_loop(self) -> None:
        try:
            self._wayland_proc = subprocess.Popen(
                ["wl-paste", "--watch", "sh", "-c", "printf 'c\\n'"],
                stdout=subprocess.PIPE,
                stderr=subprocess.DEVNULL,
                text=True,
                bufsize=1,
            )
            assert self._wayland_proc.stdout is not None
            for _line in self._wayland_proc.stdout:
                if self._wayland_stop.is_set():
                    break
                if not self._monitoring_paused and time.monotonic() >= self._ignore_until:
                    GLib.idle_add(self._schedule_capture)
        except Exception:
            pass

    # --- Colagem segura na janela anterior ---
    def _save_active_window(self) -> None:
        self._saved_wid = ""
        self._saved_wclass = ""
        if is_wayland() or not shutil.which("xdotool"):
            return
        try:
            cp = subprocess.run(["xdotool", "getactivewindow"], capture_output=True, text=True, timeout=0.8)
            wid = cp.stdout.strip()
            if wid:
                self._saved_wid = wid
                if shutil.which("xprop"):
                    xp = subprocess.run(["xprop", "-id", wid, "WM_CLASS"], capture_output=True, text=True, timeout=0.8)
                    self._saved_wclass = xp.stdout.lower()
        except Exception:
            pass

    def _put_on_clipboard(self, item: dict) -> bool:
        self._ignore_until = time.monotonic() + 1.2
        if item.get("kind") == "image":
            p = self.store.image_path(item)
            if not p.is_file():
                return False
            if is_wayland() and shutil.which("wl-copy"):
                try:
                    subprocess.run(
                        ["wl-copy", "-t", "image/png"],
                        input=p.read_bytes(),
                        stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                        close_fds=True, timeout=2.0, check=False,
                    )
                    return True
                except Exception:
                    return False
            try:
                pb = GdkPixbuf.Pixbuf.new_from_file(str(p))
                self.clipboard.set_image(pb)
                self.clipboard.store()
                return True
            except Exception as exc:
                log_line(f"set_image erro: {exc}")
                return False
        else:
            text = item.get("text") or ""
            if is_wayland() and shutil.which("wl-copy"):
                try:
                    subprocess.run(
                        ["wl-copy"],
                        input=text.encode("utf-8"),
                        stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                        close_fds=True, timeout=2.0, check=False,
                    )
                    return True
                except Exception:
                    return False
            try:
                self.clipboard.set_text(text, -1)
                self.clipboard.store()
                return True
            except Exception as exc:
                log_line(f"set_text erro: {exc}")
                return False

    def _paste_text_value(self, text: str) -> None:
        if not text:
            return
        self._ignore_until = time.monotonic() + 1.2
        if is_wayland() and shutil.which("wl-copy"):
            try:
                subprocess.run(
                    ["wl-copy"],
                    input=text.encode("utf-8"),
                    stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                    close_fds=True, timeout=2.0, check=False,
                )
            except Exception:
                self.hide_popup()
                return
        else:
            try:
                self.clipboard.set_text(text, -1)
                self.clipboard.store()
            except Exception as exc:
                log_line(f"set_text value erro: {exc}")
                self.hide_popup()
                return
        wid = self._saved_wid
        wclass = self._saved_wclass
        self.hide_popup()
        threading.Thread(target=self._send_paste_keys, args=(wid, wclass), daemon=True).start()

    def _paste_item(self, item: dict) -> None:
        if not self._put_on_clipboard(item):
            self.hide_popup()
            return
        wid = self._saved_wid
        wclass = self._saved_wclass
        self.hide_popup()
        # Thread separada para NAO bloquear o main loop GTK (necessario para atender SelectionRequest X11)
        threading.Thread(target=self._send_paste_keys, args=(wid, wclass), daemon=True).start()

    def _send_paste_keys(self, wid: str, wclass: str) -> None:
        time.sleep(0.11)
        if not is_wayland():
            if not shutil.which("xdotool"):
                return
            try:
                if wid:
                    cur = subprocess.run(["xdotool", "getactivewindow"], capture_output=True, text=True, timeout=0.6)
                    if cur.stdout.strip() != wid:
                        subprocess.run(
                            ["xdotool", "windowactivate", "--sync", wid],
                            stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                            timeout=1.0, check=False,
                        )
                        time.sleep(0.05)
                shortcut = "ctrl+shift+v" if any(t in wclass for t in MODERN_TERMINALS) else "ctrl+v"
                subprocess.run(
                    ["xdotool", "key", "--clearmodifiers", shortcut],
                    stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                    timeout=1.5, check=False,
                )
            except Exception as exc:
                log_line(f"erro xdotool paste: {exc}")
        else:
            ensure_ydotoold_socket()
            if not shutil.which("ydotool"):
                return
            try:
                help_cp = subprocess.run(["ydotool", "key", "--help"], capture_output=True, text=True, timeout=1.0)
                if "--repeat" in (help_cp.stdout + help_cp.stderr):
                    cmd = ["ydotool", "key", "--delay", "0", "ctrl+v"]
                else:
                    cmd = ["ydotool", "key", "29:1", "47:1", "47:0", "29:0"]
                subprocess.run(cmd, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, timeout=1.5, check=False)
            except Exception as exc:
                log_line(f"erro ydotool paste: {exc}")

    # --- Posicionamento e visibilidade ---
    def _monitor_workarea_at(self, px: int, py: int):
        display = Gdk.Display.get_default()
        if display is None:
            return None
        try:
            mon = display.get_monitor_at_point(px, py)
            if mon is not None:
                return mon.get_workarea()
        except Exception:
            pass
        if display.get_n_monitors() > 0:
            return display.get_monitor(0).get_workarea()
        return None

    def _apply_position(self) -> bool:
        display = Gdk.Display.get_default()
        if display is None:
            self.move(300, 120)
            return False
        px, py = 300, 200
        geom = None
        try:
            seat = display.get_default_seat()
            if seat is not None:
                ptr = seat.get_pointer()
                if ptr is not None:
                    _scr, px, py = ptr.get_position()
                    mon = display.get_monitor_at_point(px, py)
                    if mon is not None:
                        geom = mon.get_workarea()
        except Exception:
            pass
        if geom is None and display.get_n_monitors() > 0:
            geom = display.get_monitor(0).get_workarea()

        card_h = self.CARD_H
        if geom is not None:
            max_card_h = max(300, geom.height - 2 * self.SHADOW - 32)
            card_h = min(self.CARD_H, max_card_h)
        win_h = card_h + 2 * self.SHADOW
        self._current_card_h = card_h
        self.set_size_request(self.WIN_W, win_h)
        self.resize(self.WIN_W, win_h)

        # Respeita posicao escolhida pelo usuario (se dentro da tela visivel)
        if self._user_pos is not None:
            ux, uy = self._user_pos
            ugeom = self._monitor_workarea_at(ux + self.WIN_W // 2, uy + win_h // 2)
            if ugeom is not None:
                min_x = ugeom.x + 12 - self.SHADOW
                max_x = ugeom.x + ugeom.width - self.WIN_W - 12 + self.SHADOW
                min_y = ugeom.y + 12 - self.SHADOW
                max_y = ugeom.y + ugeom.height - win_h - 12 + self.SHADOW
                ux = max(min_x, min(ux, max_x)) if max_x >= min_x else min_x
                uy = max(min_y, min(uy, max_y)) if max_y >= min_y else min_y
                self.move(int(ux), int(uy))
                return False

        x = px - self.WIN_W // 2
        y = py - 24
        if geom is not None:
            margin = 16 - self.SHADOW
            min_x = geom.x + margin
            max_x = geom.x + geom.width - self.WIN_W - margin
            min_y = geom.y + margin
            max_y = geom.y + geom.height - win_h - margin
            x = max(min_x, min(x, max_x)) if max_x >= min_x else min_x
            y = max(min_y, min(y, max_y)) if max_y >= min_y else min_y
        self.move(int(x), int(y))
        return False

    def show_popup(self) -> None:
        if not self.get_visible():
            self._save_active_window()
        self._apply_theme(detect_system_dark())
        self._switch_tab("clipboard")
        self._selected_idx = 0
        self.rebuild_list()
        self._apply_position()
        self._shown_at = time.monotonic()
        self.show_all()
        self.set_keep_above(True)
        self.present()
        GLib.idle_add(self._apply_position)
        vadj = self.scroll.get_vadjustment()
        if vadj is not None:
            vadj.set_value(0.0)

    def hide_popup(self) -> None:
        self._menu_open = False
        self._dragging = False
        self.hide()

    def handle_toggle(self) -> None:
        if self.get_visible():
            self.hide_popup()
        else:
            self.show_popup()

    def set_paused(self, paused: bool) -> None:
        self._monitoring_paused = paused
        if not paused:
            self._ignore_until = time.monotonic() + 0.18

    def quit_app(self) -> None:
        self._wayland_stop.set()
        if self._wayland_proc is not None:
            try:
                self._wayland_proc.terminate()
            except OSError:
                pass
        try:
            if SOCK_PATH.exists():
                SOCK_PATH.unlink()
        except OSError:
            pass
        Gtk.main_quit()


def start_ipc_server(app: ClipboardOverlay) -> socket.socket:
    try:
        if SOCK_PATH.exists():
            SOCK_PATH.unlink()
    except OSError:
        pass
    srv = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
    srv.bind(str(SOCK_PATH))
    os.chmod(SOCK_PATH, 0o600)
    srv.listen(8)

    def _dispatch(cmd: str) -> str:
        c = cmd.strip().lower()
        if c == "toggle":
            GLib.idle_add(app.handle_toggle)
            return "ok\n"
        if c == "show":
            GLib.idle_add(app.show_popup)
            return "ok\n"
        if c == "hide":
            GLib.idle_add(app.hide_popup)
            return "ok\n"
        if c == "pause":
            GLib.idle_add(app.set_paused, True)
            return "ok\n"
        if c == "resume":
            GLib.idle_add(app.set_paused, False)
            return "ok\n"
        if c == "quit":
            GLib.idle_add(app.quit_app)
            return "ok\n"
        if c == "status":
            state = "paused" if app._monitoring_paused else "running"
            return f"state={state} items={len(app.store.get_all())}\n"
        return "err\n"

    def _serve() -> None:
        while True:
            try:
                conn, _ = srv.accept()
            except OSError:
                return
            try:
                conn.settimeout(1.0)
                data = conn.recv(128).decode("utf-8", "ignore")
                reply = _dispatch(data)
                conn.sendall(reply.encode("utf-8"))
            except Exception:
                pass
            finally:
                try:
                    conn.close()
                except OSError:
                    pass

    threading.Thread(target=_serve, daemon=True).start()
    return srv


def send_ipc(cmd: str) -> str | None:
    if not SOCK_PATH.exists():
        return None
    s = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
    s.settimeout(0.5)
    try:
        s.connect(str(SOCK_PATH))
        s.sendall((cmd + "\n").encode("utf-8"))
        return s.recv(128).decode("utf-8", "ignore").strip()
    except OSError:
        return None
    finally:
        s.close()


def main() -> int:
    args = sys.argv[1:]
    if "--quit" in args:
        send_ipc("quit")
        return 0
    if "--status" in args:
        res = send_ipc("status")
        if res is not None:
            print(res)
            return 0
        print("state=stopped")
        return 1
    if "--toggle" in args:
        if send_ipc("toggle") is not None:
            return 0
    elif "--show" in args:
        if send_ipc("show") is not None:
            return 0
    elif "--daemon" in args:
        if send_ipc("status") is not None:
            return 0

    store = HistoryStore()
    app = ClipboardOverlay(store)
    srv = start_ipc_server(app)

    signal.signal(signal.SIGTERM, lambda *_: GLib.idle_add(app.quit_app))
    signal.signal(signal.SIGINT, lambda *_: GLib.idle_add(app.quit_app))

    if "--show" in args or "--toggle" in args:
        GLib.idle_add(app.show_popup)

    try:
        Gtk.main()
    finally:
        try:
            srv.close()
        except OSError:
            pass
        try:
            if SOCK_PATH.exists():
                SOCK_PATH.unlink()
        except OSError:
            pass
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
'''

CLIPBOARD_TOGGLE_SCRIPT = r'''#!/usr/bin/env bash
# WinTools - alterna janela flutuante do historico da area de transferencia (Win+V)
set -euo pipefail
export PATH="@BIN@:/usr/local/bin:/usr/bin:/bin"
export XDG_RUNTIME_DIR="${XDG_RUNTIME_DIR:-/run/user/$(id -u)}"
export LANG="${LANG:-pt_BR.UTF-8}"
export LC_CTYPE="${LC_CTYPE:-$LANG}"

APP="@BIN@/wintools-clipboard"
SOCK="$XDG_RUNTIME_DIR/wintools-clipboard.sock"
LOG="$HOME/.cache/wintools-clipboard.log"

mkdir -p "$HOME/.cache"

if [ ! -x "$APP" ]; then
  command -v notify-send >/dev/null 2>&1 && \
    notify-send -a WinTools "Histórico (Win+V)" "Histórico não instalado. Rode o WinTools > Instalar/Reparar." || true
  exit 1
fi

if [ -S "$SOCK" ]; then
  if python3 - "$SOCK" <<'PY' 2>/dev/null
import socket, sys
s = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
s.settimeout(0.4)
try:
    s.connect(sys.argv[1])
    s.sendall(b"toggle\n")
    resp = s.recv(64)
    sys.exit(0 if resp else 1)
finally:
    s.close()
PY
  then
    exit 0
  fi
  rm -f "$SOCK"
fi

nohup "$APP" --show </dev/null >>"$LOG" 2>&1 &
disown || true
'''

CLIPBOARD_DESKTOP = """[Desktop Entry]
Type=Application
Name=WinTools - Histórico (Win+V)
Exec=@BIN@/wintools-clipboard --daemon
Icon=@ICON@
Terminal=false
X-GNOME-Autostart-enabled=true
"""


def sim_tool() -> str:
    if SYSTEM.session == "wayland":
        return "YDOTOOL"
    return "XDOTOOL" if shutil.which("xdotool") else "YDOTOOL"


def input_method() -> str:
    runtime = os.environ.get("XDG_RUNTIME_DIR") or f"/run/user/{os.getuid()}"
    if shutil.which("pw-cat") and os.path.exists(os.path.join(runtime, "pipewire-0")):
        return "PW-CAT"
    if shutil.which("parec"):
        return "PAREC"
    if shutil.which("pw-cat"):
        return "PW-CAT"
    return "SOX"


def render_script(template: str) -> str:
    return (template
            .replace("@BIN@", str(BIN))
            .replace("@MODEL@", str(MODEL_DIR))
            .replace("@ND@", str(ND_SRC / "nerd-dictation"))
            .replace("@PYBIN@", str(VENV / "bin" / "python"))
            .replace("@WHISPER_DIR@", str(WHISPER_DIR))
            .replace("@WINTOOLS_PY@", str(Path(__file__).resolve()))
            .replace("@SIMTOOL@", sim_tool())
            .replace("@INPUTMETHOD@", input_method())
            .replace("@ICON@", str(find_icon_path() or "wintools")))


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
    for d in (BIN, DATA, WHISPER_DIR, CLIP_DIR, CONFIG_DIR, HOME / ".config" / "autostart",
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


def patch_nerd_dictation(r: Runner) -> None:
    """Compatibilidade com ydotool antigo (0.1.x): --key-delay e --repeat N Backspace."""
    nd = ND_SRC / "nerd-dictation"
    if not nd.exists() or not shutil.which("ydotool"):
        return
    text = nd.read_text(encoding="utf-8", errors="ignore")
    changed = False

    cp_type = subprocess.run(["ydotool", "type", "--help"], capture_output=True, text=True)
    if "--next-delay" not in (cp_type.stdout + cp_type.stderr) and '"--next-delay"' in text:
        text = text.replace('"--next-delay"', '"--key-delay"')
        changed = True
        r.log("==> Patch de compatibilidade ydotool aplicado (--key-delay).")

    cp_key = subprocess.run(["ydotool", "key", "--help"], capture_output=True, text=True)
    old_bs = (
        '                "key",\n'
        '                "--key-delay",\n'
        '                "3",\n'
        '                "--",\n'
        '                *(["14:1", "14:0"] * delete_prev_chars),\n'
    )
    new_bs = (
        '                "key",\n'
        '                "--delay",\n'
        '                "0",\n'
        '                "--key-delay",\n'
        '                "3",\n'
        '                "--repeat",\n'
        '                str(delete_prev_chars),\n'
        '                "Backspace",\n'
    )
    if "--repeat" in (cp_key.stdout + cp_key.stderr) and old_bs in text:
        text = text.replace(old_bs, new_bs)
        changed = True
        r.log("==> Patch de compatibilidade ydotool aplicado (Backspace legado).")

    if changed:
        nd.write_text(text, encoding="utf-8")
        nd.chmod(0o755)


def whisper_model_present(model_name: str = WHISPER_DEFAULT_MODEL) -> bool:
    if not WHISPER_DIR.exists():
        return False
    target = f"*{model_name}*"
    for p in WHISPER_DIR.glob(target):
        if any(p.rglob("model.bin")):
            return True
    return any(WHISPER_DIR.rglob("model.bin"))


def install_whisper(r: Runner) -> None:
    py = VENV / "bin" / "python"
    if not py.exists():
        r.log("==> Criando ambiente virtual...")
        r.run([sys.executable, "-m", "venv", "--system-site-packages", str(VENV)], check=True)
    cp = subprocess.run(
        [str(py), "-c", "import faster_whisper, numpy; print(faster_whisper.__version__)"],
        capture_output=True, text=True,
    )
    if cp.returncode == 0:
        r.log(f"==> faster-whisper ja instalado ({cp.stdout.strip()}).")
        return
    r.log("==> Instalando faster-whisper e numpy...")
    r.run([str(VENV / "bin" / "pip"), "install", "--quiet", "--upgrade", "faster-whisper", "numpy"], check=True)
    r.log("==> faster-whisper pronto.")


def download_whisper_model(r: Runner, progress=None) -> None:
    WHISPER_DIR.mkdir(parents=True, exist_ok=True)
    if whisper_model_present(WHISPER_DEFAULT_MODEL):
        r.log(f"==> Modelo Whisper ({WHISPER_DEFAULT_MODEL}) ja instalado.")
        return
    py = VENV / "bin" / "python"
    r.log(f"==> Baixando modelo Whisper PT-BR '{WHISPER_DEFAULT_MODEL}' (~484 MB)...")
    if progress:
        progress(20)
    code = (
        "from faster_whisper import WhisperModel; "
        f"WhisperModel({WHISPER_DEFAULT_MODEL!r}, device='cpu', compute_type='int8', "
        f"download_root={str(WHISPER_DIR)!r}); print('OK')"
    )
    r.run([str(py), "-c", code], check=True)
    if progress:
        progress(100)
    r.log(f"==> Modelo Whisper '{WHISPER_DEFAULT_MODEL}' instalado em {WHISPER_DIR}.")


def write_scripts(r: Runner) -> None:
    (BIN / "wintools-dictation").write_text(render_script(DICTATION_APP_SCRIPT), encoding="utf-8")
    (BIN / "dictation-toggle").write_text(render_script(DICTATION_SCRIPT), encoding="utf-8")
    (BIN / "wintools-snip").write_text(SNIP_SCRIPT, encoding="utf-8")
    (BIN / "ocr-area").write_text(render_script(OCR_SCRIPT), encoding="utf-8")
    (BIN / "wintools-clipboard").write_text(CLIPBOARD_APP_SCRIPT, encoding="utf-8")
    (BIN / "clipboard-toggle").write_text(render_script(CLIPBOARD_TOGGLE_SCRIPT), encoding="utf-8")
    for name in (
        "wintools-dictation",
        "dictation-toggle",
        "wintools-snip",
        "ocr-area",
        "wintools-clipboard",
        "clipboard-toggle",
    ):
        (BIN / name).chmod(0o755)
    unit = HOME / ".config" / "systemd" / "user" / "ydotoold.service"
    unit.write_text(YDOTOOLD_UNIT, encoding="utf-8")
    (HOME / ".config" / "autostart" / "wintools-clipboard.desktop").write_text(
        render_script(CLIPBOARD_DESKTOP), encoding="utf-8")
    old_copyq = HOME / ".config" / "autostart" / "wintools-copyq.desktop"
    if old_copyq.exists():
        try:
            old_copyq.unlink()
            r.log("==> Removido autostart legado: " + str(old_copyq))
        except OSError:
            pass
    r.log("==> Scripts e servicos de usuario escritos.")


def install_launcher(r: Runner) -> None:
    """Cria entrada no menu de aplicativos apontando para este arquivo."""
    apps = HOME / ".local" / "share" / "applications"
    apps.mkdir(parents=True, exist_ok=True)
    icon_src = find_icon_path()
    icon_val = "preferences-system"
    if icon_src is not None:
        ICON_FILE.parent.mkdir(parents=True, exist_ok=True)
        if icon_src.resolve() != ICON_FILE.resolve():
            try:
                shutil.copy2(icon_src, ICON_FILE)
            except OSError:
                pass
        icon_val = str(ICON_FILE if ICON_FILE.is_file() else icon_src)
        if shutil.which("gtk-update-icon-cache"):
            r.run(["gtk-update-icon-cache", "-f", "-t", str(HOME / ".local" / "share" / "icons" / "hicolor")],
                  check=False, quiet=True)
    script = Path(__file__).resolve()
    desktop = apps / "wintools.desktop"
    desktop.write_text(
        "[Desktop Entry]\n"
        "Type=Application\n"
        "Name=WinTools\n"
        "Comment=Instalar ferramentas estilo Windows (Win+H, Win+Shift+T, Win+Shift+S, Win+V)\n"
        f"Exec=python3 {shlex.quote(str(script))}\n"
        f"Icon={icon_val}\n"
        "Terminal=false\n"
        "Categories=System;Settings;\n",
        encoding="utf-8")
    r.log("==> Lancador criado: " + str(desktop))


def setup_services(r: Runner) -> None:
    import socket  # noqa: PLC0415

    r.run(["systemctl", "--user", "daemon-reload"], check=False, quiet=True)
    r.run(["systemctl", "--user", "enable", "--now", "ydotoold.service"], check=False, quiet=True)

    runtime_dir = Path(os.environ.get("XDG_RUNTIME_DIR") or f"/run/user/{os.getuid()}")

    # Encerra o CopyQ legado se estiver em execucao segurando a area de transferencia
    if shutil.which("copyq"):
        cp_copyq = r.run(["pgrep", "-f", "[c]opyq"], check=False, quiet=True)
        if cp_copyq.returncode == 0:
            r.run(["copyq", "exit"], check=False, quiet=True)
            time.sleep(0.3)

    # Reinicia o widget de ditado Win+H na proxima abertura com os hooks atualizados
    dict_sock = runtime_dir / "wintools-dictation.sock"
    if dict_sock.exists():
        try:
            s = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
            s.settimeout(0.4)
            try:
                s.connect(str(dict_sock))
                s.sendall(b"quit\n")
                s.recv(64)
            finally:
                s.close()
        except OSError:
            pass

    clip_sock = runtime_dir / "wintools-clipboard.sock"
    if clip_sock.exists():
        try:
            s = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
            s.settimeout(0.4)
            try:
                s.connect(str(clip_sock))
                s.sendall(b"quit\n")
                s.recv(64)
            finally:
                s.close()
        except OSError:
            pass
        for _ in range(10):
            if not clip_sock.exists():
                break
            time.sleep(0.08)

    clip_bin = BIN / "wintools-clipboard"
    if clip_bin.exists() and (os.environ.get("DISPLAY") or os.environ.get("WAYLAND_DISPLAY")):
        try:
            subprocess.Popen(
                [str(clip_bin), "--daemon"],
                start_new_session=True,
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
            )
            for _ in range(10):
                if clip_sock.exists():
                    break
                time.sleep(0.08)
        except OSError:
            pass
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

    # Win+Shift+S = captura estilo Windows 11 (libera do GNOME/Zorin)
    gsettings("org.gnome.shell.keybindings", "show-screenshot-ui", "['Print']", r)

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
            for k in (KB_DICT, KB_SNIP, KB_OCR, KB_CLIP)}
    paths = [p for p in paths if p not in ours and "screenshot-snip" not in p]
    for k in (KB_DICT, KB_SNIP, KB_OCR, KB_CLIP):
        paths.append(f"/org/gnome/settings-daemon/plugins/media-keys/custom-keybindings/{k}/")
    gsettings("org.gnome.settings-daemon.plugins.media-keys", "custom-keybindings",
              "[" + ", ".join("'" + p + "'" for p in paths) + "]", r)

    entries = [
        (KB_DICT, "Ditado (Win+H)", str(BIN / "dictation-toggle"), "<Super>h"),
        (KB_SNIP, "Captura de tela (Win+Shift+S)", str(BIN / "wintools-snip"), "<Super><Shift>s"),
        (KB_OCR, "Extrair texto da tela (Win+Shift+T)", str(BIN / "ocr-area"), "<Super><Shift>t"),
        (KB_CLIP, "Historico da area de transferencia (Win+V)", str(BIN / "clipboard-toggle"), "<Super>v"),
    ]
    for key, name, command, binding in entries:
        schema_path = KB_SCHEMA + ":" + KB_BASE + key + "/"
        gsettings(schema_path, "name", f"'{name}'", r)
        gsettings(schema_path, "command", f"'{command}'", r)
        gsettings(schema_path, "binding", f"'{binding}'", r)
    r.log("==> Atalhos: Win+H / Win+Shift+S (captura Win11) / Win+Shift+T (OCR) / Win+V.")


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
        install_whisper(r)
        download_whisper_model(r, progress)
        if (ND_SRC / "nerd-dictation").exists():
            patch_nerd_dictation(r)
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
    clip_active = False
    clip_detail = "daemon parado"
    runtime_dir = Path(os.environ.get("XDG_RUNTIME_DIR") or f"/run/user/{os.getuid()}")
    clip_sock = runtime_dir / "wintools-clipboard.sock"
    if clip_sock.exists():
        import socket  # noqa: PLC0415
        try:
            s = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
            s.settimeout(0.4)
            try:
                s.connect(str(clip_sock))
                s.sendall(b"status\n")
                resp = s.recv(128).decode("utf-8", "ignore").strip()
                if resp.startswith("state="):
                    clip_active = True
                    clip_detail = resp
            finally:
                s.close()
        except OSError:
            pass
    if not clip_active:
        cp_clip = subprocess.run(["pgrep", "-f", "[w]intools-clipboard"], capture_output=True)
        if cp_clip.returncode == 0:
            clip_active = True
            clip_detail = "ativo"
    item("Historico Win+V em execucao", clip_active, clip_detail)
    audio_tools = {t: bool(shutil.which(t)) for t in ("pw-cat", "parec", "sox")}
    audio_ok = any(audio_tools.values())
    item("Captura de audio", audio_ok,
         f"ativo={input_method()} pw-cat={audio_tools['pw-cat']} parec={audio_tools['parec']} sox={audio_tools['sox']}")

    has_xdotool = bool(shutil.which("xdotool"))
    has_ydotool = bool(shutil.which("ydotool"))
    typing_ok = has_ydotool if SYSTEM.session == "wayland" else has_xdotool
    item("Ferramenta de digitacao", typing_ok,
         f"sessao={SYSTEM.session} xdotool={has_xdotool} ydotool={has_ydotool}")

    py = VENV / "bin" / "python"
    fw_ok = False
    fw_detail = "ausente"
    if py.exists():
        cp = subprocess.run([str(py), "-c", "import faster_whisper, numpy; print(faster_whisper.__version__)"],
                            capture_output=True, text=True)
        fw_ok = cp.returncode == 0
        if fw_ok:
            fw_detail = cp.stdout.strip()
    item("Motor faster-whisper", fw_ok, fw_detail)
    item("Modelo Whisper PT-BR", whisper_model_present(), str(WHISPER_DIR))

    for name in (
        "wintools-dictation",
        "dictation-toggle",
        "wintools-snip",
        "ocr-area",
        "wintools-clipboard",
        "clipboard-toggle",
    ):
        p = BIN / name
        item("Script " + name, p.exists() and os.access(p, os.X_OK), str(p))

    sock = any(os.path.exists(s) for s in ("/run/ydotool/socket", "/tmp/.ydotool_socket"))
    if SYSTEM.session == "wayland":
        item("ydotoold (digitar no Wayland)", sock, "socket ativo" if sock else "socket ausente")
    else:
        item("ydotoold (opcional no X11)", True,
             ("socket ativo" if sock else "socket ausente") + " (X11 usa xdotool)")

    if SYSTEM.is_gnome:
        for key, expected, label in (
            (KB_DICT, "<Super>h", "Atalho Win+H"),
            (KB_SNIP, "<Super><Shift>s", "Atalho Win+Shift+S (captura)"),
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
        item("Win+Shift+S livre do GNOME",
             "<Super><Shift>s" not in shot and "<Shift><Super>s" not in shot, shot.strip())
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
    gi.require_version("Gdk", "3.0")
    from gi.repository import Gdk, Gtk, GLib, Pango  # noqa: PLC0415

    class App(Gtk.Window):
        def __init__(self):
            super().__init__(title=f"WinTools {VERSION} - ferramentas Windows no Linux")
            w, h = 860, 600
            display = Gdk.Display.get_default()
            if display is not None:
                geom = None
                try:
                    seat = display.get_default_seat()
                    if seat is not None:
                        ptr = seat.get_pointer()
                        if ptr is not None:
                            _scr, px, py = ptr.get_position()
                            mon = display.get_monitor_at_point(px, py)
                            if mon is not None:
                                geom = mon.get_workarea()
                except Exception:
                    pass
                if geom is None and display.get_n_monitors() > 0:
                    geom = display.get_monitor(0).get_workarea()
                if geom is not None:
                    w = min(860, max(640, geom.width - 60))
                    h = min(620, max(460, geom.height - 80))
            self.set_default_size(w, h)
            self.set_position(Gtk.WindowPosition.CENTER)
            self.set_border_width(14)
            GLib.set_prgname("wintools")
            icon_path = find_icon_path()
            if icon_path is not None:
                try:
                    Gtk.Window.set_default_icon_from_file(str(icon_path))
                    self.set_icon_from_file(str(icon_path))
                except Exception:
                    pass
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
            sw.set_policy(Gtk.PolicyType.AUTOMATIC, Gtk.PolicyType.AUTOMATIC)
            sw.set_propagate_natural_height(False)
            sw.set_min_content_height(150)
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
            log_sw = Gtk.ScrolledWindow()
            log_sw.set_policy(Gtk.PolicyType.NEVER, Gtk.PolicyType.AUTOMATIC)
            log_sw.set_propagate_natural_height(False)
            self.logview = Gtk.TextView()
            self.logview.set_editable(False)
            self.logview.set_monospace(True)
            self.logview.set_wrap_mode(Gtk.WrapMode.WORD_CHAR)
            self.logbuf = self.logview.get_buffer()
            log_sw.add(self.logview)
            logframe.add(log_sw)
            logframe.set_size_request(-1, 130)
            panel.pack_start(logframe, False, False, 0)

            # --- Como usar ---
            how = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=10)
            how.set_border_width(12)
            nb.append_page(how, Gtk.Label(label="Como usar"))
            how_sw = Gtk.ScrolledWindow()
            how_sw.set_policy(Gtk.PolicyType.NEVER, Gtk.PolicyType.AUTOMATIC)
            how_sw.set_propagate_natural_height(False)
            how_sw.set_vexpand(True)
            lbl = Gtk.Label()
            lbl.set_markup("""<b>1) Ditado - Win+H</b>
Abra um campo de texto (Bloco de Notas, navegador, etc).
Pressione <b>Win+H</b>: abre a janela flutuante com o microfone azul ("Ouvindo...").
Fale normalmente — o texto é transcrito e digitado em tempo real a cada pausa.
Clique no <b>microfone</b> para pausar/retomar, em <b>⚙</b> para trocar o modelo (Base/Small/Turbo) ou arraste a barra superior para mover.
Pressione <b>Win+H</b> de novo (ou <b>✕</b>) para fechar.

<b>2) Captura de tela estilo Windows 11 - Win+Shift+S</b>
Pressione <b>Win+Shift+S</b> para abrir a barra flutuante no topo do monitor ativo:
• <b>1 / R</b> Retangular — mostra dimensões e proporção (ex.: 16:9) ao vivo.
• <b>2 / W</b> Janela — clique em qualquer janela visível (sem sombras extras).
• <b>3 / F</b> Tela inteira — clique no monitor desejado.
• <b>4 / L</b> Recorte livre — desenhe à mão livre (fundo transparente no PNG).
• <b>5 / T</b> Extrator de texto (OCR) — selecione texto palavra por palavra ou clique em "Ler esta tela".
Todas as capturas são copiadas para a área de transferência e salvas em Imagens/Capturas de tela.

<b>3) Extrair texto da tela direto - Win+Shift+T</b>
Abre a mesma barra já no modo <b>Extrator de texto (OCR)</b>: arraste sobre a área ou clique em "Ler esta tela", selecione as palavras e pressione <b>Ctrl+C</b> ou <b>Enter</b>.

<b>4) Histórico e emojis - Win+V</b>
Pressione <b>Win+V</b> para abrir o painel flutuante estilo Windows 11 — acompanha automaticamente o tema claro/escuro do sistema e pode ser arrastado pela barra superior.
No topo você alterna entre <b>Emojis</b>, <b>Kaomojis ;-)</b>, <b>Símbolos %&amp;Δ+</b> e <b>Área de transferência</b> (textos e imagens copiados).
Clique em um item (ou use <b>↑/↓</b> e <b>Enter</b>) para colar automaticamente na janela anterior.
Use o alfinete para <b>fixar</b> itens importantes, <b>⋯</b> para mais opções e <b>Limpar tudo</b> para remover os não fixados.

<b>Dicas</b>
- Use "Verificar" para ver o que falta.
- Use "Testar microfone (5s)" para conferir reconhecimento sem digitar.
- Se um atalho não responder, faça logoff/login uma vez.
- O modelo Whisper PT-BR é 100% offline: seus áudios não saem do computador.
""")
            lbl.set_line_wrap(True)
            lbl.set_xalign(0)
            lbl.set_yalign(0)
            lbl.set_selectable(True)
            how_sw.add(lbl)
            how.pack_start(how_sw, True, True, 0)

            btn_shortcuts = Gtk.Button(label="Abrir configurações de atalhos do sistema")
            btn_shortcuts.connect("clicked", self.on_open_shortcuts)
            how.pack_end(btn_shortcuts, False, False, 0)

            # --- Sobre ---
            about = Gtk.Label()
            about.set_markup(f"""<b>WinTools {VERSION}</b>\n\n
Instalador/reparador das ferramentas estilo Windows para GNOME em
Ubuntu/Debian/Zorin (apt), Fedora (dnf), Arch/CachyOS/Manjaro (pacman)
e openSUSE (zypper).\n\n
Componentes: Whisper offline (faster-whisper + Silero VAD), Tesseract OCR e painel flutuante de histórico (Win+V).\n\n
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
            if not py.exists() or not whisper_model_present():
                self.log("Instale/repare o ditado antes de testar.")
                return
            self.log("Fale algo durante 5 segundos (reconhecimento aparecera aqui)...")
            im = input_method()
            if im == "PW-CAT":
                rec_cmd = ["pw-cat", "--record", "--format=s16", "--rate", "16000", "--channels=1", "-"]
            elif im == "PAREC":
                rec_cmd = ["parec", "--record", "--rate=16000", "--channels=1", "--format=s16ne"]
            else:
                rec_cmd = ["sox", "-q", "-V1", "-d", "--buffer", "1000", "-r", "16000", "-b", "16",
                           "-e", "signed-integer", "-c", "1", "-t", "raw", "-L", "-"]
            code = (
                "import os, subprocess, time, numpy as np\n"
                "from faster_whisper import WhisperModel\n"
                f"m = WhisperModel({WHISPER_DEFAULT_MODEL!r}, device='cpu', compute_type='int8', "
                "cpu_threads=max(2, min(6, os.cpu_count() or 4)), "
                f"download_root={str(WHISPER_DIR)!r})\n"
                f"cmd = {rec_cmd!r}\n"
                "p = subprocess.Popen(cmd, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL)\n"
                "chunks = []; t0 = time.time()\n"
                "while time.time() - t0 < 5.0:\n"
                "    d = p.stdout.read(4096)\n"
                "    if not d: break\n"
                "    chunks.append(d)\n"
                "p.terminate(); p.wait(timeout=2)\n"
                "audio = np.frombuffer(b''.join(chunks), dtype='<i2').astype(np.float32) / 32768.0\n"
                "t1 = time.monotonic()\n"
                "segs, _ = m.transcribe(audio, language='pt', beam_size=2, temperature=0.0, vad_filter=True)\n"
                "txt = ' '.join(s.text.strip() for s in segs if s.text).strip()\n"
                "ms = (time.monotonic() - t1) * 1000\n"
                "print(f'[{ms:.0f} ms] ' + (txt or '(nenhuma fala detectada)'))\n"
            )
            try:
                p = subprocess.Popen([str(py), "-c", code], stdout=subprocess.PIPE,
                                     stderr=subprocess.STDOUT, text=True, bufsize=1, errors="replace")
                assert p.stdout is not None
                for line in p.stdout:
                    self.log(line.rstrip("\n"))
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
