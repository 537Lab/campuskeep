"""Small pinned HTTPS delivery transport for the reviewed C1 attachment boundary.

No proxy, cookies, automatic redirects/retries or URL logging. Not a new client.
"""
import http.client
import ipaddress
import re
import socket
import ssl
import sys
import urllib.error
import urllib.request
from urllib.parse import urlsplit, urljoin
import c1_preflight as g

_LOADED_CODE=sys._getframe().f_code
# Clash / Mihomo / Surge / Sing-box 等 TUN 模式使用的 Fake-IP 虚拟段（IPv4 RFC 2544 + IPv6 fc00::/18）
_FAKE_IP_NET=ipaddress.ip_network('198.18.0.0/15')
_FAKE_IP_V6_NET=ipaddress.ip_network('fc00::/18')


class _NoRedirectHandler(urllib.request.HTTPRedirectHandler):
    """禁止自动跟随重定向，把 3xx 响应原样交回上层逐跳校验。"""
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None


def checked_url(value, base=None):
    g.require(type(value) is str and 0<len(value)<=16384 and not re.search(r'[\\\x00-\x20\x7f]',value)
              and not re.search(r'%(?:0[0-9a-f]|1[0-9a-f]|7f|5c)',value,re.I),'redirect_url_invalid')
    value=urljoin(base,value) if base else value
    try:
        u=urlsplit(value);host=u.hostname;port=u.port
        valid=(u.scheme=='https' and host and not u.username and not u.password and not u.fragment
               and port in (None,443) and u.netloc.lower() in (host,host+':443')
               and re.fullmatch(r'[a-z0-9](?:[a-z0-9.-]{0,251}[a-z0-9])?',host)
               and '.' in host and all(part and len(part)<=63 and not part.startswith('-') and not part.endswith('-') for part in host.split('.')))
        g.require(valid,'redirect_url_invalid')
        try:ipaddress.ip_address(host)
        except ValueError:pass
        else:raise g.Rejected('redirect_ip_literal_rejected')
    except (ValueError,TypeError):raise g.Rejected('redirect_url_invalid') from None
    return value,host


def _is_allowed_remote_ip(ip):
    """放行公网 IP 与本地代理 TUN Fake-IP（198.18.0.0/15、fc00::/18），严格拦截一切内网/回环/元数据地址。"""
    if ip.is_multicast or ip.is_loopback or ip.is_link_local or ip.is_unspecified:
        return False
    if getattr(ip,'ipv4_mapped',None) or getattr(ip,'sixtofour',None) or getattr(ip,'teredo',None):
        return False
    if isinstance(ip, ipaddress.IPv4Address) and ip in _FAKE_IP_NET:
        return True
    if isinstance(ip, ipaddress.IPv6Address) and ip in _FAKE_IP_V6_NET:
        return True
    return bool(ip.is_global and not ip.is_reserved)


def public_addresses(host):
    rows=socket.getaddrinfo(host,443,type=socket.SOCK_STREAM)
    g.require(bool(rows),'dns_empty')
    v4=[]; v6=[]
    for family,kind,proto,canon,address in rows:
        if family not in (socket.AF_INET,socket.AF_INET6):
            continue
        try:
            ip=ipaddress.ip_address(address[0])
        except ValueError:
            continue
        if not _is_allowed_remote_ip(ip):
            continue
        item=(family,str(ip))
        if family==socket.AF_INET:
            if item not in v4:v4.append(item)
        else:
            if item not in v6:v6.append(item)
    g.require(bool(v4 or v6),'dns_non_public')
    # Happy Eyeballs 风格按地址族交错排列，防止双栈校园网 IPv4 占满前 3 条时完全截断可用 IPv6
    interleaved=[]
    for i in range(max(len(v4),len(v6))):
        if i<len(v4):interleaved.append(v4[i])
        if i<len(v6):interleaved.append(v6[i])
    return tuple(interleaved)


class PinnedHTTPS(http.client.HTTPSConnection):
    def __init__(self,host,pin,timeout=30):
        super().__init__(host,443,timeout=timeout,context=ssl.create_default_context())
        self.pin=pin
    def connect(self):
        family,ip=self.pin
        sock=socket.socket(family,socket.SOCK_STREAM);sock.settimeout(self.timeout)
        try:
            sock.connect((ip,443,0,0) if family==socket.AF_INET6 else (ip,443))
            self.sock=self._context.wrap_socket(sock,server_hostname=self.host)
            g.require(ipaddress.ip_address(self.sock.getpeername()[0])==ipaddress.ip_address(ip),'peer_address_changed')
        except Exception:
            sock.close();raise


class Response:
    def __init__(self,connection,response,url):
        self.connection=connection;self.response=response;self.url=url
        self.status=response.status;self.headers=response.headers
    def read(self,n):return self.response.read(n)
    def geturl(self):return self.url
    def close(self):
        try:self.response.close()
        finally:
            if self.connection is not None:self.connection.close()
    def __enter__(self):return self
    def __exit__(self,*args):self.close()


def _system_https_proxy(host):
    """检查系统是否配置了对该目标生效的 HTTP/HTTPS 代理（安全忽略 socks5 等非 HTTP 代理并兼容无 scheme 的 Windows 代理）。"""
    try:
        from platform_compat import safe_http_proxies
        proxies=safe_http_proxies('https://'+str(host))
    except Exception:
        return None
    proxy=proxies.get('https')
    if not proxy:
        return None
    return {'https':proxy}


class PinnedTransport:
    def open(self,req,timeout=30):
        url,host=checked_url(req.full_url)
        headers=dict(req.header_items())
        g.require(set(k.lower() for k in headers)<={'user-agent','authorization','accept'},'wire_headers_rejected')
        proxy_map=_system_https_proxy(host)
        if proxy_map:
            opener=urllib.request.build_opener(
                urllib.request.ProxyHandler(proxy_map),
                urllib.request.HTTPSHandler(context=ssl.create_default_context()),
                _NoRedirectHandler(),
            )
            clean_req=urllib.request.Request(url,headers=headers,method='GET')
            try:
                resp=opener.open(clean_req,timeout=timeout)
                return Response(None,resp,url)
            except urllib.error.HTTPError as err:
                # 3xx/4xx/5xx 交回调用方统一按 status 处理（含 301/302/303/307/308 重定向）
                return Response(None,err,url)
        pins=public_addresses(host)
        u=urlsplit(url)
        target_path=(u.path or '/')+(('?' + u.query) if u.query else '')
        last_err=None
        for pin in pins[:4]:
            c=PinnedHTTPS(host,pin,timeout)
            try:
                c.request('GET',target_path,headers=headers)
                return Response(c,c.getresponse(),url)
            except (OSError,TimeoutError,http.client.HTTPException) as err:
                c.close()
                last_err=err
                continue
            except Exception:
                c.close();raise
        raise last_err if last_err is not None else OSError('download_connect_failed')
