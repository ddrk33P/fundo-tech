# Fundo Tech

Aplicativo para personalizar a área de trabalho do GNOME com fotos e vídeos. Salva a escolha para as próximas sessões e prepara uma versão leve do vídeo conforme o desempenho disponível.

## Recursos

- Escolha uma foto ou um vídeo pela interface.
- Ajuste automático de resolução e taxa de quadros para reprodução leve.
- Opção de pausar o vídeo quando uma janela está aberta.
- Restauração do fundo normal sem apagar a mídia original.
- Pausa em bloqueio de tela ou fechamento da tampa, quando os eventos do sistema estão disponíveis.

## Requisitos

Linux com GNOME Shell 48, Python 3, GTK 3, PyGObject, FFmpeg, systemd de usuário e bibliotecas X11 para o modo alternativo. Em Debian ou Ubuntu, os pacotes incluem `python3-gi`, `python3-cairo`, `gir1.2-gtk-3.0`, `ffmpeg` e `libx11-6`.

## Instalação

Na pasta do projeto, execute `bash install.sh`. Encerre e entre novamente na sessão do GNOME para carregar a extensão. Abra **Fundo Tech** no menu, escolha a mídia e aplique.

A extensão foi preparada para GNOME 48. Em outros ambientes, a reprodução animada pode não funcionar. O modo alternativo usa XWayland e pode ter limitações para detectar janelas.

## Arquivos

As preferências ficam em `~/.config/fundo-tech/` e as cópias da mídia em `~/.local/share/fundo-tech/media/`. O aplicativo preserva o arquivo original.
