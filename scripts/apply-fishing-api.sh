#!/usr/bin/env bash
# fishing-api の定義を適用する。Pi 上で実行する。CI からは実行しない。
# マニフェストのイメージのタグは実在しないので、今のイメージを読んで差し替える。
set -euo pipefail

cd "$(dirname "$0")/.."

NS=fishing
DIR=manifests/fishing-api
PLACEHOLDER=ghcr.io/kazumadev619-dev/fishing-api:unset

command -v kubectl >/dev/null || { echo "kubectl が無い"; exit 1; }
command -v sops    >/dev/null || { echo "sops が無い"; exit 1; }
for f in "$DIR/secret.enc.yaml" "$DIR/migrate-secret.enc.yaml"; do
  test -f "$f" || { echo "$f が無い（作り方は $DIR/README.md）"; exit 1; }
done

# 引数: ファイル / 今のイメージ（空ならプレースホルダのまま）
apply_with_image() {
  sed "s|image: ${PLACEHOLDER}\$|image: ${2:-$PLACEHOLDER}|" "$1" | kubectl apply -f -
}

# 適用を始める前に読む。取得に失敗したらここで止まる（NotFound は空になる）
deploy_image=$(kubectl -n "$NS" get deployment fishing-api --ignore-not-found \
  -o jsonpath='{.spec.template.spec.containers[0].image}')
cronjob_image=$(kubectl -n "$NS" get cronjob fishing-api-db-migrate --ignore-not-found \
  -o jsonpath='{.spec.jobTemplate.spec.template.spec.containers[0].image}')
echo "==> Deployment のイメージ: ${deploy_image:-未設定}"
echo "==> CronJob のイメージ: ${cronjob_image:-未設定}"

# 復号して直接 apply する。平文はディスクに書かない
sops -d "$DIR/secret.enc.yaml" | kubectl apply -f -
sops -d "$DIR/migrate-secret.enc.yaml" | kubectl apply -f -

kubectl apply -f "$DIR/configmap.yaml" -f "$DIR/service.yaml" -f "$DIR/networkpolicy.yaml"
apply_with_image "$DIR/cronjob-db-migrate.yaml" "$cronjob_image"
apply_with_image "$DIR/deployment.yaml" "$deploy_image"

echo "==> 完了。Secret か ConfigMap を直した場合は rollout restart する（$DIR/README.md）"
