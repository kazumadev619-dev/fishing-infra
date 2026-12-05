# Grafana アラートルール

ADR-005（`FishingConditionsApp/docs/adr/005-monitoring-platform.md`）で定めたアラートのうち、アプリ側の 2 ルールを管理する。通知先は #282 で設定した Slack の Contact point と Default notification policy を使う。

| ファイル | ルール | 条件（ADR-005） | フォルダ / ラベル |
|---|---|---|---|
| `fishing-app-alerts.yaml` | `fishing-app-5xx-rate` | 5xx の割合が 5 分間で 5% 超え | `fishing` / `service=fishing` |
| `fishing-app-alerts.yaml` | `fishing-app-upstream-error-rate` | 上流 API のエラー率が 10 分間で 20% 超え | `fishing` / `service=fishing` |

## 1. 事前確認: Explore で span metrics のラベル名と系列数を確かめる

`fishing-app-5xx-rate` は Alloy の span metrics（`traces_span_metrics_calls_total`）を使う。先に Pi へ `manifests/monitoring/k8s-monitoring-values.yaml` を反映する。

```bash
./scripts/install-monitoring.sh
```

反映から数分後に本番で `/dashboard` や `/api/ports` を開き、Grafana Cloud の **Explore（Prometheus）** で次の 2 つを実行する。

```promql
count({__name__=~"traces_span_metrics.*"})
sum by (span_name, span_kind, http_status_code) (rate(traces_span_metrics_calls_total{service_name="fishing-conditions-app"}[10m]))
```

確認すること:

1. 1 つ目のクエリでアクティブな系列数を確認し、無料枠（1 万本）に対して余裕があることを確かめる。
2. 2 つ目のクエリで次を確認する。span metrics はまだ本番に無いため、式の中の値と名前は**未確認**。異なる場合は `fishing-app-alerts.yaml` と `dashboards/fishing-app.json` の 5xx の式を合わせる。
   - `span_kind` の値（式では `SPAN_KIND_SERVER`）
   - 状態コードのラベル名（式では `http_status_code`）
   - ルートが入るラベル名（式では `span_name`、値は `GET /dashboard` の形）

## 2. Grafana Cloud への登録手順

フォルダ `fishing` が未作成なら、先に Alerting → Alert rules（または Dashboards）でフォルダ `fishing` を作っておく。

### 方法 A: YAML を取り込む

1. Grafana Cloud の **Connections → Data sources** で Prometheus（`grafanacloud-…-prom`）を開き、URL 末尾などからデータソース UID を確認する。
2. `fishing-app-alerts.yaml` を手元にコピーし、`${DS_PROMETHEUS}` を確認した UID に置き換える（実 UID をリポジトリにはコミットしない）。
3. Grafana Cloud の **Alerting → Alert rules → Import alert rules**（または Provisioning API）から読み込む。

### 方法 B: 画面から手動で作る

Grafana Cloud の **Alerting → Alert rules → New alert rule** から、`fishing-app-alerts.yaml` の内容どおりに 2 ルールを作成する。

- **共通**: Folder = `fishing`、Evaluation group = `fishing-app`（interval `1m`）、Label = `service: fishing`、No data = `OK`、Error = `Error`
- **ルール 1（5xx の割合）**:
  - Query A（Prometheus・Instant）: `fishing-app-alerts.yaml` の `fishing-app-5xx-rate` の `expr`
  - Threshold C: `A IS ABOVE 0.05`
  - Pending period（`for`）: `1m`
- **ルール 2（上流 API のエラー率）**:
  - Query A（Prometheus・Instant）: `fishing-app-alerts.yaml` の `fishing-app-upstream-error-rate` の `A` の `expr`
  - Query B（Prometheus・Instant）: 最多 `error_type` 表示用（`topk by (server_address) (1, sum by (server_address, error_type) ((fishing_upstream_request_duration_seconds_count{error_type!=""} unless fishing_upstream_request_duration_seconds_count offset 10m) or increase(fishing_upstream_request_duration_seconds_count{error_type!=""}[10m])))`）
  - Threshold C: `A IS ABOVE 0.2`
  - Pending period（`for`）: `1m`

## 3. Preview と Slack 通知の確認

1. **Preview**: Alerting → Alert rules で 2 つのルールを開き、**Preview** を実行する。トラフィックがある状態で、正常時は `0`（閾値未満）と表示されることを確かめる（直近のアクセスが無い時間帯は `NoData` → `OK` 扱いになるため、先に本番で `/dashboard` 等を開く）。
2. **Slack 通知テスト**: 通知経路を確かめるため、いずれか（または両方）のルールで一時的に条件を緩める（例: Threshold を `IS ABOVE -1`、Pending period を `0s` に変更して保存）。
3. Slack の監視専用チャンネルに通知が 1 回届くことを確認する。
4. 確認できたら、**必ず閾値（`0.05` / `0.2`）と Pending period（`1m`）を元に戻して保存する**。

## 注意

- 新しくできた系列の最初の値は `rate` / `increase` では 0 になり、最初のエラーを見逃す。そのため式は `(m unless m offset <窓>) or increase(m[<窓>])` の形で数える。
- 窓（5 分・10 分）を過ぎると値が 0 に戻るので、Pending period を長くすると鳴らないことがある。`1m` にしている。
- 5xx には上流障害によりアプリが返す `502` / `504` も含まれる（`FishingConditionsApp/docs/reference/api-error-handling.md`）。
- 件数の下限は設けていない（ADR-005 に従う）。アクセスの少ない時間帯に 1 件の失敗で誤報が頻発する場合は、分母に下限（例: 10 分間に 5 回以上）を足すか見直す。
- 「データが 5 分届かない」「無料枠の 80% 超え」の 2 ルール（#282）は本ファイルのスコープ外（Grafana Cloud 画面で管理）。
