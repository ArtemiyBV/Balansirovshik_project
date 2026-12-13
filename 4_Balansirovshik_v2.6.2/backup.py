import argparse,hashlib,json,os,shutil,subprocess,time
from pathlib import Path
ROOT=Path(__file__).resolve().parent; STORE=Path('/var/backups/balansirovshik')
MANAGED=[ROOT/'config.yaml',ROOT/'clients.json',Path('/etc/nftables.conf'),Path('/etc/netplan/90-balansirovshik.yaml'),Path('/etc/netplan/99-balansirovshik.yaml'),Path('/etc/dnsmasq.d/balansirovshik.conf'),Path('/etc/sysctl.d/99-balansirovshik.conf'),Path('/etc/nftables.d/balansirovshik.nft'),Path('/etc/iproute2/rt_tables'),Path('/etc/systemd/system/balansirovshik.service'),Path('/etc/systemd/system/balansirovshik-network.service'),Path('/etc/systemd/system/balansirovshik-nft.service'),Path('/etc/systemd/system/balansirovshik-network.timer')]

def sha(p):
    h=hashlib.sha256();
    with p.open('rb') as f:
        for b in iter(lambda:f.read(1024*1024),b''): h.update(b)
    return h.hexdigest()
def snapshot(reason='manual'):
    if os.geteuid()!=0: raise SystemExit('backup.py требует sudo/root')
    ts=time.strftime('%Y%m%d-%H%M%S'); dst=STORE/ts; (dst/'files').mkdir(parents=True)
    manifest={'version':'2.6.1','created':time.strftime('%Y-%m-%dT%H:%M:%S%z'),'reason':reason,'files':[]}
    managed=list(MANAGED)
    netplan_dir=Path('/etc/netplan')
    if netplan_dir.exists(): managed += sorted(netplan_dir.glob('*.yaml'))
    managed=list(dict.fromkeys(managed))
    for src in managed:
        item={'source':str(src),'exists':src.exists()}
        if src.exists():
            rel=src.as_posix().lstrip('/').replace('/','__'); target=dst/'files'/rel; target.parent.mkdir(parents=True,exist_ok=True); shutil.copy2(src,target); item['backup']=str(target); item['sha256']=sha(src)
        manifest['files'].append(item)
    try: state_pkg=subprocess.run(['dpkg-query','-W','-f=${Package}=${Version}\n'],capture_output=True,text=True,check=False).stdout
    except OSError: state_pkg=''
    (dst/'packages.txt').write_text(state_pkg,encoding='utf-8')
    cmds={'routes':['ip','-4','route','show','table','all'],'rules':['ip','-4','rule','show'],'neigh':['ip','neigh','show'],'forwarding':['sysctl','-n','net.ipv4.ip_forward'],'services':['systemctl','is-enabled','balansirovshik.service']}
    state={}
    for k,c in cmds.items():
        try: state[k]=subprocess.run(c,capture_output=True,text=True,check=False).stdout
        except OSError as e: state[k]=str(e)
    (dst/'network_state.json').write_text(json.dumps(state,ensure_ascii=False,indent=2),encoding='utf-8')
    (dst/'manifest.json').write_text(json.dumps(manifest,ensure_ascii=False,indent=2),encoding='utf-8')
    (dst/'checksums.sha256').write_text('\n'.join(f"{x.get('sha256','')}  {x['source']}" for x in manifest['files'] if x.get('exists'))+'\n',encoding='utf-8')
    (STORE/'LATEST').write_text(str(dst),encoding='utf-8'); return dst

def main():
    ap=argparse.ArgumentParser(); ap.add_argument('--reason',default='manual'); a=ap.parse_args(); print('Создание резервной копии...'); print(snapshot(a.reason))
if __name__=='__main__': main()
