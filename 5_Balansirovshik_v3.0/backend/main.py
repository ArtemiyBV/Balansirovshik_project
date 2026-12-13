import asyncio, ipaddress, os, time, yaml
from pathlib import Path
from typing import Optional
from fastapi import FastAPI, HTTPException
from fastapi.responses import FileResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field
from network.interfaces import discover_roles
from network.clients import discover_clients
from network.routing import LinuxRouter, RoutingError
from network.speedtest import run_speedtest
from providers.manager import ProviderManager
from automation.failover import RouteController
from storage.clients import ClientStore
from network.traffic import ClientTrafficMonitor
from analyzer.scoring import validate_weights

ROOT=Path(__file__).resolve().parents[1]; CONFIG=ROOT/'config.yaml'; VERSION='3.0.0'
app=FastAPI(title='Балансировщик 3.0',version=VERSION)
app.mount('/static',StaticFiles(directory=ROOT/'static'),name='static')

class SettingPatch(BaseModel):
    interval_seconds:Optional[float]=None; auto_mode:Optional[bool]=None; minimum_score:Optional[float]=None
    switch_margin:Optional[float]=None; bad_cycles_before_switch:Optional[int]=None
    switch_cooldown_seconds:Optional[float]=None; switching_mode:Optional[str]=None; dry_run:Optional[bool]=None
    traffic_guard_enabled:Optional[bool]=None; traffic_switch_block_mbps:Optional[float]=None
    idle_rebalance_enabled:Optional[bool]=None; idle_cycles_before_rebalance:Optional[int]=None
    rebalance_min_difference_percent:Optional[float]=None; rebalance_max_score_loss:Optional[float]=None
class ScoringPatch(BaseModel):
    ping_weight:Optional[float]=None; jitter_weight:Optional[float]=None; loss_weight:Optional[float]=None
    download_weight:Optional[float]=None; upload_weight:Optional[float]=None
class ClientName(BaseModel): name:str=Field(min_length=1,max_length=80)
class WanAssign(BaseModel): wan:str

state={'states':[],'history':[],'last_run':None,'busy':False,'message':'Ожидание проверки',
       'last_switches':[],'errors':[],'traffic':{},'speedtests':{},'speedtest_history':[],'speedtest_busy':[]}
traffic_monitor=ClientTrafficMonitor(); controller=None; speed_locks={}

def load():
    try:c=yaml.safe_load(CONFIG.read_text(encoding='utf-8')) or {}
    except Exception as e:raise HTTPException(500,f'config.yaml: {e}')
    c.setdefault('settings',{});c.setdefault('wan',[]);c.setdefault('clients',{})
    c['clients'].setdefault('assignments',{});c.setdefault('scoring',{})
    return c
def save(c):
    t=CONFIG.with_suffix('.yaml.tmp');t.write_text(yaml.safe_dump(c,allow_unicode=True,sort_keys=False),encoding='utf-8');t.replace(CONFIG)
def get_controller(c):
    global controller
    dry=bool(c['settings'].get('dry_run',True))
    if controller is None or controller.router.dry_run!=dry:
        controller=RouteController(LinuxRouter(dry),c['wan'],c['settings'])
    controller.settings=c['settings'];controller.providers=c['wan']
    controller.client_wan.update(c['clients']['assignments'])
    return controller
async def apply_assignment(c,ip,provider,reason):
    r=get_controller(c)
    if not r.router.dry_run:
        r.router.setup_wan_table(provider);r.router.enable_forwarding()
    result=r.apply(ip,provider)
    if result.get('applied') and c['settings'].get('verify_after_switch',True):
        if not r.router.verify_client_rule(ip,provider['table']):
            raise RoutingError(f'Правило маршрутизации для {ip} не прошло проверку')
    if result.get('applied'):
        c['clients']['assignments'][ip]=provider['name'];save(c)
    return result

