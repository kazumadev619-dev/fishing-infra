#!/usr/bin/env bash
# fishing-infra/bootstrap.sh
# Pi 上で実行する。冪等。CI からは実行しない（cloudflared の適用と、Secret の復号を
# 手元に限るため。アプリの適用は Flux が行う）。
set -euo pipefail
[ -z "${CI:-}" ] || { echo "CI からは実行しない" >&2; exit 1; }

cd "$(dirname "$0")"

echo "==> 前提チェック"
command -v kubectl >/dev/null || { echo "kubectl が無い"; exit 1; }
command -v sops    >/dev/null || { echo "sops が無い"; exit 1; }
test -f "${SOPS_AGE_KEY_FILE:-$HOME/.config/sops/age/keys.txt}" \
  || { echo "age 秘密鍵が見つからない"; exit 1; }

echo "==> namespace"
kubectl apply -f manifests/namespace.yaml

echo "==> ポリシー（PriorityClass / LimitRange / ResourceQuota）"
kubectl apply -f manifests/policy/

echo "==> cloudflared の namespace と上限"
kubectl apply -f manifests/cloudflared/namespace.yaml
kubectl apply -f manifests/cloudflared/limitrange.yaml -f manifests/cloudflared/resourcequota.yaml

echo "==> シークレット（復号して直接 apply。平文はディスクに書かない）"
sops -d manifests/cloudflared/secret.enc.yaml | kubectl apply -f -

echo "==> cloudflared"
kubectl apply -f manifests/cloudflared/configmap.yaml
kubectl apply -f manifests/cloudflared/deployment.yaml

echo "==> redis"
kubectl apply -f manifests/redis/

echo "==> ロールアウト待ち"
kubectl -n cloudflared rollout status deploy/cloudflared --timeout=180s
kubectl -n fishing rollout status deploy/redis --timeout=180s

echo "==> 完了"
