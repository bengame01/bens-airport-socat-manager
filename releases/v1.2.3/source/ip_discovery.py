"""Public address discovery, read-only; never sends relay data or pairing secrets."""
import http.client
import ipaddress
import json
from pathlib import Path
import ssl
import subprocess

def public_ip(value, version=None):
    try:
        a = ipaddress.ip_address(value.strip())
        if (not a.is_global or a.is_multicast or a.is_reserved or a.is_loopback
            or a.is_link_local or (a.version == 6 and a.ipv4_mapped)
            or (version is not None and a.version != version)):
            return None
        return str(a)
    except (ValueError, AttributeError, TypeError):
        return None

def local_public_ips():
    try:
        r = subprocess.run(["ip", "-j", "address", "show", "up", "scope", "global"],
                           capture_output=True, text=True, check=True, timeout=3)
        data = json.loads(r.stdout)
        result = set()
        for interface in data:
            for info in interface.get("addr_info", []):
                if info.get("scope") != "global":
                    continue
                flags=set(info.get("flags", []))
                if flags.intersection({"tentative","dadfailed","deprecated","temporary"}) or any(info.get(k) for k in ("tentative","dadfailed","deprecated","temporary")):
                    continue
                if info.get("preferred_life_time") == 0: continue
                a=public_ip(info.get("local"))
                if a: result.add(a)
        return sorted(result)
    except (OSError, subprocess.SubprocessError, ValueError, TypeError, AttributeError):
        return []

def aws_machine():
    # Only contact AWS link-local metadata on a locally identified AWS machine.
    for path in ("/sys/class/dmi/id/sys_vendor","/sys/class/dmi/id/product_name","/sys/hypervisor/uuid"):
        try:
            s=Path(path).read_text()[:256].strip().lower()
            if "amazon ec2" in s or (path.endswith("/uuid") and s.startswith("ec2")):
                return True
        except OSError:
            pass
    return False

def aws_public_ipv4():
    if not aws_machine():return None
    conn=None
    try:
        conn=http.client.HTTPConnection("169.254.169.254",80,timeout=2)
        conn.request("PUT","/latest/api/token",headers={"X-aws-ec2-metadata-token-ttl-seconds":"60"})
        res=conn.getresponse()
        if res.status!=200:return None
        token=res.read(4097)
        if not 0<len(token)<=4096 or not all(33<=c<=126 for c in token):return None
        conn.close()
        conn=http.client.HTTPConnection("169.254.169.254",80,timeout=2)
        conn.request("GET","/latest/meta-data/public-ipv4",headers={"X-aws-ec2-metadata-token":token.decode("ascii")})
        res=conn.getresponse()
        if res.status!=200:return None
        return public_ip(res.read(129).decode("ascii"),4)
    except (OSError, http.client.HTTPException, UnicodeError, ValueError):
        return None
    finally:
        if conn:conn.close()

def external_ip():
    # Direct HTTPS, system trust store, no proxy, redirects or custom headers.
    # The provider sees source IP, as with any HTTPS request. No other data sent.
    for host,version in (("api.ipify.org",4),("api6.ipify.org",6)):
        conn=None
        try:
            conn=http.client.HTTPSConnection(host,443,timeout=3,context=ssl.create_default_context())
            conn.request("GET","/")
            res=conn.getresponse()
            if res.status!=200:continue
            address=public_ip(res.read(129).decode("ascii"),version)
            if address:return address
        except (OSError, http.client.HTTPException, UnicodeError, ValueError):
            pass
        finally:
            if conn:conn.close()
    return None

def discover(allow_external=True):
    """Return (address, source); ambiguous addresses deliberately require manual choice."""
    local=local_public_ips()
    v4=[a for a in local if ":" not in a]
    v6=[a for a in local if ":" in a]
    if len(v4)==1:return v4[0],"本機網卡"
    if len(v4)>1:return None,"多個公網 IPv4，需選擇"
    aws=aws_public_ipv4()
    if aws:return aws,"AWS IMDSv2"
    if len(v6)==1:return v6[0],"本機網卡"
    if len(v6)>1:return None,"多個公網 IPv6，需選擇"
    if allow_external:
        print("未發現本機公網地址，透過 HTTPS ipify 查詢出口 IP（只傳送一般 HTTPS 請求）。",flush=True)
        address=external_ip()
        if address:return address,"HTTPS 出口 IP（NAT 下未必可由外部連入）"
    return None,"未能自動偵測公網 IP"