async def analyze_once():
    if state['busy']:return
    state['busy']=True
    try:
        c=load()
        states=await asyncio.to_thread(ProviderManager(c['wan'],c['scoring']).test_all)
        state['states']=states;state['last_run']=time.time()
        state['errors']=[f'{x.name} ({x.interface}): {x.error}' for x in states if x.error]
        state['message']='Проверка завершена' if states else 'WAN не настроены'
        now=time.strftime('%H:%M:%S')
        entry={'time':now,'timestamp':time.time(),'wans':{}}
        for s in states:
            entry['wans'][s.name]={'score':round(float(s.scores.get('score',0)),2),
                'ping_ms':s.metrics.get('ping_ms'),'jitter_ms':s.metrics.get('jitter_ms'),
                'loss_percent':s.metrics.get('loss_percent'),'download_mbps':s.metrics.get('download_mbps'),
                'upload_mbps':s.metrics.get('upload_mbps'),'online':s.online}
        state['history'].append(entry);state['history']=state['history'][-600:]
        clients=await asyncio.to_thread(discover_clients,c.get('lan',{}).get('interface') or None,True)
        rates=await asyncio.to_thread(traffic_monitor.sample)
        traffic_status=traffic_monitor.status();state['traffic']=traffic_status
        if not c['settings'].get('auto_mode',True) or not states:return
        assignments=c['clients']['assignments'];r=get_controller(c);best=r.best(states)
        if best is None:return
        wan_loads={w.get('name'):0.0 for w in c['wan']}
        for cl in clients:
            assigned=assignments.get(cl['ip'])
            if assigned and cl['ip'] in rates:wan_loads[assigned]=wan_loads.get(assigned,0.0)+rates[cl['ip']]
        for cl in clients:
            ip=cl['ip'];current=assignments.get(ip)
            if not current:
                if not r.router.dry_run:
                    try:await apply_assignment(c,ip,next(w for w in c['wan'] if w['name']==best.name),'initial auto assignment')
                    except Exception as exc:state['errors'].append(f'{ip}: {exc}')
                else:
                    r.client_wan[ip]=best.name
                    event={'time':now,'ip':ip,'from':None,'to':best.name,'reason':'DRY-RUN: initial auto assignment','status':'not applied'}
                    if not any(x.get('ip')==ip and x.get('to')==best.name and x.get('status')=='not applied' for x in state['last_switches'][-20:]):state['last_switches'].append(event)
                continue
            desired,reason=r.decide(ip,states,
                traffic_mbps=rates.get(ip,0.0) if traffic_status['ready'] else None,
                wan_loads=wan_loads,traffic_available=traffic_status['ready'])
            if desired is None or desired.name==current:continue
            target=next((w for w in c['wan'] if w['name']==desired.name),None)
            old=next((w for w in c['wan'] if w['name']==current),None)
            if not target:continue
            try:
                if not r.router.dry_run:
                    result=await apply_assignment(c,ip,target,reason)
                    if not result.get('applied'):continue
                    status='applied'
                else:status='DRY-RUN: not applied'
                state['last_switches'].append({'time':now,'ip':ip,'from':current,'to':desired.name,'reason':reason,'status':status})
            except Exception as exc:
                if old and not r.router.dry_run:
                    try:await apply_assignment(c,ip,old,'automatic rollback after verification failure')
                    except Exception as rollback:state['errors'].append(f'{ip}: rollback failed: {rollback}')
                state['errors'].append(f'{ip}: {exc}')
        state['last_switches']=state['last_switches'][-150:]
    except Exception as exc:
        state['message']='Ошибка анализа: '+str(exc)[:240];state['errors']=[state['message']]
    finally:state['busy']=False

async def periodic():
    while True:
        await analyze_once()
        try:c=load();interval=float(c['settings'].get('interval_seconds',5))
        except Exception:interval=5
        await asyncio.sleep(max(2,min(300,interval)))

@app.on_event('startup')
async def startup():app.state.task=asyncio.create_task(periodic())
@app.on_event('shutdown')
async def shutdown():
    t=getattr(app.state,'task',None)
    if t:t.cancel()

