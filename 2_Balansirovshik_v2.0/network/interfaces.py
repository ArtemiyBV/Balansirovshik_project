import psutil

def list_interfaces():
    result = []
    addrs = psutil.net_if_addrs()
    stats = psutil.net_if_stats()

    for name, addresses in addrs.items():
        item = {
            "name": name,
            "up": bool(stats.get(name).isup) if name in stats else False,
            "speed_mbps": stats.get(name).speed if name in stats else 0,
            "ipv4": [],
            "ipv6": [],
        }
        for addr in addresses:
            if addr.family.name == "AF_INET":
                item["ipv4"].append(addr.address)
            elif addr.family.name == "AF_INET6":
                item["ipv6"].append(addr.address)
        result.append(item)

    return result

def print_interfaces():
    for item in list_interfaces():
        print(
            f'{item["name"]:16} '
            f'up={str(item["up"]):5} '
            f'speed={item["speed_mbps"]} Mbps '
            f'IPv4={",".join(item["ipv4"])}'
        )
