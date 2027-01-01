# Achados de gravidade alta: 148

Cada linha leva ao arquivo com o achado completo.

## Bugs: 139

### .serena: 5

- [P005-01](achados/P005.md) Uma única leitura negada de accounts.json bloqueia todas as contas para sempre (confirmado) `client/accounts.py:84-104`, `client/accounts.py:152-183`, `client/account_bootstrap.py:45-46`, `client/main.py:2039-2045`
- [P005-02](achados/P005.md) Se só restarem contas em exclusão, o WinZapp não abre mais (confirmado) `client/account_bootstrap.py:88-98`, `client/core/neonize_session_data.py:53-79`, `client/main.py:2024-2045`, `client/account_removal.py:195-207`
- [P005-03](achados/P005.md) No Neonize, excluir outra conta pelo gerenciador deixa a sessão viva, conectada e guardando mensagens (confirmado) `client/account_ui.py:627-632`, `client/account_ui.py:658-667`, `client/account_removal.py:173-203`, `client/main_window/neonize_bridge.py:220-227`, `neonize_bridge/server.py:2467-2510`
- [P005-04](achados/P005.md) Excluir uma conta que está aberta em outro processo apaga os arquivos dela com o programa rodando (confirmado) `client/account_ui.py:110-117`, `client/account_ui.py:608-632`, `client/account_removal.py:157-207`, `client/node_coord.py:136-141`
- [P005-06](achados/P005.md) Uma falha no segundo renomeio da migração faz a conta abrir vazia e o histórico parecer perdido (confirmado) `client/account_migration.py:226-240`, `client/account_migration.py:264-286`

### client: 2

- [P008-01](achados/P008.md) Link do WhatsApp que abre o WinZapp fechado é perdido: o código que o abriria só roda depois do laço da janela (confirmado) `client/main.py:2168-2174`, `client/main.py:1288`, `client/main.py:1697`, `client/main_window/group_invitation_links.py:44`
- [P012-01](achados/P012.md) O foco da janela de atualização começa em "Sim", embora o código queira proteger com "Não" (provável) `client/updater.py:1547-1573`, `client/updater.py:2185-2191`, `tests/test_update_dialog_default_button.py:35`

### client/api_patches: 11

- [P013-01](achados/P013.md) Mensagem de vídeo gravada pela câmera (`ptv`) é decifrada com a chave de áudio e vira lixo, sem erro (provável) `client/api_patches/decrypt.js:73-90`, `client/api_patches/decrypt.js:161`, `client/api_patches/src/controller/sessionController.ts:725`, `client/core/utils.py:1884-1926`
- [P013-18](achados/P013.md) Item reservado de segurança (confirmado) `client/api_patches/start.js`, `client/api_patches/src/config.ts`, `client/api_patches/src/util/sessionUtil.ts`
- [P014-01](achados/P014.md) Atender ou recusar uma chamada age sobre qualquer outra que esteja tocando (provável) `client/api_patches/src/controller/callController.ts:167-188`, `client/api_patches/src/controller/callController.ts:307-326`, `client/api_patches/src/controller/callController.ts:328-353`, `client/api
- [P015-01](achados/P015.md) Uma falha ao ler a lista de bloqueados pode derrubar o processo Node inteiro (provável) `client/api_patches/src/controller/deviceController.ts:931-946`, `client/main_window/contacts.py:471`, `client/main_window/sync.py:1907`
- [P017-18](achados/P017.md) Item reservado de segurança (confirmado) `client/api_patches/src/controller/messageController.ts`
- [P018-01](achados/P018.md) Mensagens de vídeo redondas (tipo "ptv") são decifradas com a chave de áudio e salvas como ruído, sem erro (confirmado) `client/api_patches/src/controller/sessionController.ts:725`, `client/api_patches/src/controller/sessionController.ts:641`, `client/api_patches/decrypt.js:74-91`
- [P018-02](achados/P018.md) Um segundo close-session durante o primeiro mata o Chrome que ainda estava gravando o perfil (confirmado) `client/api_patches/src/controller/sessionController.ts:258-288`, `client/api_patches/src/util/createSessionUtil.ts:867-901`, `client/main_window/session_lifecycle.py:758-782`
- [P018-03](achados/P018.md) Fechar durante a inicialização mata o Chrome de uma conta pareada sem pedir que ele se feche (provável) `client/api_patches/src/controller/sessionController.ts:268-288`, `client/api_patches/src/util/createSessionUtil.ts:202-248`, `client/api_patches/src/util/createSessionUtil.ts:1000-1052`
- [P019-01](achados/P019.md) Item reservado de segurança (confirmado) `client/api_patches/src/middleware/errorHandler.ts`
- [P020-01](achados/P020.md) No servidor Linux remoto, a ponte silencia no navegador o mesmo som que o PulseAudio deveria capturar (provável) `client/api_patches/src/util/callMediaBridge.ts:524-527`, `client/api_patches/src/util/callMediaBridge.ts:546-547`, `client/api_patches/src/util/callMediaBridge.ts:1878-1897`, `client/api_patches/src/
- [P023-01](achados/P023.md) Uma segunda ligação durante outra nunca é avisada no WPPConnect: a marca `waiting` se perde no cliente (confirmado) `client/api_patches/src/util/createSessionUtil.ts:2010-2026`, `client/core/websocket_client.py:2693-2715`, `client/main_window/call_waiting.py:32-40`, `client/main_window/calls.py:2727-2729`

