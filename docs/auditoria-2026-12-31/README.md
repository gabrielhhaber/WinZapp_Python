# Auditoria de bugs e desempenho do WinZapp

Commit revisado: `8b35d4efcb6b965d498a16b1f54226cfcf30e965` (main, 31/12/2026). Esta branch só acrescenta esta pasta: nenhum código do programa foi alterado.

Situação: 158 de 190 partes do código e 0 de 40 passadas temáticas concluídas, 4204 achados registrados.

## Por onde começar

- [Gravidade crítica](lista-criticas.md): 4 bugs e 0 de desempenho
- [Gravidade alta](lista-altas.md): 125 bugs e 9 de desempenho
- [Gravidade média](lista-medias.md): 1251 bugs e 193 de desempenho
- [Gravidade baixa](lista-baixas.md): 2272 bugs e 350 de desempenho

## Outros arquivos

- [COBERTURA.md](COBERTURA.md): cada arquivo do repositório, em que parte foi lido, e o que ficou de fora com o motivo.
- [RETOMAR.md](RETOMAR.md): como continuar a auditoria em outra sessão.
- [METODO.md](METODO.md): como a revisão foi feita, e o que significa cada gravidade e cada grau de certeza.
- [CONHECIDOS.md](CONHECIDOS.md): issues e PRs que já estavam abertas.
- `achados/P...`: achados de cada parte do código. `achados/T-...`: achados das passadas temáticas, que seguem um assunto pelo programa inteiro.

## Ao corrigir

Um achado saiu de leitura do código, quase sempre sem rodar o programa. Confirme a cadeia descrita antes de mexer, porque a main pode ter mudado desde o commit revisado. Itens com o título "Item reservado de segurança" têm os detalhes guardados fora do repositório, porque ele é público.
