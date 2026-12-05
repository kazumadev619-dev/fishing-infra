# Fishing-api の CI の権限と kubeconfig

Fishing-api の CI は ServiceAccount `fishing-api-deployer` を使う。Next の `ci-deployer` とは分ける。
定義は [`manifests/rbac/fishing-api-deployer.yaml`](../manifests/rbac/fishing-api-deployer.yaml)。

## できること

| 対象 | 操作 |
|---|---|
| Deployment `fishing-api` | `set image`、`rollout status`、`rollout undo` |
| ReplicaSet（namespace 全体） | 参照 |
| CronJob `fishing-api-db-migrate` | 参照、`set image` |
| Job（namespace 全体） | 作成（`create job --from=cronjob/...`）、参照、`wait` |
| Pod とログ（namespace 全体） | 参照 |

Secret の読み書き、Job の削除、ほかの Deployment の変更はできない。Job は毎回違う名前で作る
（終わった Job は `ttlSecondsAfterFinished` で消える）。

### 分けても防げないこと

この分離で防げるのは、取り違えによる Next の定義の変更や Secret の直接の読み出しまでである。
CI のトークンが漏れた場合は防げない。RBAC は Pod の中身を制限できないので、Job の作成や
Deployment の patch ができれば、namespace `fishing` のほかの Secret を参照する Pod や、
ほかの ServiceAccount で動く Pod を作れる。漏れた場合は下の手順で失効させ、namespace の
Secret の値もすべて変える。

## 適用と kubeconfig

Pi 上で `./bootstrap.sh` を流す（`manifests/rbac/` をまとめて適用し、最後に実効権限を表示する）。
そのあと kubeconfig を作る。**出力にはトークンが入るので、画面やファイルに残さない。**

`gh` にログインしている端末（Pi）では、そのまま登録する。

```bash
(set -o pipefail; ./scripts/make-kubeconfig.sh fishing-api-deployer | base64 -w0 \
  | gh secret set KUBECONFIG_B64 -R kazumadev619-dev/Fishing-api)
```

`server` は `https://127.0.0.1:6443` である。CI は `cloudflared access tcp` でこのポートを
`k8s.kazuma-lab.com` につないでから `kubectl` を呼ぶ。

## Fishing-api に登録する Secrets

| 名前 | 値 |
|---|---|
| `KUBECONFIG_B64` | 上で作った kubeconfig の base64 |
| `CF_ACCESS_CLIENT_ID` | Cloudflare Access の service token の ID |
| `CF_ACCESS_CLIENT_SECRET` | 同じ token の secret |

`SOPS_AGE_KEY` は登録しない（CI は Secret を適用しない）。cloudflared には
`TUNNEL_SERVICE_TOKEN_ID` / `TUNNEL_SERVICE_TOKEN_SECRET` という環境変数で渡す。

`gh secret set` はリポジトリの Secret に登録する。`deploy.yml` が Environment を使う場合は、
`--env <名前>` を付けて、その Environment に登録する。

## 失効

```bash
kubectl -n fishing delete secret fishing-api-deployer-token
kubectl apply -f manifests/rbac/fishing-api-deployer.yaml
```

そのあと kubeconfig を作り直して `KUBECONFIG_B64` を更新する。
