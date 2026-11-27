"""Synthetic subprocess bridge for the offline browser test; never user config."""
import json
import sys
from pathlib import Path
from unittest.mock import patch
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'src'))
import ui_preferences
from module_registry import settings_snapshot
root = Path(sys.argv[1])
assert root.parent == Path('/private/tmp') and root.name.startswith('campuskeep-controls-browser-')
with patch('ui_preferences.base_dir', return_value=root):
    try:
        if sys.argv[2] == 'save':
            result = ui_preferences.save(json.load(sys.stdin))
        elif sys.argv[2] == 'settings':
            result = settings_snapshot(root/'config.json', root/'translation.json', root/'helper') | {'read_only':False, 'integrations_read_only':True, 'preferences':ui_preferences.snapshot(), 'token':'synthetic-nonce'}
        else:
            result = ui_preferences.snapshot()
    except ValueError as error:
        result = {'error':str(error)}
    print(json.dumps(result))
