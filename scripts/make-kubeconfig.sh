#!/usr/bin/env bash
# CI 用 ServiceAccount の kubeconfig を標準出力に書き出す。
# 使い方: make-kubeconfig.sh [ci-deployer | fishing-api-deployer]（省略時は ci-deployer）
# server は 127.0.0.1:6443 固定。CI 側で cloudflared access tcp が
# このポートに橋を架ける前提（k3s の apiserver 証明書は 127.0.0.1 を SAN に含む）。
set -euo pipefail

NS=fishing
SA=${1:-ci-deployer}
case "$SA" in
  ci-deployer | fishing-api-deployer) ;;
  *) echo "知らない ServiceAccount: $SA" >&2; exit 1 ;;
esac
SECRET="${SA}-token"

TOKEN=$(kubectl -n "$NS" get secret "$SECRET" -o jsonpath='{.data.token}' | base64 -d)
CA=$(kubectl -n "$NS" get secret "$SECRET" -o jsonpath='{.data.ca\.crt}')
# 作り直した直後の Secret は、中身がまだ空のことがある
if [ -z "$TOKEN" ] || [ -z "$CA" ]; then
  echo "$SECRET の token か ca.crt が空" >&2
  exit 1
fi

cat <<EOF
apiVersion: v1
kind: Config
clusters:
  - name: fishing
    cluster:
      server: https://127.0.0.1:6443
      certificate-authority-data: ${CA}
users:
  - name: ${SA}
    user:
      token: ${TOKEN}
contexts:
  - name: ci
    context:
      cluster: fishing
      user: ${SA}
      namespace: ${NS}
current-context: ci
EOF
