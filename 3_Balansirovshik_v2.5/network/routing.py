import re
import subprocess

class RoutingError(RuntimeError): pass

class LinuxRouter:
    def __init__(self,dry_run=False): self.dry_run=dry_run
    def _run(self,cmd,check=True):
        if self.dry_run:
            return ""
        p=subprocess.run(cmd,capture_output=True,text=True,check=False)
        if check and p.returncode: raise RoutingError(f"{' '.join(cmd)}: {p.stderr.strip()}")
        return p.stdout.strip()
    def ip(self,*args,check=True): return self._run(["ip",*map(str,args)],check)
    def enable_forwarding(self):
        if self.dry_run: return
        p=subprocess.run(["sysctl","-w","net.ipv4.ip_forward=1"],capture_output=True,text=True)
        if p.returncode: raise RoutingError(p.stderr.strip())
    def setup_wan_table(self,wan):
        iface=wan["interface"]; table=int(wan["table"]); gateway=str(wan.get("gateway","auto"))
        if gateway.lower() in ("auto","dhcp",""):
            out=self.ip("-4","route","show","default","dev",iface,check=False)
            m=re.search(r"\bvia\s+(\d+(?:\.\d+){3})",out)
            if not m: raise RoutingError(f"Не найден шлюз для {iface}")
            gateway=m.group(1)
        self.ip("route","replace","default","via",gateway,"dev",iface,"table",table)
        return gateway
    def set_client_wan(self,client_ip,wan):
        table=int(wan["table"]); priority=10000 + table
        rules=self.ip("-4","rule","show",check=False)
        for line in rules.splitlines():
            m=re.match(r"\s*(\d+):\s+from\s+(\S+).*\blookup\s+(\d+)\b",line)
            if m and m.group(2).split("/")[0]==client_ip and 10000<=int(m.group(1))<11000:
                self.ip("-4","rule","del","priority",m.group(1),check=False)
        self.ip("-4","rule","add","from",client_ip,"priority",priority,"lookup",table)
    def show_rules(self): return self.ip("-4","rule","show",check=False)
