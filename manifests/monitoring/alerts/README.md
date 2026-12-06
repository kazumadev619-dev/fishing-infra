# Grafana アラート

Grafana Cloud（スタック `orangesushi3092`）に 2026-12-05 時点で入っていたアラート定義を書き出したもの。
方針は ADR-005（`FishingConditionsApp/docs/adr/005-monitoring-platform.md`）、経緯は #6。

そのあと #14 で、cloudflared の namespace の移動と Flux の導入に合わせて定義を直した。**この変更は Grafana にまだ入れていない。** 入れたらこの段落を消す。

Grafana の画面で変えた内容は自動では反映されないので、変えたらここも直す。

| ファイル | 内容 |
|---|---|
| `fishing-app-alerts.yaml` | ルールグループ `fishing-app`（2 ルール） |
| `fishing-infra-alerts.yaml` | ルールグループ `fishing-infra`（3 ルール） |
| `fishing-service-alerts.yaml` | ルールグループ `fishing-service`（7 ルール） |
| `template-fishing-ja.tmpl` | 通知テンプレート `fishing-ja` |
| `notification-policy.json` | 通知ポリシー全体 |
| `contact-point-slack-fishing-alerts.json` | Contact point の設定（Webhook の URL は含まない） |

## ルール一覧

すべてフォルダ `fishing`、ラベル `service=fishing`、評価間隔 1分、No data は `OK`（`fishing-redis-down` と `fishing-tunnel-down` だけ `Alerting`）、評価エラーは `Error`。
「待ち」は条件を満たし続けてから発火するまでの時間（`for`）。

| ルール（uid） | 何が起きたら鳴るか | 待ち | severity | 影響 |
|---|---|---|---|---|
| `fishing-app-5xx-rate` | 直近5分の 5xx の割合が 5% を超えた | 1分 | なし | 一部の利用者に、エラー画面や「データを取得できません」が出る |
| `fishing-app-upstream-error-rate` | 直近10分の外部 API のエラー率が、いずれかの接続先で 20% を超えた | 1分 | なし | 天気・潮汐・地点検索の一部が表示されないか、エラーになる（キャッシュに残る分は出る） |
| `fishing-pi-no-data` | Pi（`cluster=fishing-pi`）のメモリのメトリクスが 3分間届かない | なし | critical | Pi が止まっていればサイトも開けない。Alloy だけの停止ならサイトは動くが、ほかのアラートが鳴らなくなる |
| `fishing-cloud-usage-80` | Grafana Cloud の metrics・logs・traces のどれかが無料枠の 80% を超えた | なし | warning | サイトに影響はない。無料枠を超えるとデータが捨てられるか、課金が発生する |
| `fishing-app-down` | `fishing-app` の利用可能な Pod が 0 | 2分 | critical | 利用者がサイトを開けない |
| `fishing-tunnel-down` | `cloudflared`（namespace `cloudflared`）の利用可能な Pod が 0、またはデータが無い | 2分 | critical | アプリが動いていても、インターネットから届かない |
| `fishing-redis-down` | `redis_up` が 0、またはデータが無い | 2分 | warning | サイトは動くが表示が遅くなり、外部 API の呼び出しが増える |
| `fishing-pod-restarting` | namespace `fishing`・`cloudflared`・`flux-system` のコンテナが 15分で 3回以上再起動した | なし | warning | `fishing`・`cloudflared` では再起動のあいだサイトが開けないかエラーになる。`flux-system` では main の変更が適用されない |
| `fishing-memory-near-limit` | namespace `fishing`・`cloudflared`・`flux-system` の Pod のメモリが上限の 90% を超えた | 10分 | warning | 超えると OOMKilled になる。`fishing`・`cloudflared` ではサイトが一時的に開けなくなり、`flux-system` では main の変更の適用が遅れる |
| `fishing-flux-warning` | `flux-system` の Warning の k8s イベントが直近10分にある（Loki） | なし | warning | サイトは動くが、main の変更が適用されていない可能性がある |
| `fishing-pi-disk-full` | Pi の `/` の使用率が 85% を超えた | 15分 | warning | いっぱいになると Pod の起動やログの書き込みができず、サイトが止まる |
| `fishing-pi-memory-low` | Pi の使えるメモリが 10% を切った | 10分 | warning | Pod が止められたり、Pi 全体が遅くなったりする |

