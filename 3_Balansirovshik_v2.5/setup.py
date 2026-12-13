import ipaddress, os, shutil, subprocess, sys, time
from pathlib import Path
import yaml

ROOT=Path(__file__).resolve().parent; CONFIG=ROOT/"config.yaml"

def run(cmd,check=False):
    return subprocess.run(cmd,capture_output=True,text=True,check=check)
def ask(prompt,default=None):
    s=input(f"{prompt}" + (f" [{default}]" if default is not None else "") + ": ").strip(); return s if s else default
def yes(prompt,default=True):
    d="Y/n" if default else "y/N"; s=input(f"{prompt} [{d}]: ").strip().lower(); return default if not s else s in ("y","yes","д","да")
def interfaces():
    import psutil
    out=[]; addrs=psutil.net_if_addrs(); stats=psutil.net_if_stats()
    for name,vals in addrs.items():
        st=stats.get(name); ips=[a.address for a in vals if getattr(a.family,"name","")=="AF_INET"]
        out.append({"name":name,"up":bool(st.isup) if st else False,"speed":st.speed if st else 0,"ips":ips})
    return out
def routes():
    out=run(["ip","-4","route","show","default"]).stdout; result=[]
    import re
    for line in out.splitlines():
        m=re.search(r"default(?: via (\S+))? dev (\S+)",line)
        if m: result.append((m.group(2),m.group(1) or "auto"))
    return result
def backup(path):
    p=Path(path)
    if p.exists(): shutil.copy2(p,p.with_name(p.name+f".bak-{time.strftime('%Y%m%d-%H%M%S')}"))
def install_deps():
    venv=ROOT/".venv"
    if not venv.exists(): run([sys.executable,"-m","venv",str(venv)],check=True)
    pip=str(venv/"bin/pip"); py=str(venv/"bin/python")
    r=run([pip,"install","-r",str(ROOT/"requirements.txt")])
    if r.returncode: raise RuntimeError(r.stderr.strip() or "pip install failed")
    return py
def detect():
    items=interfaces(); defaults=routes(); default_names={x[0] for x in defaults}
    print("\nСетевые интерфейсы:")
    for i,x in enumerate(items,1): print(f" {i}. {x['name']:12} {'UP' if x['up'] else 'DOWN':4} IP={', '.join(x['ips']) or '-'} speed={x['speed'] or '-'}")
    print("\nТекущие default routes:")
    for n,g in defaults: print(f" {n}: gateway={g}")
    lan=[x for x in items if x["name"] not in default_names and x["up"]]
    wan=[x for x in items if x["name"] in default_names and x["up"]]
    print(f"\nПредварительно: LAN={lan[0]['name'] if lan else 'не определён'}, WAN={', '.join(x['name'] for x in wan) or 'не определён'}")
    return items,lan,wan

def write_config(items,lan,wan):
    cfg=yaml.safe_load(CONFIG.read_text(encoding="utf-8"))
    if lan:
        li=lan[0]["name"]; cfg["lan"]["interface"]=li
    else: li=ask("LAN-интерфейс",cfg["lan"].get("interface") or "")
    print("\nВыберите WAN-интерфейсы. В тесте можно указать до 3, конфиг поддерживает больше.")
    used={li}; selected=[]
    for idx,x in enumerate(wan[:3],1):
        if x["name"] not in used: selected.append(x); used.add(x["name"])
    if not selected:
        for x in items:
            if x["name"] not in used and x["up"]: selected.append(x); used.add(x["name"])
    count=int(ask("Количество WAN",min(3,max(1,len([x for x in items if x["name"]!=li])))))
    wans=[]
    defaults=dict(routes())
    for i in range(1,count+1):
        cand=selected[i-1]["name"] if i<=len(selected) else ""
        iface=ask(f"WAN{i} интерфейс",cand)
        if not iface: continue
        gateway=defaults.get(iface,"auto")
        gateway=ask(f"WAN{i} gateway (auto допустим)",gateway)
        wans.append({"name":f"ISP{i}","interface":iface,"gateway":gateway,"table":100+i,"metric":i*10,"target":["1.1.1.1","8.8.8.8","1.0.0.1","9.9.9.9"][i-1]})
    cfg["wan"]=wans; backup(CONFIG); CONFIG.write_text(yaml.safe_dump(cfg,allow_unicode=True,sort_keys=False),encoding="utf-8"); return cfg

def main():
    print("="*62); print(" БАЛАНСИРОВЩИК 2.5 — SETUP WIZARD"); print("="*62)
    if not sys.platform.startswith("linux"): print("Требуется Linux/Ubuntu Server."); return 1
    if os.geteuid()!=0: print("Запустите: sudo python3 setup.py"); return 1
    print("\n[1/6] Проверка Python"); print(f"Python: {sys.version.split()[0]} ✓")
    print("\n[2/6] Проверка интерфейсов")
    items,lan,wan=detect()
    if len(items)<2: print("Нужно минимум 2 сетевых интерфейса."); return 2
    print("\n[3/6] Проверка зависимостей")
    py=install_deps(); print("Python dependencies ✓")
    print("\n[4/6] Формирование конфигурации")
    cfg=write_config(items,lan,wan); print("config.yaml ✓")
    print("\n[5/6] Проверка системных возможностей")
    for cmd in ("ip","ping","systemctl","sysctl","ip"): print(f"{cmd}: {'✓' if shutil.which(cmd) else '✗'}")
    print("\n[6/6] Финальная проверка")
    print("Веб-панель и анализатор устанавливаются без изменения Netplan автоматически.")
    print("Сначала запустите dry-run и откройте панель.")
    print(f"\nГотово. Запуск: {py} -m backend.run")
    print("Браузер: http://IP_сервера:8080")
    if yes("Создать systemd-сервис для автозапуска веб-панели?",True):
        service=f'''[Unit]\nDescription=Balansirovshik 2.5 Web\nAfter=network-online.target\nWants=network-online.target\n\n[Service]\nType=simple\nWorkingDirectory={ROOT}\nExecStart={py} -m backend.run\nRestart=on-failure\nRestartSec=3\n\n[Install]\nWantedBy=multi-user.target\n'''
        path=Path("/etc/systemd/system/balansirovshik.service"); backup(path); path.write_text(service,encoding="utf-8"); run(["systemctl","daemon-reload"],True); run(["systemctl","enable","balansirovshik.service"],True); print("systemd service ✓")
    print("\nСетевые изменения (Netplan/NAT/DHCP) пока НЕ применены.")
    print("Это специально: сначала проверяем обнаружение и веб-панель, затем отдельным шагом подключим безопасное применение сети.")
    return 0
if __name__=="__main__": raise SystemExit(main())
