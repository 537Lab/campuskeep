"""Laptop-aware checkpoints. Never wake the Mac or change its power settings."""
import json, os, re, subprocess, sys, tempfile, threading, time
from pathlib import Path
from datetime import datetime, timezone

class Deferred(Exception):
    """Normal suspension, distinct from a failed network/API request."""

def lid_state():
    if sys.platform != 'darwin': return 'unknown'
    try:
        result = subprocess.run(['/usr/sbin/ioreg', '-r', '-k', 'AppleClamshellState', '-d', '4'], capture_output=True, timeout=3)
        match = re.search(rb'"AppleClamshellState"\s*=\s*(Yes|No)', result.stdout)
        return ('closed' if match[1] == b'Yes' else 'open') if result.returncode == 0 and match else 'unknown'
    except (OSError, subprocess.TimeoutExpired): return 'unknown'

class PowerGuard:
    def __init__(self, probe=lid_state, wall=time.time, monotonic=time.monotonic):
        self.probe, self.wall, self.monotonic = probe, wall, monotonic
        self.last_wall = self.last_mono = self.checked = None
        self.state = 'unknown'; self.lock = threading.Lock()
    def check(self, force=False):
        with self.lock:
            wall, mono = self.wall(), self.monotonic()
            # macOS uptime clock excludes sleep. A wall/uptime gap detects a
            # process resumed with the lid already open; discard stale sockets.
            slept = self.last_wall is not None and (wall-self.last_wall)-(mono-self.last_mono) > 30
            self.last_wall, self.last_mono = wall, mono
            if force or slept or self.checked is None or mono-self.checked >= 5:
                self.state, self.checked = self.probe(), mono
            if self.state == 'closed': raise Deferred('lid_closed')
            if slept: raise Deferred('system_sleep_detected')
            return self.state

_guard = PowerGuard()
def ensure_awake(force=False): return _guard.check(force)

def schedule_state(root, state, reason=None):
    root=Path(root); p=root/'SCHEDULE_STATE.json'
    value={'state':state, 'reason':reason, 'policy':'pause_when_lid_closed', 'wake_check_seconds':60,
           'note':'No power-setting changes. Open-lid polling; no closed-lid freshness guarantee.'}
    try:
        prior=json.loads(p.read_text(encoding="utf-8"))
        if all(prior.get(k)==v for k,v in value.items()): return
    except (OSError, ValueError): pass
    value['at']=datetime.now(timezone.utc).isoformat()
    fd,tmp=tempfile.mkstemp(prefix=p.name+'.',dir=root)
    try:
        with os.fdopen(fd,'w') as f: json.dump(value,f,ensure_ascii=False)
        os.replace(tmp,p)
    finally:
        if os.path.exists(tmp): os.unlink(tmp)
