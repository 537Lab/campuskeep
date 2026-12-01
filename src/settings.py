"""User-owned paths and non-secret configuration for CampusKeep."""
import datetime as dt
import json
import math
import os
import sys
import threading
from contextlib import contextmanager
from copy import deepcopy
from pathlib import Path
from urllib.parse import urlsplit
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

APP_NAME = "CampusKeep"
VERSION = "6.10.27"
IDENTIFIER_PREFIX = "io.github.537lab.campuskeep"
BUNDLE_IDENTIFIER = IDENTIFIER_PREFIX + ".app"
APP_BUNDLE_NAME = "CampusKeep.app"
APP_EXECUTABLE_NAME = "CampusKeep"
KEYCHAIN_PREFIX = IDENTIFIER_PREFIX + "."
TOKEN_SERVICE = KEYCHAIN_PREFIX + "canvas-token"
GMAIL_CLIENT_SERVICE = KEYCHAIN_PREFIX + "gmail-client"
GMAIL_TOKEN_SERVICE = KEYCHAIN_PREFIX + "gmail-readonly"
RCLONE_CONFIG_SERVICE = KEYCHAIN_PREFIX + "rclone-config"
MIRROR_NAME = "CampusKeep"
URL_SCHEME = "campuskeep"
REMINDER_KEY_PREFIX = "CampusKeepKey:"
CONFIG_ENV = "CAMPUSKEEP_CONFIG"
LEGACY_CONFIG_ENV = "CANVAS_STUDY_CONFIG"


def local_identity():
    """Resolve the logged-in process owner, not inherited shell identity hints."""
    if sys.platform == "win32":
        import getpass
        from types import SimpleNamespace
        return SimpleNamespace(pw_name=getpass.getuser(), pw_dir=str(Path.home()))
    import pwd
    return pwd.getpwuid(os.getuid())


def user_home():
    # Agent/terminal launchers can inherit an unrelated HOME. Keep explicit
    # CAMPUSKEEP_CONFIG overrides available for isolated installs and tests.
    return Path(local_identity().pw_dir) if sys.platform == "darwin" else Path.home()


def expand_user_path(value):
    value=str(value)
    if value=='~': return user_home()
    if value.startswith('~/'): return user_home()/value[2:]
    return Path(value).expanduser()


def base_dir():
    from platform_compat import default_base_dir
    return default_base_dir(APP_NAME)


def config_path():
    override = os.environ.get(CONFIG_ENV) or os.environ.get(LEGACY_CONFIG_ENV)
    return expand_user_path(override or str(base_dir() / "config.json"))


def canvas_token_service():
    # Credentials are explicit capabilities of a channel, never inherited by Beta.
    from app_channels import configured_channel, credential_namespace
    return credential_namespace() + '.canvas-token' if configured_channel() else TOKEN_SERVICE


_CONFIG_LOCAL = threading.local()


@contextmanager
def override_config(config):
    """仅覆盖当前线程的配置快照，支持嵌套与异常退出恢复。"""
    previous = getattr(_CONFIG_LOCAL, "config", None)
    _CONFIG_LOCAL.config = deepcopy(config)
    try:
        yield
    finally:
        if previous is None:
            del _CONFIG_LOCAL.config
        else:
            _CONFIG_LOCAL.config = previous


def load_config():
    override = getattr(_CONFIG_LOCAL, "config", None)
    if override is not None:
        config = deepcopy(override)
    else:
        path = config_path()
        if not path.is_file():
            raise ValueError("config_missing: run install.py or copy config.example.json")
        config = json.loads(path.read_text(encoding="utf-8"))
    if not isinstance(config,dict): raise ValueError('config_must_be_object')
    url = str(config.get("canvas_url", "")).rstrip("/")
    parsed = urlsplit(url)
    try: valid_port=parsed.port is None or 1 <= parsed.port <= 65535
    except ValueError: valid_port=False
    if (parsed.scheme != "https" or not parsed.hostname or parsed.path not in ("", "/")
            or not valid_port or parsed.username or parsed.password or parsed.query or parsed.fragment):
        raise ValueError("canvas_url_must_be_https_origin")
    config["canvas_url"] = url
    config.setdefault("data_root", str(base_dir() / "data"))
    config.setdefault("recordings_root", str(user_home() / "Documents" / "Class Recordings"))
    config.setdefault("cloud_adapter", {"type": "disabled"})
    budget=config.setdefault('canvas_budget_seconds',5400)
    if isinstance(budget,bool) or not isinstance(budget,(int,float)) or not math.isfinite(budget) or budget<=0:
        raise ValueError('canvas_budget_seconds_must_be_positive')
    if not isinstance(config['cloud_adapter'],dict): raise ValueError('cloud_adapter_must_be_object')
    for key in ('data_root','recordings_root'):
        if not isinstance(config[key],str) or not config[key].strip(): raise ValueError(key+'_must_be_path')
        config[key]=str(expand_user_path(config[key]))
    return config


