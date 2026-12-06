#!/usr/bin/env bash
# manifests/monitoring/alerts/*.yaml のルールを Grafana の Alerting provisioning API で入れる。
# 自分のターミナルで実行する。ruby と jq が要る。前提は manifests/monitoring/alerts/README.md。
#   DS_PROMETHEUS=<UID> DS_USAGE=<UID> DS_LOKI=<UID> ./scripts/import-grafana-alerts.sh
# PUT はルールグループを丸ごと置き換える。
set -euo pipefail

: "${DS_PROMETHEUS:?Prometheus のデータソース UID}" "${DS_USAGE:?使用量のデータソース UID}" "${DS_LOKI:?Loki のデータソース UID}"
GRAFANA_URL=${GRAFANA_URL:-https://orangesushi3092.grafana.net}

cd "$(dirname "$0")/../manifests/monitoring/alerts"
tmp=$(mktemp -d)
trap 'rm -rf "$tmp"' EXIT

printf 'Grafana token: '
read -rs TOKEN
echo
auth() { printf 'Authorization: Bearer %s\n' "$TOKEN"; } # 引数に token を出さない

FOLDER_UID=$(auth | curl -fsS -H @- "$GRAFANA_URL/api/folders" | jq -r '.[] | select(.title=="fishing") | .uid')
[ -n "$FOLDER_UID" ] || { echo "フォルダ fishing が見つからない。画面で作ってから流す" >&2; exit 1; }

# 全グループを変換できてから PUT する
for file in fishing-*-alerts.yaml; do
  json="$tmp/${file%-alerts.yaml}.json"
  # shellcheck disable=SC2016 # $stdin は ruby の変数
  sed -e "s/\${DS_PROMETHEUS}/$DS_PROMETHEUS/g" -e "s/\${DS_USAGE}/$DS_USAGE/g" -e "s/\${DS_LOKI}/$DS_LOKI/g" "$file" |
    ruby -ryaml -rjson -e 'puts JSON.generate(YAML.safe_load($stdin.read))' |
    jq --arg f "$FOLDER_UID" '.groups[0] | .name as $n
      | (.interval | capture("^(?<v>[0-9]+)(?<u>[smh])$")) as $i
      | {title: $n, folderUid: $f, interval: (($i.v | tonumber) * {s: 1, m: 60, h: 3600}[$i.u]),
         rules: [.rules[] | . + {orgID: 1, folderUID: $f, ruleGroup: $n, for: (.for // "0s")}]}' >"$json"
  # shellcheck disable=SC2016 # 置き換え忘れの ${DS_...} を文字どおり探す
  ! grep -q '${DS_' "$json" || { echo "$file に置き換えていないデータソースがある" >&2; exit 1; }
done

for json in "$tmp"/*.json; do
  group=$(basename "$json" .json)
  # X-Disable-Provenance を付けると、取り込んだあとも画面で編集できる
  auth | curl -fsS -X PUT -H @- -H 'Content-Type: application/json' -H 'X-Disable-Provenance: true' \
    --data-binary "@$json" "$GRAFANA_URL/api/v1/provisioning/folder/$FOLDER_UID/rule-groups/$group" >/dev/null
  echo "$group OK"
done
