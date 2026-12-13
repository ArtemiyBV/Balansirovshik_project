import ipaddress,re,shutil,subprocess
from pathlib import Path
class RoutingError(RuntimeError): pass
class LinuxRouter:
    def __init__(self,dry_run=False): self.dry_run=bool(dry_run); self.last_commands=[]
    def _run(self,cmd,check=True):
        cmd=[str(x) for x in cmd]; self.last_commands.append(cmd)
        if self.dry_run: return ''
        if not shutil.which(cmd[0]): raise RoutingError('Не найдена системная команда: '+cmd[0])
        p=subprocess.run(cmd,capture_output=True,text=True,check=False)
        if check and p.returncode: raise RoutingError(f"{' '.join(cmd)}: {(p.stderr or p.stdout).strip() or p.returncode}")
        return p.stdout.strip()
    def ip(self,*args,check=True): return self._run(['ip',*args],check)
    def enable_forwarding(self): self._run(['sysctl','-w','net.ipv4.ip_forward=1'])
    def setup_wan_table(self,wan):
        iface=str(wan['interface']); table=int(wan['table']); gateway=str(wan.get('gateway','auto'))
        if not re.fullmatch(r'[A-Za-z0-9_.:-]{1,15}',iface): raise RoutingError('Некорректное имя интерфейса')
        if gateway.lower() in ('auto','dhcp',''):
            out=self.ip('-4','route','show','default','dev',iface,check=False); m=re.search(r'\bvia\s+(\d+(?:\.\d+){3})',out)
            if not m: raise RoutingError(f'Не найден шлюз для {iface}')
            gateway=m.group(1)
        ipaddress.IPv4Address(gateway)
        self.ip('-4','route','replace','default','via',gateway,'dev',iface,'onlink','table',table)
        
        connected=self.ip('-4','route','show','dev',iface,check=False)
        for line in connected.splitlines():
            if 'proto kernel' in line and 'scope link' in line and 'src ' in line:
                prefix=line.split()[0]
                self.ip('-4','route','replace',prefix,'dev',iface,'scope','link','table',table)
                break
        return gateway
    def set_client_wan(self,client_ip,wan):
        addr=ipaddress.ip_address(client_ip)
        if addr.version!=4 or addr.is_unspecified or addr.is_multicast: raise RoutingError('Нужен обычный IPv4 клиента')
        table=int(wan['table']); priority=10000+table
        rules=self.ip('-4','rule','show',check=False)
        for line in rules.splitlines():
            m=re.match(r'\s*(\d+):\s+from\s+(\S+).*\blookup\s+(\d+)\b',line)
            if m and m.group(2).split('/')[0]==str(addr) and 10000<=int(m.group(1))<11000:
                self.ip('-4','rule','del','priority',m.group(1),check=False)
        self.ip('-4','rule','add','from',str(addr),'priority',priority,'lookup',table)
        return {'client_ip':str(addr),'table':table,'priority':priority,'dry_run':self.dry_run}
    def remove_client_rules(self,client_ip):
        addr=ipaddress.ip_address(client_ip); rules=self.ip('-4','rule','show',check=False)
        for line in rules.splitlines():
            m=re.match(r'\s*(\d+):\s+from\s+(\S+).*\blookup\s+(\d+)\b',line)
            if m and m.group(2).split('/')[0]==str(addr) and 10000<=int(m.group(1))<11000:
                self.ip('-4','rule','del','priority',m.group(1),check=False)
    def verify_client_rule(self,client_ip,table):
        rules=self.ip('-4','rule','show',check=False)
        return any(f'from {client_ip}' in x and f'lookup {int(table)}' in x for x in rules.splitlines())
    def show_state(self):
        return {'rules':self.ip('-4','rule','show',check=False),'routes':self.ip('-4','route','show',check=False),'forwarding':self._run(['sysctl','-n','net.ipv4.ip_forward'],check=False)}
