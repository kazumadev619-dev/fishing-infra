# clusters/pi（Pi の Flux）

Pi の k3s に入れる Flux の定義。設計は fishing-infra#12、段0 の作業は #14。
**Flux はこのディレクトリを適用しない。** オーナーが Pi で手で適用する（`bootstrap.sh` と同じ扱い）。

| 場所 | 中身 |
|---|---|
| `flux-system/` | source-controller と kustomize-controller（v2.10.1）と、起動引数のパッチ |
| `gitrepository.yaml` | GitRepository `fishing-infra`（main、資格情報なし） |
| `fishing-app.yaml`、`fishing-api.yaml` | アプリごとの ServiceAccount（`flux-system`）と Role（`fishing`） |
| `fishing-app-flux.yaml` | fishing-app（Next）の段 0〜3 の Flux の Kustomization（`kustomization.yaml` には入れない。[適用の手順](../../apps/fishing-app/README.md)） |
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
`fishing-api` が Flux で作成と更新ができる NetworkPolicy は `fishing-api-ingress` だけ（名前を変えるなら Role も直す）。
Flux は server-side apply（patch）で適用するので、別の名前は拒否される。`create` の権限は初回の作成に要る。
`create` は名前で絞れないので、Flux を通さない素の作成はこの絞り込みの対象外になる。

## 手順（すべてオーナーの承認のあと、オーナーが実行する）

上から順に進める。各手順の「Pi」「Mac」は実行する場所で、どちらも `fishing-infra` の clone で実行する。
**マージしたあとは、使う側の clone で `git switch main && git pull` をしてから次に進む。**

| 順 | すること | 場所 |
|---|---|---|
| 0 | #23 をマージする（何も自動では適用されない） | GitHub |
| 1 | secrets-encryption | Pi |
| 2a | #22 の Secret を書き換えてマージし、新しい cloudflared を起動する | Mac → Pi |
| 3 | #21 をマージし、監視を適用する | Pi と Mac（Grafana） |
| 2b | 古い cloudflared を 0 台にして確かめ、消す | Pi と Mac |
| 4 | Flux を入れる | Pi |
| 5 | #27 をマージし、監視の権限を絞る（Pi）。そのあと age 鍵を作り、ルールとテスト用の Secret の PR をマージする | Pi → Mac |
| 6 | 復号となりすましを確かめ、後片付けする | Pi → Mac |

