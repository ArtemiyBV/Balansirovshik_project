import ipaddress
import psutil

def list_interfaces():
    addrs = psutil.net_if_addrs()
    stats = psutil.net_if_stats()
    result = []
    for name, addresses in addrs.items():
        st = stats.get(name)
        ipv4 = []
        ipv6 = []
        for a in addresses:
            fam = getattr(a.family, "name", str(a.family))
            if fam == "AF_INET": ipv4.append(a.address)
            elif fam == "AF_INET6": ipv6.append(a.address)
        result.append({
            "name": name,
            "up": bool(st.isup) if st else False,
            "speed_mbps": st.speed if st and st.speed > 0 else 0,
            "ipv4": ipv4,
            "ipv6": ipv6,
        })
    return result

def default_routes():
    import subprocess, re
    try:
        out = subprocess.run(["ip", "-4", "route", "show", "default"], capture_output=True, text=True).stdout
    except OSError:
        return []
    routes=[]
    for line in out.splitlines():
        m=re.search(r"default(?: via (\S+))? dev (\S+)", line)
        if m: routes.append({"gateway":m.group(1) or "", "interface":m.group(2), "raw":line})
    return routes

def discover_roles():
    items=list_interfaces(); routes=default_routes()
    default_ifaces={r["interface"] for r in routes}
    candidates=[]
    for x in items:
        score=0; reasons=[]
        if x["up"]: score+=2; reasons.append("link UP")
        if x["name"] in default_ifaces: score+=4; reasons.append("есть default route")
        if any(ipaddress.ip_address(ip).is_private for ip in x["ipv4"]): score+=1; reasons.append("private IPv4")
        candidates.append({**x,"role_score":score,"reasons":reasons})
    wan_candidates=sorted(candidates,key=lambda x:x["role_score"],reverse=True)
    lan_candidates=sorted([x for x in candidates if x["name"] not in default_ifaces],key=lambda x:(x["up"],len(x["ipv4"])),reverse=True)
    return {"interfaces":items,"default_routes":routes,"wan_candidates":wan_candidates,"lan_candidates":lan_candidates}
