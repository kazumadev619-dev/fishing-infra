# fishing-app（Next）

[fishing-infra#16](https://github.com/kazumadev619-dev/fishing-infra/issues/16)（設計は #12 の 2、4、7）。
FishingConditionsApp の `k8s/` を Flux の形に移したもの。Flux の Kustomization は
`clusters/pi/fishing-app-flux.yaml`（4件。すべて `suspend: true`）。

| 段 | Kustomization | path | 中身 | dependsOn | timeout | interval | prune |
|---|---|---|---|---|---|---|---|
| 0 | `fishing-app-secrets` | `secrets/` | 固定名の SOPS の Secret `fishing-app-secret` | なし | 2m | 30m | false |
| 1 | `fishing-app-pre-rollout` | `pre-rollout/` | `fishing-app-db-migrate` の Job（`initContainer` の db-check のあとに prisma migrate） | 段0 | 16m | 30m | true |
| 2 | `fishing-app` | `app/` | Deployment、Service、Ingress、ConfigMap | 段1 | 5m | 15m | true |
| 3 | `fishing-app-smoke` | `smoke/` | `fishing-app-smoke` の Job（公開 URL を外から確かめる） | 段2 | 6m | 30m | true |

- 段1の Job は、移行の前の `db-check` と `db-migrate`（別名の2つの Job）を1つにまとめた。名前を変えたのは、
  Pi に残る旧い Job の Pod テンプレートと食い違わないようにするため。
- Job には `kustomize.toolkit.fluxcd.io/force: enabled` が付いていて、Pod テンプレートが変わると Flux が作り直す。
  `ttlSecondsAfterFinished` は付けない（消えた Job を Flux が作り直し、migrate が流れ直すため）。
- 段2の ConfigMap は `prune: disabled` の注釈付きで生成する。新しい Pod が起動する前に旧い ConfigMap が消えないため。
  旧い ConfigMap は残るので、オーナーが手で消す（下の「古い ConfigMap を消す」）。
- Role（`clusters/pi/fishing-app.yaml`）に Deployment、Service、ConfigMap、Ingress の `delete` は無い。
  定義から外すと `PruneFailed` で Ready=False になり、消し忘れに気づける。

## タグと digest

3つの `kustomization.yaml` の `images` は、署名付きのタグ `sha-3ab1901-28-1` と digest に差し替え済み。
FishingConditionsApp の Deploy run 49111280299（`3ab1901`、今の本番と同じコードで作った。オーナーの決定、2026-12-12）が作った。
`cosign verify`（`verify_apps.py` と同じ issuer と identity）で、2つとも署名を確かめてある。`develop` の昇格（FishingConditionsApp#588）は、この切り替えのあと。

- `fishing-app` は `pre-rollout/`、`app/`、`smoke/` の3か所、`fishing-app-migrator` は `pre-rollout/` だけ。同じ digest にそろえる。
- `app/` の `images` を変えたので、`smoke/job.yaml` の `fishing-infra/app-files-sha256` も書き換えてある（下の「Pod を入れ替える注釈」）。
- 初回の差し替えは、この PR に手で反映した（`Update images` は main の `apps/fishing-app/` だけを見るため、この PR のマージ前は使えない）。
  マージのあとの、タグを上げる PR は `Update images` が作る（`app-files-sha256` も計算し直す）。

## Secret（オーナーが Mac で作る）

オーナーが作った暗号化ファイルをこの PR に入れてある。値は読まず、コミットもしない。作り方は `docs/fishing-api-secrets.md` の「A. Next の Secret を移す」と
同じ（FishingConditionsApp の `k8s/secret.enc.yaml` を、受取人を替えて移す）。

- ファイル: `apps/fishing-app/secrets/secret.enc.yaml`。`.sops.yaml` の `apps/` 用のルール（開発者鍵、recovery 鍵、クラスタ鍵の3つ。CI 鍵は入れない）で暗号化する。
- `Secret` の名前は `fishing-app-secret`、namespace は `fishing`。
- キーは次の10個と、足す1個。手で入れ直さない。

  | キー | 補足 |
  |---|---|
  | `DATABASE_URL` | アプリが使う pooled 接続 |
  | `DATABASE_URL_DIRECT` | migrate が使う direct 接続 |
  | `DATABASE_URL_RW_DIRECT` | 元の Secret にあるもの。そのまま移す |
  | `AUTH_SECRET`、`AUTH_GOOGLE_ID`、`AUTH_GOOGLE_SECRET` | 認証 |
  | `OPENWEATHERMAP_API_KEY`、`GOOGLE_MAPS_API_KEY`、`RESEND_API_KEY`、`EMAIL_FROM` | 外部 API とメール |
  | `INTERNAL_TOKEN_SECRET`（足す） | Go（fishing-api）を呼ぶ内部トークンの鍵。fishing-api の Secret と同じ値 |

- `secrets/kustomization.yaml` の `resources` に `secret.enc.yaml` を足してある。
- 下の注釈3か所は、`sops.lastmodified` にそろえてある。Secret を作り直したら、そろえ直す。

`verify` は、Secret が段の `build` に無いと落ちる（`fishing-app-secret がどの段の build にも無い`）。

## Pod を入れ替える注釈

Pod は起動時にしか Secret と ConfigMap を読まない。Job は Pod テンプレートが変わらないと流れ直さない。
このため、Pod テンプレートの注釈を、同じ PR で書き換える。

| 注釈 | 付ける所 | 値 |
|---|---|---|
| `fishing-infra/secret-lastmodified` | `pre-rollout/job.yaml`、`app/deployment.yaml`、`smoke/job.yaml` | `secrets/secret.enc.yaml` の `sops.lastmodified` |
| `fishing-infra/app-files-sha256` | `smoke/job.yaml` | `app/` の全ファイルの sha256（下のコマンド） |

```bash
# 値は復号せずに読める
grep -E '^ *lastmodified:' apps/fishing-app/secrets/secret.enc.yaml
# app/ のファイル全体の sha256（app/ や images を変えたら書き換える）
(cd apps/fishing-app/app && find . -type f | LC_ALL=C sort | xargs shasum -a 256 | shasum -a 256 | cut -c1-64)
```

`secret-lastmodified` は Secret の `sops.lastmodified` にそろえてある。`verify` が Secret と注釈の一致を確かめる。
`app-files-sha256` は今の `app/` の値を入れてある（`secret-lastmodified` を入れたとき書き換えた）。`verify` が `app/` の今の sha256 との一致を確かめる
（#32 は main に入っているので、`verify` が確かめる）。マージしたあとは、`Update images` も
`app/` の digest を書き換えるときに、この注釈を計算し直す。手で `app/` を変えたときは、上のコマンドで書き換える。

## flux CLI を Pi に入れる

下の「適用の手順」の `flux` コマンドは、Pi に flux CLI がある前提で書いてある。Pi に入っていないときだけ、この節で入れる。

### 0. すでに入っているか確かめる（入っていれば、この節は何もしない）

```bash
command -v flux && flux --version
```

版が下の「版」と同じなら、何もしなくてよい。何も出なければ、下の手順で入れる。

### 版

版は、Flux のクラスタ側（`clusters/pi/flux-system/gotk-components.yaml`）に合わせる。リポジトリの中で確かめる。

```bash
grep -m1 'Flux Version' clusters/pi/flux-system/gotk-components.yaml
```

2026-12-13 時点は `v2.10.1`。クラスタ側の版は、flux CLI が入ったあとの `flux version`（`flux:` が CLI、`distribution:` と各 controller がクラスタ）でも見られる。

### 1. Pi から取得できるとき（Pi の bash）

公式のリリース（[fluxcd/flux2 の Releases](https://github.com/fluxcd/flux2/releases)）の `linux_arm64` の tarball と `checksums.txt` を使う。
別の版にするときは、下のコマンドの `2.10.1` をすべて書き換える。

```bash
d=$(mktemp -d)
cd "$d"
u=https://github.com/fluxcd/flux2/releases/download/v2.10.1
curl -fsSLO "$u/flux_2.10.1_linux_arm64.tar.gz"
curl -fsSLO "$u/flux_2.10.1_checksums.txt"
```

```bash
grep ' flux_2.10.1_linux_arm64.tar.gz$' "flux_2.10.1_checksums.txt" | sha256sum -c -
```

`flux_2.10.1_linux_arm64.tar.gz: OK` が出たときだけ、次へ進む。それ以外（`FAILED`、`No such file`、`no properly formatted` など）が出たとき、または終了コードが 0 でないときは進めない。

```bash
tar -xzf "flux_2.10.1_linux_arm64.tar.gz" flux
mkdir -p ~/.local/bin
install -m 0755 flux ~/.local/bin/flux
```

```bash
echo "$PATH" | tr : '\n' | grep -Fx ~/.local/bin
flux --version
```

`grep` が何も出さない（PATH に `~/.local/bin` が無い）ときは、次を実行して、入り直す（ssh をつなぎ直す）。
Debian 系の既定の `~/.profile` には、`~/.local/bin` があれば PATH に足す記述が入っている。その場合は、次のコマンドは何も追記せず、入り直すだけで PATH に入る。2 回実行しても二重にならない。

```bash
grep -qs '\.local/bin' ~/.profile || echo 'export PATH=~/.local/bin:$PATH' >> ~/.profile
```

`flux --version` が「版」と同じ版を出せば完了。

### 2. Pi から取得先に届かないとき（Mac など届く端末で取得して、scp で置く）

Pi も Mac も `release-assets.githubusercontent.com` への接続が reset されることがある（2026-12-13 に起きた）。
その場合は、届く端末で取得して照合し、tarball と checksums を Pi に置く。

届く端末（Mac など）で取得し、**その端末で**照合する。Mac には `sha256sum` が無いことがあるので、`shasum -a 256 -c` を使う。

```bash
d=$(mktemp -d)
cd "$d"
u=https://github.com/fluxcd/flux2/releases/download/v2.10.1
curl -fsSLO "$u/flux_2.10.1_linux_arm64.tar.gz"
curl -fsSLO "$u/flux_2.10.1_checksums.txt"
```

```bash
grep ' flux_2.10.1_linux_arm64.tar.gz$' "flux_2.10.1_checksums.txt" | shasum -a 256 -c -
```

`flux_2.10.1_linux_arm64.tar.gz: OK` を確かめたら、tarball と checksums を Pi に置く。
`<pi>` は ssh の接続先に置き換える（例: `ubuntu@<Pi の IP>`。自分が普段 Pi に ssh するときの `ユーザー名@ホスト` と同じ）。`<` と `>` は残さない。

```bash
scp "flux_2.10.1_linux_arm64.tar.gz" "flux_2.10.1_checksums.txt" <pi>:/tmp/
```

Pi の bash で、scp のあとにも照合する。届く途中で壊れていないことを、Pi 側でも確かめる。

```bash
cd /tmp
grep ' flux_2.10.1_linux_arm64.tar.gz$' "flux_2.10.1_checksums.txt" | sha256sum -c -
```

`flux_2.10.1_linux_arm64.tar.gz: OK` なら、上の「1.」の `tar` 以降（取り出し、`~/.local/bin` に置く、PATH と `flux --version` の確認）を同じように行う。
`/tmp` の tarball と checksums は、入れたあとに消してよい。

## 適用の手順（すべてオーナーの承認のあと、オーナーが実行する）

このディレクトリの Kustomization は、Flux が自動では適用しない。**初回は本番の DB に db-check と migrate が流れ、rollout も起きる。**

### 適用の前にそろえるもの

- #14 の手順 1〜6（段0。Flux と `sops-age`）が済んでいる。#23（`clusters/pi/`）が main にある。
- 署名付きのタグと digest に差し替えた（FishingConditionsApp の Deploy run 49111280299）この PR が、`verify` が緑のまま main に入っている。
  このタグは、アプリのコードが今の本番と同じもの（#12 の 7 の手順 3）。
- #26（`docs/fishing-api-secrets.md`）は main にある。下の「Secret を照らす」は、その手順 0 の関数を使う。
- `flux` コマンドが Pi にある（版は Flux に合わせる。下の `flux diff`、`flux resume`、`flux suspend` で使う）。入れ方と確かめ方は「[flux CLI を Pi に入れる](#flux-cli-を-pi-に入れる)」。
- `app/config.env` が、FishingConditionsApp の main の `k8s/config.env` と同じ値になっている（コメントと、`k8s/` を指す参照は除く）。
  ConfigMap の名前のハッシュが今の本番と同じになることでも確かめられる（手元で `kustomize build apps/fishing-app/app` の名前を、
  Pi の `kubectl -n fishing get deploy fishing-app -o jsonpath='{.spec.template.spec.containers[0].envFrom[0].configMapRef.name}'` と見比べる）。
  FishingConditionsApp の config.env が変わったら、この PR の前に、ここへ移す。
  ```bash
  git -C <FishingConditionsApp の clone> show origin/main:k8s/config.env | diff - apps/fishing-app/app/config.env
  ```
- Secret の暗号文と注釈は、この PR に入っている（マージ済みであること）。クラスタの `fishing-app-secret` と同じ値であることは、下の「Secret を照らす」で確かめる。
- FishingConditionsApp の `deploy.yml` の deploy ジョブと、本番の Secret・ConfigMap の変更が止まっている。
  Go 側の migration と同時にスキーマを変えない（fishing-api の README の手順の注意）。
- **Pi の作業の順番**（オーナーの決定、2026-12-12）: #16（Next を Flux に）→ #18（後片付け）→ #17（fishing-api）。
  #16 の段1は、Prisma の `db-migrate`（`fishing-app-db-migrate`）を流す。fishing-api の goose の migrate は #17 の作業で、#16 のあと。
  fishing-api の goose が本番で成功したら、この段1から Prisma の db-migrate を外す（`clusters/pi/README.md` の「(c) を終えて deploy を再開する」の2と同じ）。
  それまでは Go の migrate と両方からスキーマを変えない。

### 1. 取り込みを待って、Kustomization を作る（Pi）

```bash
git switch main && git pull
want=$(git rev-parse HEAD)
for i in $(seq 30); do   # 最大で約5分
  rev=$(kubectl -n flux-system get gitrepository fishing-infra -o jsonpath='{.status.artifact.revision}')
  git fetch -q origin main
  git merge-base --is-ancestor "$want" "${rev##*:}" 2>/dev/null && break
  sleep 10
done
git merge-base --is-ancestor "$want" "${rev##*:}" && echo 取り込み済み || echo 未取り込み
# 「未取り込み」なら進めず、kubectl -n flux-system describe gitrepository fishing-infra を見る

kubectl apply -f clusters/pi/fishing-app-flux.yaml
kubectl -n flux-system get kustomizations.kustomize.toolkit.fluxcd.io   # 4件。すべて SUSPENDED True
```

`fishing-app-secret` は今のクラスタにある（Role は更新だけで、作成はしない）。空の Secret を作り直さない。

### 2. 差分を確かめる（Pi）

```bash
flux diff kustomization fishing-app-secrets --path apps/fishing-app/secrets
flux diff kustomization fishing-app-pre-rollout --path apps/fishing-app/pre-rollout
flux diff kustomization fishing-app --path apps/fishing-app/app
flux diff kustomization fishing-app-smoke --path apps/fishing-app/smoke
```

- 見込む差分: Job は新規（`fishing-app-db-migrate`、`fishing-app-smoke`）、Deployment は Pod テンプレートの注釈とイメージの digest、
  ConfigMap は同じ内容なら同じハッシュ付きの名前（`fishing-app-config-<ハッシュ>`）。
- 現行の `k8s/` との差: 段1の Job の `tmp` の `emptyDir` に `sizeLimit: 64Mi` を付けた（`app/deployment.yaml` と同じ方針）。
  db-check と db-migrate は1つの Job にまとめた。
- 消える差分: 移行の前の `deploy.yml` が `kustomize edit add annotation` で全リソースと Pod テンプレートに付けた
  `secret-checksum` の注釈と、`app.kubernetes.io/managed-by: kustomize` のラベル。Flux が引き継ぐと外れる。
  Pod テンプレートの注釈が変わるので、初回は rollout が起きる（`fishing-infra/secret-lastmodified` が代わりを務める）。
- `flux diff` は SOPS の値を伏せて比べる。**復号となりすましの権限が通ることの確認にはならない**（suspend を外したときに分かる）。

### 3. Secret を照らす（キー名と sha256 だけを出す）

Mac（`docs/fishing-api-secrets.md` の手順 0 の関数を読み込んだ `bash` で。`$APP` は `apps/fishing-app/secrets/secret.enc.yaml`）:

```bash
json=$(sops -d --output-type json "$APP") && [ -n "$json" ] || { echo "NG: $APP を復号できない" >&2; false; }
for k in $(printf '%s' "$json" | jq -r '((.data // {}) + (.stringData // {})) | keys[]'); do
  printf '%s %s\n' "$k" "$(get "$APP" "$k" | shasum -a 256 | cut -c1-64)"
done | sort
unset json
```

Pi:

```bash
kubectl -n fishing get secret fishing-app-secret -o json | jq -r '.data | to_entries[] | "\(.key) \(.value)"' |
while read -r k v; do printf '%s %s\n' "$k" "$(printf '%s' "$v" | base64 -d | sha256sum | cut -c1-64)"; done | sort
```

2つの出力（キー名と sha256 だけ）を画面で見比べる。同じであること。違いが `INTERNAL_TOKEN_SECRET`（クラスタに無い）だけなら、
意図した差（これが入るのは suspend を外したとき）。それ以外の違いがあれば進まない。ファイルは作らない
（`EMAIL_FROM` のように推測しやすい値は、sha256 から当てられるため）。

### 4. 段0から順に suspend を外す（Pi）

suspend を外す直前に、次を確かめる。

- 3つの `kustomization.yaml` のタグが、アプリのコードが今の本番と同じ署名付きのもの（#12 の 7 の手順 3）であること。
  今の本番のイメージの digest と、`kustomization.yaml` の digest のコミットの対応を、
  `kubectl -n fishing get deploy fishing-app -o jsonpath='{.spec.template.spec.containers[0].image}'` で見て、
  FishingConditionsApp の `deploy.yml` の実行とコミットを GitHub の画面で見比べる。
- クラスタの Secret が、リポジトリの Secret と同じであること（上の「Secret を照らす」）。

**前の段の確認が通ってから次に進む。** `flux resume kustomization` は、suspend を外して新しい reconcile が
Ready になるまで待つ（古い Ready では抜けない）。失敗したら `--timeout` で止まる。別の端末で
`kubectl -n flux-system get kustomization <名前> -w` を見る。

```bash
# 段0（Secret。値が入れ替わる）
flux resume kustomization fishing-app-secrets --timeout=3m
# 段1（本番の DB に db-check と migrate が流れる）
flux resume kustomization fishing-app-pre-rollout --timeout=17m
kubectl -n fishing logs job/fishing-app-db-migrate -c db-check
kubectl -n fishing logs job/fishing-app-db-migrate -c db-migrate
# 段2（rollout が起きる）
flux resume kustomization fishing-app --timeout=6m
kubectl -n fishing rollout status deploy/fishing-app
# 段3（スモークテスト）
flux resume kustomization fishing-app-smoke --timeout=7m
kubectl -n fishing logs job/fishing-app-smoke
# 項目ごとに最大4回、3秒あけてやり直す。1回ごとに `NG: 項目名 (n/4) HTTP 503` のように理由を出す（本文は出さない）
kubectl -n flux-system get events --field-selector type=Warning
flux get kustomizations   # 4件とも READY True、SUSPENDED False
```

段1の Job は、`kubectl -n fishing get pods -l job-name=fishing-app-db-migrate` で、どのコンテナで止まったかを見る。
`backoffLimit: 0` で失敗した Job は、同じ定義のままなら作り直されない。同じタグで流し直すときは、ログを読んでから
`kubectl -n fishing delete job fishing-app-db-migrate`（Flux が作り直す）。

### 5. 古い ConfigMap を消す（Pi。確かめたあと）

移行の前に CI が作った `fishing-app-config-*` は Flux の管理に入らず、新しい ConfigMap も `prune: disabled` なので、
自動では消えない。**消してよいのは、fishing-app のどの ReplicaSet の Pod テンプレートからも参照されていないものだけ**
（`revisionHistoryLimit` の分の ReplicaSet が参照するものは残す。`rollout undo` の戻り先になる）。

```bash
comm -13 \
  <(kubectl -n fishing get rs -l app.kubernetes.io/name=fishing-app -o json |
      jq -r '.items[].spec.template.spec.containers[].envFrom[]?.configMapRef.name // empty' | sort -u) \
  <(kubectl -n fishing get cm -o name | sed 's|configmap/||' | grep '^fishing-app-config-' | sort)
# 上が消してよい候補。名前を目で確かめてから 1 つずつ消す
# kubectl -n fishing delete configmap <名前>
```

Role に ConfigMap の `delete` は無いので、Flux は消さない。オーナーの権限で消す。

### 失敗したときと戻し方

- 理由: `kubectl -n flux-system describe kustomization <名前>`。コンテナが起動する前の失敗（イメージの取得、PSA、ResourceQuota など）はログに出ない。
- **止める: 後ろの段から suspend する。**

  ```bash
  for k in fishing-app-smoke fishing-app fishing-app-pre-rollout fishing-app-secrets; do
    flux suspend kustomization "$k"
  done
  ```

  そのうえで、FishingConditionsApp の `deploy.yml` の deploy ジョブを戻す。このため、資格情報と FishingConditionsApp の `k8s/` は、
  タグを上げる PR が1回通るまで消さない（#16 の手順）。
- **`kubectl delete kustomization` と `flux delete kustomization` は使わない。** `prune: true` の段（1〜3）は、適用したもの
  （本番の Deployment など）も消えるおそれがある（`deletionPolicy: Orphan` を付けたが、動きは未確認）。
- 4件とも一度も外していなければ、`kubectl delete -f clusters/pi/fishing-app-flux.yaml` で適用の前に戻る。
- **段0を外したあとは、`fishing-app-secret` が既に書き換わっている。** 段0は `prune: false` なので、suspend や revert では元に戻らない
  （旧い値は、FishingConditionsApp の `k8s/secret.enc.yaml` と、Secret を直した PR の revert で書き戻す）。
- 段2を外して rollout が起きたあとは、**先に**後ろの段から suspend する（Flux の reconcile が undo を打ち消すため）。そのあとで、
  Deployment を前の ReplicaSet に戻す。`kubectl -n fishing rollout undo deploy/fishing-app`
  （戻り先の ConfigMap を消していないことを、「古い ConfigMap を消す」の条件で守っている）。
- 段2の Kustomization を誤って削除すると、Role に delete が無いので削除が終わらない（Deployment などは動いたまま）。
  finalizer を外して、定義を適用し直す。4件とも `suspend: true` に戻るので、段0から外し直す。

  ```bash
  kubectl -n flux-system patch kustomization fishing-app --type merge -p '{"metadata":{"finalizers":null}}'
  kubectl apply -f clusters/pi/fishing-app-flux.yaml
  ```

- マニフェストと Secret を戻すのは git の revert。**DB のスキーマは戻らない**（migration は1つ前のアプリでも動く形にする）。
- Secret だけを直した PR は、注釈が変わるので Pod が入れ替わり、db-check が流れ直す。段0は段1より先に、固定名の Secret を書き換える。
  段1が失敗しても Secret は新しい値のままで、旧い Pod が再起動すると新しい値を読む。失敗したら、すぐに PR を revert する。

## 未確認の動き

段1〜3 には `deletionPolicy: Orphan` を付けてある（Flux v2.10.1 の CRD で、この値が定義されていることは確かめた）。
誤って Kustomization を削除しても、適用したものが消えず、finalizer が固着しない見込み。**実際の動きは未確認**なので、
上の finalizer を外す手順は残してある。段0は `prune: false` で、既定の `MirrorPrune` が Orphan と同じ動きになるので付けない。
