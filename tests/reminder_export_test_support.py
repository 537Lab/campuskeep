"""Only disposable fake bridges may opt into reviewed apply in legacy tests."""
from unittest.mock import patch

def authorize_fake_bridge(bridge):
    def explicit_fake_sync(install=False):
        with patch('ui_preferences.base_dir', return_value=bridge.store.root):
            plan=bridge.inspect(authorize_read=True)
            result=bridge.apply(plan['digest'], authorize_write=True)
            if result.get('status')=='native_observed_replan_required':
                plan=bridge.plan()
                result=bridge.apply(plan['digest'], authorize_write=True)
            return result
    bridge.sync=explicit_fake_sync
