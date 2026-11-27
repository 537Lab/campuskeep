#!/usr/bin/env python3
"""Prepare a new protected offline RC using the already accepted replay path."""
import argparse
import json
from pathlib import Path
from run_real_data_replay import prepare

p = argparse.ArgumentParser()
p.add_argument('--source', required=True)
p.add_argument('--root', required=True)
p.add_argument('--pdf-inspection', required=True)
a = p.parse_args()
prepare(a.source, a.root, a.pdf_inspection)
root = Path(a.root)
config = root/'config.json'
value = json.loads(config.read_text())
value['rc_offline'] = True
config.write_text(json.dumps(value))
for name in ('logs', 'preferences', 'recordings'):
    (root/name).mkdir(mode=0o700, exist_ok=True)
print('RC_PRIVATE_DATA_READY')