### 1. k3s の secrets-encryption（Pi）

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
sudo k3s secrets-encrypt status      # Disabled、stage は start（直後は "runtime core not ready" や Internal error で失敗する。数秒待って流し直す）
sudo k3s secrets-encrypt rotate-keys # 再起動の直後は "runtime core not ready" で失敗するので、数秒待って流し直す
sudo k3s secrets-encrypt status      # reencrypt_finished になるまで待つ
sudo systemctl restart k3s
sudo k3s secrets-encrypt status      # Enabled / reencrypt_finished / All hashes match
```

完了の確認（Secret を読むアプリが動いていること）:

```bash
kubectl get nodes                                                                    # Ready
kubectl -n fishing get pods                                                          # Running
curl -fsS -o /dev/null -w '%{http_code}\n' https://fishing.kazuma-lab.com/healthz   # 200
```

k3s が起動しないとき（原因は `sudo journalctl -u k3s -n 50`）:

- `rotate-keys` の前: `config.yaml` を元に戻して（`.bak` が無ければ作ったファイルを消して）
  `sudo systemctl restart k3s`。この戻し方は手元でも試していない。
- `rotate-keys` のあと: Secret が暗号化されているので、設定の行を消すだけでは戻らない。
  バックアップの DB に戻し、暗号化の設定ファイルを退避する。

  ```bash
  sudo systemctl stop k3s
  sudo sh -c 'cd /var/lib/rancher/k3s/server &&
    mv db db.after && tar xzf /root/k3s-before-encryption.tgz &&
    mv cred/encryption-config.json cred/encryption-config.json.after &&
    mv cred/encryption-state.json cred/encryption-state.json.after'
  # config.yaml を元に戻す（.bak が無ければ作ったファイルを消す）
  sudo systemctl start k3s
  sudo k3s secrets-encrypt status   # Disabled, no configuration file found
  ```

  バックアップのあとにクラスタへ加えた変更は消える。

起動している状態で無効に戻すとき:

```bash
sudo k3s secrets-encrypt disable
sudo systemctl restart k3s
sudo k3s secrets-encrypt status   # 再起動の直後は失敗することがある。数秒待って流し直す
date -u +%T                       # 次の reencrypt を流す時刻を控える
sudo k3s secrets-encrypt reencrypt --force --skip   # "reencryption started"。再暗号化は非同期
kubectl get events -A --field-selector involvedObject.kind=Node --sort-by=.lastTimestamp
# 控えた時刻より後に、SecretsUpdateComplete か SecretsUpdateError が出るまで待つ（LAST SEEN で見分ける）
# 5分たっても Complete も Error も出なければ、待つのをやめる。先へ進まず、sudo journalctl -u k3s で原因を見る
# Error が出たときも同じ。直らなければ上の戻し方へ
# config.yaml から secrets-encryption: true の行を消す
sudo systemctl restart k3s
sudo k3s secrets-encrypt status   # Disabled, no configuration file found
```

`status` の stage は、`disable` の前の `rotate-keys` で既に `reencrypt_finished` になっているので、
`reencrypt` を流した直後の `status` では完了を判断できない（手元でも、完了前から `reencrypt_finished` のままだった）。
上の Node の event（手元では Complete が Normal、`reencrypted 2 secrets` で出た。Error は再現できず未確認）か、
`sudo journalctl -u k3s` で、`reencrypt` のあとの完了を見る。失敗すると Error の event が出て、Complete は出ない。
ただし Secret の一覧取得に失敗したときは、Complete も Error も出ずに待ち続けることがある。
待つ時間の目安は5分とする。手元の k3s では数秒で終わる量だった（正確な秒数は控えていない）ので、数十倍の余裕を見ている。
5分を超えたら、journalctl で原因を見て、直らなければ上の戻し方へ進む。

どちらも、そのあとに上の「完了の確認」をする。

有効にしたあとの注意:

- 暗号化の鍵は `/var/lib/rancher/k3s/server/cred/` にある。中身は表示しない。
- これ以降の DB のバックアップは、戻すときにこの鍵が要る。バックアップするなら `cred/` も一緒に取り、
  同じように root だけが読める場所に置く。
- 手元の検証では、直後の DB に古いリビジョンの平文が残っていた。作業の直後の DB のバックアップも
  平文を含むものとして扱う。問題が無いと分かったら `/root/k3s-before-encryption.tgz` を消す。

### 2a. 新しい namespace で cloudflared を起動する

同じトンネルのコネクタを並べてから切り替えるので、サイトはほぼ止まらない見込み（実際のトンネルでは未確認）。
2b で古いほうを止めるときに、処理中のリクエストが切れることはある。

**Mac**: マージの前に、#22 のブランチで Secret の namespace を書き換える。復号の鍵を持つオーナーが実行する
（平文は画面にもファイルにも出ない）。

```bash
git fetch && git switch 'feat/#14_cloudflared-namespace' && git pull
sops set manifests/cloudflared/secret.enc.yaml '["metadata"]["namespace"]' '"cloudflared"'
grep -n 'namespace:' manifests/cloudflared/secret.enc.yaml   # cloudflared
git commit -am '🔒️ cloudflared の Secret の namespace を変える #14' && git push
```

#22 をマージしたあと、**Pi**:

```bash
git switch main && git pull && ./bootstrap.sh
kubectl -n cloudflared get pods                      # Running
kubectl -n cloudflared logs deploy/cloudflared | grep -i 'registered tunnel connection'
```

この時点では `fishing` の古い cloudflared も動いているので、公開 URL が返っても、どちらを通ったかは分からない。
戻すときは `kubectl delete namespace cloudflared`（古いほうがそのまま受ける）。
手順 3 を適用したあとに戻すなら、先に手順 3 の戻し方を実行する。
main の定義は revert の PR で戻す。戻さないと、次の `./bootstrap.sh` で namespace `cloudflared` が作り直される。

### 3. 監視の適用

2a で新しい cloudflared が動いてから、2b の前に適用する（先に入れると `fishing-tunnel-down` が鳴る）。

#21 をマージしたあと、**Pi と Mac の両方で** `git switch main && git pull`。

取り込みの前に、`fishing-flux-warning` が使う Loki のラベルを確かめる
（[アラートの README](../../manifests/monitoring/alerts/README.md) の「取り込み方」の 4）。

1. Pi: `./scripts/install-monitoring.sh`。`kubectl -n monitoring get pods` がすべて Running。
2. Mac: [アラートの README](../../manifests/monitoring/alerts/README.md) の「取り込み方」の 4 でルールを入れ直す。
   12 ルールで health が ok。
3. Grafana: `fishing-trends-infra.json` を同じ uid で上書きインポートする。
4. Explore で `{namespace="cloudflared"}`（Loki）にログがあることを確かめる。追加した対象は末尾から読むので、
   起動時のログは出ない。cloudflared が次にログを出すまでは空のことがある。

戻し方:

1. `git log --first-parent --oneline main` で #21 のマージコミットを調べる。
2. Pi と Mac で `git switch --detach <#21 のマージコミット>^1`。
3. Pi で `./scripts/install-monitoring.sh`、Mac でルールを入れ直し、ダッシュボードを上書きインポートする。
   `fishing-flux-warning` が残っていれば画面で消す。
