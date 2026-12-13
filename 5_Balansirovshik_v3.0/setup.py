import argparse, ipaddress, os, re, shutil, subprocess, sys, tempfile
from pathlib import Path
import yaml

ROOT = Path(__file__).resolve().parent
CONFIG = ROOT / 'config.yaml'
VERSION = '3.0.0'
NETPLAN = Path('/etc/netplan/99-balansirovshik.yaml')
DNSMASQ = Path('/etc/dnsmasq.d/balansirovshik.conf')
NFT = Path('/etc/nftables.d/balansirovshik.nft')

def run(cmd, check=False, timeout=30):
    try:
        p = subprocess.run([str(x) for x in cmd], capture_output=True, text=True, timeout=timeout)
    except (OSError, subprocess.TimeoutExpired) as exc:
        if check: raise RuntimeError(f"Команда {' '.join(map(str, cmd))}: {exc}")
        return subprocess.CompletedProcess(cmd, 127, '', str(exc))
    if check and p.returncode:
        raise RuntimeError((p.stderr or p.stdout or f'код {p.returncode}').strip())
    return p

def get_ifaces():
    try:
        import psutil
        result = {}
        for name, vals in psutil.net_if_addrs().items():
            st = psutil.net_if_stats().get(name)
            ips = [a.address for a in vals if getattr(a.family, 'name', '') == 'AF_INET']
            result[name] = {'up': bool(st.isup) if st else False, 'ips': ips}
        return result
    except ImportError:
        links = run(['ip', '-o', 'link', 'show']).stdout.splitlines()
        result = {}
        for line in links:
            m = re.match(r'\d+:\s+([^:]+):\s+<([^>]*)>', line)
            if not m:
                continue
            name = m.group(1).split('@')[0]
            flags = m.group(2).split(',')
            addr_out = run(['ip', '-o', '-4', 'addr', 'show', 'dev', name]).stdout
            ips = re.findall(r'\binet\s+(\d+\.\d+\.\d+\.\d+)', addr_out)
            result[name] = {'up': 'UP' in flags, 'ips': ips}
        return result

def defaults():
    return run(['ip', '-4', 'route', 'show', 'default']).stdout.splitlines()

def load_config():
    try: cfg = yaml.safe_load(CONFIG.read_text(encoding='utf-8')) or {}
    except (OSError, yaml.YAMLError) as exc: raise ValueError(f'config.yaml: {exc}')
    cfg.setdefault('lan', {}); cfg.setdefault('wan', []); cfg.setdefault('settings', {})
    cfg.setdefault('clients', {}).setdefault('assignments', {})
    cfg.setdefault('app', {})['version'] = VERSION
    return cfg

