#!/bin/sh
# Run on the server: deploy.sh <image> <hostname>
set -eu
image=$1
hostname=$2
cd "$(dirname "$0")"
kubectl="sudo k3s kubectl"
$kubectl kustomize k8s | sed "s|image: applypilot$|image: $image|; s|value: applypilot}|value: $image}|" \
  | $kubectl apply -f -
sed "s/HOSTNAME/$hostname/g" k8s/tls/issuer-and-ingress.yaml | $kubectl apply -f -
# Picks up secret changes even when the image did not change.
$kubectl -n applypilot rollout restart deployment/api deployment/dispatcher
$kubectl -n applypilot rollout status deployment/api --timeout=300s
