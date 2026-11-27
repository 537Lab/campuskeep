"""Synthetic-only P1 browser bridge; never uses native Keychain or provider."""
import json
from pathlib import Path
import sys
from unittest.mock import patch
sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'src'))
from integration_settings import Settings
from module_registry import settings_snapshot
import ui_preferences
root=Path(sys.argv[1]);assert root.parent==Path('/private/tmp') and root.name.startswith('campuskeep-p1-browser-')
root.mkdir(exist_ok=True);root.chmod(0o700)
config=root/'config.json';translation=root/'translation_config.json';settings=Settings(config,translation)
if sys.argv[2]=='init':
    config.write_text(json.dumps({'canvas_url':'https://canvas.example.edu','data_root':str(root/'data'),'recordings_root':str(root/'recordings'),'canvas_budget_seconds':5400,'unknown_extension':'PRIVATE_CONFIG_CANARY'}));config.chmod(0o600)
try:
    with patch('ui_preferences.base_dir',return_value=root/'preferences'),patch('keychain_setup.read',side_effect=AssertionError('no secret reads')),patch('keychain_setup.save'),patch('keychain_setup.inspect_credential',return_value={'status':'present','account':'PRIVATE_ACCOUNT_CANARY'}):
        mode=sys.argv[2]
        if mode in ('init','settings'):result=settings_snapshot(config,translation,root/'missing-native-helper')|{'token':'p1-synthetic-nonce','preferences':ui_preferences.snapshot(),'integrations':settings.snapshot()}
        elif mode=='save':result=settings.save(json.load(sys.stdin))
        elif mode=='credential':result=settings.credential(json.load(sys.stdin))
        elif mode=='mutate':
            value=json.loads(config.read_text());value['canvas_budget_seconds']=1000;config.write_text(json.dumps(value));result={'mutated':True}
        elif mode=='raw':result={'config':json.loads(config.read_text()),'translation':json.loads(translation.read_text()) if translation.exists() else None}
        else:result=settings.snapshot()
    print(json.dumps(result,ensure_ascii=False))
except (OSError,ValueError) as error:print(json.dumps({'error':str(error) if isinstance(error,ValueError) else 'integration_unavailable'}))