def validate(cfg, found=None):
    lan = cfg['lan']; iface = lan.get('interface')
    if not iface or iface == 'lo': raise ValueError('Укажите корректный lan.interface')
    try: lanif = ipaddress.ip_interface(lan['address'])
    except Exception: raise ValueError('lan.address должен быть IPv4/CIDR')
    if lanif.version != 4: raise ValueError('Поддерживается только IPv4')
    lan['subnet'] = str(lanif.network)
    dhcp = lan.setdefault('dhcp', {})
    if dhcp.get('enabled', True):
        try: start, end = ipaddress.ip_address(dhcp['start']), ipaddress.ip_address(dhcp['end'])
        except Exception: raise ValueError('Неверный DHCP-пул')
        if start.version != 4 or end.version != 4 or start not in lanif.network or end not in lanif.network or int(start) > int(end):
            raise ValueError('DHCP-пул должен быть внутри LAN-подсети и start <= end')
        if lanif.ip in (start, end): raise ValueError('IP роутера не должен входить в DHCP-пул')
    if not cfg['wan']: raise ValueError('Не настроен ни один WAN')
    seen_i, seen_t, seen_n = set(), set(), set()
    for idx, w in enumerate(cfg['wan'], 1):
        wi, wn = w.get('interface'), w.get('name', f'ISP{idx}')
        if not wi or wi == 'lo' or wi == iface or wi in seen_i: raise ValueError(f'WAN{idx}: неверный или повторяющийся интерфейс')
        if wn in seen_n: raise ValueError(f'Повторяется имя WAN: {wn}')
        try: table = int(w['table']); metric = int(w.get('metric', idx * 10))
        except Exception: raise ValueError(f'WAN{idx}: table/metric должны быть числами')
        if not 1 <= table <= 252 or table in seen_t: raise ValueError(f'WAN{idx}: table должна быть уникальной, 1..252')
        if not 1 <= metric <= 32765: raise ValueError(f'WAN{idx}: metric должна быть 1..32765')
        method = w.get('method', 'dhcp')
        if method not in ('dhcp', 'static'): raise ValueError(f'WAN{idx}: method только dhcp/static')
        if method == 'static':
            try:
                if ipaddress.ip_interface(w['address']).version != 4: raise ValueError()
                ipaddress.IPv4Address(w['gateway'])
            except Exception: raise ValueError(f'WAN{idx}: неверные static address/gateway')
        w.update(name=wn, table=table, metric=metric)
        seen_i.add(wi); seen_t.add(table); seen_n.add(wn)
    mg = cfg.get('management', {})
    if mg:
        try: maddr = ipaddress.ip_interface(mg['address'])
        except Exception: raise ValueError('management.address должен быть IPv4/CIDR')
        if maddr.version != 4 or mg.get('interface') not in seen_i: raise ValueError('management должен указывать на WAN и IPv4/CIDR')
    if found is not None:
        missing = [x for x in [iface] + [w['interface'] for w in cfg['wan']] if x not in found]
        if missing: raise ValueError('Не найдены интерфейсы: ' + ', '.join(missing))
    return True

def build_netplan(cfg):
    eths = {}
    lan = cfg['lan']
    eths[lan['interface']] = {'dhcp4': False, 'dhcp6': False, 'addresses': [lan['address']]}
    management = cfg.get('management', {})
    for w in cfg['wan']:
        if w.get('method', 'dhcp') == 'static':
            item = {'dhcp4': False, 'dhcp6': False, 'addresses': [w['address']],
                    'routes': [{'to': '0.0.0.0/0', 'via': w['gateway'], 'metric': w['metric']}]}
        else:
            item = {'dhcp4': True, 'dhcp6': False, 'dhcp4-overrides': {'route-metric': w['metric']}}
        if management and management.get('interface') == w['interface']:
            item.setdefault('addresses', [])
            if management['address'] not in item['addresses']: item['addresses'].append(management['address'])
        eths[w['interface']] = item
    return {'network': {'version': 2, 'renderer': 'networkd', 'ethernets': eths}}

def build_dnsmasq(cfg):
    l, d = cfg['lan'], cfg['lan']['dhcp']
    gateway = str(ipaddress.ip_interface(l['address']).ip)
    return (f"interface={l['interface']}\nbind-dynamic\n"
            f"dhcp-range={d['start']},{d['end']},{d.get('lease_time','12h')}\n"
            f"dhcp-option=3,{gateway}\ndhcp-option=6,1.1.1.1,8.8.8.8\n")

def build_nft(cfg):
    lan, subnet = cfg['lan']['interface'], cfg['lan']['subnet']
    lines = ['table inet balansirovshik {', ' chain forward {',
             '  type filter hook forward priority filter; policy accept;']
    for w in cfg['wan']:
        lines.append(f'  iifname "{lan}" oifname "{w["interface"]}" accept')
    lines += ['  ct state established,related accept', ' }', ' chain postrouting {',
              '  type nat hook postrouting priority srcnat; policy accept;',
              f'  ip saddr {subnet} masquerade', ' }', '}']
    return '\n'.join(lines) + '\n'

def build_sysctl():
    return 'net.ipv4.ip_forward=1\nnet.ipv4.conf.all.rp_filter=0\nnet.ipv4.conf.default.rp_filter=0\n'

