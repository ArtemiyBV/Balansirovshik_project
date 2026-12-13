from collections import defaultdict, deque
from datetime import datetime

from PySide6.QtCore import Qt, QTimer
from PySide6.QtGui import QFont
from PySide6.QtWidgets import (
    QMainWindow, QWidget, QVBoxLayout, QHBoxLayout, QLabel,
    QPushButton, QFrame, QGridLayout, QScrollArea, QMessageBox
)

from matplotlib.backends.backend_qtagg import FigureCanvasQTAgg
from matplotlib.figure import Figure

from monitor import MonitorWorker
from evaluator import evaluate_all
from route_manager import get_default_route, set_default_route

class ChartCanvas(FigureCanvasQTAgg):
    def __init__(self):
        self.figure = Figure(figsize=(8, 4), tight_layout=True)
        self.ax = self.figure.add_subplot(111)
        super().__init__(self.figure)

    def update_chart(self, history, selected):
        self.ax.clear()
        self.ax.set_title("Рейтинг сети")
        self.ax.set_xlabel("Time")
        self.ax.set_ylabel("Рейтинг (0–100)")
        self.ax.set_ylim(0, 100)
        self.ax.grid(True, alpha=0.2)

        for name, values in history.items():
            if not values:
                continue
            xs = range(len(values))
            self.ax.plot(xs, list(values), marker="o", markersize=2, label=name)

        if history:
            self.ax.legend(loc="upper right")

        self.figure.canvas.draw_idle()

class MetricCard(QFrame):
    def __init__(self, title):
        super().__init__()
        self.setObjectName("metricCard")
        layout = QVBoxLayout(self)
        self.title = QLabel(title)
        self.title.setObjectName("metricTitle")
        self.value = QLabel("—")
        self.value.setObjectName("metricValue")
        layout.addWidget(self.title)
        layout.addWidget(self.value)

    def set_value(self, value):
        self.value.setText(value)

