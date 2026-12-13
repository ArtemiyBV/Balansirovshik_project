from dataclasses import dataclass
from pathlib import Path

import psutil

from analyzer.metrics import ping_host
from analyzer.scoring import calculate_score

@dataclass
class ProviderState:
    name: str
    interface: str
    gateway: str
    table: int
    online: bool
    metrics: dict
    scores: dict
    status: str = 'ERROR'
    error: str = None

class ProviderManager:
    def __init__(self, wans, scoring):
        self.wans = wans
        self.scoring = scoring

    @staticmethod
    def _interface_problem(interface):
        stats = psutil.net_if_stats().get(interface)
        if stats is None:
            return 'OFFLINE', 'Сетевой интерфейс не найден'

        carrier_file = Path('/sys/class/net') / interface / 'carrier'
        try:
            if carrier_file.exists() and carrier_file.read_text().strip() == '0':
                return 'OFFLINE', 'Нет физического соединения: проверьте кабель и порт'
        except OSError:
            pass

        if not stats.isup:
            return 'OFFLINE', 'Сетевой интерфейс выключен (DOWN)'

        ipv4 = []
        for address in psutil.net_if_addrs().get(interface, []):
            if getattr(address.family, 'name', '') == 'AF_INET':
                ipv4.append(address.address)
        if not ipv4:
            return 'ERROR', 'WAN-интерфейс не получил IPv4-адрес'

        return None, None

    def _failed_state(self, wan, status, error):
        metrics = {
            'ping_ms': None,
            'jitter_ms': None,
            'loss_percent': None,
            'download_mbps': None,
            'upload_mbps': None,
        }
        parts = {'ping': None, 'jitter': None, 'loss': None, 'download': None, 'upload': None}
        return ProviderState(
            wan['name'], wan['interface'], wan.get('gateway', 'auto'),
            int(wan['table']), False, metrics,
            {'score': 0.0, 'parts': parts}, status, error
        )

    def test_one(self, wan):
        try:
            status, error = self._interface_problem(wan['interface'])
            if status:
                return self._failed_state(wan, status, error)

            targets = self.scoring.get('ping_targets') or ['1.1.1.1']
            if not targets:
                return self._failed_state(wan, 'ERROR', 'Не заданы адреса для проверки ping')

            results = [
                ping_host(target, count=3, timeout=2, interface=wan['interface'])
                for target in targets
            ]

            for target, result in zip(targets, results):
                if not result.ok:
                    reason = result.error or 'Некорректный результат ping'
                    return self._failed_state(
                        wan, 'ERROR', 'Проверка ' + str(target) + ': ' + reason
                    )

            metrics = {
                'ping_ms': sum(x.avg_ms for x in results) / len(results),
                'jitter_ms': sum(x.jitter_ms for x in results) / len(results),
                'loss_percent': sum(x.loss_percent for x in results) / len(results),
                'download_mbps': None,
                'upload_mbps': None,
            }
            score, parts = calculate_score(metrics, self.scoring)
            return ProviderState(
                wan['name'], wan['interface'], wan.get('gateway', 'auto'),
                int(wan['table']), True, metrics,
                {'score': score, 'parts': parts}, 'ONLINE', None
            )
        except Exception as exc:
            return self._failed_state(wan, 'ERROR', 'Ошибка анализа WAN: ' + str(exc)[:180])

    def test_all(self):
        return [self.test_one(wan) for wan in self.wans]