### client/core: 10

- [P028-01](achados/P028.md) Se o microfone não abre, a ligação usa qualquer outra entrada de som do computador, inclusive a que grava o que está tocando (confirmado) `client/core/call_audio.py:1048-1062`, `client/core/call_audio.py:1165-1229`
- [P035-34](achados/P035.md) Item reservado de segurança (confirmado) `client/core/external_open.py`
- [P040-01](achados/P040.md) Resposta escrita na notificação não vira mensagem na conversa, e a falha de envio é silenciosa (confirmado) `client/core/notification_manager.py:1893-1905`, `client/core/message_queue.py:48-51`, `client/core/websocket_client.py:1626-1636`, `client/main_window/sending.py:1438-1465`, `client/main_window/sendi
- [P046-01](achados/P046.md) O som de seleção nunca é recarregado depois de trocar a saída de áudio, e cada uso dele reinicia todo o áudio (confirmado) `client/ui/conversations.py:273-276`, `client/ui/chat_lock.py:256`, `client/ui/conversation_panel/archived_panel.py:50`, `client/main_window/settings.py:1624-1687`, `client/core/sound_system.py:1302-1
- [P046-02](achados/P046.md) Uma falha no aparelho dos efeitos derruba a saída principal, que estava boa (provável) `client/core/sound_system.py:1279-1322`, `client/core/sound_system.py:774-831`, `client/core/sound_system.py:665-699`
- [P047-01](achados/P047.md) Item reservado de segurança (provável) `client/core/status_seen.py`
- [P048-01](achados/P048.md) A troca do núcleo dá a atualização por concluída quando o WinZapp.exe novo sumiu, e deixa versões misturadas ou nenhum executável (provável) `client/core/update_core_swap.py:125-157`, `client/core/update_core_swap.py:76-82`, `client/updater.py:837-863`
- [P050-02](achados/P050.md) O texto das mensagens interativas de empresas é apagado antes de ser guardado (confirmado) `client/core/utils.py:1884-1891`, `client/core/utils.py:1923-1925`, `client/core/websocket_client.py:3308`, `client/core/business_message_content.py:42-47`, `client/main_window/message_events.py:1189`
- [P051-01](achados/P051.md) Tocar um GIF ou vídeo sem som reinicia a saída de áudio, e quem escolheu um aparelho ouve que ele falhou e perde a escolha (confirmado) `client/core/video_player.py:492-561`, `client/core/video_player.py:305-338`, `client/core/sound_system.py:774-831`, `client/core/sound_system.py:480-494`, `client/core/sound_system.py:737-762`
- [P053-01](achados/P053.md) Desvincular pelo celular pode abrir dois avisos, e o segundo a ser fechado apaga o pareamento que a pessoa acabou de refazer (provável) `client/core/websocket_client.py:728-824`, `client/main_window/account_link.py:981-1055`, `client/main_window/connection.py:2242-2311`, `client/connection_state.py:83`

### client/core/local_history_import: 7

