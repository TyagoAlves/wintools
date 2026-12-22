<div align="center">

# 🪟 WinTools

### As ferramentas do Windows que você já usa, no seu Linux — com um clique.

[![Linux](https://img.shields.io/badge/Linux-🐧-2f6f9f?style=for-the-badge)](https://kernel.org)
[![GTK3](https://img.shields.io/badge/GTK-3-4d7cd6?style=for-the-badge)](https://gtk.org)
[![Python](https://img.shields.io/badge/Python-3.10%2B-3776ab?style=for-the-badge)](https://python.org)
[![License: MIT](https://img.shields.io/badge/License-MIT-yellow?style=for-the-badge)](LICENSE)

**Ditado por voz • Print/recorte • Extrair texto (OCR) • Histórico da área de transferência**

🌐 **Site:** [tyagoalves.github.io/wintools](https://tyagoalves.github.io/wintools) ·
⬇ **Downloads:** [Release v1.0.0](https://github.com/TyagoAlves/wintools/releases/tag/v1.0.0)

</div>

---

## ✨ O que é

Um instalador/configurador **gráfico** que transforma memórias musculares do Windows em atalhos reais no Linux:

| Atalho | No Windows | Aqui no Linux |
|---|---|---|
| **Win + H** | Ditado | Janela flutuante estilo Windows 11 com microfone animado; ditado em tempo real frase a frase (`faster-whisper` offline + Silero VAD, modelos `Base`/`Small`/`Turbo` em PT-BR com pontuação e acentuação automáticas) |
| **Win + Shift + S** | Recortar e anotar | Barra de captura estilo Windows 11 multi-monitor (Retangular com dimensões/proporção, Janela, Tela inteira, Recorte livre com fundo transparente e Extrator de texto OCR interativo); `Print` continua abrindo a captura nativa do sistema |
| **Win + Shift + T** | — (atalho extra) | Abre direto o Extrator de texto interativo (OCR `Tesseract` PT + EN com seleção de palavras na tela) |
| **Win + V** | Histórico da área de transferência | Histórico pesquisável e editável (`CopyQ`) |

Tudo **offline** no ditado: o áudio não sai do seu computador.

---

## 📸 Tela do programa

### Painel — verifique, instale e repare

![Painel do WinTools com status dos componentes](screenshots/01-painel.png)

### Como usar

![Aba Como usar do WinTools](screenshots/02-como-usar.png)

### Sobre

![Aba Sobre do WinTools](screenshots/03-sobre.png)

---

## 🚀 Começando

```bash
git clone https://github.com/TyagoAlves/wintools.git
cd wintools
python3 wintools.py
```

Ou, sem clonar: baixe `wintools.zip`, descompacte e rode:

```bash
./abrir-wintools.sh
```

Se o GTK3 (ou o binding Cairo usado pelo seletor OCR no X11) não estiver instalado:

```bash
# Ubuntu / Debian / Zorin / Mint
sudo apt install python3-gi python3-gi-cairo gir1.2-gtk-3.0

# Fedora
sudo dnf install python3-gobject python3-cairo gtk3

# Arch / CachyOS / Manjaro
sudo pacman -S python-gobject python-cairo gtk3

# openSUSE
sudo zypper install python3-gobject python3-cairo typelib-1_0-Gtk-3_0

# Alpine Linux
sudo apk add python3 py3-gobject3 py3-cairo gtk+3.0
```

> Na primeira instalação aparece a janela de senha do sistema (polkit). Se você cancelar,
> o app abre um terminal para digitar a senha — é só rodar **Instalar / Reparar** de novo depois.

---

## ⬇ Instaladores (Release v1.0.0)

> **Nota:** o novo ditado flutuante (`Win+H`) com `faster-whisper` offline e a barra de captura estilo Windows 11 (`Win+Shift+S`) com extrator de texto OCR interativo (`Win+Shift+T`) já estão no branch `master` (via `git clone` e no `wintools.zip` atualizado). Os pacotes `.deb`/`.rpm`/`.pkg.tar.zst`/`.apk` abaixo referem-se à tag `v1.0.0` até a publicação da próxima release.

| Distro | Arquivo | Instalar |
|---|---|---|
| Ubuntu/Debian/Zorin/Mint | `wintools_1.0.0_all.deb` | `sudo apt install ./wintools_1.0.0_all.deb` |
| Fedora/Nobara | `wintools-1.0.0-1.noarch.rpm` | `sudo dnf install ./wintools-1.0.0-1.noarch.rpm` |
| Arch/CachyOS/Manjaro | `wintools-1.0.0-1-any.pkg.tar.zst` | `sudo pacman -U ./wintools-1.0.0-1-any.pkg.tar.zst` |
| Alpine | `wintools-1.0.0-r0.apk` | `apk add --allow-untrusted ./wintools-1.0.0-r0.apk` |

Downloads na [Release v1.0.0](https://github.com/TyagoAlves/wintools/releases/tag/v1.0.0) e receitas de build
(`PKGBUILD`, `APKBUILD`, spec) na pasta [`packaging/`](packaging). Depois de instalar o pacote,
abra o app **WinTools** no menu e clique em **Instalar / Reparar**. No Alpine, as dependências são declaradas diretamente no `.apk` (a auto-instalação interna de pacotes via GUI cobre `apt`, `dnf`, `pacman` e `zypper`).

## 🐧 Distros suportadas

| Gerenciador | Distros |
|---|---|
| `apt` | Ubuntu, Debian, Zorin OS, Linux Mint, Pop!_OS |
| `dnf` | Fedora, Nobara, RHEL/Rocky/Alma |
| `pacman` | Arch, CachyOS, Manjaro, EndeavourOS |
| `zypper` | openSUSE |

O app detecta automaticamente a distro, o ambiente desktop (GNOME, KDE, XFCE…) e
se a sessão é Wayland ou X11, e escolhe os pacotes e o método de digitação corretos.

---

## 🧰 O que a interface faz

- ✅ **Verificar** — tabela com cada componente e seu estado
- 🛠️ **Instalar / Reparar** — só instala o que falta; reescreve scripts e atalhos
- 🎤 **Testar microfone (5s)** — reconhece fala sem digitar em lugar nenhum
- ⏹️ **Parar** — cancela a tarefa em andamento
- 📜 **Log ao vivo** — saída de cada comando, para diagnosticar
- 🔁 Compatibilidade com `ydotool` antigo e novo
- 🗂️ Cria lançador **WinTools** no menu de aplicativos

Modo terminal (sem interface):

```bash
python3 wintools.py --check     # status de cada item
python3 wintools.py --install   # instala/repara
python3 wintools.py --tab=2     # abre já na aba "Como usar"
```

---

## 📁 Arquivos criados no seu usuário

| Caminho | Para que serve |
|---|---|
| `~/.local/bin/wintools-dictation` | Motor `faster-whisper` + Silero VAD + janela flutuante estilo Windows 11 (`Win+H`) |
| `~/.local/bin/dictation-toggle` | Alterna o ditado flutuante (`Win+H`) instantaneamente via socket Unix |
| `~/.local/bin/wintools-snip` | Barra de captura estilo Windows 11 (`Win+Shift+S`: retangular, janela, tela inteira, livre e OCR interativo) |
| `~/.local/bin/ocr-area` | Atalho direto para o extrator de texto OCR (`Win+Shift+T`) |
| `~/.local/share/wintools/` | Ambiente virtual (`faster-whisper`) e modelos Whisper PT-BR (`whisper-models/`) |
| `~/.config/wintools/dictation.json` | Preferências do ditado (modelo Base/Small/Turbo e pontuação automática) |
| `~/.local/share/applications/wintools.desktop` | Lançador no menu de aplicativos |
| `~/.config/systemd/user/ydotoold.service` | Digitação via uinput no Wayland |
| `~/.config/autostart/wintools-copyq.desktop` | CopyQ no login |
| `~/.cache/wintools-dictation.log` | Log de diagnóstico do ditado por voz |

---

## ❓ Perguntas frequentes

**O texto do ditado não aparece.**
Clique dentro de um campo de texto antes de apertar Win+H. O texto é digitado onde o cursor está.
Veja `~/.cache/wintools-dictation.log`.

**Win+V não abre o histórico.**
O servidor do CopyQ precisa estar ativo. O botão **Instalar / Reparar** inicia e configura a autoinicialização.

**Um atalho não respondeu.**
Após configurar atalhos via `gsettings`, faça logoff/login uma vez.
Em KDE/XFCE, defina os atalhos nas configurações do ambiente (botão na aba "Como usar").

**Win+Shift+S tira print ou extrai texto?**
Agora faz os dois — abre a barra estilo Windows 11 com recorte retangular, janela, tela inteira, recorte livre e extrator de texto (OCR). `Win+Shift+T` abre direto no extrator de texto, e `Print` continua abrindo a captura nativa do GNOME.

**O reconhecimento é perfeito?**
Usa `faster-whisper` 100% offline — por padrão o modelo `small` (~484 MB) com pontuação e acentuação em PT-BR; pelo botão `⚙` da janela flutuante você pode trocar entre `Base` (leve), `Small` (equilibrado) e `Turbo` (máxima precisão, ~1,6 GB).

---

<div align="center">

Feito para quem só quer que **funcione**. 🐧

</div>
