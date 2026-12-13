import re
import socket
import subprocess

def discover_clients(lan_interface=None, reachable_only=True):
    try:
        proc=subprocess.run(["ip","neigh","show"],capture_output=True,text=True,check=False)
    except OSError:
        return []
    clients=[]
    for line in proc.stdout.splitlines():
        m=re.match(r"(?P<ip>\S+)\s+dev\s+(?P<dev>\S+)(?:\s+lladdr\s+(?P<mac>[0-9a-fA-F:]{17}))?\s+(?P<state>\S+)",line)
        if not m or not m.group("mac") or ":" in m.group("ip"): continue
        if lan_interface and m.group("dev") != lan_interface: continue
        state=m.group("state").upper()
        if reachable_only and state != "REACHABLE": continue
        ip=m.group("ip")
        try: hostname=socket.gethostbyaddr(ip)[0]
        except (OSError, socket.herror): hostname=""
        clients.append({"ip":ip,"interface":m.group("dev"),"mac":m.group("mac").lower(),"state":state,"hostname":hostname})
    return list({c["ip"]:c for c in clients}.values())
