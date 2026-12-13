import argparse,json,os,shutil,subprocess
from pathlib import Path
ROOT=Path(__file__).resolve().parent; STORE=Path('/var/backups/balansirovshik')
def snaps(): return sorted([p for p in STORE.iterdir() if p.is_dir()],reverse=True) if STORE.exists() else []
def main():
    if os.geteuid()!=0: raise SystemExit('restore.py требует sudo/root')
    ap=argparse.ArgumentParser(); ap.add_argument('--list',action='store_true'); ap.add_argument('--id'); ap.add_argument('--confirm',action='store_true'); a=ap.parse_args()
    ss=snaps()
    if a.list or not a.id:
        for p in ss: print(p.name + ('  <- LATEST' if (STORE/'LATEST').exists() and (STORE/'LATEST').read_text().strip()==str(p) else ''))
        return 0 if a.list else 2
    src=STORE/a.id
    if not src.is_dir(): raise SystemExit('Копия не найдена')
    if not a.confirm: raise SystemExit('Для восстановления добавьте --confirm')
    manifest=json.loads((src/'manifest.json').read_text(encoding='utf-8'))
    for item in manifest['files']:
        target=Path(item['source'])
        if item.get('exists'):
            b=Path(item['backup']); target.parent.mkdir(parents=True,exist_ok=True); shutil.copy2(b,target)
        elif target.exists(): target.unlink()
    subprocess.run(['systemctl','daemon-reload'],check=False)
    print('Файловая конфигурация восстановлена:',src)
    print('ВАЖНО: динамические маршруты ядра не восстанавливаются вслепую. После проверки интерфейсов выполните setup.py --check и при необходимости перезапустите network service.')
if __name__=='__main__': main()
