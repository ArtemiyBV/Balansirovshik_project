set -euo pipefail

if [[ $EUID -ne 0 ]]; then
  echo "Запустите: sudo bash install.sh"
  exit 1
fi

apt-get update
apt-get install -y \
  python3 \
  python3-venv \
  python3-pip \
  python3-yaml \
  python3-psutil \
  samba-common-bin \
  iproute2 \
  iputils-ping \
  netplan.io \
  nftables \
  dnsmasq \
  curl \
  conntrack

cd "$(dirname "$0")"

if ! python3 setup.py --check; then
  echo
  echo "Сетевые интерфейсы ещё не настроены. Запускаю мастер выбора LAN/WAN."
  python3 setup.py --wizard
fi

python3 setup.py --check
python3 setup.py --plan

echo
echo "Предварительные проверки завершены."
echo "Для повторного выбора интерфейсов запустите: sudo python3 setup.py --wizard"
echo "Для установки запустите: sudo python3 setup.py"