def atomic_write(path, data):
    path = Path(path); path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(path.name + '.balansirovshik.tmp')
    tmp.write_text(data, encoding='utf-8'); os.replace(tmp, path)

def backup(reason):
    p = run([sys.executable, str(ROOT / 'backup.py'), '--reason', reason])
    if p.returncode: raise RuntimeError('Backup failed: ' + (p.stderr or p.stdout))
    return p.stdout.strip().splitlines()[-1]

def preflight(cfg):
    with tempfile.TemporaryDirectory(prefix='balans261-') as tmp:
        tmp = Path(tmp)
        np = tmp / '99-balansirovshik.yaml'
        np.write_text(yaml.safe_dump(build_netplan(cfg), sort_keys=False), encoding='utf-8')
        dns = tmp / 'dnsmasq.conf'; dns.write_text(build_dnsmasq(cfg), encoding='utf-8')
        nft = tmp / 'rules.nft'; nft.write_text(build_nft(cfg), encoding='utf-8')
        if shutil.which('dnsmasq'):
            p = run(['dnsmasq', '--test', '--conf-file=' + str(dns)])
            if p.returncode: raise RuntimeError('dnsmasq validation: ' + (p.stderr or p.stdout))
        if shutil.which('nft'):
            existing = run(['nft', 'list', 'table', 'inet', 'balansirovshik'])
            if existing.returncode == 0:
                nft.write_text('delete table inet balansirovshik\n' + nft.read_text(encoding='utf-8'), encoding='utf-8')
            p = run(['nft', '-c', '-f', str(nft)])
            if p.returncode: raise RuntimeError('nftables validation: ' + (p.stderr or p.stdout))
        if shutil.which('netplan'):
            root = tmp / 'root'; (root / 'etc/netplan').mkdir(parents=True)
            current = Path('/etc/netplan')
            if current.exists():
                for f in current.glob('*.yaml'): shutil.copy2(f, root / 'etc/netplan' / f.name)
            shutil.copy2(np, root / 'etc/netplan' / np.name)
            p = run(['netplan', 'generate', '--root-dir', str(root)])
            if p.returncode: raise RuntimeError('netplan validation: ' + (p.stderr or p.stdout))

def ensure_dependencies():
    required = ['python3-venv', 'python3-pip', 'python3-yaml', 'iproute2', 'iputils-ping', 'netplan.io', 'nftables', 'dnsmasq', 'curl', 'python3-psutil', 'samba-common-bin']
    missing = []
    for package in required:
        if run(['dpkg-query', '-W', '-f=${Status}', package]).returncode != 0 or 'install ok installed' not in run(['dpkg-query', '-W', '-f=${Status}', package]).stdout:
            missing.append(package)
    if missing:
        print('Устанавливаю недостающие системные пакеты:', ', '.join(missing))
        run(['apt-get', 'update'], check=True, timeout=300)
        run(['apt-get', 'install', '-y', *missing], check=True, timeout=600)
    venv = ROOT / '.venv'
    if not (venv / 'bin/python').exists():
        run([sys.executable, '-m', 'venv', str(venv)], check=True, timeout=120)
    py = venv / 'bin/python'
    run([str(py), '-m', 'pip', 'install', '--upgrade', 'pip'], check=True, timeout=300)
    run([str(py), '-m', 'pip', 'install', '-r', str(ROOT / 'requirements.txt')], check=True, timeout=600)
    return py

