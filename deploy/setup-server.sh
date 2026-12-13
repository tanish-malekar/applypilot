#!/bin/sh
# Run once on a fresh Ubuntu ARM server, as a user with sudo. Installs k3s and cert-manager.
set -eu
# Oracle's Ubuntu images block everything but SSH by default; open HTTP and HTTPS.
if sudo iptables -L INPUT -n | grep -q REJECT; then
  sudo iptables -I INPUT -p tcp -m multiport --dports 80,443 -j ACCEPT
  command -v netfilter-persistent >/dev/null && sudo netfilter-persistent save
fi
curl -sfL https://get.k3s.io | sh -s - --write-kubeconfig-mode 600
sudo k3s kubectl apply -f https://github.com/cert-manager/cert-manager/releases/download/v1.18.2/cert-manager.yaml
sudo k3s kubectl -n cert-manager rollout status deployment/cert-manager-webhook --timeout=180s
sudo k3s kubectl create namespace applypilot
echo "Now create the secret; see docs/DEPLOYMENT.md."
