import re,json,glob,os,collections,sys
D=os.path.dirname(os.path.dirname(os.path.abspath(__file__)));R=os.path.dirname(os.path.dirname(D))
plan=json.load(open(f'{D}/plano.json'));exc=json.load(open(f'{D}/ferramentas/excluidos.json'));temas=json.load(open(f'{D}/temas.json'))
F=['Tipo','Gravidade','Certeza','Local','O que acontece','Como chegar','Sugestão','Conhecido']
SEV=['crítica','alta','média','baixa']
def parse(p):
    t=open(p,encoding='utf-8').read();id=os.path.basename(p)[:-3];out=[];err=[]
    if '## Contexto para conferência' not in t and situacao(id)=='concluída': err.append(f'{id}: sem contexto para conferência')
    t=t.split('\n## Contexto para conferência')[0]
    for b in re.split(r'(?m)^### ',t)[1:]:
        l=b.split('\n');m=re.match(rf'({re.escape(id)}-\d+)\s+(.*)',l[0])
        if not m: err.append(f'{id}: título fora do formato: {l[0][:80]}');continue
        d=dict(id=m[1],titulo=m[2].strip());k=None
        for x in l[1:]:
            q=re.match(r'- \**([^:*]+)\**:\**\s*(.*)',x)
            if q and q[1].strip() in F+['Detalhes','Verificação','Correção']: k=q[1].strip();d[k]=q[2].strip()
            elif x.strip() and k and not x.startswith('<!--'): d[k]+=' '+x.strip()
        s=(d.get('Gravidade','')).lower().strip('.` ');s={'critica':'crítica','media':'média'}.get(s,s)
        s=next((z for z in SEV if s.startswith(z)),None)
        if not s: err.append(f'{d["id"]}: gravidade {d.get("Gravidade")!r}')
        d['Gravidade']=s or 'baixa'
        ty=d.get('Tipo','').lower();d['Tipo']='desempenho' if ty.startswith('desemp') else 'bug'
        if not ty and 'reservado' not in d['titulo'].lower(): err.append(f'{d["id"]}: sem tipo')
        d['Certeza']=(d.get('Certeza') or '').strip('.').lower()
        if not d.get('Local'): err.append(f'{d["id"]}: sem local')
        out.append(d)
    lei=re.search(r'(?s)## Leitura\n(.*?)\n## ',t)
    if '## Achados' not in t: err.append(f'{id}: sem seção Achados')
    return out,(lei[1].strip() if lei else ''),err
def situacao(i):
    p=f'{D}/achados/{i}.md'
    if not os.path.exists(p): return 'pendente'
    return 'concluída' if '<!-- situação: concluída -->' in open(p,encoding='utf-8').read()[-300:] else 'em andamento'
def load():
    A=[];L={};E=[]
    for p in sorted(glob.glob(f'{D}/achados/*.md')):
        o,l,e=parse(p);A+=o;L[os.path.basename(p)[:-3]]=l;E+=e
    return A,L,E
if __name__=='__main__':
    A,L,E=load()
    print(len(L),'arquivos',len(A),'achados');print(collections.Counter(a['Gravidade'] for a in A),collections.Counter(a['Tipo'] for a in A),collections.Counter(a['Certeza'][:14] for a in A))
    for e in E:print('ERRO',e)
    # cobertura
    for p in plan:
        if p['id'] in L:
            for s in p['parts']:
                if s['file'] not in L[p['id']] : print('LEITURA NÃO CITA',p['id'],s['file'])
    for i,l in L.items():
        for x in l.split('\n'):
            if x.strip().startswith('-') and re.search(r'não li|parcial|amostr|exceto|sem ler',x): print('LEITURA?',i,x[:200])
    for s in('pendente','em andamento'): print(s+':',' '.join(x['id'] for x in plan+temas if situacao(x['id'])==s))
