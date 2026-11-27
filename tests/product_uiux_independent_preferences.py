import json,sys
from pathlib import Path
from unittest.mock import patch
root=Path(sys.argv[1]);assert root.parent==Path('/private/tmp') and root.name.startswith('campuskeep-flow-browser-independent-')
sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'src'))
import ui_preferences
with patch('ui_preferences.base_dir',return_value=root/'preferences'):
 try:result=ui_preferences.snapshot() if sys.argv[2]=='read' else ui_preferences.save(json.load(sys.stdin))
 except ValueError as e:result={'error':str(e)}
 print(json.dumps(result))