4. `git switch main`。main の定義は revert の PR で戻す。

### 2b. 古い cloudflared を止めて、消す

**消す前に 0 台にして**、新しいほうだけで届くことを確かめる。

```bash
# Pi
kubectl -n fishing scale deploy/cloudflared --replicas=0
kubectl -n fishing get pods | grep -c cloudflared     # 0 になるまで待つ
curl -fsS -o /dev/null -w '%{http_code}\n' https://fishing.kazuma-lab.com/healthz   # 200
```

トンネル経由の k8s API も確かめる（#14 のときの確認。#18 で経路を消したので、以後は使わない）。Pi への LAN の SSH を
開いたまま、**Mac** で実行する。Access の service token は、環境変数 `TUNNEL_SERVICE_TOKEN_ID` と
`TUNNEL_SERVICE_TOKEN_SECRET` で渡す（`CF_ACCESS_*` は読まれない）。値は `read -rs` などで入れ、
コマンドの履歴に残さない。

```bash
cloudflared access tcp --hostname <k8s-api のホスト名> --url 127.0.0.1:16443   # 端末1
curl -sk -o /dev/null -w '%{http_code}\n' https://127.0.0.1:16443/readyz     # 端末2。401 か 200 なら届いている
```

Grafana で、0 台にしてから5分ほどたっても `fishing-tunnel-down` が Normal のままであることも確かめる。

どれかが失敗したら、Pi で古いほうを戻す。

```bash
kubectl -n fishing scale deploy/cloudflared --replicas=1
```

すべて通ったら、Pi で消す。

```bash
kubectl -n fishing delete deploy/cloudflared configmap/cloudflared-config secret/cloudflared-credentials
kubectl -n fishing get deploy,configmap,secret | grep -i cloudflared   # 何も出ない
curl -fsS -o /dev/null -w '%{http_code}\n' https://fishing.kazuma-lab.com/healthz
```

消したあとに戻すときは、次の順にする。

1. Pi: `git log --first-parent --oneline main` で #22 のマージコミットを調べ、
   `git switch --detach <#22 のマージコミット>^1 && ./bootstrap.sh`（`fishing` に cloudflared が戻る）。
2. `kubectl -n fishing logs deploy/cloudflared | grep -i 'registered tunnel connection'`。
3. 手順 3 の戻し方を実行する（先に namespace を消すと `fishing-tunnel-down` が鳴り続ける）。
4. `kubectl delete namespace cloudflared`、`git switch main`。main の定義は revert の PR で戻す。

### 4. Flux を入れる（Pi）

```bash
kubectl apply --server-side -k clusters/pi/flux-system
kubectl -n flux-system rollout status deploy/source-controller --timeout=300s
kubectl -n flux-system rollout status deploy/kustomize-controller --timeout=300s
kubectl apply -k clusters/pi
kubectl -n flux-system wait gitrepository/fishing-infra --for=condition=Ready --timeout=180s  # GitHub に届く
kubectl -n flux-system get deploy kustomize-controller -o jsonpath='{.spec.template.spec.containers[0].args}'   # 3つの起動引数がある
kubectl top pod -n flux-system && kubectl top node                                           # 資源に余裕がある
```

戻し方: Kustomization がまだ無いこの時点なら
`kubectl delete -k clusters/pi` → `kubectl delete -k clusters/pi/flux-system`。
アプリの Kustomization を作ったあとは削除せず、止める（#12 の 7）。`flux suspend kustomization <名前>` か、
Pi に `flux` が無ければ次を使う。

