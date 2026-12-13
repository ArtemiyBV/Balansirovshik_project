import sys, yaml
from pathlib import Path
ROOT=Path(__file__).resolve().parents[1]
sys.path.insert(0,str(ROOT))
from network.routing import LinuxRouter, RoutingError

def main():
    cfg=yaml.safe_load((ROOT/'config.yaml').read_text(encoding='utf-8')) or {}
    if cfg.get('settings',{}).get('dry_run',True):
        print('DRY-RUN: системные маршруты не изменены'); return 0
    r=LinuxRouter(False); r.enable_forwarding()
    for w in cfg.get('wan',[]): r.setup_wan_table(w)
    for ip,name in cfg.get('clients',{}).get('assignments',{}).items():
        w=next((x for x in cfg.get('wan',[]) if x.get('name')==name),None)
        if w: r.set_client_wan(ip,w)
    print('Policy routing applied')
    return 0
if __name__=='__main__':
    try: raise SystemExit(main())
    except RoutingError as e: print('ERROR:',e,file=sys.stderr); raise SystemExit(2)
