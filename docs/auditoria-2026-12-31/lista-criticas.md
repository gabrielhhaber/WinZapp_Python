# Achados de gravidade crítica: 4

Cada linha leva ao arquivo com o achado completo.

## Bugs: 4

### client/core: 1

- [P050-01](achados/P050.md) Item reservado de segurança (provável) `client/core/utils.py`

### client/main_window: 1

- [P079-01](achados/P079.md) Limpar conversa mantendo as favoritas apaga do banco as favoritas que não estavam carregadas (confirmado) `client/main_window/chat_actions.py:630-672`, `client/core/server_event_journal.py:51-52`, `client/core/database.py:1649-1681`, `client/core/remote_chat_clear.py:102-116`

### client/ui/dialogs: 1

- [P135-01](achados/P135.md) Clicar em Continuar apaga o histórico na hora se o número digitado não bater, antes de qualquer pareamento (confirmado) `client/ui/dialogs/connect.py:1466-1467`, `client/ui/dialogs/connect.py:1328-1347`, `client/main_window/chats_store.py:208`, `client/main_window/account_link.py:244`

### installer: 1

- [P155-01](achados/P155.md) Desinstalar apaga a pasta escolhida inteira, com tudo o que a pessoa guardava nela (confirmado) `installer/uninstaller.c:406-415`, `installer/uninstaller.c:453-459`, `installer/installer.c:679-684`, `installer/installer.c:691-706`, `installer/installer.c:501-503`

## Desempenho: 0