- [P062-01](achados/P062.md) Com WhatsApp e WhatsApp Business no mesmo iPhone, só o Business é lido, sem aviso (confirmado) `client/core/local_history_import/ios_backup_crypto.py:594-609`, `client/core/local_history_import/ios_backup_crypto.py:656-657`, `client/core/local_history_import/ios_backup_crypto.py:677-679`
- [P062-02](achados/P062.md) O WAL de um aplicativo pode ser aplicado ao banco do outro e pôr mensagens no contato errado (confirmado) `client/core/local_history_import/ios_backup_crypto.py:645-665`, `client/core/local_history_import/ios_backup_crypto.py:685-721`, `client/core/local_history_import/ios_backup_crypto.py:726-749`
- [P062-03](achados/P062.md) Um único arquivo de mídia com problema derruba a importação inteira (confirmado) `client/core/local_history_import/importer.py:1269-1282`, `client/core/local_history_import/importer.py:1079-1082`, `client/core/local_history_import/importer.py:1126-1129`, `client/core/local_history
- [P063-01](achados/P063.md) Na pasta extraída do iPhone, a mídia guardada em Message/Media nunca é encontrada (confirmado) `client/core/local_history_import/ios_reader.py:294-301`, `client/core/local_history_import/ios_reader.py:323-332`, `client/core/local_history_import/ios_backup_crypto.py:818-835`
- [P063-02](achados/P063.md) Mensagens do iPhone que têm link são deixadas de fora sem aviso (provável) `client/core/local_history_import/ios_reader.py:53-62`, `client/core/local_history_import/ios_reader.py:482`, `client/core/local_history_import/ios_reader.py:501`, `client/core/local_history_import/io
- [P063-03](achados/P063.md) Importar uma conversa exportada duplica todas as mensagens que o WinZapp já tem (confirmado) `client/core/local_history_import/txt_export_reader.py:274-276`, `client/core/local_history_import/jid_normalize.py:205-223`, `client/core/local_history_import/importer.py:1031-1063`
- [P063-04](achados/P063.md) A conversa exportada do Android entra com as mensagens do mesmo minuto embaralhadas (confirmado) `client/core/local_history_import/txt_export_reader.py:244`, `client/core/local_history_import/txt_export_reader.py:252-276`, `client/core/database.py:797`, `client/core/database.py:817`, `client/ui/c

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

### client/sounds: 1

- [P105-01](achados/P105.md) Vídeo de status não é convertido para o formato do WhatsApp, embora o vídeo de conversa seja (provável) `client/status_tab/status_composer.py:419-469`, `client/core/video_transcode.py:101-168`, `client/main_window/sending.py:1534-1552`, `neonize_bridge/video_message.py:15-34`

### client/status_tab: 4

- [P106-01](achados/P106.md) A aba Status nunca se atualiza sozinha, porque o painel é procurado no lugar errado (confirmado) `client/main_window/chats_store.py:161-169`, `client/main_window/chats_store.py:199-202`, `client/main_window/status_transcription.py:37-39`, `client/main.py:1451-1463`, `client/status_tab/status_tran
- [P106-02](achados/P106.md) O fim de um envio fecha o compositor que estiver aberto e deixa uma gravação correndo escondida (confirmado) `client/status_tab/status_voice.py:408-420`, `client/status_tab/status_voice.py:556-557`, `client/status_tab/status_composer.py:139-154`, `client/status_tab/status_composer.py:158-167`, `client/status
- [P106-03](achados/P106.md) Quando o envio de um status de voz falha, a gravação é perdida (confirmado) `client/status_tab/status_voice.py:430-454`, `client/status_tab/status_voice.py:484-500`, `client/status_tab/status_voice.py:501-567`, `client/status_tab/unsent_status.py:1-14`
- [P106-04](achados/P106.md) Item reservado de segurança (provável) `client/status_tab/status_rules.py`

### client/ui: 3

- [P108-01](achados/P108.md) No macOS e no Linux, marcar com Espaço muda só o desenho em várias listas: a escolha não é guardada (confirmado) `client/ui/listbox_list_ctrl.py:441-447`, `client/core/checklist_control.py:110-129`, `client/ui/dialogs/checked_order_list.py:51-82`, `client/ui/dialogs/schedule_chats_dialog.py:90-118`, `client/ui/d
- [P109-01](achados/P109.md) Passar de um status para outro no visualizador não diz qual status está na tela (provável) `client/ui/media_viewer.py:415-453`, `client/ui/media_viewer.py:534-565`, `client/status_tab/status_viewer.py:138-146`, `client/status_tab/status_viewer.py:220-333`
- [P111-01](achados/P111.md) "Inserir na mensagem" escreve o texto na conversa que estiver aberta, não na conversa do áudio (confirmado) `client/ui/transcription_flow.py:1147-1148`, `client/ui/transcription_flow.py:1288-1307`, `client/ui/transcription_flow.py:616-626`, `client/main_window/chat_list.py:95-180`, `client/core/notification

### client/ui/conversation_panel: 25

- [P112-04](achados/P112.md) Letras maiúsculas feitas com AltGr+Shift disparam as ações em massa em vez de serem escritas (provável) `client/ui/conversation_panel/accelerators.py:109-113`, `client/ui/conversation_panel/accelerators.py:312-314`, `client/ui/conversation_panel/accelerators.py:365`, `client/ui/conversation_panel/accele
- [P113-01](achados/P113.md) Conversa aberta por trás do seletor de arquivos faz o anexo ser preparado para a pessoa errada (provável) `client/ui/conversation_panel/attachments.py:72-133`, `client/ui/conversation_panel/attachments.py:140-144`, `client/ui/conversation_panel/attachments.py:333-352`
- [P113-02](achados/P113.md) Apagar um anexo enquanto o arquivo ainda está sendo copiado para o cache não impede o envio (confirmado) `client/ui/conversation_panel/attachments.py:534-538`, `client/core/message_queue.py:231-243`, `client/ui/conversation_panel/pending_cancel.py:52-90`
- [P115-01](achados/P115.md) Cartão de contato com número sem código do país abre conversa com outra pessoa, com o nome do contato (confirmado) `client/ui/conversation_panel/contact_messages.py:43-55`, `client/ui/conversation_panel/contact_messages.py:180-203`, `client/ui/conversation_panel/message_list.py:188-196`, `client/ui/conversation_pa
- [P115-05](achados/P115.md) Item reservado de segurança (confirmado) `contact_messages.py`
- [P117-01](achados/P117.md) A página antiga que chega do servidor puxa o foco de volta, mesmo que a pessoa já esteja lendo outra mensagem ou escrevendo (confirmado) `client/ui/conversation_panel/history_loading.py:690-701`, `client/ui/conversation_panel/history_loading.py:457-465`, `client/ui/conversation_panel/message_rows.py:66-93`
- [P118-01](achados/P118.md) Depois de uma sincronização, a lista continua presa aos registros antigos: edição, lida e entregue deixam de aparecer na conversa aberta (confirmado) `client/ui/conversation_panel/list_refresh.py:834-890`, `client/ui/conversation_panel/list_refresh.py:979-1093`, `client/ui/conversation_panel/list_refresh.py:1113-1122`, `client/main_window/backfill.
- [P118-02](achados/P118.md) Convites de grupo e de canal nunca ficam na conversa: a linha aparece ao vivo e some, ou não aparece (confirmado) `client/ui/conversation_panel/message_rendering.py:785-830`, `client/ui/conversation_panel/list_refresh.py:1265-1267`, `client/core/group_invites.py:25-26`, `client/core/channel_invites.py:25-27`, `cl
- [P118-03](achados/P118.md) Uma edição em qualquer conversa regrava todas as linhas da conversa aberta, e o leitor de telas pode reler a mensagem em foco (provável) `client/ui/conversation_panel/list_refresh.py:253-280`, `client/main_window/message_events.py:462-468`, `client/ui/conversation_panel/message_list.py:882-890`, `client/main_window/old_sticker_packs.py
- [P119-01](achados/P119.md) Depois de inserir uma menção em texto com emoji ou quebra de linha, o cursor fica no lugar errado e o que se digita entra no meio do nome (confirmado) `client/ui/conversation_panel/mentions.py:261-264`, `client/ui/conversation_panel/mentions.py:398-404`, `client/core/emoticons.py:125-165`, `client/ui/dialogs/quick_composer.py:205-221`
- [P119-02](achados/P119.md) Legenda com ponto vira a extensão do arquivo: a foto não abre, é salva com extensão errada ou o visualizador falha (confirmado) `client/ui/conversation_panel/media_files.py:629-645`, `client/ui/conversation_panel/media_files.py:702-717`, `client/ui/conversation_panel/media_files.py:217-220`, `client/ui/conversation_panel/media
- [P119-04](achados/P119.md) Apagar à mão uma menção escolhida não a retira: a pessoa, ou o grupo inteiro, é notificada mesmo assim (confirmado) `client/ui/conversation_panel/mentions.py:358-386`, `client/ui/conversation_panel/mentions.py:388-408`, `client/ui/conversation_panel/text_sending.py:289-296`, `client/ui/conversation_panel/text_sendi
- [P119-05](achados/P119.md) Escolher Todos antes de os participantes carregarem envia "@todos" sem mencionar ninguém, sem aviso (confirmado) `client/ui/conversation_panel/mentions.py:328-349`, `client/ui/conversation_panel/mentions.py:374-408`, `client/core/mention_suggestions.py:33-60`, `client/core/remote_group_events.py:42-47`
- [P119-10](achados/P119.md) Duração descoberta ao tocar um vídeo pode gravar a mensagem em outra conversa (confirmado) `client/ui/conversation_panel/media_files.py:478-496`, `client/ui/conversation_panel/media_files.py:547-551`, `client/ui/conversation_panel/message_actions.py:64-90`, `client/core/database.py:1187-121
- [P119-41](achados/P119.md) Item reservado de segurança (confirmado) `client/ui/conversation_panel/media_files.py`
- [P120-01](achados/P120.md) Editar uma mensagem com link coloca o título e a descrição da prévia dentro do texto, e salvar manda isso para o contato (confirmado) `client/ui/conversation_panel/message_actions.py:359-363`, `client/ui/conversation_panel/message_actions.py:389`, `client/ui/conversation_panel/message_rendering.py:480-496`, `client/core/utils.py:984
- [P121-01](achados/P121.md) Chegar à primeira linha por um salto deixa o foco numa mensagem e a seleção em outra, e o próximo comando age na mensagem errada (confirmado) `client/ui/conversation_panel/message_list.py:1081-1085`, `client/ui/conversation_panel/message_list.py:994-997`, `client/ui/conversation_panel/message_list.py:1170-1172`, `client/ui/conversation_pane
- [P121-02](achados/P121.md) Shift+Seta para cima até a primeira linha marca uma mensagem antiga que a pessoa não ouviu, no lugar da mensagem em foco (confirmado) `client/ui/conversation_panel/message_list.py:896-910`, `client/ui/conversation_panel/message_list.py:1024-1028`, `client/ui/conversation_panel/message_list.py:591-600`
- [P121-03](achados/P121.md) No modo caixa de lista, os saltos feitos pelo WinZapp não atualizam links, botões, reações, leitura nem histórico (confirmado) `client/ui/conversation_panel/message_list.py:900-902`, `client/ui/conversation_panel/message_list.py:995-997`, `client/ui/conversation_panel/message_list.py:1083-1091`, `client/ui/conversation_panel/
- [P122-01](achados/P122.md) “Ir para a mensagem citada” chama um método do banco que não existe e nunca acha uma mensagem fora da lista (confirmado) `client/ui/conversation_panel/message_menu.py:860-867`, `client/core/database_bridge.py:344`, `tests/test_goto_quoted_history.py:13-20`
- [P122-26](achados/P122.md) Item reservado de segurança (confirmado) `client/ui/conversation_panel/message_menu.py`
- [P123-01](achados/P123.md) Mensagem apagada volta para a lista quando a pessoa passa de novo pelos resultados da pesquisa (confirmado) `client/ui/conversation_panel/message_search.py:213-232`, `client/ui/conversation_panel/message_search.py:264-289`, `client/ui/conversation_panel/pinned_messages.py:356-376`, `client/ui/conversation_p
- [P123-02](achados/P123.md) Enter logo depois de digitar diz "Nenhum resultado" enquanto o histórico ainda está sendo lido (confirmado) `client/ui/conversation_panel/message_search.py:156-159`, `client/ui/conversation_panel/message_search.py:197-211`, `client/ui/conversation_panel/message_search.py:246-262`
- [P128-01](achados/P128.md) Microfone ligado depois da primeira gravação não é usado, e tirar o microfone padrão pode impedir gravar até reiniciar (provável) `client/ui/conversation_panel/voice_recording.py:274-276`, `client/ui/conversation_panel/voice_recording.py:400-425`, `client/core/portaudio_session.py:40-43`, `client/status_tab/status_voice.py:103-1
- [P129-01](achados/P129.md) Falha ao gravar o WAV temporário deixa a mensagem de voz "enviando" para sempre, sem aviso (confirmado) `client/ui/conversation_panel/voice_recording.py:2567-2591`, `client/ui/conversation_panel/voice_recording.py:2712-2719`, `client/core/ordered_dispatch.py:62-66`

