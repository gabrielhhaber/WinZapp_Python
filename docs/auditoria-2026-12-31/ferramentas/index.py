import json,collections,os
from agg import load,plan,exc,temas,situacao,D,SEV
A,L,E=load()
pa={p['id']:p['area'] for p in plan}
nome={'crítica':'criticas','alta':'altas','média':'medias','baixa':'baixas'}
def link(a): return f"[{a['id']}](achados/{a['id'].rsplit('-',1)[0]}.md)"
def area(a): return pa.get(a['id'].rsplit('-',1)[0],'passada temática')
for s in SEV:
    X=[a for a in A if a['Gravidade']==s]
    with open(f'{D}/lista-{nome[s]}.md','w') as f:
        f.write(f'# Achados de gravidade {s}: {len(X)}\n\nCada linha leva ao arquivo com o achado completo.\n')
        for t in('bug','desempenho'):
            Y=[a for a in X if a['Tipo']==t]
            f.write(f"\n## {'Bugs' if t=='bug' else 'Desempenho'}: {len(Y)}\n")
            g=collections.defaultdict(list)
            for a in Y:g[area(a)].append(a)
            for k in sorted(g):
                f.write(f'\n### {k}: {len(g[k])}\n\n')
                for a in g[k]:
                    v=a.get('Verificação','')
                    f.write(f"- {link(a)} {a['titulo']} ({a['Certeza'] or 'sem certeza indicada'}{'; verificado: '+v.split('.')[0][:60] if v else ''}) {a.get('Local','')[:200]}\n")
c=collections.Counter((a['Gravidade'],a['Tipo']) for a in A)
done=[p for p in plan if situacao(p['id'])=='concluída'];dt=[x for x in temas if situacao(x['id'])=='concluída']
with open(f'{D}/README.md','w') as f:
    f.write(f'''# Auditoria de bugs e desempenho do WinZapp

Commit revisado: `8b35d4efcb6b965d498a16b1f54226cfcf30e965` (main, 31/12/2026). Esta branch só acrescenta esta pasta: nenhum código do programa foi alterado.

Situação: {len(done)} de {len(plan)} partes do código e {len(dt)} de {len(temas)} passadas temáticas concluídas, {len(A)} achados registrados.

## Por onde começar

''')
    for s in SEV:
        f.write(f"- [Gravidade {s}](lista-{nome[s]}.md): {c[(s,'bug')]} bugs e {c[(s,'desempenho')]} de desempenho\n")
    f.write('''
## Outros arquivos

- [COBERTURA.md](COBERTURA.md): cada arquivo do repositório, em que parte foi lido, e o que ficou de fora com o motivo.
- [RETOMAR.md](RETOMAR.md): como continuar a auditoria em outra sessão.
- [METODO.md](METODO.md): como a revisão foi feita, e o que significa cada gravidade e cada grau de certeza.
- [CONHECIDOS.md](CONHECIDOS.md): issues e PRs que já estavam abertas.
''')
    if os.path.exists(f'{D}/REPETIDOS.md'): f.write('- [REPETIDOS.md](REPETIDOS.md): achados que descrevem o mesmo problema, juntados em grupos.\n')
    f.write('''- `achados/P...`: achados de cada parte do código. `achados/T-...`: achados das passadas temáticas, que seguem um assunto pelo programa inteiro.

## Ao corrigir

Um achado saiu de leitura do código, quase sempre sem rodar o programa. Confirme a cadeia descrita antes de mexer, porque a main pode ter mudado desde o commit revisado. Itens com o título "Item reservado de segurança" têm os detalhes guardados fora do repositório, porque ele é público.
''')
with open(f'{D}/COBERTURA.md','w') as f:
    f.write(f'# Cobertura\n\nPartes concluídas: {len(done)} de {len(plan)}. "Lido" quer dizer que o revisor da parte declarou ter lido todas as linhas; as notas de leitura estão no começo de cada arquivo em `achados/`.\n\n## Código dividido em partes\n')
    n=collections.Counter(a['id'].rsplit('-',1)[0] for a in A)
    for p in plan:
        ok=p['id'] in L
        f.write(f"\n### {p['id']} ({p['area']}): "+(f"[{situacao(p['id'])}, {n[p['id']]} achados](achados/{p['id']}.md)" if ok else 'pendente')+'\n\n')
        for s in p['parts']: f.write(f"- `{s['file']}` linhas {s['a']}-{s['b']} de {s['total']}\n")
    f.write(f'\n## Passadas temáticas: {len(dt)} de {len(temas)} concluídas\n\n')
    for x in temas:
        i=x['id'];s=situacao(i)
        f.write(f"- {i} {x['tema']}: "+('pendente' if s=='pendente' else f'[{s}, {n[i]} achados](achados/{i}.md)')+'\n')
    f.write('\n## O que ficou de fora da leitura linha por linha\n')
    g=collections.defaultdict(list)
    for a,w in exc:g[w].append(a)
    for w in sorted(g,key=lambda w:len(g[w])):
        f.write(f'\n### {w}: {len(g[w])} arquivos\n\n')
        if len(g[w])<=60:
            for x in g[w]:f.write(f'- `{x}`\n')
        else:
            d=collections.Counter(os.path.dirname(x) or '.' for x in g[w])
            for k,v in sorted(d.items()):f.write(f'- `{k}/`: {v} arquivos\n')
print('ok',len(A),len(E))
