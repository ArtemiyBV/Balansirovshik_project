



import json, os, re, shutil, subprocess, sys, ipaddress
from pathlib import Path
import yaml
BASE=Path(__file__).resolve().parent
CONFIG=BASE/'config.yaml'
APP='Балансировщик V2.1'

def run(cmd, check=False):
    return subprocess.run(cmd, text=True, capture_output=True, check=check)
def ask(prompt, default=None):
    value=input(f'{prompt}'+(f' [{default}]' if default is not None else '')+': ').strip()
    return value or default
def yes(prompt, default=False):
    ans=input(f'{prompt} (y/n) [{"Y/n" if default else "y/N"}]: ').strip().lower()
    return default if not ans else ans in ('y','yes','д','да')
def interfaces():
    try:
        names=sorted(p.name for p in Path('/sys/class/net').iterdir() if p.name!='lo' and not p.name.startswith(('docker','veth','br-','virbr')))
    except OSError: names=[]
    out=[]
    for name in names:
        state=Path('/sys/class/net')/name/'operstate'
        status=state.read_text().strip() if state.exists() else 'unknown'
        ip=run(['ip','-4','-o','addr','show','dev',name])
        ips=re.findall(r'inet\s+(\S+)',ip.stdout)
        out.append({'name':name,'state':status,'ips':ips})
    return out

def choose_iface(items, label, used):
    avail=[x for x in items if x['name'] not in used]
    if not avail: raise RuntimeError(f'Нет свободного Ethernet-интерфейса для {label}.')
    print(f'\nИнтерфейс для {label}:')
    for i,x in enumerate(avail,1): print(f' {i}. {x["name"]:16} {x["state"]:10} IP={", ".join(x["ips"]) or "нет"}')
    while True:
        try: n=int(ask('Номер',1))
        except (TypeError,ValueError): n=0
        if 1<=n<=len(avail): used.add(avail[n-1]['name']); return avail[n-1]['name']
        print('Введите номер из списка.')

def detect_gateway(iface):
    r=run(['ip','-4','route','show','default','dev',iface])
    m=re.search(r'\bvia\s+(\d+(?:\.\d+){3})',r.stdout)
    return m.group(1) if m else 'auto'

def install_packages():
    if os.geteuid()!=0: raise RuntimeError('Для установки системных компонентов запусти: sudo .venv/bin/python setup.py')
    packages=['python3-venv','python3-pip','iproute2','iputils-ping','nftables','dnsmasq','netplan.io']
    print('\nУстанавливаю системные зависимости:',', '.join(packages))
    if not yes('Разрешить apt install?',True): raise RuntimeError('Установка пакетов отменена.')
    r=run(['apt-get','update'])
    if r.returncode: raise RuntimeError('apt-get update: '+r.stderr.strip())
    r=run(['apt-get','install','-y',*packages])
    if r.returncode: raise RuntimeError('apt install: '+r.stderr.strip())
    venv=BASE/'.venv'
    if not (venv/'bin/python').exists():
        r=run([sys.executable,'-m','venv',str(venv)])
        if r.returncode: raise RuntimeError('Не удалось создать .venv: '+r.stderr.strip())
    r=run([str(venv/'bin/python'),'-m','pip','install','--upgrade','pip'])
    if r.returncode: raise RuntimeError('pip update: '+r.stderr.strip())
    r=run([str(venv/'bin/python'),'-m','pip','install','-r',str(BASE/'requirements.txt')])
    if r.returncode: raise RuntimeError('pip install: '+r.stderr.strip())

def backup(path):
    p=Path(path)
    if p.exists():
        stamp=__import__('datetime').datetime.now().strftime('%Y%m%d-%H%M%S')
        dest=p.with_name(p.name+'.balans-backup-'+stamp)
        shutil.copy2(p,dest); print('Резервная копия:',dest)

