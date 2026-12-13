import json
from pathlib import Path
class ClientStore:
    def __init__(self,path): self.path=Path(path)
    def _read(self):
        try: return json.loads(self.path.read_text(encoding='utf-8'))
        except (OSError,ValueError): return {}
    def name_for(self,ip,default): return self._read().get(ip,default)
    def set_name(self,ip,name):
        d=self._read(); d[ip]=name; self.path.write_text(json.dumps(d,ensure_ascii=False,indent=2),encoding='utf-8')
