# docs の地図

仕様の理解や振り返りのとき、何がどこにあるか。

| 知りたいこと | 場所 |
|---|---|
| 全体の境界・契約・リソース予算・災害復旧 | [../README.md](../README.md) |
| クラスタの実測値 | [cluster-facts.md](cluster-facts.md) |
| 共有基盤の manifest | [../manifests/](../manifests/)（`namespace.yaml`、`rbac/`、`redis/`、`cloudflared/`、`policy/`） |
| Flux の定義・導入の手順・アプリごとの権限 | [../clusters/pi/README.md](../clusters/pi/README.md) |
| fishing-api の定義（Deployment、段に分けた Secret と migration の Job）と最初のデプロイ | [../apps/fishing-api/README.md](../apps/fishing-api/README.md) |
| 監視の収集・ダッシュボード | [../manifests/monitoring/](../manifests/monitoring/) |
| アラートの定義と取り込み | [../manifests/monitoring/alerts/README.md](../manifests/monitoring/alerts/README.md) |
| 初回構築・監視の導入 | [../bootstrap.sh](../bootstrap.sh)、[../scripts/install-monitoring.sh](../scripts/install-monitoring.sh) |
| CI の検査（`verify`・`test`）とタグを上げる workflow | [../scripts/ci/README.md](../scripts/ci/README.md)、このリポジトリの決まりの検査は [../scripts/ci/test_repo.py](../scripts/ci/test_repo.py) |
| fishing-api の Secret を暗号化して足す手順（オーナーが実行） | [fishing-api-secrets.md](fishing-api-secrets.md) |
| Flux 移行の後片付け（CI の資格情報と k8s API の公開を消す。オーナーが実行） | [ci-credentials-cleanup.md](ci-credentials-cleanup.md) |
| シークレットの暗号化の鍵 | [../.sops.yaml](../.sops.yaml) |
| 設計と決めた理由 | Flux への移行は [issue #12](https://github.com/kazumadev619-dev/fishing-infra/issues/12)。ほかの経緯は各 issue と PR |
