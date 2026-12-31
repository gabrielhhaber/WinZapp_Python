# Problemas já conhecidos no início da auditoria

Issues e PRs abertas em 31/12/2026. Um achado que explica ou repete um destes leva o número no campo `Conhecido`.

- #1455 (PR): builds do CI mais rápidos (macOS, Linux, Windows, caches, shards).
- #1040: no Neonize, o estado das chaves parece sair de sincronia (erros de MAC, "no valid sessions", prekey, "didn't find app state key"), e mensagens de voz chegam só a parte dos aparelhos de um grupo grande. Causa desconhecida.
- #896: não consegue fazer chamadas nem videochamadas; aparece um erro. Sem detalhes.
- #889: o Smart App Control do Windows 11 bloqueia o WinZapp.
- #774: em chamada de grupo no Neonize, o áudio que chega falha: não ouve ninguém, ou ouve só um participante. Chamada individual funciona.
- #689: no Neonize, o toque continua depois de a pessoa atender, conexão demora uns 30 s, chamada em grupo dá HTTP 500 ("the call could not be placed"), chamada recebida sem áudio da outra pessoa, `Error opening OutputStream: Insufficient memory [PaErrorCode -9992]` em WASAPI, eventos `remote audio starved`.
- #685: pedido de um canal de relato de problemas sem conta no GitHub (é recurso novo, não falha).
- `docs/plans/threads-report.md`: levantamento de 18/12/2026 sobre travamentos e uso de threads.