def data_root():
    try:
        return Path(load_config()["data_root"]).expanduser()
    except (OSError, ValueError):
        return base_dir() / "data"


def canvas_url():
    try:
        return load_config()["canvas_url"]
    except (OSError, ValueError):
        return "https://canvas.example.edu"


_WINDOWS_TZ_TO_IANA = {
    "China Standard Time": "Asia/Shanghai",
    "Singapore Standard Time": "Asia/Singapore",
    "Taipei Standard Time": "Asia/Taipei",
    "Tokyo Standard Time": "Asia/Tokyo",
    "Korea Standard Time": "Asia/Seoul",
    "Pacific Standard Time": "America/Los_Angeles",
    "Mountain Standard Time": "America/Denver",
    "Central Standard Time": "America/Chicago",
    "Eastern Standard Time": "America/New_York",
    "Atlantic Standard Time": "America/Halifax",
    "GMT Standard Time": "Europe/London",
    "W. Europe Standard Time": "Europe/Berlin",
    "Central Europe Standard Time": "Europe/Budapest",
    "Romance Standard Time": "Europe/Paris",
    "AUS Eastern Standard Time": "Australia/Sydney",
    "E. Australia Standard Time": "Australia/Brisbane",
    "Cen. Australia Standard Time": "Australia/Adelaide",
    "W. Australia Standard Time": "Australia/Perth",
    "New Zealand Standard Time": "Pacific/Auckland",
    "India Standard Time": "Asia/Kolkata",
    "UTC": "UTC",
}


def _windows_iana_timezone():
    """在 Windows 下通过注册表读取当前系统时区并映射为带冬夏令时规则的 IANA ZoneInfo。"""
    if sys.platform != "win32":
        return None
    try:
        import winreg
        with winreg.OpenKey(
            winreg.HKEY_LOCAL_MACHINE,
            r"SYSTEM\CurrentControlSet\Control\TimeZoneInformation",
        ) as key:
            win_tz, _ = winreg.QueryValueEx(key, "TimeZoneKeyName")
        iana = _WINDOWS_TZ_TO_IANA.get(str(win_tz or "").strip())
        if iana:
            return ZoneInfo(iana)
    except Exception:
        pass
    return None


def timezone():
    try:
        name = load_config().get("timezone", "local")
        if name and name != "local":
            return ZoneInfo(name)
    except (OSError, ValueError, ZoneInfoNotFoundError):
        pass
    # datetime.astimezone().tzinfo is normally a fixed UTC offset, so using it
    # for a future deadline can be wrong after a daylight-saving transition.
    for name in (os.environ.get("TZ"),):
        if name and not name.startswith(":"):
            try:
                return ZoneInfo(name)
            except (OSError, ValueError, ZoneInfoNotFoundError):
                pass
    win_tz = _windows_iana_timezone()
    if win_tz is not None:
        return win_tz
    localtime = Path("/etc/localtime")
    try:
        target = localtime.resolve()
        marker = "/zoneinfo/"
        if marker in str(target):
            return ZoneInfo(str(target).split(marker, 1)[1])
        if localtime.is_file():
            with localtime.open("rb") as source:
                return ZoneInfo.from_file(source, key="local")
    except (OSError, ValueError, ZoneInfoNotFoundError):
        pass
    return dt.datetime.now().astimezone().tzinfo
