import sys, time, traceback, os, shutil
from pathlib import Path
from datetime import datetime
import yaml
from PySide6.QtCore import Qt, QThread, Signal, QTimer
from PySide6.QtWidgets import (QApplication, QMainWindow, QWidget, QVBoxLayout,
    QHBoxLayout, QLabel, QPushButton, QTableWidget, QTableWidgetItem, QHeaderView,
    QMessageBox, QDialog, QPlainTextEdit, QDialogButtonBox, QComboBox, QFormLayout,
    QSpinBox, QDoubleSpinBox, QCheckBox, QGroupBox, QSplitter)
from analyzer.metrics import ping_host, measure_throughput
from analyzer.scoring import calculate_score
from network.clients import discover_clients
from network.routing import LinuxRouter
from storage.clients import ClientStore

BASE = Path(__file__).resolve().parent
CONFIG = BASE / 'config.yaml'

def load_config():
    with CONFIG.open('r', encoding='utf-8') as f:
        cfg = yaml.safe_load(f)
    validate_config(cfg)
    return cfg

def validate_config(cfg):
    for key in ('settings', 'scoring', 'lan', 'wan'):
        if key not in cfg:
            raise ValueError(f'В config.yaml отсутствует раздел {key}')
    if not cfg['wan']:
        raise ValueError('Добавьте хотя бы одного провайдера в config.yaml')
    total = sum(float(cfg['scoring'][k]) for k in ('ping_weight','jitter_weight','loss_weight','download_weight','upload_weight'))
    if abs(total - 100) > .001:
        raise ValueError(f'Сумма весов должна быть 100%, сейчас {total:g}%')
    if float(cfg['settings']['interval_seconds']) < 1:
        raise ValueError('Интервал измерений не может быть меньше 1 секунды')

class ScanWorker(QThread):
    results = Signal(object, object, str)
    def __init__(self, cfg):
        super().__init__()
        self.cfg = cfg
    def run(self):
        try:
            states=[]
            for p in self.cfg['wan']:
                iface=p['interface']
                target=p.get('target') or self.cfg['scoring']['ping_targets'][0]
                ping=ping_host(target, interface=iface)
                down, up=measure_throughput(iface, interval=.25)
                metrics={'ping_ms':ping.avg_ms,'jitter_ms':ping.jitter_ms,'loss_percent':ping.loss_percent,'download_mbps':down,'upload_mbps':up}
                scores=calculate_score(metrics,self.cfg['scoring'])
                states.append({'name':p['name'],'interface':iface,'gateway':p.get('gateway','auto'),'table':int(p.get('table',101)), 'target':target,'metrics':metrics,'scores':scores,'online':ping.loss_percent<100})
            clients=discover_clients()
            self.results.emit(states,clients,'')
        except Exception as e:
            self.results.emit([],[],f'{type(e).__name__}: {e}')

class ConfigDialog(QDialog):
    def __init__(self, parent=None):
        super().__init__(parent)
        self.setWindowTitle('Редактор config.yaml')
        self.resize(760,620)
        layout=QVBoxLayout(self)
        self.editor=QPlainTextEdit()
        self.editor.setPlainText(CONFIG.read_text(encoding='utf-8'))
        layout.addWidget(QLabel('Можно редактировать текущий YAML. Перед сохранением структура проверяется.'))
        layout.addWidget(self.editor)
        buttons=QDialogButtonBox(QDialogButtonBox.Save|QDialogButtonBox.Cancel)
        buttons.accepted.connect(self.save); buttons.rejected.connect(self.reject)
        layout.addWidget(buttons)
    def save(self):
        try:
            candidate=yaml.safe_load(self.editor.toPlainText())
            validate_config(candidate)
        except Exception as e:
            QMessageBox.critical(self,'Ошибка конфигурации',str(e)); return
        backup=CONFIG.with_suffix('.yaml.bak')
        if CONFIG.exists(): shutil.copy2(CONFIG,backup)
        CONFIG.write_text(self.editor.toPlainText().rstrip()+'\n',encoding='utf-8')
        self.accept()

