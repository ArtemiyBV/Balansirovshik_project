set -euo pipefail
if [[ $EUID -ne 0 ]]; then
  echo "Запустите: sudo bash install.sh"
  exit 1
fi
apt-get update
apt-get install -y python3 python3-venv python3-pip python3-yaml python3-psutil samba-common-bin iproute2 iputils-ping netplan.io nftables dnsmasq curl
cd "$(dirname "$0")"
python3 setup.py --check
python3 setup.py --plan
echo
echo "Предварительные проверки завершены."
echo "Для выбора LAN/WAN запустите: python3 setup.py --wizard"
echo "Для установки запустите: sudo python3 setup.py"
