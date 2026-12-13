# Network_Analyzer

Прототип для проекта «Интеллектуальный анализатор сетевого трафика».

## Что умеет

- обнаруживает активные сетевые интерфейсы Linux;
- измеряет ping, jitter и packet loss;
- отслеживает фактический входящий/исходящий трафик интерфейса;
- рассчитывает Score 0–100;
- сравнивает подключения;
- показывает текущий маршрут;

## Установка

```bash
sudo apt update
sudo apt install -y python3 python3-pip python3-venv iproute2 iputils-ping

python3 -m venv .venv
source .venv/bin/activate
pip install -r requirements.txt
```

## Запуск

```bash
python3 main.py
```

Если нужно применять изменение маршрута:

```bash
sudo .venv/bin/python main.py
```

## Важное замечание о скорости

В MVP показатель Download/Upload — это скорость наблюдаемого трафика интерфейса за короткий интервал. Если интерфейс простаивает, значение будет близко к нулю.