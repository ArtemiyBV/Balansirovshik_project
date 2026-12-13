import ipaddress,re,shutil,subprocess
class RoutingError(RuntimeError):pass
class LinuxRouter:
    def __init__(self,dry_run=False):self.dry_run=bool(dry_run);self.last_commands=[]
    def _run(self,cmd,check=True):
        cmd=[str(x) for x in cmd];self.last_commands.append(cmd)
        if self.dry_run:return ''
        if not shutil.which(cmd[0]):raise RoutingError('Не найдена системная команда: '+cmd[0])
        p=subprocess.run(cmd,capture_output=True,text=True,check=False,timeout=10)
        if check and p.returncode:raise RoutingError(f"{' '.join(cmd)}: {(p.stderr or p.stdout).strip() or p.returncode}")
        return p.stdout.strip()
    def ip(self,*args,check=True):return self._run(['ip',*args],check)
    def enable_forwarding(self):self._run(['sysctl','-w','net.ipv4.ip_forward=1'])
    def setup_wan_table(self,wan):
        iface=str(wan['interface']);table=int(wan['table']);gateway=str(wan.get('gateway','auto'))
        if not re.fullmatch(r'[A-Za-z0-9_.:-]{1,15}',iface):raise RoutingError('Некорректное имя интерфейса')
        if gateway.lower() in ('auto','dhcp',''):
            defaults=self.ip('-4','route','show','default','dev',iface,check=False)
            m=re.search(r'\bvia\s+(\d+(?:\.\d+){3})',defaults)
            if not m:raise RoutingError(f'Не найден DHCP-шлюз для {iface}; проверьте адрес и маршрут провайдера')
            gateway=m.group(1)
        gw=ipaddress.IPv4Address(gateway)
        addrout=self.ip('-o','-4','addr','show','dev',iface,check=False)
        match=re.search(r'\binet\s+(\d+(?:\.\d+){3}/\d+)',addrout)
        if not match:raise RoutingError(f'На {iface} нет IPv4-адреса для таблицы {table}')
        iface_addr=ipaddress.ip_interface(match.group(1))
        if gw not in iface_addr.network:
            raise RoutingError(f'Шлюз {gw} не входит в подсеть {iface_addr.network} интерфейса {iface}; маршрут не изменён')
        self.ip('-4','route','replace',str(iface_addr.network),'dev',iface,'scope','link','src',str(iface_addr.ip),'table',table)
        self.ip('-4','route','replace','default','via',str(gw),'dev',iface,'table',table)
        return str(gw)
    def set_client_wan(self,client_ip,wan):
        addr=ipaddress.ip_address(client_ip)
        if addr.version!=4 or addr.is_unspecified or addr.is_multicast:raise RoutingError('Нужен обычный IPv4 клиента')
        table=int(wan['table']);priority=10000+table
        rules=self.ip('-4','rule','show',check=False)
        for line in rules.splitlines():
            m=re.match(r'\s*(\d+):\s+from\s+(\S+).*\blookup\s+(\d+)\b',line)
            if m and m.group(2).split('/')[0]==str(addr) and 10000<=int(m.group(1))<11000:
                self.ip('-4','rule','del','priority',m.group(1),check=False)
        self.ip('-4','rule','add','from',str(addr),'priority',priority,'lookup',table)
        return {'client_ip':str(addr),'table':table,'priority':priority,'dry_run':self.dry_run}
    def remove_client_rules(self,client_ip):
        addr=ipaddress.ip_address(client_ip);rules=self.ip('-4','rule','show',check=False)
        for line in rules.splitlines():
            m=re.match(r'\s*(\d+):\s+from\s+(\S+).*\blookup\s+(\d+)\b',line)
            if m and m.group(2).split('/')[0]==str(addr) and 10000<=int(m.group(1))<11000:self.ip('-4','rule','del','priority',m.group(1),check=False)
    def verify_client_rule(self,client_ip,table):
        rules=self.ip('-4','rule','show',check=False)
        return any(f'from {client_ip}' in x and f'lookup {int(table)}' in x for x in rules.splitlines())
    def show_state(self):
        return {'rules':self.ip('-4','rule','show',check=False),'routes':self.ip('-4','route','show',check=False),'forwarding':self._run(['sysctl','-n','net.ipv4.ip_forward'],check=False)}