### client/ui/dialogs: 9

- [P130-01](achados/P130.md) Pesquisar depressa e apertar Enter pode pôr no grupo o primeiro contato da lista, e não o pesquisado (confirmado) `client/ui/dialogs/add_member_dialog.py:79-81`, `client/ui/dialogs/add_member_dialog.py:118-120`, `client/ui/dialogs/add_member_dialog.py:221-231`, `client/ui/dialogs/contact_list_picker.py:136-137`, 
- [P135-02](achados/P135.md) O próprio número escrito em outro formato é lido como número diferente e provoca a limpeza (confirmado) `client/ui/dialogs/connect.py:1343-1347`, `client/main_window/identity_rules.py:64`, `client/main_window/contacts.py:580`
- [P135-03](achados/P135.md) Continuar com o campo do número vazio começa um pareamento para o código do país e pode apagar o histórico (confirmado) `client/ui/dialogs/connect.py:1400-1404`, `client/ui/dialogs/connect.py:602-605`, `client/ui/dialogs/connect.py:1466-1467`
- [P135-05](achados/P135.md) Trocar para o QR durante o pedido do código não cancela o pedido, que depois apaga o token da sessão nova (confirmado) `client/ui/dialogs/connect.py:903-962`, `client/ui/dialogs/connect.py:840-901`, `client/ui/dialogs/connect.py:1552-1583`, `client/ui/dialogs/connect.py:1617-1656`
- [P137-01](achados/P137.md) Aba Mídia de uma conversa que não está aberta responde, reage e favorita na conversa que está aberta (confirmado) `client/ui/dialogs/conversation_data_dialog.py:1802-1814`, `client/ui/dialogs/conversation_data_dialog.py:1851-1862`, `client/ui/conversation_panel/message_menu.py:801-814`, `client/ui/conversation_pa
- [P137-02](achados/P137.md) Ao abrir os dados de um contato, o foco é levado para a Visão geral mesmo se a pessoa já está em outra aba (confirmado) `client/ui/dialogs/conversation_data_dialog.py:989-990`, `client/ui/dialogs/conversation_data_dialog.py:217-220`, `client/ui/dialogs/conversation_data_dialog.py:1962`, `client/ui/dialogs/conversation_
- [P142-35](achados/P142.md) Item reservado de segurança (confirmado) `client/ui/dialogs/new_conversation.py`
- [P143-01](achados/P143.md) O número extra digitado em Novo grupo sai sem código do país e pode pôr um desconhecido de outro país no grupo (confirmado) `client/ui/dialogs/new_group.py:225-229`, `client/main_window/groups.py:674-681`, `client/ui/dialogs/add_member_dialog.py:30-62`, `client/core/number_lookup.py:60-91`
- [P150-01](achados/P150.md) "Apagar transcrições salvas deste modelo" não apaga nada com o componente em Automático, que é o padrão (confirmado) `client/ui/dialogs/transcription_cache.py:157-173`, `client/core/transcription/stored.py:469-475`, `client/core/database.py:1474-1492`, `client/core/utils.py:1475`

