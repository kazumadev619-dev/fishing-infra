# fishing-api（Go）

Fishing-api を Pi で動かすための定義。設計と決定は
[Fishing-api#27](https://github.com/kazumadev619-dev/Fishing-api/issues/27#issuecomment-7437750109) を参照。

| ファイル | 内容 |
|---|---|
| `deployment.yaml` | サーバー。probe は `/health` だけ |
| `service.yaml` | ClusterIP。`http://fishing-api.fishing.svc.cluster.local`（80 → 8080） |
| `networkpolicy.yaml` | 入口は Next の Pod（`app.kubernetes.io/name: fishing-app`）だけ |
| `configmap.yaml` | 非機密の環境変数 |
| `cronjob-db-migrate.yaml` | db-migrate の Job のひな形（`suspend: true`） |
| `secret.enc.yaml` | アプリ用の Secret `fishing-api-secret`（SOPS。オーナーが作る） |
| `migrate-secret.enc.yaml` | migrate 用の Secret `fishing-api-migrate-secret`（SOPS。オーナーが作る） |

役割の分担:

- 定義はこのリポジトリが持ち、Pi で `./scripts/apply-fishing-api.sh` を手で流して適用する
- Fishing-api の CI が変えるのは、Deployment と CronJob の**イメージだけ**

## イメージの前提

Fishing-api の Dockerfile は次に合わせる。

- `ghcr.io/kazumadev619-dev/fishing-api`（arm64）
- サーバーは `/server`（ENTRYPOINT）、migrate は `/migrate`
- uid / gid は 65532（distroless の nonroot）
- `imagePullSecrets` は置いていないので、Next と同じく GHCR のパッケージを public にする。
  private のままだと ImagePullBackOff になる

## Secret

平文のファイルは作らない。Claude Code の `!` からは実行せず、自分のターミナルで
`sops edit` を開く（[`.sops.yaml`](../../.sops.yaml) の 3 鍵で暗号化される）。

アプリ用:

```bash
sops edit manifests/fishing-api/secret.enc.yaml
```

```yaml
apiVersion: v1
kind: Secret
metadata:
  name: fishing-api-secret
  namespace: fishing
type: Opaque
stringData:
  DATABASE_URL: ""
  JWT_ACCESS_SECRET: ""
  JWT_REFRESH_SECRET: ""
  INTERNAL_TOKEN_SECRET: ""
  OPENWEATHER_API_KEY: ""
```

migrate 用:

```bash
sops edit manifests/fishing-api/migrate-secret.enc.yaml
```

```yaml
apiVersion: v1
kind: Secret
metadata:
  name: fishing-api-migrate-secret
  namespace: fishing
type: Opaque
stringData:
  DATABASE_URL_DIRECT: ""
```

| キー | Secret | 入れる値 |
|---|---|---|
| `DATABASE_URL` | アプリ用 | Neon の `fishing_app_rw` の pooled 接続。`sslmode=verify-full` |
| `JWT_ACCESS_SECRET` | アプリ用 | 乱数。段9 まで使わないが、無いと起動しない |
| `JWT_REFRESH_SECRET` | アプリ用 | 同上（別の値） |
| `INTERNAL_TOKEN_SECRET` | アプリ用 | 32 バイト以上の乱数。FishingConditionsApp の `fishing-app-secret` と**同じ値** |
| `OPENWEATHER_API_KEY` | アプリ用 | OpenWeather の API キー。Next のキー名 `OPENWEATHERMAP_API_KEY` とは違う |
| `DATABASE_URL_DIRECT` | migrate 用 | Neon のオーナーの direct 接続（pooler を通さない）。`sslmode=verify-full` |

- 接続文字列に `sslaccept` は付けない（Prisma 用の指定で、pgx は受け付けない）。
- Next の値をコピーするときは、`sslmode=require` を `verify-full` に直す。
- `GOOGLE_MAPS_API_KEY` と `RESEND_API_KEY` は、無くても起動する。地点の検索やメール送信を
  Go で使う段で足す。

### 適用したあとの確認（値は出さない）

接続文字列の `sslmode`（どちらも `OK` になること）:

```bash
check() {
  kubectl -n fishing get secret "$1" -o jsonpath="{.data.$2}" | base64 -d \
    | grep -qE '[?&]sslmode=verify-full(&|$)' && echo "$2 OK" || echo "$2 NG"
}
check fishing-api-secret DATABASE_URL
check fishing-api-migrate-secret DATABASE_URL_DIRECT
```

`INTERNAL_TOKEN_SECRET` が Next と同じ値か（FishingConditionsApp の Secret にキーを足して
デプロイしたあと）:

```bash
for s in fishing-api-secret fishing-app-secret; do
  v=$(kubectl -n fishing get secret "$s" -o jsonpath='{.data.INTERNAL_TOKEN_SECRET}' | base64 -d)
  [ "${#v}" -ge 32 ] && len=OK || len=NG
  echo "$s length>=32:$len sha256:$(printf %s "$v" | sha256sum | cut -c1-64)"
done
unset v
```

2 行とも `length>=32:OK` で、sha256 が一致すること。

### Secret や ConfigMap を直したとき

環境変数は Pod の起動時にしか読まれない。適用だけでは反映されないので、再起動する。

```bash
./scripts/apply-fishing-api.sh
kubectl -n fishing rollout restart deploy/fishing-api
kubectl -n fishing rollout status deploy/fishing-api --timeout=300s
```

`INTERNAL_TOKEN_SECRET` を変えるときは Next の Secret も直して両方を再起動する。
両方が入れ替わるまで、中継したリクエストは失敗する。

## 適用

```bash
./scripts/apply-fishing-api.sh
```

- Pi に `kubectl`、`sops`、age の秘密鍵が要る。`bootstrap.sh` とは別で、CI からは実行しない。
- **`kubectl apply -f manifests/fishing-api/` は使わない。** ファイルのタグは実在しない `unset`
  なので、動いているイメージが置き換わって pull できなくなる。スクリプトは Deployment と
  CronJob の今のイメージを読み、そのまま引き継ぐ。
- Fishing-api の deploy が動いている間は流さない。読んだあとに CI がイメージを変えると、
  古いイメージに戻る。

## 最初のデプロイ

1. Fishing-api の goose の手順 (a)(b)（Fishing-api の `docs/goose-adopt-production.md`）を済ませる。
2. 2 つの Secret を作る。
3. CI 用の ServiceAccount と権限（fishing-infra#9）を適用し、Fishing-api に Secrets を登録する。
4. `./scripts/apply-fishing-api.sh` を流し、上の `sslmode` の確認をする。
   この時点の Pod は ImagePullBackOff のままでよい。
5. Fishing-api の deploy を `workflow_dispatch` で手で流す。
6. 下の確認をしてから、push でも deploy が動くようにする。

最初の rollout が失敗した場合、戻り先は `unset` のイメージしか無い。原因を直して deploy を
流し直す。

### 確認: probe と NetworkPolicy

probe が通ること（`READY` が `1/1`、`RESTARTS` が増えない）:

```bash
kubectl -n fishing get pods -l app.kubernetes.io/name=fishing-api
```

Next の Pod からは届くこと（`200`）:

```bash
kubectl -n fishing exec deploy/fishing-app -- node -e \
  "fetch('http://fishing-api.fishing.svc.cluster.local/health',{signal:AbortSignal.timeout(5000)}).then(r=>console.log(r.status))"
```

Next 以外の Pod からは届かないこと（接続の拒否か時間切れで `blocked`）:

```bash
kubectl -n fishing exec deploy/redis -c redis -- sh -c \
  'wget -qO- -T 5 http://fishing-api.fishing.svc.cluster.local/health && echo REACHED || echo blocked'
```

`bad address` が出た場合は名前解決の失敗なので、確認になっていない。`REACHED` が出たら、
deploy を push で動かす前に原因を直す。