```bash
kubectl patch kustomization <名前> -n flux-system --type merge -p '{"spec":{"suspend":true}}'
```

### 5. クラスタの age 鍵

#### 監視の権限を絞る（#27。次の確認の前に済ませる）

監視（k8s-monitoring 4.5.3）の operator と Alloy は、これまで API 経由で `flux-system` の Secret を読めた。
[`k8s-monitoring-values.yaml`](../../manifests/monitoring/k8s-monitoring-values.yaml) で、operator を `monitoring` の中だけの Role にし、
Alloy の権限からクラスタ全体の Secret と ConfigMap の読み取りを外した（`monitoring` の中だけ読める）。

**この変更が絞るのは、API 経由の Secret の読み取りだけである。** `monitoring` に残る権限（クラスタ全体には効かない）:

- operator（Role `k8s-monitoring-alloy-operator`）: Secret の読み書き、Deployment・DaemonSet・StatefulSet の作成と更新、Role・RoleBinding の bind と escalate
- `monitoring` は PSA privileged で、operator はそこにワークロードを作れる。Pi は1台なので、ノードを通じて境界を越えうる点は残る

operator を外す構成に移れば、operator 経由でそうしたワークロードを作られる経路は塞げる。ただし node-exporter や Alloy 自体も、
ホストの資源に触れる権限で同じノードに残る。この構成のまま運用するか、operator を外す構成に移るかは、オーナーが決める。

**適用は Pi でオーナーが行う。** helm の更新で operator と Alloy が作り直され、メトリクス・ログ・イベントの収集が
数分止まることがある。アプリをデプロイしていない時間に行う。

収集が止まると、データが無いときに鳴るアラート（`fishing-tunnel-down`、`fishing-redis-down`）が誤って鳴りうる。3分以上の欠測では、`fishing-pi-no-data`（critical）も鳴りうる。
適用中に Slack に出ても慌てない。作業のあと、収集が戻れば解消する。気になるなら、先に Grafana で silence をかける。

#27 をマージしたあと、**Pi** で `git switch main && git pull`。

1. `./scripts/install-monitoring.sh`。失敗したら 2 に進まず、下の戻し方へ。
2. 新しい権限が4つとも在ることを確かめる。1つでも無ければ 3 に進まない（古い権限を消すと、Alloy が権限を失う）。

   ```bash
   kubectl get clusterrole/k8s-monitoring-alloy-scoped clusterrolebinding/k8s-monitoring-alloy-scoped
   kubectl -n monitoring get role/k8s-monitoring-alloy-secrets rolebinding/k8s-monitoring-alloy-secrets
   ```

3. 古い Alloy の権限を消す。operator は新しい構成ではクラスタの権限を消せないので、手で消す
   （消す前は、古い権限が残っていて絞れていない）。既に無ければ、そのまま進んでよい。

   ```bash
   kubectl delete clusterrolebinding k8s-monitoring-alloy --ignore-not-found
   kubectl delete clusterrole k8s-monitoring-alloy --ignore-not-found
   ```

4. `kubectl -n monitoring get pods` がすべて Running。古い権限が無いことを一括で確かめる。
   出る名前は `k8s-monitoring-alloy-scoped` と `k8s-monitoring-kube-state-metrics` だけ。

   ```bash
   kubectl get clusterrole,clusterrolebinding | grep k8s-monitoring
   ```

5. Pod が Running でも、権限が足りずに止まっていることがある。次を確かめる。
   - 更新の途中は、新しい operator のログの先頭に `forbidden` が残りうる（古い権限を消せずに出る）。
     3 のあと5分待ってから、その5分の分だけを見る: `kubectl -n monitoring logs deploy/k8s-monitoring-alloy-operator --since=5m` と
     `kubectl -n monitoring logs ds/k8s-monitoring-alloy -c alloy --since=5m` に `forbidden` が無い。
   - `kubectl -n monitoring get alloy k8s-monitoring-alloy -o jsonpath='{.status}'` が失敗を示していない。
   - この下の `can-i` の確認を流し、`monitoring` の ServiceAccount が出ない。