### installer: 5

- [P155-03](achados/P155.md) O desinstalador apaga a instalação que está no registro, e não aquela em que ele próprio está (confirmado) `installer/uninstaller.c:160-181`, `installer/uninstaller.c:453-459`, `installer/installer.c:470-512`
- [P155-04](achados/P155.md) Desinstalar apaga contas, mensagens e mídia sem dizer isso e sem oferecer guardar (confirmado) `installer/uninstaller.c:31-138`, `installer/uninstaller.c:462-476`, `installer/uninstaller.c:406-415`, `installer/uninstaller.rc:13`
- [P155-05](achados/P155.md) Instalado em Arquivos de Programas, o WinZapp não consegue abrir (provável) `installer/installer.c:541-610`, `installer/installer.c:689-712`, `client/app_paths.py:122-134`, `client/main.py:1998-2004`
- [P155-06](achados/P155.md) Com senha de outro administrador, tudo é instalado no perfil errado e a pessoa não consegue abrir (confirmado) `installer/installer.manifest:6`, `installer/installer.c:657-662`, `installer/installer.c:584-596`, `installer/uninstaller.c:263-273`, `installer/uninstaller.c:278-307`
- [P155-09](achados/P155.md) Instalar por cima com o WinZapp, o Node ou a ponte abertos falha no meio, sem dizer o que fechar (confirmado) `installer/installer.c:541-576`, `installer/zipextract.c:842-881`

