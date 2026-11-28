# Grafana ダッシュボード

| ファイル | 内容 |
|---|---|
| `fishing-trends-infra.json` | Pi・Pod・Redis の傾向（既定で直近7日） |
| `fishing-app.json` | アプリ（ルート・上流 API・キャッシュ・スポット）の監視（既定で直近24時間） |

## 取り込み手順（手動）

1. Grafana Cloud で Dashboards → New → Import を開く。
2. JSON ファイルをアップロードする。
3. データソースを選ぶ。
   - `fishing-trends-infra.json`: Prometheus（`grafanacloud-…-prom`）
   - `fishing-app.json`: Prometheus（`grafanacloud-…-prom`）・Loki（`grafanacloud-…-logs`）・Tempo（`grafanacloud-…-traces`）の 3 つ
4. 変更したいときは、このリポジトリの JSON を直し、同じ uid（`fishing-trends-infra` / `fishing-app`）で上書きインポートする。

## 注意

- メトリクスの保持は14日。それより長い推移はここでは見えない（ADR-005）。
- 「No data」のパネルは、Alloy の allowlist に無いメトリクス名の可能性がある。Explore で名前を確かめ、`k8s-monitoring-values.yaml` の `metricsTuning` に足すか、クエリを直す。
- `fishing-app.json` のルート行は Tempo の TraceQL メトリクスを使う。`quantile_over_time` の値は 2 のべき乗に丸められるため目安として見る。画面（`/dashboard` 等）はストリーミングのため `next.span_type = "AppRender.getBodyResult"` のスパンで測っている。
- `fishing-app.json` のスポット行は、FishingConditionsApp #496 で追加するスポットログ（固定文言 `ダッシュボード地点取得`）が本番に入った後に値が出る。
- 5xx や上流エラーが 0 件の時間帯、およびリクエストの無い時間帯はデータ無し（線なし）になる。
