#!/usr/bin/env bash
set -euo pipefail

repo_url='https://github.com/floriankac2020-prog/vinted-resell-scout.git'
install_dir='/opt/resell-scout'

sudo apt-get update
sudo apt-get install -y python3 git

if ! id resellscout >/dev/null 2>&1; then
  sudo useradd --system --home-dir /var/lib/resell-scout --shell /usr/sbin/nologin resellscout
fi

if [[ -d "$install_dir/.git" ]]; then
  sudo git -C "$install_dir" pull --ff-only origin main
else
  sudo git clone --branch main "$repo_url" "$install_dir"
fi

sudo install -m 644 "$install_dir/deploy/resell-scout.service" /etc/systemd/system/resell-scout.service
sudo install -m 644 "$install_dir/deploy/resell-scout.timer" /etc/systemd/system/resell-scout.timer

if [[ ! -f /etc/resell-scout.env ]]; then
  read -r -s -p 'Deinen bereits in ntfy abonnierten Kanal eingeben: ' topic
  printf '\n'
  if [[ ! "$topic" =~ ^[A-Za-z0-9_-]{16,64}$ ]]; then
    echo 'Der Kanalname muss 16 bis 64 Buchstaben, Zahlen, _ oder - enthalten.' >&2
    exit 1
  fi
  env_temp=$(mktemp)
  trap 'rm -f "$env_temp"' EXIT
  printf 'NTFY_TOPIC=%s\nVINTED_ACCESS_ALLOWED=1\n' "$topic" > "$env_temp"
  sudo install -m 600 -o root -g root "$env_temp" /etc/resell-scout.env
  rm -f "$env_temp"
  trap - EXIT
fi

sudo systemctl daemon-reload
sudo systemctl enable --now resell-scout.timer
sudo systemctl start resell-scout.service
sudo systemctl --no-pager status resell-scout.timer
sudo journalctl -u resell-scout.service -n 25 --no-pager