### linux: 3

- [P156-01](achados/P156.md) O programa empacotado procura textos, sons e novidades em uma pasta onde eles não estão (confirmado) `linux/build_app.py:181-227`, `linux/winzapp_linux/paths_linux.py:332-339`, `client/app_paths.py:65-91`, `client/core/translation_catalog.py:53-55`, `client/main.py:521`
- [P156-02](achados/P156.md) O ffmpeg que já vem na instalação do servidor é jogado fora, e sem ffmpeg no sistema não há mensagem de voz (confirmado) `linux/runtime_prune.py:21`, `linux/runtime_prune.py:170-180`, `linux/winzapp_linux/sound_linux.py:79-92`, `client/main_window/sending.py:778-829`
- [P156-10](achados/P156.md) Abrir outra conta depois de trocar o pacote derruba o servidor da conta que está aberta (confirmado) `linux/winzapp_linux/paths_linux.py:237-256`, `linux/winzapp_linux/paths_linux.py:259-302`, `linux/winzapp_linux/paths_linux.py:355-358`

### macos: 8

- [P158-01](achados/P158.md) Com as novidades de hoje, a primeira versão alfa posta na lista de atualizações do Sparkle impede todas as seguintes (provável) `macos/release/mac-release-sparkle.patch:1277-1281`, `macos/release/mac-release-sparkle.patch:181-192`, `macos/release/mac-release-sparkle.patch:215-231`, `macos/release/mac-release-sparkle.patch:338-
- [P158-18](achados/P158.md) Desligar o início automático fecha o próprio WinZapp quando ele foi aberto pelo início automático, e a opção continua ligada (provável) `macos/winzapp_mac/autostart_mac.py:80-84`, `client/main_window/settings.py:369-372`, `client/main.py:1968-1980`
- [P159-01](achados/P159.md) As ações do VoiceOver e os menus Conversas e Mensagens da barra não fazem nada nas listas principais (confirmado) `macos/winzapp_mac/native_rows.py:188-202`, `macos/winzapp_mac/native_rows.py:160-178`, `macos/winzapp_mac/menubar_mac.py:59-65`, `client/core/menu_binds.py:25-63`, `client/ui/conversation_panel/chat_
- [P159-03](achados/P159.md) A resposta escrita na notificação de uma conta é enviada por outra conta se o macOS a entregar ao processo errado (provável) `macos/winzapp_mac/notify_mac.py:51-73`, `macos/winzapp_mac/notify_mac.py:166-168`
- [P159-04](achados/P159.md) Trocar uma tecla global em Configurações, Atalhos do teclado grava a tecla errada no Mac (provável) `macos/winzapp_mac/hotkey_mac.py:251-260`, `client/ui/dialogs/shortcut_capture.py:118`, `client/ui/dialogs/shortcuts_tab.py:570-581`
- [P159-05](achados/P159.md) A ajuda do F1 e a janela de atalhos mostram só as teclas do Windows (confirmado) `macos/winzapp_mac/keymap_mac.py:406-420`, `macos/winzapp_mac/keymap_mac.py:423-428`, `client/ui/shortcut_names.py:39-59`, `client/ui/dialogs/shortcuts_tab.py:180`, `client/ui/dialogs/shortcuts_tab.py
- [P159-06](achados/P159.md) A árvore de atalhos das Configurações não tem substituto acessível (provável) `macos/winzapp_mac/listctrl.py:43-44`, `client/ui/dialogs/shortcuts_tab.py:269-277`
- [P160-01](achados/P160.md) No Mac, a janela de Configurações não abre (confirmado) `macos/winzapp_mac/settings_rows_mac.py:53-56`, `macos/winzapp_mac/native_rows.py:353-358`, `client/ui/dialogs/settings_pages.py:301`, `client/ui/dialogs/settings_pages.py:439-450`, `client/ui/dialogs

