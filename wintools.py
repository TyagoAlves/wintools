#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
WinTools - instalar/configurar ferramentas estilo Windows no Linux.

Instala e repara:
  * Win+H       -> ditado voz -> texto (faster-whisper offline + janela flutuante)
  * Win+Shift+S -> captura estilo Windows 11 (retangular, janela, tela inteira, livre, OCR)
  * Win+Shift+T -> extrator de texto interativo (OCR por+eng)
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

WHISPER_DIR = DATA / "whisper-models"
WHISPER_DEFAULT_MODEL = "small"
CONFIG_DIR = HOME / ".config" / "wintools"
DICT_CONFIG = CONFIG_DIR / "dictation.json"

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
        "clipboard": ["copyq", "wl-clipboard", "xclip"],
        "dictation": ["sox", "xdotool", "ydotool", "xclip", "wl-clipboard", "python3-gi-cairo", "python3-venv", "python3-pip"],
    },
    "dnf": {
        "ocr": ["tesseract", "tesseract-langpack-por", "tesseract-langpack-eng", "python3-cairo", "wl-clipboard", "xclip"],
        "clipboard": ["copyq", "wl-clipboard", "xclip"],
        "dictation": ["sox", "xdotool", "ydotool", "xclip", "wl-clipboard", "python3-cairo", "python3-pip"],
    },
    "pacman": {
        "ocr": ["tesseract", "tesseract-data-por", "tesseract-data-eng", "python-cairo", "wl-clipboard", "xclip"],
        "clipboard": ["copyq", "wl-clipboard", "xclip"],
        "dictation": ["sox", "xdotool", "ydotool", "xclip", "wl-clipboard", "python-cairo", "python"],
    },
    "zypper": {
        "ocr": ["tesseract", "tesseract-ocr-por", "tesseract-ocr-eng", "python3-cairo", "wl-clipboard", "xclip"],
        "clipboard": ["copyq", "wl-clipboard", "xclip"],
        "dictation": ["sox", "xdotool", "ydotool", "xclip", "wl-clipboard", "python3-cairo", "python3-pip"],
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


def _copyq_is_monitoring() -> bool:
    if not shutil.which("copyq"):
        return False
    try:
        if subprocess.run(["pgrep", "-f", "[c]opyq -s"], capture_output=True, timeout=1.0).returncode != 0:
            return False
        cp = subprocess.run(["copyq", "eval", "monitoring()"], capture_output=True, text=True, timeout=1.2)
        return cp.returncode == 0 and cp.stdout.strip() == "true"
    except Exception:
        return False


def _copyq_set(enabled: bool) -> None:
    try:
        subprocess.run(
            ["copyq", "enable" if enabled else "disable"],
            stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
            timeout=1.2, check=False,
        )
    except Exception:
        pass


def insert_text(text: str) -> None:
    """Insere texto UTF-8 preservando acentos PT-BR sem deixar o CopyQ poluir o historico."""
    if not text:
        return
    copyq_was_on = _copyq_is_monitoring()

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
            try:
                if copyq_was_on:
                    _copyq_set(False)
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
                if copyq_was_on:
                    time.sleep(0.08)
                    _copyq_set(True)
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
            try:
                if copyq_was_on:
                    _copyq_set(False)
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
                if copyq_was_on:
                    time.sleep(0.08)
                    _copyq_set(True)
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
    for d in (BIN, DATA, WHISPER_DIR, CONFIG_DIR, HOME / ".config" / "autostart",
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
    for name in ("wintools-dictation", "dictation-toggle", "wintools-snip", "ocr-area"):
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
        (KB_CLIP, "Historico da area de transferencia (Win+V)", "copyq toggle", "<Super>v"),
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
    item("CopyQ", bool(shutil.which("copyq")), shutil.which("copyq") or "ausente")
    cpq = subprocess.run(["pgrep", "-f", "[c]opyq -s"], capture_output=True)
    item("CopyQ em execucao", cpq.returncode == 0, "servidor ativo" if cpq.returncode == 0 else "servidor parado")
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

    for name in ("wintools-dictation", "dictation-toggle", "wintools-snip", "ocr-area"):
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

<b>4) Histórico - Win+V</b>
Pressione <b>Win+V</b> para abrir o histórico do CopyQ.
Clique em um item para recolocá-lo na área de transferência.

<b>Dicas</b>
- Use "Verificar" para ver o que falta.
- Use "Testar microfone (5s)" para conferir reconhecimento sem digitar.
- Se um atalho não responder, faça logoff/login uma vez.
- O modelo Whisper PT-BR é 100% offline: seus áudios não saem do computador.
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
Componentes: Whisper offline (faster-whisper + Silero VAD), Tesseract OCR e CopyQ.\n\n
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