対応の手順は各ルールの `annotations.action` にあり、通知にも載る。

### 限界

- No data が `OK` のルールは、メトリクス自体が無くなると鳴らない。Pi か Alloy 全体の停止は `fishing-pi-no-data` が拾う。
- `fishing-redis-down` は、Redis の Pod が無くなってサイドカーの redis_exporter も止まった場合に鳴るよう、No data を `Alerting` にしている。
  そのため、Pi や Alloy の停止などで `redis_up` が届かないだけでも鳴る。
- `fishing-tunnel-down` も、namespace の指定漏れや Deployment の削除に気づけるように No data を `Alerting` にしている。Pi や Alloy の停止でも鳴る。
- `fishing-flux-warning` は Flux の導入前は鳴らない。Warning が出続けないと10分で解決になる。
- ADR-005 は「データが5分届かない」だが、今の設定は 3分。
- 新しくできた系列の最初の値は `rate` / `increase` では 0 になるため、`fishing-app` の式は
  `(m unless m offset <窓>) or increase(m[<窓>])` の形で数える。窓を過ぎると 0 に戻るので、待ちは 1分にしている。
- 5xx には、外部 API の障害でアプリが返す `502` / `504` も含まれる。件数の下限は無い。

## 通知の振り分け

| ポリシー | 条件 | 通知先 | まとめ方 |
|---|---|---|---|
| Default | ほかに当たらないもの | `empty`（どこにも送らない） | `grafana_folder`, `alertname` |
| 子ルート | `service = fishing` | `slack-fishing-alerts`（Slack の `#fishing-alerts`） | 同上。Group wait 10秒、Group interval 5分、Repeat interval 4時間 |

**Default を Slack に向けない。** Grafana Cloud が最初から入れている約640件のルールまで Slack に流れる。
新しいルールには必ず `service=fishing` を付ける。

## 通知テンプレート

`template-fishing-ja.tmpl` は次の2つを定義する。

- `fishing-ja.title`: 【発生】か【解決】とルール名
- `fishing-ja.text`: 状態、概要、詳細、影響、対応、開始と解決の時刻（日本時間）、ダッシュボード `fishing-app` へのリンク

## 取り込み方

作り直すときや、別のスタックに入れるときの手順。順番は テンプレート → Contact point → 通知ポリシー → ルール。

**この節の手順は実際の Grafana では試していない。** 確かめたのは、YAML から API 用の JSON への変換が手元で動くことだけ。

次の2つの方法は使えない。

