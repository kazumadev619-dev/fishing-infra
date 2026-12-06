# clusters/pi（Pi の Flux）

Pi の k3s に入れる Flux の定義。設計は fishing-infra#12、段0 の作業は #14。
**Flux はこのディレクトリを適用しない。** オーナーが Pi で手で適用する（`bootstrap.sh` と同じ扱い）。

| 場所 | 中身 |
|---|---|
| `flux-system/` | source-controller と kustomize-controller（v2.10.1）と、起動引数のパッチ |
| `gitrepository.yaml` | GitRepository `fishing-infra`（main、資格情報なし） |
| `fishing-app.yaml`、`fishing-api.yaml` | アプリごとの ServiceAccount（`flux-system`）と Role（`fishing`） |
| `test/` | 復号となりすましを確かめる一時的な定義 |
| `fishing-api-flux.yaml` | fishing-api の段 1〜3 の Flux の Kustomization（`kustomization.yaml` には入れない。[適用の手順](#fishing-api-の段-13-を適用する)） |

## 決めた名前（アプリの定義はこれに合わせる）

| もの | 名前 |
|---|---|
| アプリの定義の置き場 | `apps/<アプリ名>/`。段に分けるときはその下にディレクトリを切る |
| Secret のファイル名 | `secret` を含み `.enc.yaml` で終わる（例: `secret.enc.yaml`、`migrate-secret.enc.yaml`） |
| GitRepository | `flux-system/fishing-infra` |
| ServiceAccount | `flux-system/fishing-app`、`flux-system/fishing-api` |
| 復号の鍵の Secret | `flux-system/sops-age`（キー名 `age.agekey`） |

Role が読み書きできる Secret は `fishing-app-secret`、`fishing-api-secret`、`fishing-api-migrate-secret` だけで、
作成と削除はできない。**初回の Secret はオーナーが作る。**
`fishing-api` が更新できる NetworkPolicy は `fishing-api-ingress` だけ（名前を変えるなら Role も直す）。
NetworkPolicy の作成は名前で絞れない。

## 手順（すべてオーナーの承認のあと、オーナーが実行する）

Pi の上の、`fishing-infra` の clone で実行する。順番どおりに進める。

### 1. k3s の secrets-encryption

再起動の間は API が止まる（動いている Pod は止まらない）。トンネル経由の k8s API も止まるので、
アプリの deploy をしない時間に行う。バックアップを含めて再起動は3回。手元の Docker では1回が約10秒だった。
Pi では測っていないので、数分を見込む。
[k3s の手順](https://docs.k3s.io/cli/secrets-encrypt)（既存のクラスタ向け。v1.34.6+k3s1 から）。

先に DB のバックアップを取る。**このバックアップには平文の Secret が入る**ので、root だけが読める場所に置く。

```bash
sudo systemctl stop k3s
sudo sh -c 'umask 077; tar czf /root/k3s-before-encryption.tgz -C /var/lib/rancher/k3s/server db token'
sudo systemctl start k3s
sudo test -f /etc/rancher/k3s/config.yaml && sudo cp -a /etc/rancher/k3s/config.yaml /etc/rancher/k3s/config.yaml.bak
```

有効にする。

```bash
sudo k3s secrets-encrypt status      # Disabled, no configuration file found
sudo k3s secrets-encrypt enable
echo 'secrets-encryption: true' | sudo tee -a /etc/rancher/k3s/config.yaml   # 既に config.yaml があれば中身を先に確かめる
sudo systemctl restart k3s
sudo k3s secrets-encrypt status      # Disabled、stage は start
sudo k3s secrets-encrypt rotate-keys # 再起動の直後は "runtime core not ready" で失敗するので、少し待って流し直す
sudo k3s secrets-encrypt status      # reencrypt_finished になるまで待つ
sudo systemctl restart k3s
sudo k3s secrets-encrypt status      # Enabled / reencrypt_finished / All hashes match
```

k3s が起動しないとき（原因は `sudo journalctl -u k3s -n 50`）。次の2つの戻し方は、手元でも試していない。

- `rotate-keys` の前: `config.yaml` を元に戻して（`.bak` が無ければ作ったファイルを消して）
  `sudo systemctl restart k3s`。
- `rotate-keys` のあと: Secret が暗号化されているので、設定の行を消すだけでは戻らない。
  `sudo systemctl stop k3s` → `/var/lib/rancher/k3s/server/db` を別の名前に移す →
  `sudo tar xzf /root/k3s-before-encryption.tgz -C /var/lib/rancher/k3s/server` →
  `config.yaml` を元に戻す → `sudo systemctl start k3s`。

起動している状態で無効に戻すときは、`sudo k3s secrets-encrypt disable` → `sudo systemctl restart k3s` →
`sudo k3s secrets-encrypt reencrypt --force --skip`。

有効にしたあとの注意:

- 暗号化の鍵は `/var/lib/rancher/k3s/server/cred/` にある。中身は表示しない。
- これ以降の DB のバックアップは、戻すときにこの鍵が要る。バックアップするなら `cred/` も一緒に取り、
  同じように root だけが読める場所に置く。
- 手元の検証では、直後の DB に古いリビジョンの平文が残っていた。作業の直後の DB のバックアップも
  平文を含むものとして扱う。問題が無いと分かったら `/root/k3s-before-encryption.tgz` を消す。

### 2. cloudflared を専用の namespace に移す

先に、#22 のブランチで Secret の namespace を書き換える。復号の鍵を持つオーナーが Mac で実行する
（平文は画面にもファイルにも出ない）。

```bash
git fetch && git switch 'feat/#14_cloudflared-namespace' && git pull
sops set manifests/cloudflared/secret.enc.yaml '["metadata"]["namespace"]' '"cloudflared"'
grep -n 'namespace:' manifests/cloudflared/secret.enc.yaml   # cloudflared
git commit -am '🔒️ cloudflared の Secret の namespace を変える #14' && git push
```

マージのあと、Pi で:

```bash
git switch main && git pull && ./bootstrap.sh
kubectl -n cloudflared get pods                      # Running
kubectl -n cloudflared logs deploy/cloudflared | grep -i 'registered tunnel connection'
```

この時点では `fishing` の古い cloudflared も、同じトンネルの2つ目のコネクタとして動いている。
そのため、公開 URL が返っても、どちらを通ったかは分からない。ここで戻すときは
`kubectl delete namespace cloudflared`（古いほうがそのまま受ける）。

続けて手順 3 の監視を適用する。そのあとで、古いほうを **消す前に 0 台にして**、新しいほうだけで届くことを確かめる。

```bash
# Pi
kubectl -n fishing scale deploy/cloudflared --replicas=0
kubectl -n fishing get pods | grep -c cloudflared     # 0 になるまで待つ
curl -fsS -o /dev/null -w '%{http_code}\n' https://fishing.kazuma-lab.com/healthz   # 200
```

トンネル経由の k8s API も確かめる（CI の deploy は #18 まではこの経路を使う）。Pi への LAN の SSH を
開いたまま、Mac で実行する。Access の service token は、自分の端末の環境変数で渡す。

```bash
cloudflared access tcp --hostname k8s.kazuma-lab.com --url 127.0.0.1:16443   # 端末1
curl -sk -o /dev/null -w '%{http_code}\n' https://127.0.0.1:16443/readyz     # 端末2。401 か 200 なら届いている
```

どちらかが失敗したら、Pi で古いほうを戻す。

```bash
kubectl -n fishing scale deploy/cloudflared --replicas=1
```

両方とも通ったら消す。

```bash
kubectl -n fishing delete deploy/cloudflared configmap/cloudflared-config secret/cloudflared-credentials
kubectl -n fishing get deploy,configmap,secret | grep -i cloudflared   # 何も出ない
curl -fsS -o /dev/null -w '%{http_code}\n' https://fishing.kazuma-lab.com/healthz
```

消したあとに戻すときは、移す前のコミットを checkout して `./bootstrap.sh` を流し、
`kubectl delete namespace cloudflared`。

### 3. 監視の適用

手順 2 で新しい cloudflared が動いてから、古いほうを 0 台にする前に適用する
（先に入れると `fishing-tunnel-down` が鳴る）。

取り込みの前に、Grafana の Explore（Loki）で
`{cluster="fishing-pi",job="integrations/kubernetes/eventhandler",level="Warning"}` を開き、
`level`、`reason`、`name` のラベルがあることを確かめる。違うと `fishing-flux-warning` は鳴らないので、式を直してから入れる。

1. Pi: `./scripts/install-monitoring.sh`。`kubectl -n monitoring get pods` がすべて Running。
2. Grafana: `manifests/monitoring/alerts/README.md` の「取り込み方」の 4 でルールを入れ直す。
   12 ルールで health が ok。
3. Grafana: `fishing-trends-infra.json` を同じ uid で上書きインポートする。
4. Explore で `{namespace="cloudflared"}`（Loki）にログがあることを確かめる。

戻し方: 1 つ前のコミットで同じ手順を流す。`fishing-flux-warning` は画面で消す
（ルールグループの `PUT` なら、古い定義を入れると消える）。

### 4. Flux を入れる

```bash
kubectl apply --server-side -k clusters/pi/flux-system
kubectl -n flux-system rollout status deploy/source-controller --timeout=300s
kubectl -n flux-system rollout status deploy/kustomize-controller --timeout=300s
kubectl apply -k clusters/pi
kubectl -n flux-system wait gitrepository/fishing-infra --for=condition=Ready --timeout=180s  # GitHub に届く
```

戻し方: Kustomization がまだ無いこの時点なら
`kubectl delete -k clusters/pi` → `kubectl delete -k clusters/pi/flux-system`。
アプリの Kustomization を作ったあとは削除せず、止める（#12 の 7）。`flux suspend kustomization <名前>` か、
Pi に `flux` が無ければ次を使う。

```bash
kubectl patch kustomization <名前> -n flux-system --type merge -p '{"spec":{"suspend":true}}'
```

### 5. クラスタの age 鍵

秘密鍵の作成と保管はオーナー。**Claude Code の `!` からは実行しない。** Pi の自分の端末で:

```bash
command -v age-keygen           # 無ければ入れる
umask 077
age-keygen -o /dev/shm/flux.agekey    # 表示される公開鍵（Public key:）を控える
kubectl -n flux-system create secret generic sops-age --from-file=age.agekey=/dev/shm/flux.agekey
# ここで秘密鍵を手元のパスワードマネージャとオフラインに保管する
rm /dev/shm/flux.agekey
kubectl -n flux-system get secret sops-age   # DATA 1
```

戻し方: `kubectl -n flux-system delete secret sops-age`（まだ何も暗号化していなければ、作り直すだけでよい）。

次に PR で [`.sops.yaml`](../../.sops.yaml) の **先頭** にルールを足し、テスト用の Secret を置く。
recipients は開発者鍵、recovery 鍵、クラスタの公開鍵の3つ。CI 鍵は入れない。

```yaml
  - path_regex: ^apps/.*secret[^/]*\.enc\.yaml$
    encrypted_regex: ^(data|stringData)$
    age: >-
      <開発者の公開鍵>,
      <recovery の公開鍵>,
      <クラスタの公開鍵>
```

`apps/flux-test/kustomization.yaml`:

```yaml
apiVersion: kustomize.config.k8s.io/v1beta1
kind: Kustomization
resources:
  - secret.enc.yaml
```

`apps/flux-test/secret.enc.yaml` は次の中身（秘密ではない値）を書いてから
`sops encrypt -i apps/flux-test/secret.enc.yaml` で暗号化する（公開鍵だけで足りる）。

```yaml
apiVersion: v1
kind: Secret
metadata:
  name: flux-test
  namespace: fishing
type: Opaque
stringData:
  probe: ok
```

`sops-age` を読める範囲も確かめる。監視の ServiceAccount に `yes` があれば、扱いをオーナーが決める。

```bash
for sa in $(kubectl -n monitoring get serviceaccounts -o name | cut -d/ -f2); do
  echo "$sa: $(kubectl auth can-i get secrets -n flux-system --as=system:serviceaccount:monitoring:$sa)"
done
```

### 6. 復号となりすましを確かめる

上の PR を main に入れたあと、Pi で:

```bash
kubectl -n fishing create secret generic flux-test     # Role は create できないので先に作る
kubectl apply -k clusters/pi/test
kubectl -n flux-system wait kustomization/flux-test --for=condition=Ready --timeout=180s
kubectl -n fishing get secret flux-test -o jsonpath='{.data.probe}' | base64 -d   # ok
kubectl -n flux-system get events --field-selector type=Warning
```

`flux-test` が Ready になれば、次も確かめられたことになる。

- `flux-system` から kube-apiserver に届く（適用できている）
- k3s の上で Flux の NetworkPolicy があっても、source-controller と kustomize-controller の間の通信が通る

後片付け（戻し方も同じ）:

```bash
kubectl delete -k clusters/pi/test
kubectl -n fishing delete secret flux-test
```

`apps/flux-test/` は PR で消す。

## fishing-api の段 1〜3 を適用する

すべてオーナーの承認のあと、オーナーが実行する。上の手順 1〜6（段0）が終わっていることが前提。
段の中身と Secret のキーは `apps/fishing-api/README.md`。

| 順 | Kustomization | path | dependsOn | timeout | interval | prune |
|---|---|---|---|---|---|---|
| 1 | `fishing-api-secrets` | `apps/fishing-api/secrets` | なし | 2m | 30m | false |
| 2 | `fishing-api-db-migrate` | `apps/fishing-api/db-migrate` | `fishing-api-secrets` | 11m | 30m | true |
| 3 | `fishing-api` | `apps/fishing-api/app` | `fishing-api-db-migrate` | 5m | 15m | true |

### 適用の前にそろえるもの

- #23（`clusters/pi/`）、#10（`apps/fishing-api/`）、この定義の PR が、この順で main に入っている。
  #10 より先に #19（検証の CI。`scripts/ci` の `APPS` は `fishing-api` を含む）も main に入っている。
- Secret の PR が main に入っている。`.sops.yaml` の `apps/` 用のルール（手順 5）、暗号化ファイル2つ、
  `secrets/kustomization.yaml` の `resources`、Pod テンプレートの注釈。**入る前に段1を進めない。**
  `resources: []` のまま進めると、Secret が無いまま段2に進む。
- Fishing-api の `docs/goose-adopt-production.md` の手順 (a)(b) が済んでいる。
- `db-migrate/` と `app/` の `images` が、使うタグと digest になっている。

### 手順

Pi の上の `fishing-infra` の clone で実行する。

```bash
git switch main && git pull
kubectl -n flux-system wait gitrepository/fishing-infra --for=condition=Ready --timeout=180s
kubectl -n flux-system get gitrepository fishing-infra -o jsonpath='{.status.artifact.revision}{"\n"}'
git rev-parse HEAD                      # 上の sha1: の後ろと同じ（違えば1分ほど待つ）

# Role は Secret を create できないので、空の Secret を先に作る。値は段1の Flux が入れる
kubectl -n fishing create secret generic fishing-api-secret
kubectl -n fishing create secret generic fishing-api-migrate-secret

kubectl apply -f clusters/pi/fishing-api-flux.yaml
kubectl -n flux-system get kustomizations.kustomize.toolkit.fluxcd.io   # 3件。まだ何も適用されない
```

段1から順に suspend を外す。**前の段の確認が通ってから次に進む。**

`kubectl wait` は、段が失敗してもすぐには終わらず `--timeout` まで待つ。待つ間は別の端末で
`kubectl -n flux-system get kustomization <名前> -w` を実行して状態を見る。一度 Ready になった段を
外し直すときは、前の Ready が残っていると新しい適用の前に `wait` が通るので、同じコマンドで確かめる。

#### 段1（Secret）

```bash
kubectl -n flux-system patch kustomization fishing-api-secrets --type merge -p '{"spec":{"suspend":false}}'
kubectl -n flux-system wait kustomization/fishing-api-secrets --for=condition=Ready --timeout=3m
# キー名だけを出す（値は出さない）
for s in fishing-api-secret fishing-api-migrate-secret; do
  echo "$s:"; kubectl -n fishing get secret "$s" -o go-template='{{range $k,$v := .data}}  {{$k}}{{"\n"}}{{end}}'
done
```

キー名が `apps/fishing-api/README.md` の表と同じこと。続けて、同じ README の「適用したあとの確認」
（`sslmode` と `INTERNAL_TOKEN_SECRET`）を通す。

#### 段2（migration。本番の DB が変わる）

```bash
kubectl -n flux-system patch kustomization fishing-api-db-migrate --type merge -p '{"spec":{"suspend":false}}'
kubectl -n flux-system wait kustomization/fishing-api-db-migrate --for=condition=Ready --timeout=12m
kubectl -n fishing get job fishing-api-db-migrate      # COMPLETIONS 1/1
kubectl -n fishing logs job/fishing-api-db-migrate
```

#### 段3（本体）

```bash
kubectl -n flux-system patch kustomization fishing-api --type merge -p '{"spec":{"suspend":false}}'
kubectl -n flux-system wait kustomization/fishing-api --for=condition=Ready --timeout=6m
kubectl -n fishing rollout status deploy/fishing-api
kubectl -n fishing get pods -l app.kubernetes.io/name=fishing-api   # 1/1、RESTARTS が増えない
kubectl -n flux-system get events --field-selector type=Warning
```

最後に `apps/fishing-api/README.md` の「確認: probe と NetworkPolicy」を通す。

`fishing-api-flux.yaml` を適用し直すと3件とも `suspend: true` に戻る。適用し直したら、上の順で外し直す。

### 失敗したときと戻し方

- 失敗した理由: `kubectl -n flux-system describe kustomization <名前>`。段2は
  `kubectl -n fishing logs job/fishing-api-db-migrate`。
- 段2が一時的な原因（DB の停止など）で失敗し、同じタグで流し直すとき: ログを読んでから Job を消す。
  段2の suspend を外したままなら、Flux が Job を作り直して migration が流れる。

  ```bash
  kubectl -n fishing delete job fishing-api-db-migrate
  kubectl -n flux-system get kustomization fishing-api-db-migrate -w   # Ready になるまで見る
  ```

- 止める: 後ろの段から suspend する。

  ```bash
  for k in fishing-api fishing-api-db-migrate fishing-api-secrets; do
    kubectl -n flux-system patch kustomization "$k" --type merge -p '{"spec":{"suspend":true}}'
  done
  ```

- 3件とも一度も suspend を外していなければ、`kubectl delete -f clusters/pi/fishing-api-flux.yaml` と
  `kubectl -n fishing delete secret fishing-api-secret fishing-api-migrate-secret`（空の Secret）で、適用の前に戻る。
- 一度でも外したあとは、Kustomization を **削除しない**（適用したものが Flux の管理の外に残るか、
  削除が終わらなくなる）。
- マニフェストと Secret を戻すのは git の revert。**DB のスキーマは戻らない。**
- まだ誰も使っていない最初のデプロイで本体を取り下げるときは、止めたあとに
  `kubectl -n fishing scale deploy/fishing-api --replicas=0`。

## 手元で確かめたこと

Pi ではなく、Docker の k3s v1.34.6+k3s1 で確かめた（2026-12-06）。

- 手順 1 の流れで、既存の Secret が暗号化される
- 手順 4 の適用、GitHub からの main の取得、Role の権限（`kubectl auth can-i`）
- `fishing-api` の ServiceAccount で、自分の NetworkPolicy は作成と更新ができ、`redis-ingress` の更新は拒否される
- 使い捨ての鍵とテスト用の git サーバーで、復号となりすましの適用。`serviceAccountName` を外すと拒否される
- cloudflared の定義が PSA restricted と ResourceQuota を通る（認証情報はダミー）

Pi の上の資源、Pi の `age` と `sops` の版、実際のトンネルの接続は確かめていない。
