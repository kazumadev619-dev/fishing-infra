# Grafana アラート

Grafana Cloud（スタック `orangesushi3092`）に 2026-12-05 時点で入っていたアラート定義を書き出したもの。
方針は ADR-005（`FishingConditionsApp/docs/adr/005-monitoring-platform.md`）、経緯は #6。
Grafana の画面で変えた内容は自動では反映されないので、変えたらここも直す。

## ルールの限界

- No data が `OK` のルールは、メトリクス自体が無くなると鳴らない。Pi か Alloy 全体の停止は `fishing-pi-no-data` が拾う。
- `fishing-redis-down` は、Redis の Pod が無くなってサイドカーの redis_exporter も止まった場合に鳴るよう、No data を `Alerting` にしている。
  そのため、Pi や Alloy の停止などで `redis_up` が届かないだけでも鳴る。
- ADR-005 は「データが5分届かない」だが、今の設定は 3分。
- 新しくできた系列の最初の値は `rate` / `increase` では 0 になるため、`fishing-app` の式は
  `(m unless m offset <窓>) or increase(m[<窓>])` の形で数える。窓を過ぎると 0 に戻るので、待ちは 1分にしている。
- 5xx には、外部 API の障害でアプリが返す `502` / `504` も含まれる。件数の下限は無い。

## 通知の振り分け

通知ポリシー全体は `notification-policy.json`。

**Default を Slack に向けない。** Grafana Cloud が最初から入れている約640件のルールまで Slack に流れる。

## 取り込み方

作り直すときや、別のスタックに入れるときの手順。順番は テンプレート → Contact point → 通知ポリシー → ルール。

**この節の手順は実際の Grafana では試していない。** 確かめたのは、スクリプトを偽の `curl` で流すテストだけ。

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

1. 画面でフォルダ `fishing` を作る。
2. データソース UID を確かめる（Connections → Data sources で開き、URL の末尾）。
   Prometheus は `grafanacloud-prom`、使用量は `grafanacloud-usage` のデータソース。
3. Alerting のルールを書き込める Service account token を作る。
4. 自分のターミナルで次を実行し、聞かれたら token を貼る。`ruby` と `jq` が要る。

```bash
DS_PROMETHEUS=<UID> DS_USAGE=<UID> ./scripts/import-grafana-alerts.sh   # 別のスタックなら GRAFANA_URL も
```

- `PUT` はルールグループを丸ごと置き換える。画面で足したルールがあると消えるので、先に書き出して比べる。
- 途中のグループの `PUT` が失敗すると、残りのグループを入れずに止まる。
- 画面から1つずつ手で作ることもできる（式、しきい値、待ち、ラベル、annotations を YAML から写す）。

### 5. 確認

1. Alerting → Alert rules で、フォルダ `fishing` に YAML のルールがそろい、health が ok であることを見る。
2. 通知を試すときは、必ず発火する一時的なルール（`service=fishing` 付き）を作り、`#fishing-alerts` に届いたら消す。

2026-12-05 には、一時的なルールで `#fishing-alerts` に届くことを確かめた記録が #6 にある。
