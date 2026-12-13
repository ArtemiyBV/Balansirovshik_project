import os, shutil, subprocess, tempfile, time
from analyzer.metrics import ping_host

DOWNLOAD_URL='https://speed.cloudflare.com/__down?bytes=10000000'
UPLOAD_URL='https://speed.cloudflare.com/__up'

def _curl(args,timeout):
    if not shutil.which('curl'):raise RuntimeError('Не найдена команда curl (установите пакет curl)')
    p=subprocess.run(['curl','--fail','--location','--silent','--show-error','--interface',args[0],*args[1:]],
                     capture_output=True,text=True,timeout=timeout,check=False)
    if p.returncode:raise RuntimeError((p.stderr or 'Ошибка curl').strip()[:220])
    return p.stdout.strip()

def run_speedtest(wan):
    iface=wan['interface']; started=time.monotonic()
    ping=ping_host('1.1.1.1',count=4,timeout=2,interface=iface)
    if not ping.ok:raise RuntimeError('WAN не прошёл контрольный ping: '+str(ping.error))
    down_raw=_curl([iface,'-o','/dev/null','-w','%{size_download} %{time_total}',DOWNLOAD_URL],55)
    try:down_bytes,down_seconds=map(float,down_raw.split())
    except Exception:raise RuntimeError('Не удалось разобрать результат загрузки')
    if down_seconds<=0 or down_bytes<=0:raise RuntimeError('Тест загрузки вернул пустой результат')
    download=down_bytes*8/down_seconds/1_000_000
    fd,path=tempfile.mkstemp(prefix='balans-speed-',suffix='.bin')
    try:
        with os.fdopen(fd,'wb') as f:
            chunk=b'B'*65536
            remaining=5_000_000
            while remaining:
                part=chunk[:min(len(chunk),remaining)];f.write(part);remaining-=len(part)
        up_raw=_curl([iface,'-o','/dev/null','-w','%{size_upload} %{time_total}','-X','POST','--data-binary','@'+path,UPLOAD_URL],55)
        try:up_bytes,up_seconds=map(float,up_raw.split())
        except Exception:raise RuntimeError('Не удалось разобрать результат отдачи')
        if up_seconds<=0 or up_bytes<=0:raise RuntimeError('Тест отдачи вернул пустой результат')
        upload=up_bytes*8/up_seconds/1_000_000
    finally:
        try:os.unlink(path)
        except OSError:pass
    return {'wan':wan['name'],'interface':iface,'ping_ms':round(ping.avg_ms,2),
            'download_mbps':round(download,2),'upload_mbps':round(upload,2),
            'duration_seconds':round(time.monotonic()-started,1),'status':'OK',
            'tested_at':time.strftime('%Y-%m-%d %H:%M:%S')}
