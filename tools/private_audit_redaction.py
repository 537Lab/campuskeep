#!/usr/bin/env python3
"""Conservative offline redaction for derived audit/inspection copies.

来源原件保留于私有目录；派生诊断中 URL 只保留协议和域名。
Never use redacted copies as executable download instructions.
"""
import re
from urllib.parse import urlsplit

URL = re.compile(r'https?://[^\s<>"\'\\]+', re.I)
SECRET_KEY = re.compile(r'^(?:authorization|cookie|set-cookie|token|access_token|refresh_token|verifier|signature|secret|password|x-amz-signature)$', re.I)

def redact(value):
    if isinstance(value, dict):
        return {key: '[REDACTED]' if SECRET_KEY.fullmatch(str(key)) else redact(item) for key,item in value.items()}
    if isinstance(value, list):
        return [redact(item) for item in value]
    if not isinstance(value, str):
        return value
    def origin(match):
        try:
            parsed=urlsplit(match.group())
            host=parsed.hostname
            return parsed.scheme.lower()+'://'+host+'/[REDACTED_URL]' if host else '[REDACTED_URL]'
        except ValueError:
            return '[REDACTED_URL]'
    value=URL.sub(origin,value)
    value=re.sub(r'\bBearer\s+[^\s"\'<>]+','Bearer [REDACTED]',value,flags=re.I)
    return re.sub(r'((?:verifier|access_token|token|signature|x-amz-signature)\s*(?:=|%3d)\s*)[^\s&"\'<>]+',r'\1[REDACTED]',value,flags=re.I)
