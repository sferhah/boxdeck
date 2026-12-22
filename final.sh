#!/bin/sh
S=/etc/enigma2/settings
L5=/etc/enigma2/lamedb5
init 4
i=0; while pidof enigma2 >/dev/null && [ $i -lt 60 ]; do sleep 1; i=$((i+1)); done
grep -v -E '^t:0dca0000:ff0[123]:ff00' $L5 | grep -v 'NILETEST' > /tmp/l5 && cp /tmp/l5 $L5
grep -v -E '^config\.Nims\.0\.dvbs\.diseqc(A|B|C|D|Mode)=|^config\.Nims\.1\.dvbs\.configMode=' $S > /tmp/s.new
cat >> /tmp/s.new <<EOF
config.Nims.0.dvbs.diseqcA=3530
config.Nims.0.dvbs.diseqcB=3601
config.Nims.0.dvbs.diseqcC=3601
config.Nims.0.dvbs.diseqcD=192
config.Nims.0.dvbs.diseqcMode=diseqc_a_b_c_d
config.Nims.1.dvbs.configMode=nothing
EOF
cp /tmp/s.new $S
init 3
i=0; until wget -qO- http://127.0.0.1/api/statusinfo >/dev/null 2>&1; do sleep 2; i=$((i+1)); [ $i -gt 60 ] && break; done
sleep 5
echo "settings:"; grep -E 'Nims\.[01]\.dvbs\.(diseqc|configMode)' $S
echo "test entries left: $(grep -c -E 'NILETEST|^t:0dca0000:ff0' $L5)"
wget -qO- "http://127.0.0.1/api/zap?sRef=1:0:19:2336:442:1:C00000:0:0:0:" >/dev/null; sleep 8
echo "CNEWS: $(wget -qO- http://127.0.0.1/api/tunersignal | tr -d '\n ')"
python3 /tmp/sdt.py
rm -f /tmp/rawtune.py /tmp/sdt_lib.py /tmp/porttest.sh /tmp/niletest.sh /tmp/quick.sh /tmp/consts.py /tmp/runraw.sh /tmp/s.new /tmp/l5
