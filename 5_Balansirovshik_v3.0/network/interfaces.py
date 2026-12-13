import ipaddress, re, subprocess, psutil

def list_interfaces():
    addrs=psutil.net_if_addrs(); stats=psutil.net_if_stats(); out=[]
    for name, vals in addrs.items():
        st=stats.get(name); ipv4=[]; ipv6=[]
        for a in vals:
            fam=getattr(a.family,'name',str(a.family))
            if fam=='AF_INET': ipv4.append(a.address)
            elif fam=='AF_INET6': ipv6.append(a.address)
        out.append({'name':name,'up':bool(st.isup) if st else False,'speed_mbps':st.speed if st and st.speed>0 else 0,'ipv4':ipv4,'ipv6':ipv6})
    return out

def default_routes():
    try: out=subprocess.run(['ip','-4','route','show','default'],capture_output=True,text=True,check=False).stdout
    except OSError: return []
    result=[]
    for line in out.splitlines():
        m=re.search(r'default(?: via (\S+))? dev (\S+)(?: proto (\S+))?(?: metric (\d+))?',line)
        if m: result.append({'gateway':m.group(1) or '','interface':m.group(2),'proto':m.group(3) or '','metric':int(m.group(4) or 0),'raw':line})
    return result

def route_for_interface(iface):
    try: out=subprocess.run(['ip','-4','route','show','dev',iface],capture_output=True,text=True,check=False).stdout
    except OSError: return []
    return out.splitlines()

def discover_roles():
    items=list_interfaces(); routes=default_routes(); default_ifaces={r['interface'] for r in routes}; candidates=[]
    for x in items:
        score=(2 if x['up'] else 0)+(4 if x['name'] in default_ifaces else 0)+(1 if any(ipaddress.ip_address(ip).is_private for ip in x['ipv4']) else 0)
        candidates.append({**x,'role_score':score,'reasons':(['link UP'] if x['up'] else [])+(['есть default route'] if x['name'] in default_ifaces else [])+(['private IPv4'] if any(ipaddress.ip_address(ip).is_private for ip in x['ipv4']) else [])})
    return {'interfaces':items,'default_routes':routes,'wan_candidates':sorted(candidates,key=lambda x:x['role_score'],reverse=True),'lan_candidates':sorted([x for x in candidates if x['name'] not in default_ifaces],key=lambda x:(x['up'],len(x['ipv4'])),reverse=True)}
