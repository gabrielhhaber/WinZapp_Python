# Como retomar esta auditoria em outra sessão

Tudo o que é preciso está nesta pasta, nesta branch.

## O que há aqui
- `plano.json`: a divisão do código em partes `P001` a `P190`, com arquivos e linhas de cada uma.
- `temas.json`: as passadas transversais `T01` a `T40`, com o que cada uma procura.
- `METODO.md`: a instrução completa que cada revisor recebe.
- `COBERTURA.md`: a situação de cada parte e de cada tema (pendente, em andamento ou concluída).
- `achados/<ID>.md`: o que cada revisor achou. Só vale como concluído se a última linha for `<!-- situação: concluída -->`.
- `ferramentas/`: os scripts que geram as listas, a cobertura e o README.

## Passo a passo
1. Entre na branch `audit/bugs-e-desempenho-2026-12-31`. O código nela é o do commit `8b35d4efc`; não junte a main, senão os números de linha mudam.
2. Rode `python3 docs/auditoria-2026-12-31/ferramentas/agg.py`. Ele diz o que está pendente, o que ficou pela metade e o que está fora do formato.
3. Para cada id pendente ou pela metade, abra um agente separado com esta instrução, trocando o ID: "Você é o revisor <ID> da auditoria do WinZapp. Leia docs/auditoria-2026-12-31/METODO.md e siga à risca as Instruções ao revisor para o id <ID> (em plano.json se começa com P, em temas.json se começa com T). Se já existir achados/<ID>.md sem a linha de conclusão, continue dele, sem apagar nada. Grave em achados/<ID>.md. Resposta final em até 4 linhas." Na nuvem, cerca de 20 ao mesmo tempo funcionaram bem.
4. Faça primeiro as partes P, depois os temas T, porque os temas consultam o que as partes já acharam.
5. Rode `python3 docs/auditoria-2026-12-31/ferramentas/index.py` para refazer as listas, e faça commit e push. Durante a revisão isso é feito sozinho por `ferramentas/vigia.sh`, a cada agente que termina.
6. Verificação: para os achados críticos e altos, um agente que não os escreveu confere cada um no código e acrescenta ao achado um campo `- Verificação: ...` (confirmado, corrigido ou não se sustenta, com o motivo). Lotes de 8 a 10 achados por agente.
7. Repetidos: junte em `REPETIDOS.md` os achados que descrevem o mesmo problema, sem apagar nenhum.

## Cuidados
- O repositório é público. Falha de segurança explorável não entra aqui. Os detalhes dos itens reservados estão na pasta de arquivos do projeto no app (`/mnt/project-files/winzapp-revisao/reservados/`), que uma sessão fora desse projeto não enxerga.
- Não corrija código nesta branch. Correções saem da main, uma por vez.
