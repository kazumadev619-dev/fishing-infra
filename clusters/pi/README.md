# clusters/pi（Pi の Flux）

Pi の k3s に入れる Flux の定義。設計は fishing-infra#12、段0 の作業は #14。
**Flux はこのディレクトリを適用しない。** オーナーが Pi で手で適用する（`bootstrap.sh` と同じ扱い）。

| 場所 | 中身 |
|---|---|
| `flux-system/` | source-controller と kustomize-controller（v2.10.1）と、起動引数のパッチ |
| `gitrepository.yaml` | GitRepository `fishing-infra`（main、資格情報なし） |
| `fishing-app.yaml`、`fishing-api.yaml` | アプリごとの ServiceAccount（`flux-system`）と Role（`fishing`） |
| `test/` | 復号となりすましを確かめる一時的な定義 |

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

## 手順（すべてオーナーの承認のあと、オーナーが実行する）

Pi の上の、`fishing-infra` の clone で実行する。順番どおりに進める。

### 1. k3s の secrets-encryption

再起動の間は API が止まる（動いている Pod は止まらない）。
[k3s の手順](https://docs.k3s.io/cli/secrets-encrypt)（既存のクラスタ向け。v1.34.6+k3s1 から）。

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

- 戻し方: `sudo k3s secrets-encrypt disable` → `sudo systemctl restart k3s` →
  `sudo k3s secrets-encrypt reencrypt --force --skip`。
- `/var/lib/rancher/k3s/server/cred/` の中身は表示もコピーもしない。
- 手元の検証では、直後の DB に古いリビジョンの平文が残っていた。この作業より前の DB のバックアップは平文として扱う。

### 2. cloudflared を専用の namespace に移す

先に、PR の中で Secret の namespace を書き換える。復号の鍵を持つオーナーが Mac で実行する
（平文は画面にもファイルにも出ない）。

```bash
sops set manifests/cloudflared/secret.enc.yaml '["metadata"]["namespace"]' '"cloudflared"'
grep -n 'namespace:' manifests/cloudflared/secret.enc.yaml   # cloudflared
git commit -am '🔒️ cloudflared の Secret の namespace を変える #14' && git push
```

マージのあと、Pi で:

```bash
git pull && ./bootstrap.sh
kubectl -n cloudflared get pods                      # Running
kubectl -n cloudflared logs deploy/cloudflared | grep -i 'registered tunnel connection'
curl -fsS -o /dev/null -w '%{http_code}\n' https://fishing.kazuma-lab.com/healthz   # 200
```

- この時点では `fishing` の古い cloudflared も動いたまま（同じトンネルの2つ目のコネクタになる）。
- 戻し方（古いほうを消す前）: `kubectl delete namespace cloudflared`。`fishing` の cloudflared がそのまま受ける。
- 続けて手順 3 の監視を適用し、そのあとで古いほうを消す。

```bash
kubectl -n fishing delete deploy/cloudflared configmap/cloudflared-config secret/cloudflared-credentials
kubectl -n fishing get deploy,configmap,secret | grep -i cloudflared   # 何も出ない
curl -fsS -o /dev/null -w '%{http_code}\n' https://fishing.kazuma-lab.com/healthz
```

消したあとに戻すときは、移す前のコミットを checkout して `./bootstrap.sh` を流し、
`kubectl delete namespace cloudflared`。

### 3. 監視の適用

手順 2 で新しい cloudflared が動いてから適用する（先に入れると `fishing-tunnel-down` が鳴る）。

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
アプリの Kustomization を作ったあとは削除せず、`flux suspend` を使う（#12 の 7）。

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

### 6. 復号となりすましを確かめる

上の PR を main に入れたあと、Pi で:

```bash
kubectl -n fishing create secret generic flux-test     # Role は create できないので先に作る
kubectl apply -k clusters/pi/test
kubectl -n flux-system wait kustomization/flux-test --for=condition=Ready --timeout=180s
kubectl -n fishing get secret flux-test -o jsonpath='{.data.probe}' | base64 -d   # ok
kubectl -n flux-system get events --field-selector type=Warning
```

後片付け（戻し方も同じ）:

```bash
kubectl delete -k clusters/pi/test
kubectl -n fishing delete secret flux-test
```

`apps/flux-test/` は PR で消す。

## 手元で確かめたこと

Pi ではなく、Docker の k3s v1.34.6+k3s1 で確かめた（2026-12-06）。

- 手順 1 の流れで、既存の Secret が暗号化される
- 手順 4 の適用、GitHub からの main の取得、Role の権限（`kubectl auth can-i`）
- 使い捨ての鍵とテスト用の git サーバーで、復号となりすましの適用。`serviceAccountName` を外すと拒否される
- cloudflared の定義が PSA restricted と ResourceQuota を通る（認証情報はダミー）

Pi の上の資源、Pi の `age` と `sops` の版、実際のトンネルの接続は確かめていない。