class MainWindow(QMainWindow):
    def __init__(self):
        super().__init__()
        self.setWindowTitle("Динамический анализатор сети")
        self.resize(1250, 760)

        self.history = defaultdict(lambda: deque(maxlen=30))
        self.latest = []
        self.active = get_default_route()

        self.build_ui()

        self.worker = MonitorWorker(self.on_measurement, interval=5)
        self.worker.start()

    def closeEvent(self, event):
        self.worker.stop()
        event.accept()

    def build_ui(self):
        self.setStyleSheet("""
            QMainWindow { background: #10131a; color: #eef2f7; }
            QLabel { color: #eef2f7; }
            QFrame#sidebar, QFrame#panel, QFrame#metricCard {
                background: #171c25;
                border: 1px solid #252d3a;
                border-radius: 12px;
            }
            QLabel#title { font-size: 24px; font-weight: 700; }
            QLabel#subtitle { color: #8f9aaa; }
            QLabel#metricTitle { color: #8f9aaa; font-size: 12px; }
            QLabel#metricValue { font-size: 21px; font-weight: 700; }
            QPushButton {
                background: #222a36;
                border: 1px solid #303a49;
                border-radius: 8px;
                padding: 9px 14px;
            }
            QPushButton:hover { background: #2b3544; }
            QPushButton#apply { background: #304b3b; }
            QScrollArea { border: none; }
        """)

        central = QWidget()
        root = QVBoxLayout(central)
        root.setContentsMargins(20, 18, 20, 18)
        self.setCentralWidget(central)

        header = QHBoxLayout()
        title_box = QVBoxLayout()
        title = QLabel("ДИНАМИЧЕСКИЙ АНАЛИЗАТОР СЕТИ")
        title.setObjectName("title")
        subtitle = QLabel("Мониторинг и выбор оптимального сетевого подключения")
        subtitle.setObjectName("subtitle")
        title_box.addWidget(title)
        title_box.addWidget(subtitle)
        header.addLayout(title_box)
        header.addStretch()

        self.status = QLabel("● СИСТЕМА АКТИВНА")
        self.status.setStyleSheet("color: #6fd28c; font-weight: 700;")
        header.addWidget(self.status)
        root.addLayout(header)

        body = QHBoxLayout()
        root.addLayout(body, 1)

        sidebar = QFrame()
        sidebar.setObjectName("sidebar")
        sidebar.setFixedWidth(285)
        side = QVBoxLayout(sidebar)

        lbl = QLabel("ПОДКЛЮЧЕНИЯ")
        lbl.setStyleSheet("font-weight:700;")
        side.addWidget(lbl)

        self.scroll = QScrollArea()
        self.scroll.setWidgetResizable(True)
        self.conn_widget = QWidget()
        self.conn_layout = QVBoxLayout(self.conn_widget)
        self.conn_layout.addStretch()
        self.scroll.setWidget(self.conn_widget)
        side.addWidget(self.scroll, 1)

        self.apply_btn = QPushButton("Применить выбранный маршрут")
        self.apply_btn.setObjectName("apply")
        self.apply_btn.clicked.connect(self.apply_route)
        side.addWidget(self.apply_btn)

        body.addWidget(side)

        right = QVBoxLayout()
        body.addLayout(right, 1)

        panel = QFrame()
        panel.setObjectName("panel")
        panel_layout = QVBoxLayout(panel)

        current_row = QHBoxLayout()
        current_label = QLabel("ТЕКУЩИЙ МАРШРУТ")
        current_label.setStyleSheet("font-weight:700;")
        self.current_route = QLabel("—")
        self.current_route.setStyleSheet("font-size:18px; font-weight:700;")
        current_row.addWidget(current_label)
        current_row.addStretch()
        current_row.addWidget(self.current_route)
        panel_layout.addLayout(current_row)

        self.chart = ChartCanvas()
        panel_layout.addWidget(self.chart, 1)
        right.addWidget(panel, 1)

        metrics = QGridLayout()
        self.cards = {}
        for i, name in enumerate(["Ping", "Jitter", "Packet loss", "Download", "Upload", "Score"]):
            card = MetricCard(name)
            self.cards[name] = card
            metrics.addWidget(card, i // 3, i % 3)
        right.addLayout(metrics)

        self.log = QLabel("Ожидание первого измерения…")
        self.log.setObjectName("subtitle")
        right.addWidget(self.log)

    def on_measurement(self, raw):
        data = evaluate_all(raw)
        self.latest = data

        if data:
            best = data[0]
            for item in data:
                self.history[item["name"]].append(item["score"])

            self.chart.update_chart(self.history, self.active)
            self.current_route.setText(self.active or "не определён")

            shown = next((x for x in data if x["name"] == (self.active or best["name"])), best)
            for key, value in [
                ("Ping", f'{shown["ping"]:.1f} ms'),
                ("Jitter", f'{shown["jitter"]:.1f} ms'),
                ("Packet loss", f'{shown["loss"]:.1f} %'),
                ("Download", f'{shown["download"]:.1f} Mbps'),
                ("Upload", f'{shown["upload"]:.1f} Mbps'),
                ("Score", f'{shown["score"]:.1f}/100'),
            ]:
                self.cards[key].set_value(value)

            self.log.setText(
                f'{datetime.now().strftime("%H:%M:%S")}  '
                f'Лучшее подключение: {best["name"]} '
                f'({best["score"]:.1f}/100)'
            )

        self.rebuild_connections(data)

    def rebuild_connections(self, data):
        while self.conn_layout.count():
            item = self.conn_layout.takeAt(0)
            if item.widget():
                item.widget().deleteLater()

        for item in data:
            text = (
                f'● {item["name"]}\n'
                f'   Score: {item["score"]:.1f}/100\n'
                f'   Ping: {item["ping"]:.1f} ms'
            )
            label = QLabel(text)
            label.setStyleSheet(
                "padding:10px; background:#1d2430; border-radius:8px;"
            )
            self.conn_layout.addWidget(label)

        self.conn_layout.addStretch()

    def apply_route(self):
        if not self.latest:
            QMessageBox.information(self, "Нет данных", "Сначала дождитесь измерения.")
            return

        best = self.latest[0]
        answer = QMessageBox.question(
            self,
            "Переключить маршрут?",
            f'Переключить default route на {best["name"]}?\n\n'
            "Для этого нужны права root.",
        )
        if answer != QMessageBox.StandardButton.Yes:
            return

        ok, msg = set_default_route(best["name"])
        QMessageBox.information(self, "Результат", msg)
        if ok:
            self.active = best["name"]
            self.current_route.setText(self.active)