@app.get('/')
async def root():return {'app':'Балансировщик 3.0','version':VERSION,'ui':'/control','api':'/docs'}
@app.get('/control',include_in_schema=False)
async def control():return FileResponse(ROOT/'static'/'index.html')
@app.get('/api/health')
async def health():return {'ok':True,'version':VERSION,'busy':state['busy']}
@app.get('/api/system')
async def system():
    import psutil
    c=load()
    return {'name':c['app']['name'],'version':VERSION,'cpu':psutil.cpu_percent(),
        'ram':psutil.virtual_memory().percent,'uptime':int(time.time()-psutil.boot_time()),
        'dry_run':c['settings'].get('dry_run',True),'last_run':state['last_run'],
        'message':state['message'],'errors':state['errors']}
@app.get('/api/interfaces')
async def interfaces():return discover_roles()
@app.get('/api/wans')
async def wans():
    if not state['states']:await analyze_once()
    return [{'name':s.name,'interface':s.interface,'gateway':s.gateway,'table':s.table,
        'online':s.online,'status':s.status,'error':s.error,'metrics':s.metrics,'scores':s.scores,
        'last_speedtest':state['speedtests'].get(s.name)} for s in state['states']]
@app.get('/api/history')
async def history(limit:int=240):
    if limit<1 or limit>600:raise HTTPException(400,'limit должен быть 1..600')
    return state['history'][-limit:]
@app.get('/api/clients')
async def clients():
    c=load();store=ClientStore(ROOT/'clients.json')
    found=await asyncio.to_thread(discover_clients,c.get('lan',{}).get('interface') or None,True)
    a=c['clients']['assignments']
    return [{**x,'name':store.name_for(x['ip'],x.get('hostname') or x['ip']),
        'wan':a.get(x['ip']) or get_controller(c).client_wan.get(x['ip']),
        'assignment_saved':x['ip'] in a,
        'traffic_mbps':state['traffic'].get('rates_mbps',{}).get(x['ip']) if state['traffic'].get('ready') else None} for x in found]
@app.get('/api/config')
async def config():return load()
@app.get('/api/events')
async def events():return {'switches':state['last_switches'],'errors':state['errors'],'message':state['message'],'traffic':state['traffic']}
@app.get('/api/traffic')
async def traffic():return state['traffic']
@app.get('/api/routing')
async def routing():
    c=load();return LinuxRouter(bool(c['settings'].get('dry_run',True))).show_state()

@app.post('/api/speedtest/{wan_name}')
async def speedtest_one(wan_name:str):
    c=load();wan=next((w for w in c['wan'] if w['name']==wan_name),None)
    if not wan:raise HTTPException(404,'WAN не найден')
    lock=speed_locks.setdefault(wan_name,asyncio.Lock())
    if lock.locked():raise HTTPException(409,'Тест скорости этого WAN уже выполняется')
    async with lock:
        state['speedtest_busy'].append(wan_name)
        try:
            result=await asyncio.to_thread(run_speedtest,wan)
            state['speedtests'][wan_name]=result
            state['speedtest_history'].append({'time':result.get('tested_at',time.strftime('%H:%M:%S')),'timestamp':time.time(),'wans':{wan_name:{'download_mbps':result.get('download_mbps'),'upload_mbps':result.get('upload_mbps'),'ping_ms':result.get('ping_ms')}}})
            state['speedtest_history']=state['speedtest_history'][-120:]
            return result
        except Exception as exc:
            result={'wan':wan_name,'interface':wan['interface'],'status':'ERROR','error':str(exc)[:240],
                    'tested_at':time.strftime('%Y-%m-%d %H:%M:%S')}
            state['speedtests'][wan_name]=result
            state['speedtest_history'].append({'time':result.get('tested_at',time.strftime('%H:%M:%S')),'timestamp':time.time(),'wans':{wan_name:{'download_mbps':None,'upload_mbps':None,'ping_ms':None}}})
            state['speedtest_history']=state['speedtest_history'][-120:]
            raise HTTPException(502,result['error'])
        finally:
            if wan_name in state['speedtest_busy']:state['speedtest_busy'].remove(wan_name)
@app.get('/api/speedtest/history')
async def speedtest_history():return state['speedtest_history']

