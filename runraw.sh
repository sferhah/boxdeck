#!/bin/sh
init 4
i=0; while pidof enigma2 >/dev/null && [ $i -lt 60 ]; do sleep 1; i=$((i+1)); done
sleep 2
python3 /tmp/rawtune.py
init 3