def create_config(items):
    if len(items)<2: raise RuntimeError('Нужно минимум 2 сетевых интерфейса: один WAN и один LAN.')
    print('\nНастройка Ethernet-портов. Каждый интерфейс может быть назначен только одной роли.')
    used=set(); max_wan=min(4,len(items)-1)
    while True:
        try: count=int(ask(f'Сколько провайдеров WAN (1–{max_wan})',min(4,max_wan)))
        except (TypeError,ValueError): count=0
        if 1<=count<=max_wan: break
    wans=[]
    for i in range(1,count+1):
        iface=choose_iface(items,f'WAN{i} / провайдер {i}',used)
        print('  1. DHCP (обычно подходит при подключении к роутеру/ONT провайдера)\n  2. Статический IP')
        mode=ask('Тип подключения',1)
        if mode=='2':
            address=ask('IP интерфейса с префиксом (например 192.168.10.2/24)')
            ipaddress.ip_interface(address)
            gateway=ask('Шлюз провайдера')
            ipaddress.ip_address(gateway)
        else:
            address=None; gateway=detect_gateway(iface)
            print(f'  Шлюз сейчас: {gateway}; при DHCP будет определяться повторно при запуске роутера.')
        wans.append({'name':ask(f'Название WAN{i}',f'ISP{i}'),'interface':iface,'gateway':gateway,'table':100+i,'metric':i*10,'target':['1.1.1.1','8.8.8.8','1.0.0.1','9.9.9.9'][i-1], 'dhcp': mode!='2','address':address})
    lan_iface=choose_iface(items,'LAN / коммутатор клиентских ПК',used)
    while True:
        lan_ip=ask('LAN-IP сервера', '192.168.100.1')
        try: ipaddress.ip_address(lan_ip); break
        except ValueError: print('Некорректный IPv4-адрес.')
    while True:
        try: prefix=int(ask('Префикс LAN',24)); network=ipaddress.ip_network(f'{lan_ip}/{prefix}',strict=False); break
        except ValueError: print('Префикс должен быть от 1 до 32.')
    default_start=str(network.network_address+100) if network.num_addresses>102 else str(network.network_address+10)
    default_end=str(network.broadcast_address-1)
    dhcp=yes('Включить DHCP для ПК в LAN?',True)
    start=end=None
    if dhcp:
        start=ask('Начало DHCP-диапазона',default_start); end=ask('Конец DHCP-диапазона',default_end)
        if ipaddress.ip_address(start) not in network or ipaddress.ip_address(end) not in network or int(ipaddress.ip_address(start))>int(ipaddress.ip_address(end)): raise RuntimeError('DHCP-диапазон должен быть внутри LAN-подсети и в правильном порядке.')
        if lan_ip in (start,end): raise RuntimeError('LAN-IP сервера не должен совпадать с DHCP-диапазоном.')
    cfg=yaml.safe_load(CONFIG.read_text(encoding='utf-8')) if CONFIG.exists() else {}
    cfg.setdefault('settings',{}).update({'interval_seconds':float(ask('Интервал анализа, сек',5)),'auto_mode':yes('Включить автоматическое назначение WAN?',True),'dry_run':True,'minimum_score':30.0,'switch_margin':5.0})
    cfg.setdefault('scoring',{}).update({'ping_weight':25,'jitter_weight':20,'loss_weight':30,'download_weight':15,'upload_weight':10,'max_ping_ms':100,'max_jitter_ms':50,'max_download_mbps':1000,'max_upload_mbps':1000,'ping_targets':['1.1.1.1','8.8.8.8']})
    cfg['lan']={'interface':lan_iface,'subnet':str(network),'address':f'{lan_ip}/{prefix}','dhcp':{'enabled':dhcp,'start':start,'end':end}}
    cfg['wan']=[{k:v for k,v in w.items() if k not in ('dhcp','address')} for w in wans]
    cfg['wan_setup']=wans
    cfg['setup_v21']={'version':'2.1','network_apply_pending':True,'lan_ip':lan_ip,'lan_prefix':prefix,'dhcp_enabled':dhcp}
    if CONFIG.exists(): backup(CONFIG)
    CONFIG.write_text(yaml.safe_dump(cfg,allow_unicode=True,sort_keys=False),encoding='utf-8')
    return cfg,wans,network