6. Grafana で、収集が従来どおり届いていること（数分待つ）。手元の k3s では、トークンがダミーで送信は確かめられず、node-exporter も動かせなかった。
   - メトリクス: node-exporter（`node_*`）、kube-state-metrics（`kube_*`）、kubelet・cAdvisor（`container_*`）
   - 注釈で拾う redis_exporter（`redis_up`）
   - アプリの OTLP のトレースと、`traces_span_metrics_*`（5xx のアラートが使う）、`fishing_upstream_request_duration_seconds_count`
   - ログ: `fishing` に加えて、`cloudflared` と `flux-system`
   - イベント、アラート（[アラートの README](../../manifests/monitoring/alerts/README.md)）。誤報が収まっていること

戻し方: PR を revert して main を取り直し、`./scripts/install-monitoring.sh`。operator が ClusterRole を持つ構成に戻る。
`k8s-monitoring-alloy-scoped` が残れば `kubectl delete clusterrolebinding,clusterrole k8s-monitoring-alloy-scoped`。
`monitoring` の Role と RoleBinding も残れば `kubectl -n monitoring delete rolebinding,role k8s-monitoring-alloy-secrets`
（`kubectl -n monitoring get rolebinding,role k8s-monitoring-alloy-secrets` で残りを確かめる）。

#### 読める ServiceAccount の確認

**Pi**: 鍵を作る前に、`sops-age` を置く `flux-system` の Secret を誰が読めるかを確かめる。
`list` と `watch` でも中身まで読めるので、3つとも調べる。対象はすべての namespace の ServiceAccount で、
`no` 以外の答えだけが出る。

```bash
kubectl get serviceaccounts -A -o jsonpath='{range .items[*]}{.metadata.namespace}:{.metadata.name}{"\n"}{end}' |
while read -r sa; do
  for verb in get list watch; do
    r=$(kubectl auth can-i $verb secrets -n flux-system --as=system:serviceaccount:$sa </dev/null)
    [ "$r" = no ] || echo "$sa $verb: $r"
  done
done
```

出てよいのは次のものだけ。ほかの行（`fishing` の ServiceAccount など）やエラーが出たら進めない。

- Flux: `flux-system` の `source-controller`、`kustomize-controller`
- k3s の既定の部品（`kube-system`）: `traefik`、`helm-traefik`、`helm-traefik-crd`、`generic-garbage-collector`、
  `namespace-controller`、`resourcequota-controller`（k3s v1.34.6 を手元で起動して確認。Pi では未確認）
- 監視（`monitoring`）は出ない。出たら、上の「監視の権限を絞る」を済ませていない。出なくても、`monitoring` に残る権限がある（上の節）。

#### 鍵の作成

秘密鍵の作成と保管はオーナー。**Claude Code の `!` からは実行しない。** **Pi** の自分の端末で:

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

次に **Mac** で、PR で [`.sops.yaml`](../../.sops.yaml) の **先頭** にルールを足し、テスト用の Secret を置く。
recipients は開発者鍵、recovery 鍵、クラスタの公開鍵の3つ。CI 鍵は入れない。
今の [`.sops.yaml`](../../.sops.yaml) の3つの公開鍵は、上から開発者、CI、recovery の順
（FishingConditionsApp の `.sops.yaml` のコメントによる）。開発者（`age1wwpn…`）と
recovery（`age1uugu…`）を使い、CI（`age19243…`）は入れない。順番はオーナーの記録でも確かめる。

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

暗号化したあと、取り違えていないことを公開情報だけで照合する（秘密鍵のファイルは開かない）。

```bash
grep -c 'recipient: age1' apps/flux-test/secret.enc.yaml                 # 3
grep -c 'age19243y8pewm9rq8ldjffptyvkfex2ytem2wncdhzj4gl8q0awyqqq0l56wk' apps/flux-test/secret.enc.yaml   # 0（CI 鍵が入っていない）
grep -c '<Pi の手順で控えたクラスタの公開鍵>' apps/flux-test/secret.enc.yaml   # 1
```

### 6. 復号となりすましを確かめる

上の PR を main に入れたあと、**Pi** で。先に Flux が新しいコミットを取り込むのを待つ
（待たずに適用すると、`apps/flux-test` が無いという Warning が出て `fishing-flux-warning` が鳴る）。

