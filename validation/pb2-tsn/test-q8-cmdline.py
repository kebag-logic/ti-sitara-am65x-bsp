#!/usr/bin/env python3
# SPDX-License-Identifier: Apache-2.0
"""Check Q8 parameters in the kernel while preserving either RAUC slot."""
from pathlib import Path
import json, subprocess, sys, tempfile
k=Path(sys.argv[1]); config=Path(sys.argv[2]).read_text()
assert 'CONFIG_CMDLINE_EXTEND=y' in config.splitlines(), 'Q8 missing from rootfs-only update: CMDLINE_EXTEND disabled'
assert 'CONFIG_CMDLINE_FORCE=y' not in config.splitlines()
cmd=next(s.split('=',1)[1] for s in config.splitlines() if s.startswith('CONFIG_CMDLINE='))
args=json.loads(cmd)
assert set(args.split()) == {'ti_am65_cpsw_nuss.rx_flows=8','ti_am65_cpsw_nuss.zc_rx_flows=4','ti_am65_cpsw_nuss.q8_layout=1'}
s=(k/'drivers/of/fdt.c').read_text(); a=s.index('#ifdef CONFIG_CMDLINE',s.index('handle_cmdline:')); z=s.index('#endif /* CONFIG_CMDLINE */',a)+len('#endif /* CONFIG_CMDLINE */')
source='#include <stdio.h>\n#include <string.h>\n#define COMMAND_LINE_SIZE 2048\n#define CONFIG_CMDLINE_EXTEND 1\n#define CONFIG_CMDLINE '+cmd+'\n#define strlcat(d,s,n) strncat(d,s,(n)-strlen(d)-1)\nint main(int argc,char **argv){char cmdline[COMMAND_LINE_SIZE]; if(argc!=2)return 2; snprintf(cmdline,sizeof cmdline,"%s",argv[1]);\n'+s[a:z]+'\nputs(cmdline);return 0;}\n'
with tempfile.TemporaryDirectory() as t:
    p=Path(t); (p/'test.c').write_text(source)
    subprocess.run(['cc','-Wall','-Werror',str(p/'test.c'),'-o',str(p/'test')],check=True)
    for slot,part in [('A',2),('B',3)]:
        boot=f'console=ttyS3 root=/dev/mmcblk1p{part} ro rauc.slot={slot} ti_am65_cpsw_nuss.zc_rx_flows=12'
        result=subprocess.check_output([str(p/'test'),boot],text=True).strip()
        assert result.startswith(boot+' ')
        opts=dict(x.split('=',1) for x in result.split() if '=' in x)
        assert opts['root']==f'/dev/mmcblk1p{part}' and opts['rauc.slot']==slot
        assert opts['ti_am65_cpsw_nuss.zc_rx_flows']=='4' and opts['ti_am65_cpsw_nuss.q8_layout']=='1'
        print('PASS root and RAUC slot',slot,'retained; Q8 parameters appended last')
