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
- `fishing-app.json` のルート行は Tempo の TraceQL メトリクスを使う。`quantile_over_time` の値は 2 のべき乗に丸められるため目安として見る。proxy を通るリクエストは SERVER スパンが 2 本出る（外側の `GET` は応答時間ではない）ため、`name =~ "[A-Z]+ /.*"` で内側だけに絞る。画面も API も同じパネルで見る。スパン名は Next が付けるので、#505 で名前を変えるときはこの絞り込みも直す。
- `fishing-app.json` の「5xx の割合」は span metrics（Prometheus）を使う。ラベル名（`span_kind` の値、`http_status_code`、`span_name`）は、2026-12-05 に Grafana の Prometheus で確認した（#6）。
- `fishing-app.json` のスポット行は、FishingConditionsApp #496 で追加するスポットログ（固定文言 `ダッシュボード地点取得`）が本番に入った後に値が出る。
- 「エラー種別ごとの数」は、エラー系列がまだ無ければデータ無しになる。「5xx の割合」は、リクエストがある時間帯は 0 件なら 0、リクエストの無い時間帯はデータ無し（線なし）になる。