```bash
git switch main && git pull
want=$(git rev-parse HEAD)
for i in $(seq 30); do   # 最大で約5分
  rev=$(kubectl -n flux-system get gitrepository fishing-infra -o jsonpath='{.status.artifact.revision}')
  git fetch -q origin main   # 待つ間に main が進んでも判定できるようにする
  git merge-base --is-ancestor "$want" "${rev##*:}" 2>/dev/null && break
  sleep 10
done
git merge-base --is-ancestor "$want" "${rev##*:}" && echo 取り込み済み || echo 未取り込み
# 「未取り込み」なら進めず、kubectl -n flux-system describe gitrepository fishing-infra を見る
kubectl -n fishing create secret generic flux-test     # Role は create できないので先に作る
kubectl apply -k clusters/pi/test
kubectl -n flux-system wait kustomization/flux-test --for=condition=Ready --timeout=180s
kubectl -n fishing get secret flux-test -o jsonpath='{.data.probe}' | base64 -d   # ok
kubectl -n flux-system get events --field-selector type=Warning
```

`flux-test` が Ready になれば、次も確かめられたことになる。

- `flux-system` から kube-apiserver に届く（適用できている）
- k3s の上で Flux の NetworkPolicy があっても、source-controller と kustomize-controller の間の通信が通る

後片付け（戻し方も同じ）。**この順にする。** 先に `apps/flux-test/` を消すと Warning が出る。

1. Pi:

   ```bash
   kubectl delete -k clusters/pi/test
   kubectl -n fishing delete secret flux-test
   ```