def render_system_configs(cfg,wans,network):
    lan=cfg['lan']; lan_ip=cfg['setup_v21']['lan_ip']; prefix=cfg['setup_v21']['lan_prefix']
    lines=['# Generated by Balansirovshik V2.1 — review before applying','network:','  version: 2','  renderer: networkd','  ethernets:']
    for w in wans:
        lines += [f'    {w["interface"]}:', '      dhcp4: '+('true' if w.get('dhcp',True) else 'false')]
        if not w.get('dhcp',True): lines += [f'      addresses: ["{w["address"]}"]','      routes:',f'        - to: default',f'          via: {w["gateway"]}','          table: {w["table"]}','      routing-policy:',f'        - from: {w["address"].split("/")[0]}/32','          table: {w["table"]}']
    lines += [f'    {lan["interface"]}:','      dhcp4: false',f'      addresses: ["{lan_ip}/{prefix}"]','      optional: true']
    netplan='\n'.join(lines)+'\n'
    netdir=Path('/etc/netplan'); netdir.mkdir(parents=True,exist_ok=True)
    target=netdir/'99-balans-v21.yaml'; backup(target); target.write_text(netplan,encoding='utf-8'); target.chmod(0o600)
    dnsfile=Path('/etc/dnsmasq.d/balans-v21.conf')
    backup(dnsfile)
    dns=['# Generated by Balansirovshik V2.1',f'interface={lan["interface"]}','bind-dynamic',f'listen-address={lan_ip}','domain-needed','bogus-priv']
    if lan['dhcp']['enabled']:
        dns += [f'dhcp-range={lan["dhcp"]["start"]},{lan["dhcp"]["end"]},12h',f'dhcp-option=option:router,{lan_ip}','dhcp-option=option:dns-server,1.1.1.1,8.8.8.8']
    dnsfile.parent.mkdir(parents=True,exist_ok=True); dnsfile.write_text('\n'.join(dns)+'\n',encoding='utf-8')
    nft=Path('/etc/nftables.d'); nft.mkdir(parents=True,exist_ok=True)
    rules=['# Generated by Balansirovshik V2.1','table ip balans_router {','  chain forward {','    type filter hook forward priority filter; policy drop;','    ct state established,related accept',f'    iifname "{lan["interface"]}" accept']
    for w in wans: rules.append(f'    oifname "{w["interface"]}" ct state established,related accept')
    rules += ['  }','  chain postrouting {','    type nat hook postrouting priority srcnat; policy accept;']
    for w in wans: rules.append(f'    oifname "{w["interface"]}" ip saddr {network} masquerade')
    rules += ['  }','}']
    nftfile=nft/'balans-v21.nft'; backup(nftfile); nftfile.write_text('\n'.join(rules)+'\n',encoding='utf-8')
    sysctl=Path('/etc/sysctl.d/99-balans-v21.conf'); backup(sysctl); sysctl.write_text('net.ipv4.ip_forward=1\nnet.ipv4.conf.all.rp_filter=2\nnet.ipv4.conf.default.rp_filter=2\n',encoding='utf-8')
    service=Path('/etc/systemd/system/balans-v21-network.service'); backup(service)
    service.write_text("[Unit]\\nDescription=Balansirovshik V2.1 NAT rules\\nAfter=network-pre.target\\nBefore=network.target\\n\\n[Service]\\nType=oneshot\\nExecStart=/usr/sbin/nft -f /etc/nftables.d/balans-v21.nft\\nRemainAfterExit=yes\\n\\n[Install]\\nWantedBy=multi-user.target\\n",encoding='utf-8')
    return target,dnsfile,nftfile,sysctl,service

def main():
    print('='*64+'\n БАЛАНСИРОВЩИК V2.1 — УСТАНОВКА И НАСТРОЙКА ETHERNET\n'+'='*64)
    if not sys.platform.startswith('linux'): print('Установщик предназначен для Ubuntu Server 22.04/24.04.'); return 1
    if os.geteuid()!=0: print('Запусти установщик командой: sudo python3 setup.py'); return 1
    items=interfaces()
    if len(items)<2: print('Нужно минимум два сетевых интерфейса Ethernet (WAN + LAN).'); return 1
    print('Обнаружены интерфейсы:')
    for x in items: print(f'  {x["name"]:16} {x["state"]:10} IP={", ".join(x["ips"]) or "нет"}')
    if not yes('Продолжить и установить зависимости?',True): return 0
    install_packages()
    cfg,wans,network=create_config(items)
    print('\nБудут созданы системные файлы Netplan, dnsmasq, nftables и sysctl.')
    print('Сеть ещё НЕ применена. Сначала будет сохранена резервная копия существующих файлов.')
    files=render_system_configs(cfg,wans,network)
    print('\nСозданы файлы:')
    for f in files: print(' ',f)
    print('Конфигурация приложения:',CONFIG)
    print('\nВАЖНО: применение Netplan может отключить SSH и текущий доступ к серверу.')
    if yes('Проверить Netplan и подготовить сервисы (без применения сетевой конфигурации)?',True):
        r=run(['netplan','generate'])
        if r.returncode: print('ОШИБКА Netplan:',r.stderr.strip()); print('Файл Netplan нужно исправить до применения.'); return 2
        run(['systemctl','enable','dnsmasq'])
        run(['systemctl','daemon-reload'])
        run(['systemctl','enable','balans-v21-network.service'])
        run(['sysctl','--system'])
        print('Проверка Netplan прошла. DHCP/NAT сервисы подготовлены; Netplan пока не применялся.')
    if yes('Применить Netplan сейчас? Делай это локально, а не через SSH.',False):
        r=run(['netplan','try','--timeout','30'])
        if r.returncode: print('Netplan не подтвердился/не применён:',r.stderr.strip()); return 3
        r=run(['systemctl','restart','dnsmasq'])
        if r.returncode: print('ПРЕДУПРЕЖДЕНИЕ dnsmasq:',r.stderr.strip())
        print('Сетевая конфигурация применена.')
    else: print('Сеть оставлена без изменений. Для применения позже: sudo netplan try --timeout 30')
    print('\nГотово. GUI запускать так: sudo .venv/bin/python gui.py')
    print('Сначала рекомендуется тестовый запуск: .venv/bin/python main.py --dry-run --once')
    return 0
if __name__=='__main__':
    try: raise SystemExit(main())
    except KeyboardInterrupt: print('\nОтменено пользователем.'); raise SystemExit(130)
    except Exception as e: print(f'\n[ОШИБКА] {e}'); raise SystemExit(1)