@app.post('/api/speedtest')
async def speedtest_all():
    c=load();results=[]
    for wan in c['wan']:
        try:results.append(await speedtest_one(wan['name']))
        except HTTPException as exc:results.append({'wan':wan['name'],'status':'ERROR','error':exc.detail})
    return {'results':results}

@app.patch('/api/settings')
async def patch_settings(p:SettingPatch):
    c=load();data=p.model_dump(exclude_none=True) if hasattr(p,'model_dump') else p.dict(exclude_none=True)
    if data.get('switching_mode') not in (None,'margin','bad_cycles','both'):raise HTTPException(400,'Неверный режим')
    if 'interval_seconds' in data and not 2<=data['interval_seconds']<=300:raise HTTPException(400,'Интервал 2..300 секунд')
    if 'bad_cycles_before_switch' in data and data['bad_cycles_before_switch']<1:raise HTTPException(400,'Циклы >= 1')
    if 'traffic_switch_block_mbps' in data and not 0.1<=data['traffic_switch_block_mbps']<=100000:raise HTTPException(400,'Порог трафика должен быть 0.1..100000 Мбит/с')
    if 'idle_cycles_before_rebalance' in data and data['idle_cycles_before_rebalance']<1:raise HTTPException(400,'Циклы простоя >= 1')
    if 'rebalance_min_difference_percent' in data and not 1<=data['rebalance_min_difference_percent']<=100:raise HTTPException(400,'Разница загрузки должна быть 1..100%')
    if 'rebalance_max_score_loss' in data and not 0<=data['rebalance_max_score_loss']<=100:raise HTTPException(400,'Допустимое снижение рейтинга 0..100')
    if 'dry_run' in data and data['dry_run'] is False and os.geteuid()!=0:raise HTTPException(403,'Для отключения DRY-RUN нужен root backend')
    c['settings'].update(data);save(c);return c['settings']
@app.patch('/api/scoring')
async def patch_scoring(p:ScoringPatch):
    c=load();data=p.model_dump(exclude_none=True) if hasattr(p,'model_dump') else p.dict(exclude_none=True)
    updated={**c['scoring'],**data}
    try:validate_weights(updated)
    except ValueError as exc:raise HTTPException(400,str(exc))
    c['scoring']=updated;save(c);return c['scoring']
@app.put('/api/clients/{ip}/name')
async def rename(ip:str,p:ClientName):
    try:ipaddress.ip_address(ip)
    except ValueError:raise HTTPException(400,'Некорректный IP')
    ClientStore(ROOT/'clients.json').set_name(ip,p.name);return {'ok':True}
@app.post('/api/clients/{ip}/wan')
async def assign(ip:str,p:WanAssign):
    try:addr=ipaddress.ip_address(ip);assert addr.version==4 and not addr.is_unspecified and not addr.is_multicast
    except Exception:raise HTTPException(400,'Нужен корректный IPv4 клиента')
    c=load();target=next((w for w in c['wan'] if w['name']==p.wan),None)
    if not target:raise HTTPException(404,'WAN не найден')
    old_name=c['clients']['assignments'].get(str(addr));old=next((w for w in c['wan'] if w['name']==old_name),None);r=get_controller(c)
    try:
        result=await apply_assignment(c,str(addr),target,'manual assignment')
        if not result.get('applied'):
            r.client_wan[str(addr)]=target['name']
            return {'ok':True,'applied':False,'dry_run':True,'commands':r.router.last_commands[-10:],'message':'DRY-RUN: реальные правила не изменены'}
        state['last_switches'].append({'time':time.strftime('%H:%M:%S'),'ip':str(addr),'from':old_name,'to':target['name'],'reason':'manual','status':'applied'})
        return {'ok':True,'applied':True,'message':f'Маршрут {addr} -> {target["name"]} применён и проверен'}
    except Exception as exc:
        if old and not r.router.dry_run:
            try:await apply_assignment(c,str(addr),old,'rollback after manual failure')
            except Exception:pass
        raise HTTPException(500,str(exc))
@app.post('/api/analyze')
async def analyze():await analyze_once();return {'ok':True,'message':state['message']}