### neonize_bridge: 8

- [P164-01](achados/P164.md) O grupo de uma ligação nunca é lido do convite, porque o código só olha o campo de texto do atributo (provável) `neonize_bridge/calls.py:77-87`, `neonize_bridge/calls.py:136`, `neonize_bridge/calls.py:286`, `neonize_bridge/call_trace.py:41-47`, `neonize_bridge/call_trace.py:110-116`, `neonize_bridge/test_call_t
- [P166-01](achados/P166.md) Mensagem enviada ao @lid sai permanente em conversa temporária quando a linha do @lid ainda não tem o tempo (confirmado) `neonize_bridge/chat_timers.py:156-166`, `neonize_bridge/store.py:299-305`, `neonize_bridge/store.py:443-452`, `neonize_bridge/server.py:2982-2989`
- [P166-02](achados/P166.md) Mudança do tempo de um grupo mantém a data antiga da configuração, e o cliente pode apagar mensagens permanentes (confirmado) `neonize_bridge/chat_timers.py:168-177`, `neonize_bridge/server.py:1172-1175`, `neonize_bridge/chat_listing.py:97-102`, `client/core/expired_group_messages.py:37-72`
- [P166-08](achados/P166.md) Criar comunidade pode falhar sempre por campo obrigatório não preenchido (não confirmado) `neonize_bridge/communities.py:254-260`
- [P172-01](achados/P172.md) Item reservado de segurança (provável) `neonize_bridge/server.py`
- [P172-02](achados/P172.md) Mudança do tempo das mensagens temporárias de um grupo guarda a data antiga, e o cliente apaga mensagens que não eram temporárias (provável) `neonize_bridge/server.py:1172-1175`, `neonize_bridge/chat_timers.py:168-177`, `neonize_bridge/chat_listing.py:97-102`, `client/core/expired_group_messages.py:37-67`, `client/main_window/expired_messa
- [P173-01](achados/P173.md) Conversa que sai do arquivo por causa de mensagem nova volta sozinha para o arquivo em até um minuto (confirmado) `neonize_bridge/server.py:1926-1983`, `neonize_bridge/server.py:1870-1884`, `neonize_bridge/server.py:2678-2680`, `neonize_bridge/chat_archive.py:95-118`
- [P174-29](achados/P174.md) Item reservado de segurança (provável) `neonize_bridge/store.py`, `neonize_bridge/server.py`

