import re, shutil, socket, subprocess

def _netbios_name(ip):
    if not shutil.which('nmblookup'):
        return ''
    try:
        p=subprocess.run(['nmblookup','-A',str(ip)],capture_output=True,text=True,timeout=2,check=False)
    except (OSError,subprocess.TimeoutExpired):
        return ''
    if p.returncode not in (0,1):
        return ''
    for line in (p.stdout or '').splitlines():
        m=re.match(r'^\s*([A-Za-z0-9_.-]{1,15})\s+<(?:00|20)>\s+-\s+(.*)$',line)
        if m and '<GROUP>' not in m.group(2) and '<ACTIVE>' in m.group(2):
            name=m.group(1)
            if name.upper() not in ('WORKGROUP','MSHOME'):
                return name
    return ''

def _hostname(ip):
    name=_netbios_name(ip)
    if name:return name
    try:
        reverse=socket.gethostbyaddr(ip)[0]
        return reverse.split('.')[0]
    except OSError:
        return ''

def discover_clients(lan_interface=None,reachable_only=True):
    try:
        out=subprocess.run(['ip','neigh','show'],capture_output=True,text=True,check=False,timeout=3).stdout
    except (OSError,subprocess.TimeoutExpired):
        return []
    result=[]
    for line in out.splitlines():
        m=re.match(r'(?P<ip>\S+)\s+dev\s+(?P<dev>\S+)(?:\s+lladdr\s+(?P<mac>[0-9a-fA-F:]{17}))?\s+(?P<state>\S+)',line)
        if not m or not m.group('mac') or ':' in m.group('ip'):continue
        if lan_interface and m.group('dev')!=lan_interface:continue
        state=m.group('state').upper()
        if reachable_only and state!='REACHABLE':continue
        ip=m.group('ip')
        result.append({'ip':ip,'interface':m.group('dev'),'mac':m.group('mac').lower(),'state':state,'hostname':_hostname(ip)})
    return list({x['ip']:x for x in result}.values())
