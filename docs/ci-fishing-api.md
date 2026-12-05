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

分離は片方向である。Next の `ci-deployer` は namespace 全体の Deployment と Job の権限を持つので、
`fishing-api` の定義も変えられる。

この分離で防げるのは、取り違えによる Next の定義の変更や Secret の直接の読み出しまでである。
CI のトークンが漏れた場合は防げない。RBAC は Pod の中身を制限できないので、Job の作成や
Deployment の patch ができれば、namespace `fishing` のほかの Secret を参照する Pod や、
ほかの ServiceAccount で動く Pod を作れる。漏れた場合は下の「漏れた場合」を行う。

影響は fishing-api にとどまらない。`fishing-api-deployer` が作る Job は、次を使える。

- namespace `fishing` の任意の Secret。`cloudflared-credentials`（トンネルの資格情報）、
  `fishing-app-secret`、`fishing-api-secret`、`fishing-api-migrate-secret`（Neon のオーナー接続）を含む
- `ci-deployer` のトークン。これを使うと、Ingress、Service、ConfigMap（`cloudflared-config` を含む）の
  作成や変更と、ほかの Deployment（cloudflared を含む）の変更もできる

## 適用と kubeconfig

Pi 上で `./bootstrap.sh` を流す（`manifests/rbac/` をまとめて適用し、最後に実効権限を表示する）。
そのあと kubeconfig を作る。**出力にはトークンが入るので、画面やファイルに残さない。**

`gh` にログインしている端末（Pi）では、そのまま登録する。

```bash
(set -euo pipefail
  # 作れなかったときに空の値で上書きしないよう、先に作り切る
  kc=$(./scripts/make-kubeconfig.sh fishing-api-deployer)
  printf '%s\n' "$kc" | base64 -w0 | gh secret set KUBECONFIG_B64 -R kazumadev619-dev/Fishing-api)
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

## 漏れた場合

失効だけでは、書き換えられた定義や作られた Pod が残る。

1. `fishing-api-deployer-token` を失効させる（上の手順。kubeconfig の再登録は最後に行う）。
2. Pod 経由で `ci-deployer` のトークンも読めるので、これも失効させる（README の「災害復旧」の 4）。
3. namespace `fishing` の Job、Pod、Deployment、CronJob、Ingress、Service、ConfigMap を確かめ、
   覚えの無いものを消す。cloudflared などの基盤は、Pi への SSH から `./bootstrap.sh` を流して戻す。
4. Deployment `fishing-api` と CronJob `fishing-api-db-migrate` は、`delete` してから適用し直す
   （`apply` は後から足されたコンテナを消さないことがあり、適用のスクリプトは今のイメージを引き継ぐ）。
   イメージは信頼できるコミットから Fishing-api の deploy で入れ直す。
5. namespace `fishing` の Secret の値をすべて変える。
6. トンネルの資格情報を作り直す。値を変えるだけでは足りないので、新しいトンネルを作り、
   `manifests/cloudflared/secret.enc.yaml`、`configmap.yaml` のトンネル ID、DNS の向き先を
   差し替えて適用し、古いトンネルを削除する。CI はこのトンネルを通るので、作業は Pi への SSH
   （LAN 内）で行う。
7. 両方の kubeconfig を作り直して、それぞれのリポジトリに登録する。