## Desempenho: 9

### .serena: 1

- [P005-05](achados/P005.md) Excluir conta trava a janela durante a remoção de gigabytes e as esperas de trava (confirmado) `client/account_ui.py:627-632`, `client/account_removal.py:142-207`, `client/core/profile_recovery.py:486-531`, `client/coord_locks.py:326-356`

### client/main_window: 5

- [P079-02](achados/P079.md) Arquivar e desarquivar fazem a chamada de rede na thread da janela (confirmado) `client/main_window/chat_actions.py:534-566`, `client/ui/conversation_panel/chat_menu.py:338-342`, `client/ui/conversation_panel/chat_selection.py:168-169`, `client/ui/conversation_panel/archived_pane
- [P081-05](achados/P081.md) Montar a lista faz uma chamada HTTP de até 10 segundos para cada grupo sem nome, em toda reconstrução (confirmado) `client/main_window/chat_list.py:327-340`, `client/main_window/groups.py:164-192`, `client/main_window/groups.py:511-523`
- [P090-02](achados/P090.md) Downloads de mídia ao vivo ocupam as mesmas quatro threads que gravam as mensagens no banco (confirmado) `client/main_window/message_events.py:1316`, `client/main.py:1105-1107`, `client/core/message_insert.py:58`, `client/main_window/media.py:346-388`
- [P102-03](achados/P102.md) Trocar para uma conta que está fechada trava a janela por mais de 3 segundos (confirmado) `client/main_window/window_chrome.py:620-652`, `client/main_window/window_chrome.py:728-730`, `client/account_launcher.py:59-73`, `client/ipc.py:569-585`, `client/ipc.py:658-667`
- [P104-03](achados/P104.md) O download do navegador e o conserto do npm rodam antes da janela, na thread principal, sem diálogo nem fala, por até 30 minutos ou sem limite (confirmado) `client/main_window/wpp_server.py:317-326`, `client/main_window/wpp_server.py:571-580`, `client/main_window/wpp_server.py:349-358`, `client/main.py:840-846`

### client/ui: 1

- [P109-04](achados/P109.md) O vídeo é ampliado com o filtro mais lento, quadro a quadro, na thread da janela (provável) `client/ui/media_viewer.py:40-51`, `client/ui/media_viewer.py:66-87`, `client/core/video_player.py:856-915`, `client/core/video_player.py:299-301`

### client/ui/conversation_panel: 1

- [P119-06](achados/P119.md) Mencionar todos cria dois controles por membro do grupo no painel de menções pendentes (confirmado) `client/ui/conversation_panel/mentions.py:410-446`, `client/core/mention_suggestions.py:50-55`, `client/ui/conversation_panel/message_actions.py:371-385`, `client/ui/conversation_panel/message_drafts.

### client/ui/dialogs: 1

- [P135-18](achados/P135.md) A preparação do QR faz várias chamadas de rede e a limpeza dos dados na thread da janela (confirmado) `client/ui/dialogs/connect.py:903-949`, `client/ui/dialogs/connect.py:993-1010`, `client/ui/dialogs/connect.py:1020-1055`, `client/ui/dialogs/connect.py:1059-1088`