- ファイルによる provisioning（このディレクトリの YAML の形式）は、
  [Grafana Cloud では使えない](https://grafana.com/docs/grafana/latest/alerting/set-up/provision-alerting-resources/file-provisioning/)。
- 画面の「Import to Grafana-managed rules」が受け付けるのは、
  [Prometheus 形式の YAML かデータソース上のルール](https://grafana.com/docs/grafana/latest/alerting/alerting-rules/alerting-migration/)で、この形式ではない。

そのため、ルールは [Alerting provisioning HTTP API](https://grafana.com/docs/grafana/latest/developers/http_api/alerting_provisioning/) で入れる。
Grafana 13 ではこの API（`/api/v1/provisioning/*`）は非推奨になっている。

### 1. テンプレート

Alerting → Contact points → Notification Templates → New notification template。
名前を `fishing-ja` にし、`template-fishing-ja.tmpl` の中身を貼って保存する
（[公式の手順](https://grafana.com/docs/grafana/latest/alerting/configure-notifications/template-notifications/manage-notification-templates/)）。
ダッシュボードのリンクは固定なので、別のスタックでは直す。

### 2. Contact point（オーナーが作る）

1. Slack で `#fishing-alerts` 向けの Incoming Webhook を作る。
2. Alerting → Contact points で新しい Contact point を作る。Name は `slack-fishing-alerts`、Integration は Slack。
3. Webhook URL の欄に、オーナーが URL を貼る。**URL はこのリポジトリ、issue、PR、チャットに書かない。**
4. 任意設定の Title に `{{ template "fishing-ja.title" . }}`、本文（Text Body）に `{{ template "fishing-ja.text" . }}` を入れる。
5. 解決の通知は送る（Disable resolved message はオフ）。保存する。

### 3. 通知ポリシー

Alerting → Notification policies で、Default policy は変えずに子のポリシーを1つ足し、上の表の値を入れる。

`notification-policy.json` は API の形式だが、`PUT /api/v1/provisioning/policies` は
**ポリシー全体を置き換える**。別の子ルートがあると消えるので、画面で足すほうを使う。

### 4. ルール

`fishing-flux-warning` が使う Loki のラベル（`level`、`reason`、`name`）は、Grafana Cloud の上ではまだ確かめていない。
No data が `OK` なので、ラベルが違うと一度も鳴らない。取り込みの前に Explore（Loki）で確かめる。
ふだんは Warning のイベントが無いことがあるので、`level` で絞らずに見る。時間の範囲は、行が出るまで広げる。
通常イベント（Normal）の `level` は Alloy が `Info` に書き換える。Warning はそのまま `Warning` で入る。

- `{cluster="fishing-pi",job="integrations/kubernetes/eventhandler"}` の行を開き、`namespace`、`level`、`reason`、`name` がある。
- `sum by (reason, name) (count_over_time({cluster="fishing-pi",job="integrations/kubernetes/eventhandler"}[1h]))`
  の結果の系列に、`reason` と `name` が付く。

違っていれば、式を直してから取り込む。

1. 画面でフォルダ `fishing` を作る。
2. データソース UID を確かめる（Connections → Data sources で開き、URL の末尾）。
   Prometheus は `grafanacloud-prom`、Loki は `grafanacloud-…-logs`、使用量は `grafanacloud-usage` のデータソース。
3. Alerting のルールを書き込める Service account token を作る。
4. このディレクトリで、自分のターミナル（bash か zsh）から次を実行する。`ruby` と `jq` が要る。

```bash
export GRAFANA_URL=https://orangesushi3092.grafana.net   # 別のスタックなら直す
export DS_PROMETHEUS='ここに Prometheus の UID' DS_USAGE='ここに使用量の UID' DS_LOKI='ここに Loki の UID'
printf 'Grafana token: '; read -rs TOKEN; echo
auth() { printf 'Authorization: Bearer %s\n' "$TOKEN"; }   # 引数に token を出さない

FOLDER_UID=$(auth | curl -fsS -H @- "$GRAFANA_URL/api/folders" | jq -r '.[] | select(.title=="fishing") | .uid')

for g in app infra service; do
  [ -n "$FOLDER_UID" ] || { echo "フォルダ fishing が見つからない（FOLDER_UID が空）。画面でフォルダを作ったか確かめる"; break; }
  sed -e "s/\${DS_PROMETHEUS}/$DS_PROMETHEUS/g" -e "s/\${DS_USAGE}/$DS_USAGE/g" -e "s/\${DS_LOKI}/$DS_LOKI/g" "fishing-$g-alerts.yaml" |
    ruby -ryaml -rjson -e 'puts JSON.generate(YAML.safe_load($stdin.read))' |
    jq --arg f "$FOLDER_UID" '.groups[0] | .name as $n | {title: $n, folderUid: $f, interval: 60,
        rules: [.rules[] | . + {orgID: 1, folderUID: $f, ruleGroup: $n, for: (.for // "0s")}]}' > "/tmp/fishing-$g.json"
  auth | curl -fsS -X PUT -H @- -H 'Content-Type: application/json' -H 'X-Disable-Provenance: true' \
    --data-binary "@/tmp/fishing-$g.json" \
    "$GRAFANA_URL/api/v1/provisioning/folder/$FOLDER_UID/rule-groups/fishing-$g" > /dev/null && echo "fishing-$g OK"
done
rm -f /tmp/fishing-{app,infra,service}.json
unset TOKEN
```

- `PUT` はルールグループを丸ごと置き換える。画面で足したルールがあると消えるので、先に書き出して比べる。
- `X-Disable-Provenance: true` を付けると、取り込んだあとも画面で編集できる。
- `interval: 60` は YAML の `1m` に当たる。評価間隔を変えたら、ここも直す。
- 画面から1つずつ手で作ることもできる（式、しきい値、待ち、ラベル、annotations を YAML から写す）。

### 5. 確認

1. Alerting → Alert rules で、フォルダ `fishing` に 12 ルールがあり、health が ok であることを見る。
2. 通知を試すときは、必ず発火する一時的なルール（`service=fishing` 付き）を作り、`#fishing-alerts` に届いたら消す。

2026-12-05 には、一時的なルールで `#fishing-alerts` に届くことを確かめた記録が #6 にある。