def install_files(cfg):
    atomic_write('/etc/netplan/99-balansirovshik.yaml', yaml.safe_dump(build_netplan(cfg), sort_keys=False))
    if cfg['lan']['dhcp'].get('enabled', True): atomic_write(DNSMASQ, build_dnsmasq(cfg))
    atomic_write('/etc/sysctl.d/99-balansirovshik.conf', build_sysctl())
    atomic_write(NFT, build_nft(cfg))
    py = ROOT / '.venv/bin/python'
    atomic_write('/etc/systemd/system/balansirovshik-network.service', f'''[Unit]\nDescription=Balansirovshik policy routing\nAfter=network-online.target\nWants=network-online.target\n[Service]\nType=oneshot\nExecStart={py} {ROOT}/scripts/apply-network.py\nRemainAfterExit=yes\n[Install]\nWantedBy=multi-user.target\n''')
    atomic_write('/etc/systemd/system/balansirovshik-nft.service', f'''[Unit]\nDescription=Balansirovshik nftables rules\nAfter=network-pre.target\nBefore=network-online.target\n[Service]\nType=oneshot\nExecStartPre=-/usr/sbin/nft delete table inet balansirovshik\nExecStart=/usr/sbin/nft -f {NFT}\nExecReload=-/usr/sbin/nft delete table inet balansirovshik\nExecReload=/usr/sbin/nft -f {NFT}\nRemainAfterExit=yes\n[Install]\nWantedBy=multi-user.target\n''')
    atomic_write('/etc/systemd/system/balansirovshik.service', f'''[Unit]\nDescription=Balansirovshik 3.0.0 Web and Analyzer\nAfter=network-online.target balansirovshik-network.service\nWants=network-online.target\n[Service]\nType=simple\nWorkingDirectory={ROOT}\nExecStart={py} -m backend.run\nRestart=on-failure\nRestartSec=3\n[Install]\nWantedBy=multi-user.target\n''')
    run(['chmod', '+x', str(ROOT / 'scripts/apply-network.py')], check=True)
    run(['systemctl', 'daemon-reload'], check=True)

def interface_wizard(cfg, found):

    items = list(found.items())
    if not items:
        raise RuntimeError('Не удалось обнаружить сетевые интерфейсы')
    print('Выберите интерфейсы по номерам:')
    for i, (name, info) in enumerate(items, 1):
        print(f" {i}. {name}: {'UP' if info['up'] else 'DOWN'} IP={','.join(info['ips']) or '-'}")
    def choose(prompt, allow_many=False):
        raw = input(prompt).strip()
        try:
            nums = [int(x.strip()) for x in raw.split(',')] if allow_many else [int(raw)]
            if not nums or any(x < 1 or x > len(items) for x in nums) or len(set(nums)) != len(nums):
                raise ValueError()
            return [items[x-1][0] for x in nums]
        except ValueError:
            raise RuntimeError('Некорректный номер интерфейса')
    lan_if = choose('Номер LAN-интерфейса: ')[0]
    wan_ifs = choose('Номера WAN-интерфейсов через запятую: ', True)
    if lan_if in wan_ifs:
        raise RuntimeError('Один интерфейс нельзя одновременно назначить LAN и WAN')
    old_lan = cfg.get('lan', {})
    cfg['lan']['interface'] = lan_if
    if not cfg['lan'].get('address'):
        cfg['lan']['address'] = input('IPv4/CIDR LAN (например 192.168.100.1/24): ').strip()
    new_wans = []
    for i, iface in enumerate(wan_ifs, 1):
        old = next((x for x in cfg.get('wan', []) if x.get('interface') == iface), {})
        name = input(f'Имя WAN для {iface} [{old.get("name", "ISP"+str(i))}]: ').strip() or old.get('name', 'ISP'+str(i))
        table = int(input(f'Таблица маршрутизации [{old.get("table", 100+i)}]: ').strip() or old.get('table', 100+i))
        method = (input(f'Получение адреса для {iface}: DHCP/static [dhcp]: ').strip().lower() or 'dhcp')
        item = {'name': name, 'interface': iface, 'method': method,
                'gateway': 'auto' if method == 'dhcp' else input('Шлюз IPv4: ').strip(),
                'table': table, 'metric': int(old.get('metric', i*10)),
                'capacity_mbps': float(old.get('capacity_mbps', 100))}
        if method == 'static':
            item['address'] = input('Статический IPv4/CIDR: ').strip()
        new_wans.append(item)
    management = cfg.get('management', {})
    if management and management.get('interface') not in wan_ifs:
        raise RuntimeError('Вы исключили management-интерфейс. Чтобы не потерять SSH, мастер не изменил конфигурацию. Добавьте текущий management-интерфейс в WAN или заранее перенесите управление.')
    cfg['wan'] = new_wans
    validate(cfg)
    tmp = CONFIG.with_suffix('.yaml.tmp')
    tmp.write_text(yaml.safe_dump(cfg, allow_unicode=True, sort_keys=False), encoding='utf-8')
    os.replace(tmp, CONFIG)
    print('Конфигурация интерфейсов сохранена. Сеть не применялась; выполните setup.py --check и --plan.')

