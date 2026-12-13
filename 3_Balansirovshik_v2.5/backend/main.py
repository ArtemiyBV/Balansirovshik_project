import asyncio
import copy
import json
import time
from pathlib import Path
import yaml
from fastapi import FastAPI, HTTPException
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field
from analyzer.metrics import ping_host
from network.interfaces import list_interfaces, discover_roles
from network.clients import discover_clients
from network.routing import LinuxRouter
from providers.manager import ProviderManager
from automation.failover import RouteController
from storage.clients import ClientStore

ROOT=Path(__file__).resolve().parents[1]
CONFIG=ROOT/"config.yaml"
app=FastAPI(title="Балансировщик 2.5",version="2.5.0")
app.mount("/static",StaticFiles(directory=ROOT/"static"),name="static")

class SettingPatch(BaseModel):
    interval_seconds: float|None=None; auto_mode: bool|None=None; minimum_score: float|None=None
    switch_margin: float|None=None; bad_cycles_before_switch: int|None=None; switch_cooldown_seconds: float|None=None
    switching_mode: str|None=None
class ClientName(BaseModel): name: str = Field(min_length=1,max_length=80)
class WanAssign(BaseModel): wan: str

state={"states":[],"history":[],"last_run":None,"busy":False,"message":"Ожидание проверки"}

def load(): return yaml.safe_load(CONFIG.read_text(encoding="utf-8"))
def save(cfg): CONFIG.write_text(yaml.safe_dump(cfg,allow_unicode=True,sort_keys=False),encoding="utf-8")
def controller(cfg): return RouteController(LinuxRouter(dry_run=bool(cfg["settings"].get("dry_run",True))),cfg.get("wan",[]),cfg["settings"])

async def analyze_once():
    if state["busy"]: return
    state["busy"]=True
    try:
        cfg=load(); pm=ProviderManager(cfg.get("wan",[]),cfg["scoring"]); states=await asyncio.to_thread(pm.test_all)
        state["states"]=states; state["last_run"]=time.time(); state["message"]="Проверка завершена"
        now=time.strftime("%H:%M:%S")
        state["history"].append({"time":now,"wans":{s.name:round(s.scores.get("score",0),2) for s in states}})
        state["history"]=state["history"][-120:]
    finally: state["busy"]=False

@app.get("/")
async def root(): return {"app":"Балансировщик 2.5","ui":"/static/index.html"}
@app.get("/api/system")
async def system():
    import psutil
    cfg=load(); return {"name":cfg["app"]["name"],"version":cfg["app"]["version"],"cpu":psutil.cpu_percent(),"ram":psutil.virtual_memory().percent,"uptime":int(time.time()-psutil.boot_time()),"dry_run":cfg["settings"].get("dry_run",True),"last_run":state["last_run"],"message":state["message"]}
@app.get("/api/interfaces")
async def interfaces(): return discover_roles()
@app.get("/api/wans")
async def wans():
    if not state["states"]: await analyze_once()
    return [{"name":s.name,"interface":s.interface,"gateway":s.gateway,"table":s.table,"online":s.online,"metrics":s.metrics,"scores":s.scores} for s in state["states"]]
@app.get("/api/history")
async def history(): return state["history"]
@app.get("/api/clients")
async def clients():
    cfg=load(); store=ClientStore(ROOT/"clients.json"); found=await asyncio.to_thread(discover_clients,cfg.get("lan",{}).get("interface") or None,True)
    return [{**c,"name":store.name_for(c["ip"],c.get("hostname") or c["ip"])} for c in found]
@app.get("/api/config")
async def config(): return load()
@app.patch("/api/settings")
async def patch_settings(p:SettingPatch):
    cfg=load(); data=p.model_dump(exclude_none=True)
    if data.get("switching_mode") not in (None,"margin","bad_cycles","both"): raise HTTPException(400,"Неверный режим переключения")
    cfg["settings"].update(data)
    save(cfg); return cfg["settings"]
@app.put("/api/clients/{ip}/name")
async def rename(ip:str,p:ClientName):
    store=ClientStore(ROOT/"clients.json"); store.set_name(ip,p.name); return {"ok":True}
@app.post("/api/clients/{ip}/wan")
async def assign(ip:str,p:WanAssign):
    cfg=load(); w=next((x for x in cfg.get("wan",[]) if x["name"]==p.wan),None)
    if not w: raise HTTPException(404,"WAN не найден")
    c=controller(cfg); c.apply(ip,w); return {"ok":True,"message":f"{ip} → {p.wan}","dry_run":c.router.dry_run}
@app.post("/api/analyze")
async def analyze(): await analyze_once(); return {"ok":True,"count":len(state["states"])}
@app.get("/api/health")
async def health(): return {"ok":True,"busy":state["busy"]}
