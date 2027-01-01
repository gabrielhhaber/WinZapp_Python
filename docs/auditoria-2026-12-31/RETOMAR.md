# Como retomar esta auditoria em outra sessão

Tudo o que é preciso está nesta pasta, nesta branch.

## O que há aqui
- `plano.json`: a divisão do código em partes `P001` a `P190`, com arquivos e linhas de cada uma.
- `temas.json`: as passadas transversais `T01` a `T40`, com o que cada uma procura.
- `METODO.md`: a instrução completa que cada revisor recebe.
- `COBERTURA.md`: a situação de cada parte e de cada tema (pendente, em andamento ou concluída).
- `achados/<ID>.md`: o que cada revisor achou. Só vale como concluído se a última linha for `<!-- situação: concluída -->`.
- `ferramentas/`: os scripts que geram as listas, a cobertura e o README.

## Onde parou
Em 01/01/2027, as 190 partes P estão concluídas: 140 foram feitas na nuvem e 50 no computador do Gustavo. As seis últimas, P156 a P161 (Linux e macOS), foram feitas em Linux na nuvem, e por isso os revisores puderam executar código:
- Nelas, o campo `Como chegar` começa com `Reproduzido no Linux:`, `Confirmado só pela leitura:` ou `Não deu para confirmar aqui:`. Os módulos do Mac e o wxPython foram trocados por falsos, então o efeito final no macOS, no VoiceOver, no Orca, no GTK e no pacote montado ainda precisa ser visto no ambiente real.
- Os achados de gravidade alta dessas seis partes e uma amostra dos médios já foram conferidos no código por quem não os escreveu. Só ganharam o campo `Verificação` os que mudaram (P156-63 e P157-27).

Antes de abrir um agente, dê pull e confira com `agg.py` o que ainda está pendente, para não repetir trabalho.

Depois das partes P, faltam, nesta ordem: os 40 temas T, a verificação dos críticos e altos, o contexto para conferência das 44 primeiras partes (as que `agg.py` lista como "sem contexto") e os repetidos. Só comece essas etapas quando ele disser.

## Passo a passo
1. Entre na branch `audit/bugs-e-desempenho-2026-12-31`. O código nela é o do commit `8b35d4efc`; não junte a main, senão os números de linha mudam.
2. Rode `python3 docs/auditoria-2026-12-31/ferramentas/agg.py`. Ele diz o que está pendente, o que ficou pela metade e o que está fora do formato.
3. Para cada id pendente ou pela metade, abra um agente separado com esta instrução, trocando o ID: "Você é o revisor <ID> da auditoria do WinZapp. Leia docs/auditoria-2026-12-31/METODO.md e siga à risca as Instruções ao revisor para o id <ID> (em plano.json se começa com P, em temas.json se começa com T). Se já existir achados/<ID>.md sem a linha de conclusão, continue dele, sem apagar nada. Grave em achados/<ID>.md. Resposta final em até 4 linhas." Na nuvem, o limite é de 32 agentes ao mesmo tempo.
4. Faça primeiro as partes P, depois os temas T, porque os temas consultam o que as partes já acharam.
5. Rode `python3 docs/auditoria-2026-12-31/ferramentas/index.py` para refazer as listas, e faça commit e push. Durante a revisão isso é feito sozinho por `ferramentas/vigia.sh`, a cada agente que termina.
6. Verificação: para os achados críticos e altos, um agente que não os escreveu confere cada um no código e acrescenta ao achado um campo `- Verificação: ...` (confirmado, corrigido ou não se sustenta, com o motivo). Lotes de 8 a 10 achados por agente.
7. Repetidos: junte em `REPETIDOS.md` os achados que descrevem o mesmo problema, sem apagar nenhum.

## Os agentes não ficam salvos
Conferido em 31/12/2026: um revisor que terminou não pode ser reaberto, nem na mesma sessão, e o contexto dele some. Por isso cada arquivo de `achados/` tem a seção `Contexto para conferência`, que faz o papel da memória do revisor. Nas primeiras 44 partes ela foi escrita depois, por outro agente, a partir dos achados e do código.

## Conferir as correções, semanas depois
1. Na correção, cite no commit ou na PR os ids dos achados resolvidos (por exemplo `P083-01`).
2. Para cada parte corrigida, abra um agente novo com esta instrução: "Você confere correções do WinZapp. Leia docs/auditoria-2026-12-31/achados/<ID>.md na branch da auditoria, começando por Contexto para conferência. Depois leia o código atual dos locais citados e o diff da correção. Para cada achado corrigido, diga se a causa sumiu em todos os locais citados, se algo novo quebrou (use Cuidados ao corrigir e as regras de que a parte depende) e se há teste que falha sem a correção." 
3. As linhas citadas são do commit `8b35d4efc`. Para achar o trecho no código novo, use `git show 8b35d4efc:<arquivo>` e procure pelo nome da função.
4. Marque o resultado acrescentando ao achado `- Correção: resolvido em <commit>, conferido em <data>`, ou o que faltou. Não apague achados.
5. Um achado marcado como provável ou não confirmado pode não existir na prática: confirme antes de corrigir.

## Cuidados
- O repositório é público. Falha de segurança explorável não entra aqui. Os detalhes dos itens reservados estão na pasta de arquivos do projeto no app (`/mnt/project-files/winzapp-revisao/reservados/`), que uma sessão fora desse projeto não enxerga.
- Não corrija código nesta branch. Correções saem da main, uma por vez.
