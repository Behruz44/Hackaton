#!/bin/bash
# usage: retry_heavy.sh <log> <cwd> -- cmd...   ; retries on rc 75 every 60 s up to 45 times
W='<WS>'
for i in $(seq 1 46); do
  /c/Python313/python -I "$W/lab/tools/heavy.py" "$@"
  rc=$?
  if [ $rc -ne 75 ]; then echo "attempt $i rc=$rc"; exit $rc; fi
  if [ $i -eq 46 ]; then echo "BLOCKED after 45 retries"; exit 75; fi
  echo "attempt $i: busy, wait 60s"; sleep 60
done