class MainWindow(QMainWindow):
    def __init__(self):
        super().__init__()
        self.setWindowTitle('Балансировщик V2.1 — сетевой анализатор и multi-WAN роутер')
        self.resize(1180,760)
        self.cfg=load_config(); self.worker=None; self.states=[]; self.clients=[]
        self.router=LinuxRouter(dry_run=bool(self.cfg['settings'].get('dry_run',False)))
        self.store=ClientStore(str(BASE/'clients.json'))
        central=QWidget(); self.setCentralWidget(central); outer=QVBoxLayout(central)
        header=QHBoxLayout()
        title=QLabel('БАЛАНСИРОВЩИК V2.1'); title.setObjectName('title')
        self.status=QLabel('Готов к запуску')
        self.auto=QCheckBox('Автоматически выбирать WAN'); self.auto.setChecked(bool(self.cfg['settings'].get('auto_mode',True)))
        self.auto.stateChanged.connect(self.toggle_auto)
        self.scan=QPushButton('Обновить сейчас'); self.scan.clicked.connect(self.refresh)
        self.edit=QPushButton('Настройки'); self.edit.clicked.connect(self.edit_config)
        header.addWidget(title); header.addStretch(); header.addWidget(self.auto); header.addWidget(self.scan); header.addWidget(self.edit)
        outer.addLayout(header); outer.addWidget(self.status)
        split=QSplitter(Qt.Vertical); outer.addWidget(split,1)
        provider_box=QWidget(); pv=QVBoxLayout(provider_box); pv.addWidget(QLabel('ПРОВАЙДЕРЫ / КАЧЕСТВО КАНАЛОВ'))
        self.provider_table=QTableWidget(0,8); self.provider_table.setHorizontalHeaderLabels(['Провайдер','Интерфейс','Статус','Рейтинг','Ping, ms','Jitter, ms','Потери, %','Трафик ↓ / ↑ Mbps'])
        self.provider_table.horizontalHeader().setSectionResizeMode(QHeaderView.Stretch); self.provider_table.setEditTriggers(QTableWidget.NoEditTriggers); self.provider_table.setSelectionBehavior(QTableWidget.SelectRows); pv.addWidget(self.provider_table); split.addWidget(provider_box)
        client_box=QWidget(); cv=QVBoxLayout(client_box); cv.addWidget(QLabel('КЛИЕНТЫ LAN'))
        self.client_table=QTableWidget(0,6); self.client_table.setHorizontalHeaderLabels(['Имя','IPv4','MAC','Состояние','WAN','Назначить WAN вручную'])
        self.client_table.horizontalHeader().setSectionResizeMode(QHeaderView.Stretch); self.client_table.setEditTriggers(QTableWidget.NoEditTriggers); cv.addWidget(self.client_table)
        row=QHBoxLayout(); self.rename=QPushButton('Переименовать выбранный ПК'); self.rename.clicked.connect(self.rename_client); self.apply_route=QPushButton('Применить WAN выбранному ПК'); self.apply_route.clicked.connect(self.manual_route); row.addWidget(self.rename); row.addWidget(self.apply_route); row.addStretch(); cv.addLayout(row); split.addWidget(client_box)
        self.log=QPlainTextEdit(); self.log.setReadOnly(True); self.log.setMaximumBlockCount(300); self.log.setMaximumHeight(120); outer.addWidget(self.log)
        self.setStyleSheet('QMainWindow{background:#111827;color:#e5e7eb} QWidget{color:#e5e7eb;font-size:13px} QTableWidget,QPlainTextEdit{background:#1f2937;gridline-color:#374151;border:1px solid #374151} QHeaderView::section{background:#374151;padding:6px;border:0} QPushButton{background:#2563eb;padding:8px 12px;border-radius:5px} QPushButton:hover{background:#1d4ed8} QCheckBox{spacing:6px} QLabel#title{font-size:22px;font-weight:700;color:#60a5fa}')
        self.timer=QTimer(self); self.timer.timeout.connect(self.refresh); self.timer.start(max(1000,int(float(self.cfg['settings']['interval_seconds'])*1000)))
        self.refresh()
    def add_log(self,msg): self.log.appendPlainText(f'[{datetime.now():%H:%M:%S}] {msg}')
    def toggle_auto(self,state):
        self.cfg['settings']['auto_mode']=bool(state)
        self.add_log('Автоматический выбор WAN '+('включён' if state else 'выключен'))
    def edit_config(self):
        dlg=ConfigDialog(self)
        if dlg.exec():
            try:
                self.cfg=load_config(); self.router=LinuxRouter(dry_run=bool(self.cfg['settings'].get('dry_run',False)))
                self.auto.setChecked(bool(self.cfg['settings'].get('auto_mode',True)))
                self.timer.setInterval(max(1000,int(float(self.cfg['settings']['interval_seconds'])*1000)))
                self.add_log('Конфигурация сохранена; резервная копия config.yaml.bak')
                self.refresh()
            except Exception as e: QMessageBox.critical(self,'Ошибка',str(e))
    def refresh(self):
        if self.worker and self.worker.isRunning(): return
        try: self.cfg=load_config()
        except Exception as e: self.status.setText(f'Ошибка config.yaml: {e}'); return
        self.scan.setEnabled(False); self.status.setText('Измеряю каналы…')
        self.worker=ScanWorker(self.cfg); self.worker.results.connect(self.got_results); self.worker.finished.connect(lambda:self.scan.setEnabled(True)); self.worker.start()
    def got_results(self,states,clients,error):
        if error:
            self.status.setText('Ошибка измерения: '+error); self.add_log(error); return
        self.states=states; self.clients=clients
        self.provider_table.setRowCount(len(states))
        for r,s in enumerate(states):
            m=s['metrics']; cells=[s['name'],s['interface'],'ONLINE' if s['online'] else 'OFFLINE',f"{s['scores']['score']:.1f}",self.fmt(m['ping_ms']),self.fmt(m['jitter_ms']),f"{m['loss_percent']:.1f}",f"{m['download_mbps']:.1f} / {m['upload_mbps']:.1f}"]
            for c,val in enumerate(cells): self.provider_table.setItem(r,c,QTableWidgetItem(str(val)))
        self.client_table.setRowCount(len(clients))
        for r,c in enumerate(clients):
            ip=c['ip']; name=self.store.name_for(ip,ip); current=self.store.data.get('_wan_'+ip,'—')
            combo=QComboBox(); combo.addItem('Авто',None)
            for s in states: combo.addItem(s['name'],s['name'])
            cells=[name,ip,c['mac'],c.get('state','?'),current]
            for col,val in enumerate(cells): self.client_table.setItem(r,col,QTableWidgetItem(str(val)))
            self.client_table.setCellWidget(r,5,combo)
        if self.auto.isChecked() and not self.cfg['settings'].get('dry_run',False):
            if os.geteuid()!=0:
                self.status.setText('Мониторинг работает; для изменения маршрутов запустите GUI через sudo.')
            else:
                self.auto_routes(states,clients)
        else: self.status.setText(f'Обновлено {datetime.now():%H:%M:%S} · провайдеров: {len(states)} · клиентов: {len(clients)}')
    @staticmethod
    def fmt(value): return '—' if value is None else f'{value:.2f}'
    def auto_routes(self,states,clients):
        good=[s for s in states if s['online'] and s['scores']['score']>=float(self.cfg['settings'].get('minimum_score',30))]
        if not good: self.status.setText('Нет доступных WAN с приемлемым рейтингом'); return
        best=max(good,key=lambda s:s['scores']['score'])
        changed=0
        try:
            for state in states:
                if state['online']:
                    self.router.setup_wan_table(state)
        except Exception as e:
            self.add_log(f'Не удалось подготовить таблицы маршрутизации: {e}')
            self.status.setText('Ошибка настройки таблиц маршрутизации; проверь шлюзы WAN')
            return
        for client in clients:
            ip=client['ip']; current=self.store.data.get('_wan_'+ip)
            chosen=best
            if current:
                old=next((s for s in states if s['name']==current and s['online']),None)
                if old and best['name']!=old['name'] and best['scores']['score']-old['scores']['score']<float(self.cfg['settings'].get('switch_margin',5)): chosen=old
            try:
                self.router.set_client_wan(ip,{'table':chosen['table']})
                if current!=chosen['name']:
                    self.store.data['_wan_'+ip]=chosen['name']; changed+=1
            except Exception as e: self.add_log(f'Маршрут {ip}: {e}')
        if changed: self.store.save(); self.add_log(f'Автомаршрутизация: назначено/обновлено маршрутов {changed}')
        self.status.setText(f'Авто: лучший канал {best["name"]} ({best["scores"]["score"]:.1f}) · клиентов: {len(clients)}')
    def selected_client_row(self):
        row=self.client_table.currentRow()
        if row<0 or row>=len(self.clients): QMessageBox.information(self,'Выбор ПК','Сначала выбери строку клиента.'); return None
        return row
    def rename_client(self):
        row=self.selected_client_row()
        if row is None:return
        from PySide6.QtWidgets import QInputDialog
        ip=self.clients[row]['ip']; old=self.store.name_for(ip,ip)
        name,ok=QInputDialog.getText(self,'Имя клиента','Название ПК:',text=old)
        if ok and name.strip(): self.store.set_name(ip,name.strip()); self.refresh()
    def manual_route(self):
        row=self.selected_client_row()
        if row is None:return
        combo=self.client_table.cellWidget(row,5); name=combo.currentData()
        if not name: QMessageBox.information(self,'Маршрут','Выбери конкретного провайдера, не «Авто».'); return
        if os.geteuid()!=0 and not self.cfg['settings'].get('dry_run',False): QMessageBox.warning(self,'Нужны права','Для изменения маршрута запусти: sudo .venv/bin/python gui.py'); return
        provider=next((s for s in self.states if s['name']==name),None)
        if not provider:return
        ip=self.clients[row]['ip']
        try:
            self.router.setup_wan_table(provider)
            self.router.set_client_wan(ip,{'table':provider['table']})
            self.store.data['_wan_'+ip]=name; self.store.save()
            self.add_log(f'Вручную: {ip} → {name}'); self.status.setText(f'{ip} направлен через {name}')
        except Exception as e: QMessageBox.critical(self,'Ошибка маршрутизации',str(e))

if __name__=='__main__':
    app=QApplication(sys.argv)
    try: window=MainWindow()
    except Exception as exc:
        QMessageBox.critical(None,'Не удалось запустить GUI',str(exc)); raise
    window.show(); sys.exit(app.exec())
