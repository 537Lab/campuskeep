"""Stable desktop channel identity; no credential access or platform imports."""
import json
import os
import sys
from pathlib import Path

CHANNELS = {
    'beta': {'name': 'CampusKeep Beta', 'bundle_id': 'io.github.537lab.campuskeep.beta',
             'scheme': 'campuskeep-beta', 'directory': 'Beta'},
    'stable': {'name': 'CampusKeep', 'bundle_id': 'io.github.537lab.campuskeep.app',
               'scheme': 'campuskeep', 'directory': 'Stable'},
}


def channel_root(channel, home=None, platform=None):
    if channel not in CHANNELS:
        raise ValueError('unknown_app_channel')
    plat = platform or sys.platform
    if home is None:
        from settings import user_home
        home = user_home()
    home = Path(home)
    if plat == 'darwin':
        base = home / 'Library' / 'Application Support' / 'CampusKeep'
    elif plat == 'win32':
        local = os.environ.get('LOCALAPPDATA') or os.environ.get('APPDATA')
        base = (Path(local) / 'CampusKeep') if local else (home / 'AppData' / 'Local' / 'CampusKeep')
    else:
        base = home / '.local' / 'share' / 'CampusKeep'
    return base / CHANNELS[channel]['directory']


def configured_channel():
    """Legacy RCs keep their previous namespaces and roots."""
    from settings import config_path
    try:
        raw = json.loads(config_path().read_text(encoding="utf-8"))
        if not isinstance(raw, dict):
            return None
        value = raw.get('app_channel')
    except (OSError, ValueError, TypeError):
        return None
    if value is not None and (not isinstance(value, str) or value not in CHANNELS):
        raise ValueError('unknown_app_channel')
    return value


def credential_namespace(channel=None):
    return CHANNELS[channel or configured_channel() or 'stable']['bundle_id']


def build_info():
    try:
        value = json.loads((Path(__file__).parent / 'build-info.json').read_text(encoding="utf-8"))
        return {k: value[k] for k in ('version', 'commit', 'channel', 'built_at')}
    except (OSError, ValueError, KeyError):
        from settings import VERSION
        return {'version': VERSION, 'channel': configured_channel() or 'source', 'commit': None}


def runtime_info(root):
    from platform_compat import platform_name
    value = build_info()
    value.update(data_root=str(Path(root).resolve()), network_policy='manual_only',
                 platform=platform_name(),
                 notifications='user_opt_in' if configured_channel() == 'beta' else 'disabled_for_channel' if configured_channel() else 'legacy')
    return value
