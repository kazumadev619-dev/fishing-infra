# fishing-api（Go）

Fishing-api を Pi の k3s で動かすための定義。クラスタの中の Flux が fishing-infra の main を
段ごとに適用する。設計は [fishing-infra#12](https://github.com/kazumadev619-dev/fishing-infra/issues/12)。

**下書き。** 名前と置き方は `clusters/pi/` の定義（[fishing-infra#14](https://github.com/kazumadev619-dev/fishing-infra/issues/14)）に
合わせている。fishing-api の Flux の Kustomization（`clusters/pi/fishing-api-flux.yaml`）と適用の手順は
[#25](https://github.com/kazumadev619-dev/fishing-infra/pull/25) が main に入るまで無い。

| 段 | ディレクトリ | Flux の Kustomization | 中身 |
|---|---|---|---|
| 1 | `secrets/` | `fishing-api-secrets` | SOPS の Secret 2つ（`prune: false`） |
| 2 | `db-migrate/` | `fishing-api-db-migrate` | goose の migration の Job |
| 3 | `app/` | `fishing-api` | Deployment、Service、NetworkPolicy、ConfigMap |

このディレクトリには、アプリのマニフェストとこの README を置く。Flux の Kustomization、
ServiceAccount、Role は `clusters/pi/` の側で持ち、オーナーが Pi で手で適用する。

役割の分担:

- Fishing-api の CI は、イメージの build、push、署名だけをする
- タグと digest は、fishing-infra の workflow が出す PR で `db-migrate/` と `app/` の `images` を
  同じ値に書き換える（fishing-infra#15）
- main へのマージがデプロイの承認になる

## イメージの前提

Fishing-api の Dockerfile と、次の点で合わせる。

- `ghcr.io/kazumadev619-dev/fishing-api`（arm64）
- サーバーは `/server`（ENTRYPOINT）、migrate は `/migrate`
- uid / gid は 65532（distroless の nonroot）
- `imagePullSecrets` は置いていないので、GHCR のパッケージは public にする

## Secret

平文のファイルは作らない。値を扱うのはオーナーだけ。Claude Code の `!` からは実行せず、
自分のターミナルで `sops edit` を開く。

`apps/` の暗号化ファイルは、[`.sops.yaml`](../../.sops.yaml) の先頭にある `apps/` 用のルール
（`^apps/.*secret[^/]*\.enc\.yaml$`。受取人にクラスタの鍵が入り、CI 鍵は入らない。
`clusters/pi/README.md` の手順 5）で暗号化する。ファイル名はこの正規表現に合わせる（`secret` を含み
`.enc.yaml` で終わる）。合わないと `manifests/` 用のルールにも当たらず、`sops` がエラーになる。
誤って別の受取人で暗号化した場合は、push する前に `sops updatekeys <ファイル>` で受取人を合わせる。暗号化ファイルは [#10](https://github.com/kazumadev619-dev/fishing-infra/pull/10) には
入れず、そのマージのあとの別の PR で足す。

```bash
sops edit apps/fishing-api/secrets/secret.enc.yaml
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

```bash
sops edit apps/fishing-api/secrets/migrate-secret.enc.yaml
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

| キー | 入れる値 |
|---|---|
| `DATABASE_URL` | Neon の `fishing_app_rw` の pooled 接続。`sslmode=verify-full` |
| `JWT_ACCESS_SECRET` | 乱数。段9 まで使わないが、無いと起動しない |
| `JWT_REFRESH_SECRET` | 同上（別の値） |
| `INTERNAL_TOKEN_SECRET` | 32 バイト以上の乱数。FishingConditionsApp の Secret と**同じ値** |
| `OPENWEATHER_API_KEY` | OpenWeather の API キー。Next のキー名 `OPENWEATHERMAP_API_KEY` とは違う |
| `DATABASE_URL_DIRECT` | Neon のオーナーの direct 接続（pooler を通さない）。`sslmode=verify-full` |

- 接続文字列に `sslaccept` は付けない（Prisma 用の指定で、pgx は受け付けない）。
- Next の値をコピーするときは、`sslmode=require` を `verify-full` に直す。
- `GOOGLE_MAPS_API_KEY` と `RESEND_API_KEY` は、無くても起動する。使う段で足す。

作ったら、同じ PR で次の2つをする。

1. `secrets/kustomization.yaml` の `resources` に2つのファイルを足す（`[]` を消す）
2. 下の「Secret を変えるとき」の注釈を書く

### Secret を変えるとき

Pod は起動時にしか Secret を読まない。同じ PR で、読む側の Pod テンプレートの注釈
`fishing-infra/secret-lastmodified` を、暗号化ファイルの `sops.lastmodified` にそろえる。

| 暗号化ファイル | 注釈を直すファイル |
|---|---|
| `secrets/secret.enc.yaml` | `app/deployment.yaml` |
| `secrets/migrate-secret.enc.yaml` | `db-migrate/job.yaml` |

時刻は復号せずに読める。

```bash
grep -E '^ *lastmodified:' apps/fishing-api/secrets/secret.enc.yaml
```

`INTERNAL_TOKEN_SECRET` を変えるときは Next の Secret も直し、両方の Pod を入れ替える。
両方が入れ替わるまで、中継したリクエストは失敗する。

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

`INTERNAL_TOKEN_SECRET` が Next と同じ値か:

```bash
for s in fishing-api-secret fishing-app-secret; do
  get() { kubectl -n fishing get secret "$s" -o jsonpath='{.data.INTERNAL_TOKEN_SECRET}' | base64 -d; }
  [ "$(get | wc -c)" -ge 32 ] && len=OK || len=NG
  echo "$s length>=32:$len sha256:$(get | sha256sum | cut -c1-64)"
done
```

2 行とも `length>=32:OK` で、sha256 が一致すること。Next の Secret にこのキーが入る
（fishing-infra#16）前は `NG` になる。Next が Go への中継を使い始める前にそろえる。

## 設定を変えるとき

`app/config.env` を直して PR を出す。ConfigMap の名前にハッシュが付くので、Pod は自動で
入れ替わる。`kubectl rollout restart` や手での変更は Flux が戻すので使わない。

旧い ConfigMap は prune されずに残る。ときどきオーナーが Pi で消す。消してよいのは、
どの ReplicaSet の Pod テンプレートからも参照されていない `fishing-api-config-*` だけ。

## 最初のデプロイ（オーナーの承認が要る）

適用のコマンドは、[`clusters/pi/README.md`](../../clusters/pi/README.md) の
「fishing-api の段 1〜3 を適用する」にまとめる。

1. 段0（同じ README の手順 1〜6）を済ませる。Flux と、`fishing-api` 用の ServiceAccount と Role が入る。
2. FishingConditionsApp の deploy を止めてから、Fishing-api の
   [`docs/goose-adopt-production.md`](https://github.com/kazumadev619-dev/Fishing-api/blob/main/docs/goose-adopt-production.md)
   の手順 (a)(b) を済ませる。deploy は同じ手順の (c) が終わるまで止めておく。deploy は Prisma の
   `db-migrate` Job を流すので、間に流れると、比べたスキーマが変わるか、両方からスキーマを変える。
   Next を Flux でデプロイしている場合も、Prisma の Job が流れないようにする。
3. 同じ節の「適用の前にそろえるもの」をそろえる（deploy を止めていることを含む）。上の「Secret」の暗号化ファイルを足した PR が main に
   入っていて、`db-migrate/` と `app/` の `images` が使うタグと digest になっていること。
4. 同じ節の「手順」のとおり、空の Secret `fishing-api-secret` と `fishing-api-migrate-secret` を作り、
   Flux の Kustomization `fishing-api-secrets`、`fishing-api-db-migrate`、`fishing-api` を適用して、
   段1から順に suspend を外す。値は段1の Flux が復号して入れる。
5. 下の「適用したあとの確認」と「確認: probe と NetworkPolicy」を通す。
6. 手順書の (c) を終える。段2 の Job が本番で成功したことを確かめてから、FishingConditionsApp の
   Prisma の `db-migrate` Job を外す。外す変更が反映されるまで Prisma の Job は流さず、deploy を
   再開しない。同じ README の「(c) を終えて deploy を再開する」の順にする。

手順 2 以降のどこで途中でやめても、失敗しても、手順書の「後片付け」に従う。

Secret の値を Pi で復号して適用しない（`sops -d` の出力を `kubectl apply` に渡さない）。
Pi に開発者の age 鍵が要るうえ、client-side apply の注釈に平文の値が残るためである。

## 失敗したときと戻し方

- migrate の Job が失敗すると段3 は適用されず、旧い Pod が残る
  （`kubectl -n fishing logs job/fishing-api-db-migrate`）。直したタグを main に入れる。
  同じタグで流し直すときは、オーナーが Pi で Job を消す（Flux が作り直す。待ち時間と reconcile の要求は
  `clusters/pi/README.md` の「失敗したときと戻し方」）。
- 戻すのは git の revert。DB のスキーマは戻らないので、migration はひとつ前のアプリでも
  動く形にする。
- 緊急に止めるときは suspend する。`kubectl delete kustomization` と
  `flux delete kustomization` は使わない（適用したものが消えるか、Flux の管理の外に残るか、
  削除が終わらなくなる）。
- Service や NetworkPolicy を定義から外すと、Role に `delete` が無ければ prune が失敗する。
  オーナーが Pi で消す。

## 確認: probe と NetworkPolicy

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
原因を直してから使い始める。
