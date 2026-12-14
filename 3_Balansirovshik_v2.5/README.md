# ДАННАЯ ВЕРСИЯ НЕ ВКЛЮЧАЕТ В СЕБЯ ФУНКЦИИ МАРШРУТИЗАЦИИ


# Балансировщик 2.5

Веб-ориентированная версия multi-WAN анализатора/роутера для Ubuntu Server 22.04.

## Что это
- FastAPI backend + HTML/CSS/JS frontend.
- Автоматическое обнаружение сетевых интерфейсов и предварительное определение LAN/WAN.
- Мониторинг ping/jitter/loss и наблюдаемого трафика.
- Рейтинг WAN по взвешенной формуле.
- Клиенты LAN: только REACHABLE, IP/MAC/interface/hostname.
- Ручное назначение WAN клиенту.
- Автоматическая логика переключения с порогом рейтинга, количеством проигрышей и cooldown.
- Setup Wizard, который сначала диагностирует систему и только затем предлагает действия.

## Важное ограничение текущего 2.5.0
Системное применение Netplan/dnsmasq/nftables специально не выполняется автоматически в этой первой сборке. Сетапер создаёт/обновляет конфигурацию приложения и сервис веб-панели, но оставляет опасные изменения сети отдельным этапом. Это сделано, чтобы не потерять SSH и сначала проверить UI/API.

## Быстрый запуск на обычном ПК
Нужен Python 3.10+.

```bash
python -m venv .venv
# Linux: .venv/bin/pip install -r requirements.txt
# Windows: .venv\\Scripts\\pip install -r requirements.txt
# Linux: .venv/bin/python -m backend.run
# Windows: .venv\\Scripts\\python -m backend.run
```

Открыть `http://127.0.0.1:8080`.

## Ubuntu Server 22.04
```bash
sudo python3 setup.py
```

После setup:
```bash
.venv/bin/python -m backend.run
```

