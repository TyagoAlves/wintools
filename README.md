<div align="center">

<img src="wintools.png" width="96" alt="Ícone do WinTools">

# WinTools

### As ferramentas do Windows 11 que você já usa, no seu Linux — com um clique.

[![Linux](https://img.shields.io/badge/Linux-🐧-2f6f9f?style=for-the-badge)](https://kernel.org)
[![GTK3](https://img.shields.io/badge/GTK-3-4d7cd6?style=for-the-badge)](https://gtk.org)
[![Python](https://img.shields.io/badge/Python-3.10%2B-3776ab?style=for-the-badge)](https://python.org)
[![Release](https://img.shields.io/badge/Release-v2.0.0-2568ef?style=for-the-badge)](https://github.com/TyagoAlves/wintools/releases/tag/v2.0.0)
[![License: MIT](https://img.shields.io/badge/License-MIT-yellow?style=for-the-badge)](LICENSE)

**Ditado por voz offline • Captura de tela estilo Windows 11 • Extrator de texto (OCR) • Histórico da área de transferência nativo**

🌐 **Site:** [tyagoalves.github.io/wintools](https://tyagoalves.github.io/wintools) ·
⬇ **Downloads:** [Release v2.0.0](https://github.com/TyagoAlves/wintools/releases/tag/v2.0.0)

</div>

---

## ✨ O que é

Um instalador/configurador **gráfico** que transforma memórias musculares do Windows em atalhos reais no Linux — agora **100% nativo em GTK3 + Cairo** (sem depender de CopyQ nem de VOSK):

| Atalho | No Windows | Aqui no Linux (v2.0.0) |
|---|---|---|
| **Win + H** | Ditado | Janela flutuante estilo Windows 11 com microfone animado; ditado em tempo real frase a frase (`faster-whisper` offline + Silero VAD, modelos `Base`/`Small`/`Turbo` em PT-BR com pontuação e acentuação automáticas e pausa automática do histórico `Win+V`) |
| **Win + Shift + S** | Recortar e anotar | Barra de captura estilo Windows 11 multi-monitor (`1/R` Retangular com dimensões/proporção, `2/W` Janela, `3/F` Tela inteira, `4/L` Recorte livre com fundo transparente e `5/T` Extrator de texto OCR interativo); salva em `Imagens/Capturas de tela` e copia automaticamente; `Print` continua abrindo a captura nativa |
| **Win + Shift + T** | — (atalho extra) | Abre direto o Extrator de texto interativo (OCR `Tesseract` PT + EN multi-monitor no X11, seleção palavra por palavra ou **"Ler esta tela"**) |
| **Win + V** | Histórico da área de transferência | Painel flutuante nativo estilo Windows 11 em GTK3 + Cairo (**sem CopyQ**): abas offline de **Emojis**, **Kaomojis (`;-)` )** e **Símbolos (`%&Δ+`)** + **Área de transferência** (textos e imagens com miniaturas, 25 recentes + fixados com alfinete preservados em **Limpar tudo**, menu `⋯`, arraste livre com o mouse, tema claro/escuro automático do sistema, teclado `↑`/`↓`/`Enter`/`Delete`/`Esc`, colagem automática e proteção contra senhas `passwordManagerHint`) |

Tudo **offline e local**: áudio, capturas e histórico não saem do seu computador.

---

## 🚀 Novidades da v2.0.0

- **Histórico `Win+V` nativo (substitui o CopyQ):** janela flutuante estilo Windows 11 em GTK3 + Cairo que **acompanha automaticamente o tema claro/escuro do sistema**, pode ser **arrastada livremente pela barra superior** e respeita os limites do monitor. Inclui abas offline de **Emojis**, **Kaomojis (`;-)` )** e **Símbolos (`%&Δ+`)** além da **Área de transferência** (textos e miniaturas PNG, fixar/desafixar com alfinete, menu `⋯`, botão **Limpar tudo**, persistência em `~/.local/share/wintools/clipboard/`, colagem automática com `Ctrl+Shift+V` em terminais modernos, pausa automática durante o ditado `Win+H` e proteção contra captura de senhas `passwordManagerHint`).
- **Ditado `Win+H` com `faster-whisper` offline:** substitui o antigo `nerd-dictation` + VOSK por `faster-whisper` + Silero VAD com janela flutuante estilo Windows 11, microfone reativo à voz, pontuação automática e troca rápida entre os modelos `Base` (~145 MB), `Small` (~484 MB) e `Turbo` (~1,6 GB) pelo botão `⚙`.
- **Barra de captura `Win+Shift+S` estilo Windows 11:** captura multi-monitor com 5 modos (`Retangular`, `Janela`, `Tela inteira`, `Recorte livre` e `OCR interativo`), cópia imediata para a área de transferência e salvamento em `Imagens/Capturas de tela`.
- **Extrator OCR `Win+Shift+T` interativo:** seleção palavra por palavra, opção de remover quebras de linha, botão **"Ler esta tela"** e cópia direta via `xclip`/`wl-copy`.
- **Remoção automática do legado:** o instalador remove `~/.config/autostart/wintools-copyq.desktop` se ainda existir e sobe o novo daemon `wintools-clipboard`.

---

## ⌨️ Atalhos internos de cada ferramenta

| Ferramenta | Controle / Tecla | Ação |
|---|---|---|
| **Win+H** (Ditado) | `Win+H` | Abre/retoma o ditado ou fecha a janela flutuante |
| **Win+H** (Ditado) | Botão do microfone / `✕` | Pausa/retoma a captura ou fecha o painel |
| **Win+H** (Ditado) | Botão `⚙` / barra superior | Troca modelo (`Base`/`Small`/`Turbo`), ativa/desativa pontuação automática ou arrasta a janela |
| **Win+Shift+S** (Captura) | `1` / `R` | Recorte retangular (mostra dimensões e proporção ao vivo) |
| **Win+Shift+S** (Captura) | `2` / `W` | Captura de janela (clique em qualquer janela visível) |
| **Win+Shift+S** (Captura) | `3` / `F` | Tela inteira (clique no monitor desejado) |
| **Win+Shift+S** (Captura) | `4` / `L` | Recorte livre (salva PNG com fundo transparente) |
| **Win+Shift+S** (Captura) | `5` / `T` | Extrator de texto (OCR interativo) |
| **Win+Shift+T** (OCR) | Arrastar / **Ler esta tela** | Reconhece texto com Tesseract PT+EN e permite selecionar palavras |
| **Win+Shift+T** (OCR) | `Ctrl+C` / `Enter` / `Esc` | Copia o texto selecionado ou cancela |
| **Win+V** (Histórico) | Abas no topo | Alterna entre **Emojis**, **Kaomojis (`;-)` )**, **Símbolos (`%&Δ+`)** e **Área de transferência** (100% offline) |
| **Win+V** (Histórico) | Barra superior / área livre | Arrasta livremente a janela com o mouse (acompanha tema claro/escuro do sistema) |
| **Win+V** (Histórico) | `↑` / `↓` / `Tab` | Navega entre os cards do histórico |
| **Win+V** (Histórico) | Clique / `Enter` | Cola automaticamente o item na janela ativa anterior |
| **Win+V** (Histórico) | `Delete` / `BackSpace` | Exclui o item selecionado (remove também o `.png`, se houver) |
| **Win+V** (Histórico) | Alfinete / `⋯` / **Limpar tudo** | Fixa/desafixa, abre opções (`Colar`, `Copiar`, `Fixar`, `Excluir`) ou limpa os não fixados |
| **Win+V** (Histórico) | `Esc` / clique fora / `✕` | Fecha o painel flutuante |

---

## 📸 Telas da v2.0.0

### Painéis flutuantes (Win+H, Win+Shift+S e Win+V)

#### Ditado por voz offline — `Win+H`
![Janela flutuante do ditado por voz Win+H](screenshots/04-win-h.png)

#### Barra de captura estilo Windows 11 — `Win+Shift+S`
![Barra de captura Win+Shift+S com seleção retangular](screenshots/05-win-shift-s.png)

#### Histórico, Emojis, Kaomojis e Símbolos — `Win+V`
![Painel flutuante Win+V com abas offline e tema automático](screenshots/06-win-v.png)

### Instalador WinTools

#### Painel — verifique, instale e repare
![Painel do WinTools com status dos componentes](screenshots/01-painel.png)

#### Como usar
![Aba Como usar do WinTools](screenshots/02-como-usar.png)

#### Sobre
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

Se o GTK3 (ou o binding Cairo usado pelos painéis flutuantes e pelo seletor OCR no X11) não estiver instalado:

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

## ⬇ Instaladores (Release v2.0.0)

| Distro | Arquivo | Instalar |
|---|---|---|
| Ubuntu/Debian/Zorin/Mint | `wintools_2.0.0_all.deb` | `sudo apt install ./wintools_2.0.0_all.deb` |
| Fedora/Nobara | `wintools-2.0.0-1.noarch.rpm` | `sudo dnf install ./wintools-2.0.0-1.noarch.rpm` |
| Arch/CachyOS/Manjaro | `wintools-2.0.0-1-any.pkg.tar.zst` | `sudo pacman -U ./wintools-2.0.0-1-any.pkg.tar.zst` |
| Alpine | `wintools-2.0.0-r0.apk` | `apk add --allow-untrusted ./wintools-2.0.0-r0.apk` |
| Qualquer distro (código-fonte) | `wintools.zip` | Descompacte e rode `./abrir-wintools.sh` |

Downloads na [Release v2.0.0](https://github.com/TyagoAlves/wintools/releases/tag/v2.0.0) e receitas de build
(`PKGBUILD`, `APKBUILD`, `wintools.spec` e `build-packages.py`) na pasta [`packaging/`](packaging). Depois de instalar o pacote,
abra o app **WinTools** no menu e clique em **Instalar / Reparar**. No Alpine, as dependências são declaradas diretamente no `.apk` (a auto-instalação interna de pacotes via GUI cobre `apt`, `dnf`, `pacman` e `zypper`).

---

## 🐧 Distros suportadas

| Gerenciador | Distros |
|---|---|
| `apt` | Ubuntu, Debian, Zorin OS, Linux Mint, Pop!_OS |
| `dnf` | Fedora, Nobara, RHEL/Rocky/Alma |
| `pacman` | Arch, CachyOS, Manjaro, EndeavourOS |
| `zypper` | openSUSE |

O app detecta automaticamente a distro, o ambiente desktop (GNOME, KDE, XFCE…) e
se a sessão é Wayland ou X11, e escolhe os pacotes e o método de digitação/colagem corretos.

---

## 🧰 O que a interface faz

- ✅ **Verificar** — tabela com cada componente e seu estado (21 itens no GNOME)
- 🛠️ **Instalar / Reparar** — só instala o que falta; reescreve scripts, serviços e atalhos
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
python3 wintools.py --version   # mostra a versão (2.0.0)
```

---

## 📁 Arquivos criados no seu usuário

| Caminho | Para que serve |
|---|---|
| `~/.local/bin/wintools-dictation` | Motor `faster-whisper` + Silero VAD + janela flutuante estilo Windows 11 (`Win+H`) |
| `~/.local/bin/dictation-toggle` | Alterna o ditado flutuante (`Win+H`) via socket Unix |
| `~/.local/bin/wintools-snip` | Barra de captura estilo Windows 11 (`Win+Shift+S`: retangular, janela, tela inteira, livre e OCR interativo) |
| `~/.local/bin/ocr-area` | Atalho direto para o extrator de texto OCR (`Win+Shift+T`) |
| `~/.local/bin/wintools-clipboard` | Daemon e painel flutuante nativo do histórico da área de transferência (`Win+V`) |
| `~/.local/bin/clipboard-toggle` | Alterna o painel do histórico (`Win+V`) via socket Unix |
| `~/.local/share/wintools/` | Ambiente virtual (`faster-whisper`) e modelos Whisper PT-BR (`whisper-models/`) |
| `~/.local/share/wintools/clipboard/` | Histórico persistente (`history.json`) e miniaturas/imagens (`images/*.png`) |
| `~/Imagens/Capturas de tela/` | Capturas salvas automaticamente pelo `Win+Shift+S` |
| `~/.config/wintools/dictation.json` | Preferências do ditado (modelo `Base`/`Small`/`Turbo` e pontuação automática) |
| `~/.config/autostart/wintools-clipboard.desktop` | Inicia o daemon do histórico `Win+V` no login |
| `~/.config/systemd/user/ydotoold.service` | Digitação/colagem via `uinput` no Wayland |
| `~/.local/share/applications/wintools.desktop` | Lançador no menu de aplicativos |
| `~/.cache/wintools-dictation.log` | Log de diagnóstico do ditado por voz |
| `~/.cache/wintools-clipboard.log` | Log de diagnóstico do histórico `Win+V` |

---

## ❓ Perguntas frequentes

**O texto do ditado não aparece.**
Clique dentro de um campo de texto antes de apertar `Win+H`. O texto é digitado onde o cursor está.
Veja `~/.cache/wintools-dictation.log`.

**`Win+V` não abre o histórico.**
O daemon nativo `wintools-clipboard` precisa estar ativo. Rode **Instalar / Reparar** (ou `wintools --install`): ele cria os scripts, remove o autostart legado do CopyQ (se houver), inicia o daemon e configura a autoinicialização no login. Veja `~/.cache/wintools-clipboard.log` se precisar diagnosticar.

**O histórico `Win+V` é privado e seguro com senhas?**
Sim. Tudo fica salvo localmente em `~/.local/share/wintools/clipboard/` (sem nuvem nem telemetria). O daemon ignora automaticamente conteúdos marcados por gerenciadores de senha (`x-kde-passwordManagerHint`) e é pausado durante o ditado `Win+H` para não registrar frases ditadas.

**Um atalho não respondeu.**
Após configurar atalhos via `gsettings`, faça logoff/login uma vez.
Em KDE/XFCE, defina os atalhos nas configurações do ambiente (botão na aba "Como usar").

**`Win+Shift+S` tira print ou extrai texto?**
Faz os dois — abre a barra estilo Windows 11 com recorte retangular, janela, tela inteira, recorte livre e extrator de texto (OCR). `Win+Shift+T` abre direto no extrator de texto, e `Print` continua abrindo a captura nativa do GNOME.

**O reconhecimento de voz é perfeito?**
Usa `faster-whisper` 100% offline — por padrão o modelo `small` (~484 MB) com pontuação e acentuação em PT-BR; pelo botão `⚙` da janela flutuante você pode trocar entre `Base` (leve), `Small` (equilibrado) e `Turbo` (máxima precisão, ~1,6 GB).

---

<div align="center">

Feito para quem só quer que **funcione**. 🐧

</div>
