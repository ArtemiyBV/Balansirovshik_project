import re, shutil, subprocess
from dataclasses import dataclass
from analyzer.metrics import ping_host
from analyzer.scoring import calculate_score

@dataclass
class ProviderState:
    name:str
    interface:str
    gateway:str
    table:int
    online:bool
    metrics:dict
    scores:dict
    status:str='ONLINE'
    error:str=None

class ProviderManager:
    def __init__(self,wans,scoring):
        self.wans=wans; self.scoring=scoring

    def _interface_problem(self,iface):
        if not re.fullmatch(r'[A-Za-z0-9_.:-]{1,15}',str(iface)):
            return 'ERROR','Некорректное имя сетевого интерфейса'
        if not shutil.which('ip'):
            return 'ERROR','Не найдена команда ip'
        try:
            p=subprocess.run(['ip','-o','link','show','dev',str(iface)],capture_output=True,text=True,timeout=3)
            if p.returncode:return 'OFFLINE',f'Интерфейс {iface} не найден'
            if 'LOWER_UP' not in p.stdout:return 'OFFLINE',f'Интерфейс {iface} не имеет физического линка (LOWER_UP отсутствует)'
            a=subprocess.run(['ip','-o','-4','addr','show','dev',str(iface)],capture_output=True,text=True,timeout=3)
            if a.returncode or not re.search(r'inet\s+\d+\.\d+\.\d+\.\d+/',a.stdout):
                return 'ERROR',f'На интерфейсе {iface} нет IPv4-адреса'
        except (OSError,subprocess.TimeoutExpired) as exc:return 'ERROR',str(exc)[:180]
        return None,None

    def _failed(self,w,status,error):
        metrics={'ping_ms':None,'jitter_ms':None,'loss_percent':None,'download_mbps':None,'upload_mbps':None}
        return ProviderState(w['name'],w['interface'],w.get('gateway','auto'),int(w['table']),False,metrics,{'score':0.0,'parts':{}},status,error)

    def test_one(self,w):
        try:
            status,error=self._interface_problem(w['interface'])
            if status:return self._failed(w,status,error)
            targets=self.scoring.get('ping_targets') or ['1.1.1.1']
            results=[ping_host(t,count=3,timeout=2,interface=w['interface']) for t in targets]
            for target,res in zip(targets,results):
                if not res.ok:return self._failed(w,'ERROR',f'Проверка {target}: {res.error or "ping не прошёл"}')
            metrics={
              'ping_ms':sum(x.avg_ms for x in results)/len(results),
              'jitter_ms':sum((x.jitter_ms if x.jitter_ms is not None else 0) for x in results)/len(results),
              'loss_percent':sum(x.loss_percent for x in results)/len(results),
              'download_mbps':None,'upload_mbps':None}
            score,parts=calculate_score(metrics,self.scoring)
            return ProviderState(w['name'],w['interface'],w.get('gateway','auto'),int(w['table']),True,metrics,{'score':score,'parts':parts},'ONLINE',None)
        except Exception as exc:return self._failed(w,'ERROR','Ошибка анализа WAN: '+str(exc)[:180])
    def test_all(self):return [self.test_one(w) for w in self.wans]
