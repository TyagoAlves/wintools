%global debug_package %{nil}

Name:           wintools
Version:        2.0.0
Release:        1%{?dist}
Summary:        Ferramentas estilo Windows no Linux (Win+H, Win+Shift+S, Win+Shift+T, Win+V)
License:        MIT
URL:            https://github.com/TyagoAlves/wintools
Source0:        wintools-%{version}.tar.gz
BuildArch:      noarch

Requires:       python3 >= 3.10
Requires:       python3-gobject
Requires:       python3-cairo
Requires:       gtk3
Requires:       tesseract
Requires:       tesseract-langpack-por
Requires:       tesseract-langpack-eng
Requires:       xdotool
Requires:       wl-clipboard
Requires:       xclip
Requires:       sox
Requires:       ydotool
Requires:       python3-pip
Requires:       git
Requires:       curl
Requires:       unzip

%description
App grafico para instalar/reparar ditado por voz (Win+H), print/recorte
(Win+Shift+S), OCR da tela (Win+Shift+T) e historico da area de transferencia (Win+V) no Linux.

%prep
%setup -q

%install
install -d %{buildroot}/usr/lib/wintools
install -d %{buildroot}%{_bindir}
install -d %{buildroot}%{_datadir}/applications
install -d %{buildroot}%{_datadir}/icons/hicolor/256x256/apps
install -d %{buildroot}%{_docdir}/wintools/screenshots

install -m 0644 wintools.py %{buildroot}/usr/lib/wintools/
install -m 0644 wintools.png %{buildroot}/usr/lib/wintools/
install -m 0644 wintools.png %{buildroot}%{_datadir}/icons/hicolor/256x256/apps/wintools.png
install -m 0644 screenshots/*.png %{buildroot}%{_docdir}/wintools/screenshots/

printf '#!/bin/sh\nexec python3 /usr/lib/wintools/wintools.py "$@"\n' > %{buildroot}%{_bindir}/wintools
chmod 0755 %{buildroot}%{_bindir}/wintools

cat > %{buildroot}%{_datadir}/applications/wintools.desktop <<'EOF'
[Desktop Entry]
Type=Application
Name=WinTools
Comment=Instalar ferramentas estilo Windows (Win+H, Win+Shift+S, Win+Shift+T, Win+V)
Exec=wintools
Icon=wintools
Terminal=false
Categories=System;Settings;
EOF
chmod 0644 %{buildroot}%{_datadir}/applications/wintools.desktop

%files
%{_bindir}/wintools
/usr/lib/wintools/
%{_datadir}/applications/wintools.desktop
%{_datadir}/icons/hicolor/256x256/apps/wintools.png
%{_docdir}/wintools/screenshots/
%doc README.md
%license LICENSE

%changelog
* Tue Dec 22 2026 TyagoAlves <wintools@users.noreply.github.com> - 2.0.0-1
- Ditado Win+H migrado para faster-whisper offline com janela flutuante estilo Windows 11
- Barra de captura Win+Shift+S estilo Windows 11 e extrator OCR interativo Win+Shift+T
- Historico Win+V nativo em GTK3 + Cairo (substitui CopyQ)

* Sun Dec 20 2026 TyagoAlves <wintools@users.noreply.github.com> - 1.0.0-1
- Initial release
