# Grafana アラート

Grafana Cloud（スタック `orangesushi3092`）のアラート定義を書き出したもの。最初の書き出しは 2026-12-05。
方針は ADR-005（`FishingConditionsApp/docs/adr/005-monitoring-platform.md`）、経緯は #6。

#14 で直した定義（cloudflared の namespace の移動、Flux の導入）は、`fishing-tunnel-down` を含めて Grafana に入っている。
2026-12-24 に Grafana の `fishing` フォルダを読んだところ、規則は 12 本（下の表）で、グループ・`for`・severity はこのディレクトリの YAML と一致し、`fishing-pi-disk-full` のしきい値は 0.80 だった。全部 state=normal、health=ok。

## 規則の一覧

| グループ（YAML） | 規則 | しきい値 | for | severity |
|---|---|---|---|---|
| fishing-app | `fishing-app-5xx-rate` | 5xx の割合 > 5%（5分） | 1m | warning |
| fishing-app | `fishing-app-upstream-error-rate` | 上流 API のエラー率 > 20%（10分） | 1m | warning |
| fishing-infra | `fishing-pi-no-data` | メトリクスが3分届かない | なし | critical |
| fishing-infra | `fishing-cloud-usage-80` | 無料枠の使用量 > 80% | なし | warning |
| fishing-infra | `fishing-flux-warning` | Warning のイベント > 0（10分） | なし | warning |
| fishing-service | `fishing-app-down` | 利用可能な replica < 1 | 2m | critical |
| fishing-service | `fishing-tunnel-down` | 利用可能な replica < 1 | 2m | critical |
| fishing-service | `fishing-redis-down` | `redis_up` < 1 | 2m | warning |
| fishing-service | `fishing-pod-restarting` | 15分の再起動 > 2 回 | なし | warning |
| fishing-service | `fishing-memory-near-limit` | メモリ / 上限 > 90% | 10m | warning |
| fishing-service | `fishing-pi-disk-full` | ディスク使用率 > 80%（#5） | 15m | warning |
| fishing-service | `fishing-pi-memory-low` | メモリの空き < 10% | 10m | warning |

`fishing-app` の 2 本は severity を付けていない。共通ラベルは `service=fishing`。

Grafana の画面で変えた内容は自動では反映されないので、変えたらここも直す。

## ルールの限界

- No data が `OK` のルールは、メトリクス自体が無くなると鳴らない。Pi か Alloy 全体の停止は `fishing-pi-no-data` が拾う。
- `fishing-redis-down` は、Redis の Pod が無くなってサイドカーの redis_exporter も止まった場合に鳴るよう、No data を `Alerting` にしている。
  そのため、Pi や Alloy の停止などで `redis_up` が届かないだけでも鳴る。
- `fishing-tunnel-down` も、namespace の指定漏れや Deployment の削除に気づけるように No data を `Alerting` にしている。Pi や Alloy の停止でも鳴る。
- `fishing-flux-warning` は、Warning が出続けないと10分で解決になる。
- ADR-005 は「データが5分届かない」だが、今の設定は 3分。
- 新しくできた系列の最初の値は `rate` / `increase` では 0 になるため、`fishing-app` の式は
  `(m unless m offset <窓>) or increase(m[<窓>])` の形で数える。窓を過ぎると 0 に戻るので、待ちは 1分にしている。
- 5xx には、外部 API の障害でアプリが返す `502` / `504` も含まれる。件数の下限は無い。

## 通知の振り分け

通知ポリシー全体は `notification-policy.json`。

**Default を Slack に向けない。** Grafana Cloud が最初から入れている約640件のルールまで Slack に流れる。

## 取り込み方

作り直すときや、別のスタックに入れるときの手順。順番は テンプレート → Contact point → 通知ポリシー → ルール。

ルールは `scripts/import-grafana-alerts.sh` で入れる手順。**現在の 12 本をこのスクリプトで入れたという記録は、ここには無い。** 手順を確かめたのは、スクリプトを偽の `curl` で流すテストだけ。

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

Alerting → Notification policies で、Default policy は変えずに子のポリシーを1つ足し、`notification-policy.json` の子ルートの値を入れる。

`notification-policy.json` は API の形式だが、`PUT /api/v1/provisioning/policies` は
**ポリシー全体を置き換える**。別の子ルートがあると消えるので、画面で足すほうを使う。

### 4. ルール

`fishing-flux-warning` が使う Loki のラベル（`level`、`reason`、`name`）を Grafana Cloud の上で確かめた記録は、まだ無い。
規則は入っていて normal だが、No data が `OK` なので、ラベルが違うと一度も鳴らない。作り直す前に Explore（Loki）で確かめる。
ふだんは Warning のイベントが無いことがあるので、`level` で絞らずに見る。時間の範囲は、行が出るまで広げる。
通常イベント（Normal）の `level` は Alloy が `Info` に書き換える。Warning はそのまま `Warning` で入る。

- `{cluster="fishing-pi",job="integrations/kubernetes/eventhandler"}` の行を開き、`namespace`、`level`、`reason`、`name` がある。
- `sum by (reason, name) (count_over_time({cluster="fishing-pi",job="integrations/kubernetes/eventhandler"}[1h]))`
  の結果の系列に、`reason` と `name` が付く。

違っていれば、式を直してから取り込む（入れ済みの規則なら、画面か `PUT` で直す）。

1. 画面でフォルダ `fishing` を作る。
2. データソース UID を確かめる（Connections → Data sources で開き、URL の末尾）。
   Prometheus は `grafanacloud-prom`、Loki は `grafanacloud-…-logs`、使用量は `grafanacloud-usage` のデータソース。
3. Alerting のルールを書き込める Service account token を作る。
4. 自分のターミナルで次を実行し、聞かれたら token を貼る。`ruby` と `jq` が要る。

```bash
DS_PROMETHEUS=<UID> DS_USAGE=<UID> DS_LOKI=<UID> ./scripts/import-grafana-alerts.sh   # 別のスタックなら GRAFANA_URL も
```

- `PUT` はルールグループを丸ごと置き換える。画面で足したルールがあると消えるので、先に書き出して比べる。
- 途中のグループの `PUT` が失敗すると、残りのグループを入れずに止まる。
- 画面から1つずつ手で作ることもできる（式、しきい値、待ち、ラベル、annotations を YAML から写す）。

### 5. 確認

1. Alerting → Alert rules で、フォルダ `fishing` に YAML のルールがそろい、health が ok であることを見る。
2. 通知を試すときは、必ず発火する一時的なルール（`service=fishing` 付き）を作り、`#fishing-alerts` に届いたら消す。

2026-12-05 には、一時的なルールで `#fishing-alerts` に届くことを確かめた記録が #6 にある。