2. Mac: `apps/flux-test/` を PR で消す。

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
- FishingConditionsApp の deploy を止めている。deploy は Prisma の `db-migrate` Job を流すので、
  Go の `db-migrate` と両方からスキーマを変えないようにする。**(a) の前から (c) が終わるまで止めておく**
  （[(c) を終えて deploy を再開する](#c-を終えて-deploy-を再開する)）。Next を Flux でデプロイしている場合も、
  Prisma の Job が流れないようにする。
- Fishing-api の
  [`docs/goose-adopt-production.md`](https://github.com/kazumadev619-dev/Fishing-api/blob/main/docs/goose-adopt-production.md)
  の手順 (a)(b) が済んでいる。途中でやめるときや失敗したときは、同じ手順書の「後片付け」に従う。
- `fishing-api-secret` の暗号化ファイルに `GOOGLE_MAPS_API_KEY` がある。無ければ、`docs/fishing-api-secrets.md` の
  「`GOOGLE_MAPS_API_KEY` を足すとき」で足す。足した PR が main に入るまで、Fishing-api#108 を含むイメージに上げる PR をマージしない。
- `db-migrate/` と `app/` の `images` が、使うタグと digest になっている。

### 手順

Pi の上の `fishing-infra` の clone で実行する。

```bash
git switch main && git pull
want=$(git rev-parse HEAD)
for i in $(seq 30); do   # 最大で約5分。手順 6 と同じ待ち方
  rev=$(kubectl -n flux-system get gitrepository fishing-infra -o jsonpath='{.status.artifact.revision}')
  git fetch -q origin main
  git merge-base --is-ancestor "$want" "${rev##*:}" 2>/dev/null && break
  sleep 10
done
git merge-base --is-ancestor "$want" "${rev##*:}" && echo 取り込み済み || echo 未取り込み
# 「未取り込み」なら進めず、kubectl -n flux-system describe gitrepository fishing-infra を見る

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
（`sslmode` と `INTERNAL_TOKEN_SECRET`）を流す。

- `sslmode` は2件とも `OK` であること。
- `INTERNAL_TOKEN_SECRET` は、#16（`apps/fishing-app/` への切り替え）の前は `fishing-api-secret` の行が
  `length>=32:OK` なら段2に進む。`fishing-app-secret` にはまだこのキーが無いので、その行は `NG` になる。
- 2つの Secret の sha256 が一致することは、#16 を適用するときに確かめる（Next が Go への中継を使い始める前）。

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

#### (c) を終えて deploy を再開する

手順書の (c) を終える。

1. 段2の Job のログに `"msg":"migration succeeded"` があり、本番で動いたことを確かめる。
2. FishingConditionsApp の Prisma の `db-migrate` Job を外す。
3. 外す変更が反映されてから、FishingConditionsApp の deploy を再開する。それまで Prisma の Job は流さない。
4. 手順書の「後片付け」をする。

`fishing-api-flux.yaml` を適用し直すと3件とも `suspend: true` に戻る。適用し直したら、上の順で外し直す。

### 失敗したときと戻し方

- 失敗した理由: `kubectl -n flux-system describe kustomization <名前>`。段2は次も見る。コンテナが
  起動する前の失敗（イメージの取得、PSA、ResourceQuota など）はログに出ない。

  ```bash
  kubectl -n fishing describe job fishing-api-db-migrate
  kubectl -n fishing get pods -l job-name=fishing-api-db-migrate
  kubectl -n fishing logs job/fishing-api-db-migrate
  ```

  段2の Job が本番で成功するまで、FishingConditionsApp の deploy は止めたままにする。やめるときは
  手順書の「後片付け」に従う。
- 段2が一時的な原因（DB の停止など）で失敗し、同じタグで流し直すとき: ログを読んでから Job を消す。
  段2の suspend を外したままなら、Flux が Job を作り直して migration が流れる。作り直すのは次の
  reconcile なので、失敗した状態からは最大で約2分（`retryInterval`）、Ready だった場合は最大で約30分
  （`interval`）かかる。すぐ流すには、削除のあとの2つ目のコマンドで reconcile を要求する。

  ```bash
  kubectl -n fishing delete job fishing-api-db-migrate
  kubectl -n flux-system annotate --overwrite kustomization/fishing-api-db-migrate \
    reconcile.fluxcd.io/requestedAt="$(date +%s)"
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
- 段3（`fishing-api`）は `prune: true` だが、Role に Deployment、Service、ConfigMap、NetworkPolicy、
  Ingress の `delete` は無い。定義から外したり名前を変えたりすると `PruneFailed` で Ready=False になる。
  これは消し忘れに気づくための意図した形で、**オーナーが Pi で古いリソースを消す**
  （`kubectl -n fishing delete <種類> <名前>`）。次の reconcile で Ready に戻る。
  `prune: disabled` の注釈がある旧 ConfigMap は対象にならない。
- 段3の Kustomization を誤って削除すると、同じ理由で削除が終わらない（Deployment などは動いたまま）。
  戻すには、finalizer を外して削除を終わらせ、定義を適用し直す。3件とも `suspend: true` に戻るので、
  段1から順に外し直す。

  ```bash
  kubectl -n flux-system patch kustomization fishing-api --type merge -p '{"metadata":{"finalizers":null}}'
  kubectl apply -f clusters/pi/fishing-api-flux.yaml
  ```

  段2の Kustomization の削除は Job の `delete` があるので通り、Job が消える。適用し直して suspend を外すと、
  migration がもう一度流れる。
- マニフェストと Secret を戻すのは git の revert。**DB のスキーマは戻らない。**
- まだ誰も使っていない最初のデプロイで本体を取り下げるときは、止めたあとに
  `kubectl -n fishing scale deploy/fishing-api --replicas=0`。

## 手元で確かめたこと

Pi ではなく、Docker の k3s v1.34.6+k3s1 で確かめた（2026-12-06）。

- 手順 1 の流れで、既存の Secret が暗号化される。無効に戻す流れと、`rotate-keys` のあとに
  バックアップへ戻す流れ（戻したあとの再有効化も）
- 手順 4 の適用、GitHub からの main の取得、Role の権限（`kubectl auth can-i`）
- `fishing-api` の ServiceAccount で、自分の NetworkPolicy は作成と更新ができ、`redis-ingress` の更新は拒否される。
  server-side apply では、別の名前の作成も拒否される
- 使い捨ての鍵とテスト用の git サーバーで、復号となりすましの適用。`serviceAccountName` を外すと拒否される
- cloudflared の定義が PSA restricted と ResourceQuota を通る（認証情報はダミー）
- fishing-api の Role でなりすます `prune: true` の Kustomization（中身は公開のサンプル、Flux v2.10.1）で、
  定義から外した Service の削除が `PruneFailed` になり、手で消すと Ready に戻る。Kustomization の削除は
  終わらず、finalizer を外すと対象を残して消え、適用し直すと Ready になる。reconcile の要求で
  すぐに適用し直される
- 監視の権限を絞る構成（#27）: `helm template` で RBAC を描画し、ClusterRole が Alloy 用と kube-state-metrics だけになること。
  install と、旧構成からの `helm upgrade` のあとで、`monitoring` の ServiceAccount が `flux-system` の Secret を読めない（`kubectl auth can-i` が `no`）。
  未確認は Pi での動作（収集・アラート）、node-exporter、`helm uninstall`

Pi の上の資源、Pi の `age` と `sops` の版、実際のトンネルの接続は確かめていない。
