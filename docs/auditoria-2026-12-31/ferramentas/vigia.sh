#!/bin/bash
# Faz commit e push a cada revisor que termina (e do trabalho parcial a cada 5 minutos).
cd "$(git -C "$(dirname "$0")" rev-parse --show-toplevel)" || exit 1
D=docs/auditoria-2026-12-31; last=""; t0=$(date +%s)
while true; do
  now=$(grep -l 'situação: concluída' $D/achados/*.md 2>/dev/null | xargs -n1 basename -s .md | sort)
  novos=$(comm -13 <(echo "$last") <(echo "$now") | grep . | tr '\n' ' ')
  if [ -n "$novos" ] || [ $(( $(date +%s) - t0 )) -ge 300 ]; then
    t0=$(date +%s); python3 $D/ferramentas/index.py || true
    git add -A $D ':!'$D'/ferramentas/__pycache__'
    python3 $D/ferramentas/trava.py
    git diff --cached --quiet || git commit -q -m "Audit findings: ${novos:-partial progress}" -m "Co-Authored-By: Claude Opus 5.6 <noreply@anthropic.com>"
    git push -q -u origin HEAD 2>&1 | grep -iE 'error|reject|fatal' ; last="$now"
  fi
  sleep 20
done
