"""Small pinned HTTPS delivery transport for the reviewed C1 attachment boundary.

No proxy, cookies, automatic redirects/retries or URL logging. Not a new client.
"""
import http.client
import ipaddress
import re
import socket
import ssl
import sys
from urllib.parse import urlsplit, urljoin
import c1_preflight as g

_LOADED_CODE=sys._getframe().f_code

def checked_url(value, base=None):
    g.require(type(value) is str and 0<len(value)<=16384 and not re.search(r'[\\\x00-\x20\x7f]',value)
              and not re.search(r'%(?:0[0-9a-f]|1[0-9a-f]|7f|5c)',value,re.I),'redirect_url_invalid')
    value=urljoin(base,value) if base else value
    try:
        u=urlsplit(value);host=u.hostname;port=u.port
        valid=(u.scheme=='https' and host and not u.username and not u.password and not u.fragment
               and port in (None,443) and u.netloc in (host,host+':443')
               and re.fullmatch(r'[a-z0-9](?:[a-z0-9.-]{0,251}[a-z0-9])?',host)
               and '.' in host and all(part and len(part)<=63 and not part.startswith('-') and not part.endswith('-') for part in host.split('.')))
        g.require(valid,'redirect_url_invalid')
        try:ipaddress.ip_address(host)
        except ValueError:pass
        else:raise g.Rejected('redirect_ip_literal_rejected')
    except (ValueError,TypeError):raise g.Rejected('redirect_url_invalid') from None
    return value,host


def public_addresses(host):
    rows=socket.getaddrinfo(host,443,type=socket.SOCK_STREAM)
    g.require(bool(rows),'dns_empty')
    result=[]
    for family,kind,proto,canon,address in rows:
        ip=ipaddress.ip_address(address[0])
        g.require(ip.is_global and not ip.is_multicast and not ip.is_reserved
                  and not ip.is_loopback and not ip.is_link_local and not ip.is_unspecified
                  and not getattr(ip,'ipv4_mapped',None) and not getattr(ip,'sixtofour',None) and not getattr(ip,'teredo',None),'dns_non_public')
        g.require(family in (socket.AF_INET,socket.AF_INET6),'dns_family_rejected')
        if (family,str(ip)) not in result:result.append((family,str(ip)))
    return tuple(result)


class PinnedHTTPS(http.client.HTTPSConnection):
    def __init__(self,host,pin,timeout=10):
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
        self.response.close();self.connection.close()
    def __enter__(self):return self
    def __exit__(self,*args):self.close()


class PinnedTransport:
    def open(self,req,timeout=10):
        url,host=checked_url(req.full_url)
        pins=public_addresses(host) # all returned addresses checked; connect one, no retry
        c=PinnedHTTPS(host,pins[0],timeout)
        u=urlsplit(url)
        try:
            headers=dict(req.header_items())
            g.require(set(k.lower() for k in headers)<={'user-agent','authorization','accept'},'wire_headers_rejected')
            c.request('GET',(u.path or '/')+(('?' + u.query) if u.query else ''),headers=headers)
            return Response(c,c.getresponse(),url)
        except Exception:
            c.close();raise
