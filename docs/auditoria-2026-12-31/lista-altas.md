# Achados de gravidade alta: 67

Cada linha leva ao arquivo com o achado completo.

## Bugs: 61

### .serena: 5

- [P005-01](achados/P005.md) Uma única leitura negada de accounts.json bloqueia todas as contas para sempre (confirmado) `client/accounts.py:84-104`, `client/accounts.py:152-183`, `client/account_bootstrap.py:45-46`, `client/main.py:2039-2045`
- [P005-02](achados/P005.md) Se só restarem contas em exclusão, o WinZapp não abre mais (confirmado) `client/account_bootstrap.py:88-98`, `client/core/neonize_session_data.py:53-79`, `client/main.py:2024-2045`, `client/account_removal.py:195-207`
- [P005-03](achados/P005.md) No Neonize, excluir outra conta pelo gerenciador deixa a sessão viva, conectada e guardando mensagens (confirmado) `client/account_ui.py:627-632`, `client/account_ui.py:658-667`, `client/account_removal.py:173-203`, `client/main_window/neonize_bridge.py:220-227`, `neonize_bridge/server.py:2467-2510`
- [P005-04](achados/P005.md) Excluir uma conta que está aberta em outro processo apaga os arquivos dela com o programa rodando (confirmado) `client/account_ui.py:110-117`, `client/account_ui.py:608-632`, `client/account_removal.py:157-207`, `client/node_coord.py:136-141`
- [P005-06](achados/P005.md) Uma falha no segundo renomeio da migração faz a conta abrir vazia e o histórico parecer perdido (confirmado) `client/account_migration.py:226-240`, `client/account_migration.py:264-286`

### client: 1

- [P008-01](achados/P008.md) Link do WhatsApp que abre o WinZapp fechado é perdido: o código que o abriria só roda depois do laço da janela (confirmado) `client/main.py:2168-2174`, `client/main.py:1288`, `client/main.py:1697`, `client/main_window/group_invitation_links.py:44`

### client/api_patches: 4

- [P015-01](achados/P015.md) Uma falha ao ler a lista de bloqueados pode derrubar o processo Node inteiro (provável) `client/api_patches/src/controller/deviceController.ts:931-946`, `client/main_window/contacts.py:471`, `client/main_window/sync.py:1907`
- [P017-18](achados/P017.md) Item reservado de segurança (confirmado) `client/api_patches/src/controller/messageController.ts`
- [P019-01](achados/P019.md) Item reservado de segurança (confirmado) `client/api_patches/src/middleware/errorHandler.ts`
- [P020-01](achados/P020.md) No servidor Linux remoto, a ponte silencia no navegador o mesmo som que o PulseAudio deveria capturar (provável) `client/api_patches/src/util/callMediaBridge.ts:524-527`, `client/api_patches/src/util/callMediaBridge.ts:546-547`, `client/api_patches/src/util/callMediaBridge.ts:1878-1897`, `client/api_patches/src/

### client/core: 4

- [P035-34](achados/P035.md) Item reservado de segurança (confirmado) `client/core/external_open.py`
- [P040-01](achados/P040.md) Resposta escrita na notificação não vira mensagem na conversa, e a falha de envio é silenciosa (confirmado) `client/core/notification_manager.py:1893-1905`, `client/core/message_queue.py:48-51`, `client/core/websocket_client.py:1626-1636`, `client/main_window/sending.py:1438-1465`, `client/main_window/sendi
- [P050-02](achados/P050.md) O texto das mensagens interativas de empresas é apagado antes de ser guardado (confirmado) `client/core/utils.py:1884-1891`, `client/core/utils.py:1923-1925`, `client/core/websocket_client.py:3308`, `client/core/business_message_content.py:42-47`, `client/main_window/message_events.py:1189`
- [P053-01](achados/P053.md) Desvincular pelo celular pode abrir dois avisos, e o segundo a ser fechado apaga o pareamento que a pessoa acabou de refazer (provável) `client/core/websocket_client.py:728-824`, `client/main_window/account_link.py:981-1055`, `client/main_window/connection.py:2242-2311`, `client/connection_state.py:83`

### client/data: 2

