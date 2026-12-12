# fishing-infra

Raspberry Pi 5 上の k3s クラスタで、`FishingConditionsApp`（Next.js）と
`Fishing-api`（Go）が共有する基盤を管理するリポジトリ。何がどこにあるかは [docs/README.md](docs/README.md)。

## 所有の境界

`manifests/`（共有の基盤、cloudflared、監視の収集）と、Flux の定義とアプリごとの権限（[`clusters/pi/`](clusters/pi/README.md)）は
このリポジトリが所有する。fishing-api の定義は [`apps/fishing-api/`](apps/fishing-api/README.md) にあり、Fishing-api はマニフェストを持たない。
FishingConditionsApp は自分の
Deployment / Service / Ingress / ConfigMap / Secret / Job のみを持つ。
Secret は `fishing-app-secret` だけで、いまの CI の Role では新規作成できない（#1）。

## アプリリポジトリへの契約

| # | 契約 | 値 |
|---|------|-----|
| 1 | namespace | `fishing` |
| 2 | Redis | `redis.fishing.svc.cluster.local:6379`。**キー空間は論理 DB で分離する**（Next = DB 0、Go = DB 1）。アプリ内のキー接頭辞は各リポジトリの裁量 |
| 3 | Ingress | `ingressClassName: traefik` |
| 4 | DB スキーマ所有者 | **Go（Fishing-api の goose の migration）**。切り替え（Phase 4）が終わるまでは Prisma が DDL を流すので、両方から変更しない（[ADR 0007](https://github.com/kazumadev619-dev/Fishing-api/blob/main/docs/adr/0007-schema-ownership-goose.md)） |
| 5 | 外からの経路 | Ingress は `/*` を Next に向ける。ブラウザは Go を直接呼ばず、Next が中継する（[ADR 0006](https://github.com/kazumadev619-dev/Fishing-api/blob/main/docs/adr/0006-incremental-migration-via-nextjs-bff.md)） |

## リソース予算（namespace: fishing）

アプリの分（このリポジトリの分はマニフェストの `resources`）:

| ワークロード | requests.memory | limits.memory | 所有リポジトリ |
|-------------|-----------------|---------------|---------------|
| fishing-app（Next.js） | 256Mi | 512Mi | FishingConditionsApp |
| fishing-api（Go） | 128Mi | 256Mi | fishing-infra（[`apps/fishing-api/`](apps/fishing-api/README.md)） |
| fishing-api-db-migrate（デプロイ中の Job） | 64Mi | 128Mi | fishing-infra |

ローリング更新中は対象ワークロードの limits が一時的に 2 倍必要になる。

## bootstrap

初回と、`manifests/`（`monitoring/` 以外）を変えたときに、Pi で `./bootstrap.sh` を実行する。

## 災害復旧

1. **アウトオブバンド経路**: Pi への SSH（LAN 内）。cloudflared の変更は必ずこの経路で
   ロールバックできる状態で行う。
2. **age 秘密鍵**: 開発者鍵はパスワードマネージャ、recovery 鍵はオフライン保管。
   両方失うと git 上の全暗号文が永久に復号不能になる。
3. **k3s を再構築した場合**: CA が変わるため、`scripts/make-kubeconfig.sh` を再実行して
   GitHub Secrets の `KUBECONFIG_B64` を更新する。
4. **CI トークンを失効させる場合**: `kubectl -n fishing delete secret ci-deployer-token`
   → `kubectl apply -f manifests/rbac/token-secret.yaml` → kubeconfig 再生成 →
   GitHub Secrets 更新。

## 監視（Grafana Cloud）

ダッシュボードは [`manifests/monitoring/dashboards/`](manifests/monitoring/dashboards/README.md)、
アラートは [`manifests/monitoring/alerts/`](manifests/monitoring/alerts/README.md)。

初回の手順（設定を変えたときは 2 だけ）:

1. トークンの Secret を `sops edit manifests/monitoring/secret.enc.yaml` で入れる。
   **Claude Code の `!` からは実行しない**（エディタが開けず、平文が会話ログに出る）。
   トークンは Grafana Cloud の access policy `fishing-alloy` のもの。scope は
   metrics:write / logs:write / traces:write。
2. Pi で `./scripts/install-monitoring.sh` を実行する（helm が要る）。

## シークレット運用

- recipients は 開発者鍵 / CI 鍵 / recovery 鍵 の 3 つ。`apps/` の Secret だけは 開発者鍵 / recovery 鍵 / クラスタ鍵 にする（CI 鍵は入れない）。
  `.sops.yaml` の先頭に `apps/` 用のルールを足した（[`clusters/pi/`](clusters/pi/README.md) の手順 5）。
- クラスタの Secret とクラスタ鍵は、Flux、k3s の部品、監視の基盤を信頼する前提で置く（理由と代替案は同じ手順 5）。
- 編集は `sops edit <file>` の in-place で行い、平文ファイルを作らない。ただし `apps/` の Secret は `sops edit` を使わず、[docs/fishing-api-secrets.md](docs/fishing-api-secrets.md) の手順（bash の関数で暗号化）で作る。
- recipient を増減したら `sops updatekeys <file>` で既存暗号文を更新する。
- 鍵が漏洩したら、現在値だけでなく **git 履歴上の全バージョンの値**をローテーションする。

## 疎通確認済みの経路（2026-08-13）

- `cloudflared access tcp --hostname k8s.kazuma-lab.com --url 127.0.0.1:6443` +
  `server: https://127.0.0.1:6443` の kubeconfig で `kubectl get pods -n fishing` が通ることを確認。
- service token は環境変数 `TUNNEL_SERVICE_TOKEN_ID` / `TUNNEL_SERVICE_TOKEN_SECRET` で渡す
  （`CF_ACCESS_*` という名前の環境変数は cloudflared が読まない）。
- `/api/*` の Cloudflare キャッシュ無効化ルール（`bypass-cache-api`）を作成済み。
  動作確認（`cf-cache-status` ヘッダ）の記録は無い。