def main():
    ap = argparse.ArgumentParser(description='Балансировщик 3.0.0')
    ap.add_argument('--check', action='store_true'); ap.add_argument('--plan', action='store_true')
    ap.add_argument('--preflight', action='store_true'); ap.add_argument('--wizard', action='store_true')
    args = ap.parse_args()
    try:
        cfg = load_config(); found = get_ifaces() if shutil.which('ip') else None
        print(f'=== БАЛАНСИРОВЩИК {VERSION} — SETUP ===\nUbuntu Server 22.04 target')
        print('\nИнтерфейсы:')
        for n, x in (found or {}).items(): print(f" {n}: {'UP' if x['up'] else 'DOWN'} IP={','.join(x['ips']) or '-'}")
        print('\nDefault routes:')
        for x in defaults(): print(' ', x)
        validate(cfg, found if not (args.check or args.plan) else None)
        if args.check: print('\nCHECK OK'); return 0
        if args.preflight: preflight(cfg); print('\nPREFLIGHT OK'); return 0
        print('\nПлан:'); print(' LAN:', cfg['lan']['interface'], cfg['lan']['address'])
        for w in cfg['wan']: print(f" {w['name']}: {w['interface']} {w.get('method','dhcp')} table={w['table']}")
        if cfg.get('management'): print(' SSH:', cfg['management']['address'], 'на', cfg['management']['interface'])
        if args.plan: print('\nPLAN: изменений нет'); return 0
        if os.geteuid() != 0: raise RuntimeError('Запустите с sudo: sudo python3 setup.py')
        release = Path('/etc/os-release').read_text(encoding='utf-8')
        if 'VERSION_ID="22.04"' not in release: raise RuntimeError('Требуется Ubuntu Server 22.04')
        preflight(cfg)
        ans = input('\nПроверки пройдены. Подготовить и применить настройки сейчас? [y/N]: ').strip().lower()
        if ans not in ('y', 'yes', 'д', 'да'):
            print('Отменено. Файлы и сеть не изменены.'); return 0
        ans = input('Подтверждаете netplan apply? Продолжайте только при физическом доступе к консоли. [y/N]: ').strip().lower()
        if ans not in ('y', 'yes', 'д', 'да'):
            print('Отменено до записи файлов. Текущая сеть не затронута.'); return 0
        print('Backup:', backup('before-setup-3.0.0'))
        ensure_dependencies()
        preflight(cfg)
        install_files(cfg)
        tmp = CONFIG.with_suffix('.yaml.tmp'); tmp.write_text(yaml.safe_dump(cfg, allow_unicode=True, sort_keys=False), encoding='utf-8'); os.replace(tmp, CONFIG)
        run(['netplan', 'generate'], check=True); run(['netplan', 'apply'], check=True, timeout=60)
        if cfg['lan']['dhcp'].get('enabled', True): run(['systemctl', 'enable', '--now', 'dnsmasq'], check=True)
        run(['systemctl', 'enable', '--now', 'balansirovshik-nft.service'], check=True)
        run(['systemctl', 'enable', '--now', 'balansirovshik-network.service'], check=True)
        run(['systemctl', 'enable', '--now', 'balansirovshik.service'], check=True)
        print('\nУстановка 3.0.0 завершена.'); return 0
    except (ValueError, RuntimeError, KeyError, OSError, yaml.YAMLError) as exc:
        print('\nОШИБКА SETUP:', exc, file=sys.stderr); return 2

if __name__ == '__main__': raise SystemExit(main())
