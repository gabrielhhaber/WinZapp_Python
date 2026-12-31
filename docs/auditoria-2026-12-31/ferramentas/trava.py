"""Impede o commit de número, JID ou segredo que não esteja já no código do commit revisado."""
import re,subprocess,sys
g=lambda *a:subprocess.run(['git',*a],capture_output=True,text=True)
ruins=set()
for f in g('diff','--cached','--name-only').stdout.split('\n'):
    if not f: continue
    for l in g('diff','--cached','-U0','--',f).stdout.split('\n'):
        if not l.startswith('+'): continue
        for m in re.findall(r'(?<![\w.])\d{10,17}(?=@(?:s\.whatsapp|c\.us|lid|g\.us))|(?:ghp|gho|github_pat|AKIA|AIza)[A-Za-z0-9_]{10,}|BEGIN [A-Z ]*PRIVATE KEY',l):
            if re.search(r'0{5}|9{5}|1{5}|12345678',m): continue
            if g('grep','-q','-F',m,'8b35d4efc').returncode==0: continue
            ruins.add(f)
for f in ruins:
    print('FORA DO COMMIT, revisar:',f); g('reset','-q','--',f)