- [P074-01](achados/P074.md) Item reservado de segurança (confirmado) `client/data/settings_default.json`
- [P074-04](achados/P074.md) Se a limpeza do banco falha na troca de número, a sincronização completa da conta nova começa mesmo assim por cima dos dados da antiga (confirmado) `client/main_window/account_link.py:434-469`, `client/main_window/account_link.py:582-609`, `client/main_window/account_link.py:904-923`, `client/main_window/chats_store.py:419-428`, `client/core/data

### client/main_window: 36

- [P076-01](achados/P076.md) Uma conversa que nunca consegue enviar o pedido ao celular ocupa para sempre a única vaga por passada (provável) `client/main_window/backfill.py:1165-1245`, `client/main_window/backfill.py:1540-1547`, `client/core/sync_lifecycle.py:57-65`, `client/api_patches/src/controller/deviceController.ts:3216-3223`
- [P078-01](achados/P078.md) A câmera do usuário liga e transmite sozinha quando a ligação é adotada por um evento da página (provável) `client/main_window/calls.py:2405-2413`, `client/main_window/calls.py:841-958`, `client/main_window/calls.py:1149-1160`, `client/main_window/calls.py:2217-2241`
- [P079-30](achados/P079.md) Ao adotar uma chamada de vídeo atendida fora do WinZapp, a câmera liga e transmite sem o usuário pedir (provável) `client/main_window/calls.py:2219-2241`, `client/main_window/calls.py:2306-2314`, `client/main_window/calls.py:2405-2413`, `client/main_window/calls.py:841-858`, `client/main_window/calls.py:1993-1997
- [P082-01](achados/P082.md) Item reservado de segurança (confirmado) `client/main_window/chat_lock.py`
- [P082-02](achados/P082.md) Item reservado de segurança (confirmado) `client/main_window/chat_lock.py`
- [P083-01](achados/P083.md) A fusão de @lid ignora a proteção de identidade e pode juntar a conversa de outra pessoa com a do próprio usuário (confirmado) `client/main_window/chats_store.py:1791-1849`, `client/core/jid_alias_guard.py:24-44`
- [P083-02](achados/P083.md) Trocar de conta não apaga os cortes de "limpar conversa" nem outros ajustes por contato que ficam em settings.json (confirmado) `client/main_window/chats_store.py:208-219`, `client/main_window/chats_store.py:306-417`, `client/main_window/chat_actions.py:644`, `client/main_window/chat_actions.py:896-905`, `client/core/settings_
- [P084-01](achados/P084.md) Nome de usuário do Windows com ü, É, ł, ś e outras letras faz a consulta dos processos do Chrome falhar, e o fechamento para antes de encerrar o Node (provável) `client/main_window/connection.py:375-402`, `client/main_window/connection.py:525-534`, `client/main_window/wpp_server.py:1639-1690`, `client/main_window/updates.py:264-272`, `client/main_window/sessi
- [P084-02](achados/P084.md) A detecção de sessão "zumbi" depois da suspensão quase nunca roda, porque a marca de conectado fica verdadeira (confirmado) `client/main_window/connection.py:78-89`, `client/main_window/connection.py:134-153`, `client/main_window/connection.py:207-208`, `client/main_window/connection.py:1814-1824`, `client/connection_state
- [P085-01](achados/P085.md) Sessão aceita pelo celular mas ainda sem a marca `paired` tem o banco apagado na primeira leitura de QR ou de 401 (provável) `client/main_window/connection.py:1914-1919`, `client/main_window/connection.py:2243`, `client/main_window/connection.py:2307-2317`, `client/ui/dialogs/connect.py:113-121`, `client/ui/dialogs/connect.
- [P085-03](achados/P085.md) A consulta periódica troca `self.chats` inteiro por uma cópia antiga e perde o que mudou durante a busca (confirmado) `client/main_window/contacts.py:475-481`, `client/main_window/chats_store.py:1030-1055`, `client/main_window/message_events.py:943-968`, `client/main_window/identity.py:147-150`, `client/main_window/c
- [P086-01](achados/P086.md) Uma única mensagem recebida ao vivo faz a sincronização incremental não perceber um buraco no histórico (confirmado) `client/main_window/conversation_sync.py:453-499`, `client/main_window/conversation_sync.py:633-639`, `client/core/incremental_sync.py:222-227`, `client/main_window/message_rules.py:693`
- [P086-02](achados/P086.md) O marcador de buraco no histórico é apagado na busca seguinte, com o buraco ainda aberto (confirmado) `client/main_window/conversation_sync.py:626-678`, `client/main_window/backfill.py:481-530`, `client/main_window/backfill.py:1187-1190`, `client/core/gap_phone_repair.py:1-40`
- [P087-01](achados/P087.md) Item reservado de segurança (confirmado) `client/main_window/group_invitation_links.py`
- [P087-03](achados/P087.md) Com duas pessoas digitando em um grupo, o anúncio se repete e muda a cada poucos segundos (confirmado) `client/main_window/group_activity.py:85-122`, `client/main_window/chat_events.py:565-585`, `client/main_window/chat_events.py:645-659`, `client/core/activity_session.py:3-16`
- [P089-01](achados/P089.md) Uma pessoa que o WhatsApp não sabe nomear deixa a conversa aberta redesenhando para sempre, uma vez por segundo (confirmado) `client/main_window/identity.py:1711-1723`, `client/main_window/identity.py:1488-1510`, `client/main_window/identity.py:1073-1078`, `client/ui/conversation_panel/message_rendering.py:1482-1487`, `clie
- [P089-03](achados/P089.md) A varredura das mensagens antigas pode trocar o número da própria conta pelo número de outra pessoa (provável) `client/main_window/identity.py:638-647`, `client/main_window/identity.py:1262-1267`, `client/main_window/identity.py:1096-1103`
- [P089-29](achados/P089.md) Mensagem recebida pode ligar o @lid de quem escreve ao número de outra pessoa (não confirmado) `client/main_window/identity.py:371-383`, `client/main_window/message_events.py:792-805`
- [P090-01](achados/P090.md) Limite de tamanho do download automático não vale para vídeo, foto nem áudio, só para documento (confirmado) `client/main_window/media.py:320-342`, `client/core/media_tab_order.py:15-20`, `client/core/websocket_client.py:3136-3192`, `client/core/websocket_client.py:3224`
- [P092-01](achados/P092.md) Mensagem mandada pelo celular toma o lugar da mensagem que o WinZapp ainda está enviando (confirmado) `client/main_window/message_events.py:1041-1120`, `client/core/unsent_rows.py:40-81`, `client/core/send_refusal.py:98-117`, `client/main_window/sending.py:1370-1381`
- [P095-02](achados/P095.md) Resposta ou menção com link ignora a prévia escolhida no WPPConnect e volta à busca que travava o envio (provável) `client/main_window/sending.py:543-563`, `client/main_window/sending.py:587-594`, `client/main_window/sending.py:481-498`, `client/api_patches/src/controller/messageController.ts:1616-1644`, `client/a
- [P095-08](achados/P095.md) Falha definitiva de texto, voz, contato ou enquete não é falada, e o motivo é jogado fora (confirmado) `client/main_window/sending.py:1438-1468`, `client/main_window/sending.py:762-770`, `client/main_window/sending.py:914-919`, `client/core/message_queue.py:553-569`, `client/ui/conversation_panel/text_
- [P097-01](achados/P097.md) Falha ao gravar as configurações logo no início impede o WinZapp de abrir (confirmado) `client/main_window/settings.py:1095-1112`, `client/main_window/settings.py:547-562`, `client/main_window/settings.py:1025-1026`, `client/main.py:490`, `client/main.py:540`, `client/main.py:557`
- [P097-02](achados/P097.md) Qualquer falha ao ler `settings.json`, mesmo passageira, apaga as configurações e o pareamento (confirmado) `client/main_window/settings.py:516-532`, `client/core/settings_file.py:70-78`, `client/main_window/session_tokens.py:88-128`
- [P097-05](achados/P097.md) Trocar do servidor personalizado para o WPPConnect mantém o endereço do servidor antigo (confirmado) `client/main_window/settings.py:138-151`, `client/main_window/settings.py:124-130`, `client/core/connection_engine.py:97-106`, `client/ui/dialogs/settings_dialog.py:3610-3634`, `client/main.py:630-638
- [P099-01](achados/P099.md) Enquanto as mídias baixam, o programa inteiro age como se a primeira sincronização não tivesse acabado (confirmado) `client/main_window/sync.py:804-858`, `client/main_window/sync.py:2155-2278`, `client/main_window/contacts.py:451-453`, `client/main_window/chat_events.py:794-801`, `client/main_window/window_chrome.p
- [P099-02](achados/P099.md) F5 com o modo offline manual ligado apaga todas as conversas e não baixa nada (confirmado) `client/main_window/sync.py:154-177`, `client/main_window/sync.py:374-413`, `client/main_window/sync.py:1097-1109`, `client/main_window/sync.py:1311-1314`, `client/main_window/window_chrome.py:1491-15
- [P100-23](achados/P100.md) Uma falha na atualização da WPPConnect deixa o servidor parado até a pessoa fechar a caixa de erro (confirmado) `client/main_window/updates.py:336-372`, `client/main_window/updates.py:397-417`, `client/ui/dialogs/error_details.py:37-44`, `client/core/wpp_connection_recovery.py:17`, `client/core/sync_lifecycle.p
- [P101-01](achados/P101.md) Uma tecla de mensagens do buffer virtual descarta sem aviso a gravação em andamento quando outra conversa foi escolhida (confirmado) `client/main_window/virtual_buffer_chats.py:98-110`, `client/main_window/virtual_buffer_chats.py:134-137`, `client/main_window/virtual_buffer.py:105-107`, `client/main_window/virtual_buffer.py:235-238
- [P102-01](achados/P102.md) Depois da primeira troca pelo menu Contas, escolher de novo a mesma conta no menu não faz nada (provável) `client/main_window/window_chrome.py:206-211`, `client/main_window/window_chrome.py:501-512`, `client/main_window/window_chrome.py:675-699`, `client/account_ui.py:362-368`
- [P102-02](achados/P102.md) AltGr com número troca de conta em vez de escrever "@", "#" ou "|" em teclados de espanhol, português de Portugal e outros (confirmado) `client/main_window/window_chrome.py:323-356`, `client/main_window/window_chrome.py:219-222`, `client/core/shortcut_catalog.py:440-448`, `client/account_ui.py:26-35`
- [P102-06](achados/P102.md) Desconectar a conta não esvazia a fila de envio, e as mensagens antigas saem pela conta que for pareada depois (confirmado) `client/main_window/window_chrome.py:1206-1222`, `client/main_window/window_chrome.py:1224-1301`, `client/main_window/chats_store.py:208-520`, `client/core/message_queue.py:349-440`, `client/core/webs
- [P104-01](achados/P104.md) Uma porta automática ocupada por outro programa é adotada como se fosse o servidor desta conta, e na saída esse programa pode ser encerrado (confirmado) `client/main_window/wpp_server.py:1812-1823`, `client/main_window/wpp_server.py:1846-1850`, `client/main_window/wpp_server.py:1050-1056`, `client/main_window/wpp_server.py:1121-1131`, `client/main_win
- [P104-02](achados/P104.md) No Mac e no Linux, depois de uma atualização do WPPConnect a volta à versão anterior falha e a saída não encerra mais o servidor (confirmado) `macos/winzapp_mac/server_mac.py:95-119`, `linux/winzapp_linux/server_linux.py:170-187`, `client/main_window/wpp_update_validation.py:94-114`, `client/main_window/updates.py:258-268`
- [P104-04](achados/P104.md) Aceitar a atualização oferecida na abertura apaga a pasta da API enquanto outra conta usa o servidor dela, e sem cópia para voltar atrás (confirmado) `client/main_window/wpp_server.py:780-853`, `client/main_window/updates.py:204-222`, `client/ui/dialogs/api_setup.py:1146-1168`, `client/ui/dialogs/api_setup.py:168`
- [P104-05](achados/P104.md) Com servidor próprio compartilhado, sair do WinZapp fecha a sessão de outra pessoa que só estava recarregando (confirmado) `client/main_window/wpp_server.py:1719-1748`, `client/api_patches/src/controller/sessionController.ts:492-512`, `client/api_patches/src/controller/sessionController.ts:256-288`

### client/ui/conversation_panel: 9

- [P113-01](achados/P113.md) Conversa aberta por trás do seletor de arquivos faz o anexo ser preparado para a pessoa errada (provável) `client/ui/conversation_panel/attachments.py:72-133`, `client/ui/conversation_panel/attachments.py:140-144`, `client/ui/conversation_panel/attachments.py:333-352`
- [P113-02](achados/P113.md) Apagar um anexo enquanto o arquivo ainda está sendo copiado para o cache não impede o envio (confirmado) `client/ui/conversation_panel/attachments.py:534-538`, `client/core/message_queue.py:231-243`, `client/ui/conversation_panel/pending_cancel.py:52-90`
- [P117-01](achados/P117.md) A página antiga que chega do servidor puxa o foco de volta, mesmo que a pessoa já esteja lendo outra mensagem ou escrevendo (confirmado) `client/ui/conversation_panel/history_loading.py:690-701`, `client/ui/conversation_panel/history_loading.py:457-465`, `client/ui/conversation_panel/message_rows.py:66-93`
- [P118-01](achados/P118.md) Depois de uma sincronização, a lista continua presa aos registros antigos: edição, lida e entregue deixam de aparecer na conversa aberta (confirmado) `client/ui/conversation_panel/list_refresh.py:834-890`, `client/ui/conversation_panel/list_refresh.py:979-1093`, `client/ui/conversation_panel/list_refresh.py:1113-1122`, `client/main_window/backfill.
- [P118-02](achados/P118.md) Convites de grupo e de canal nunca ficam na conversa: a linha aparece ao vivo e some, ou não aparece (confirmado) `client/ui/conversation_panel/message_rendering.py:785-830`, `client/ui/conversation_panel/list_refresh.py:1265-1267`, `client/core/group_invites.py:25-26`, `client/core/channel_invites.py:25-27`, `cl
- [P118-03](achados/P118.md) Uma edição em qualquer conversa regrava todas as linhas da conversa aberta, e o leitor de telas pode reler a mensagem em foco (provável) `client/ui/conversation_panel/list_refresh.py:253-280`, `client/main_window/message_events.py:462-468`, `client/ui/conversation_panel/message_list.py:882-890`, `client/main_window/old_sticker_packs.py
- [P122-01](achados/P122.md) “Ir para a mensagem citada” chama um método do banco que não existe e nunca acha uma mensagem fora da lista (confirmado) `client/ui/conversation_panel/message_menu.py:860-867`, `client/core/database_bridge.py:344`, `tests/test_goto_quoted_history.py:13-20`
- [P122-26](achados/P122.md) Item reservado de segurança (confirmado) `client/ui/conversation_panel/message_menu.py`
- [P128-01](achados/P128.md) Microfone ligado depois da primeira gravação não é usado, e tirar o microfone padrão pode impedir gravar até reiniciar (provável) `client/ui/conversation_panel/voice_recording.py:274-276`, `client/ui/conversation_panel/voice_recording.py:400-425`, `client/core/portaudio_session.py:44-47`, `client/status_tab/status_voice.py:103-1

## Desempenho: 6

### .serena: 1

- [P005-05](achados/P005.md) Excluir conta trava a janela durante a remoção de gigabytes e as esperas de trava (confirmado) `client/account_ui.py:627-632`, `client/account_removal.py:142-207`, `client/core/profile_recovery.py:486-531`, `client/coord_locks.py:326-356`

### client/main_window: 5

- [P079-02](achados/P079.md) Arquivar e desarquivar fazem a chamada de rede na thread da janela (confirmado) `client/main_window/chat_actions.py:534-566`, `client/ui/conversation_panel/chat_menu.py:338-342`, `client/ui/conversation_panel/chat_selection.py:168-169`, `client/ui/conversation_panel/archived_pane
- [P081-05](achados/P081.md) Montar a lista faz uma chamada HTTP de até 10 segundos para cada grupo sem nome, em toda reconstrução (confirmado) `client/main_window/chat_list.py:327-340`, `client/main_window/groups.py:164-192`, `client/main_window/groups.py:511-523`
- [P090-02](achados/P090.md) Downloads de mídia ao vivo ocupam as mesmas quatro threads que gravam as mensagens no banco (confirmado) `client/main_window/message_events.py:1316`, `client/main.py:1105-1107`, `client/core/message_insert.py:58`, `client/main_window/media.py:346-388`
- [P102-03](achados/P102.md) Trocar para uma conta que está fechada trava a janela por mais de 3 segundos (confirmado) `client/main_window/window_chrome.py:620-652`, `client/main_window/window_chrome.py:728-730`, `client/account_launcher.py:59-73`, `client/ipc.py:569-585`, `client/ipc.py:658-667`
- [P104-03](achados/P104.md) O download do navegador e o conserto do npm rodam antes da janela, na thread principal, sem diálogo nem fala, por até 30 minutos ou sem limite (confirmado) `client/main_window/wpp_server.py:317-326`, `client/main_window/wpp_server.py:571-580`, `client/main_window/wpp_server.py:349-358`, `client/main.py:840-846`
