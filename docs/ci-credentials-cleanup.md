# Flux 移行の後片付け: CI の資格情報と k8s API の公開を消す（オーナーが実行する）

[fishing-infra#18](https://github.com/kazumadev619-dev/fishing-infra/issues/18)（設計は #12 の 7 章「移行後に消すもの・直すもの」と「k8s API のトンネル公開をやめられるか」）。
**この文書は手順だけで、書いた時点では何も実行していない。** Pi と k3s に触れるコマンドは、オーナーが Pi の SSH（LAN 内）で打つ。
GitHub と Cloudflare の画面の操作もオーナーが行う。値は読まない・貼らない。確かめるのは名前、件数、有無、HTTP のコード、`NotFound` までにする。
**Claude Code の `!`、エージェントの端末、画面共有中の端末では実行しない。**

## 承認

次の 4 つは **#18 の【承認】の項目**で、**実行の前にオーナーの承認が要る**（承認は coordinator 経由で聞く）。
承認を取る前に、画面の操作もコマンドも始めない。

| 手順 | 【承認】 |
|---|---|
| 1. GitHub の production 環境の secret を消す | 要る |
| 2. Pi の `ci-deployer` を消す | 要る |
| 3. Cloudflare の CI 用 service token を失効させる | 要る |
| 5. トンネルの k8s API の経路と Access のアプリを消す | 要る（先に 5-0 で LAN の外の運用の有無を確かめる） |

4（SOPS の recipients）、6（写しの確認）、7（`bootstrap.sh`、README）、8（#1）に【承認】の印は無い。ただし #18 の「共通の決まり」で、
**main へのマージと本番に影響する操作は毎回オーナーの承認が要る**。4 と 7 は PR を main に入れるときに承認を取る。

## 始める前の条件

すべて満たしてから始める。1 つでも欠けたら、この文書の手順に入らない。

1. [#16](https://github.com/kazumadev619-dev/fishing-infra/issues/16)（Next を Flux のデプロイに切り替える）が Pi に当たっている。
   `flux get kustomizations` で fishing-app の段がすべて Ready（Pi）。
2. #16 の「タグを上げる PR」を 1 回以上通し、db-check → migrate → rollout → スモークテストの順に進んだことを確かめた（#12 の 7「Next の段の進め方」の 6）。
3. FishingConditionsApp の `deploy.yml` の deploy ジョブが止まっている（build と署名だけ）。止まっていないまま 1 を消すと、次の push で deploy が失敗する。
4. 戻し方に使うので、**手順 1 が終わるまで** FishingConditionsApp の `deploy.yml` を戻せる状態（git の revert）にしておく。

#12 の 7「戻し方」のとおり、資格情報は 2 が通るまで消さない前提だった。**この文書の手順は、プッシュ型に戻る道を閉じる。**
閉じたあとの戻し方は、各手順の「戻し方」に書いた。

## 順番

戻しやすいもの、影響が小さいものから消す。**5 は経路 → Access のアプリ → DNS の順を崩さない**（Access を先に消すと、経路が残ったまま保護だけが無くなる）。

| 順 | 内容 | 戻せるか |
|---|---|---|
| 0 | 条件の確認と、LAN の外の運用の確認（5-0） | — |
| 1 | GitHub の secret を消す | CI 鍵の秘密鍵の控えが無ければ、同じ値には戻せない（新しく作り直す） |
| 2 | Pi の `ci-deployer` を消す | `manifests/rbac/` から作り直せる（トークンは別の値になる） |
| 3 | Cloudflare の service token を失効 | 戻せない（新しい token を作る） |
| 4 | SOPS の recipients から CI 鍵を外す PR | git の revert |
| 5 | トンネルの経路、Access のアプリ、DNS | 経路は `configmap.yaml` だけを戻して Pi で適用。Access のアプリは作り直し |
| 6 | 写しの確認 | — |
| 7 | `bootstrap.sh`、README を直す PR（4 は別。実施日に同じ PR か別の PR で） | git の revert |
| 8 | #1 を閉じる | issue を開け直す |

1 → 2 → 3 は、間に 1 日以上あけなくてよいが、**1 の直後に、タグを上げる PR が通ること（またはスモークテストが Ready のまま）を 1 回見てから** 2 に進む。
Flux 側が GitHub の secret に頼っていないことを、消した状態で確かめるためである。

## 0. 前提を確かめる

```bash
# Pi
flux get kustomizations                       # fishing-app の段が Ready
kubectl -n fishing get deploy fishing-app     # READY が 1/1
```

成功の見分け方: すべて Ready で、`fishing-app` が `1/1`。Ready でなければ、ここで止まる（#16 に戻る）。

## 1. GitHub の production 環境の secret を消す【承認】

対象: FishingConditionsApp リポジトリの production 環境の secret 4 つ（`KUBECONFIG_B64`、`SOPS_AGE_KEY`、`CF_ACCESS_CLIENT_ID`、`CF_ACCESS_CLIENT_SECRET`）。
production 環境には承認と許可ブランチの設定がある。**消すのは secret だけで、環境の設定は残す。**

先に、消す前の状態を名前だけで控える。

```bash
# Mac。名前と更新日だけが出る（値は出ない）
gh secret list --env production -R kazumadev619-dev/FishingConditionsApp
```

操作: GitHub の FishingConditionsApp → Settings → Environments → production → Environment secrets で、4 つの右の削除（ごみ箱）を押す。
CLI の場合は 1 つずつ `gh secret delete <名前> --env production -R kazumadev619-dev/FishingConditionsApp`。

成功の見分け方:

- 上の `gh secret list --env production ...` を再度流して、4 つの名前が出ない。
- `gh api repos/kazumadev619-dev/FishingConditionsApp/environments/production -q '.protection_rules | length'` が、消す前と同じ数（環境の設定が残っている）。
- FishingConditionsApp の main に、4 つの名前を参照する workflow が残っていない（clone で `git grep -n -E 'KUBECONFIG_B64|SOPS_AGE_KEY|CF_ACCESS_CLIENT'` が 0 件）。
- 次に fishing-infra のタグを上げる PR（または Actions の `workflow_dispatch`）が通る。わかるのは、build と署名と更新の PR が、消した secret なしで回ること。

戻し方: 秘密鍵の控えがあれば、同じ値を入れ直す。控えが無い値は戻せない。
`KUBECONFIG_B64` は 2 の前なら `scripts/make-kubeconfig.sh` で作り直せる。CI 鍵は、新しい鍵を作って recipients に入れる必要がある（実質は移行のやり直し）。
**プッシュ型に戻す判断は、1 の前にする。**

## 2. Pi の `ci-deployer` を消す【承認】

対象: `fishing` の `ci-deployer-token`（Secret）、ServiceAccount `ci-deployer`、Role `ci-deployer`、RoleBinding `ci-deployer`
（定義は `manifests/rbac/`（手順 7 の PR で消すので、リンクにしない）。この 4 ファイルがすべて）。Secret を消すとトークンが失効する。
`scripts/make-kubeconfig.sh` は、手順 7 の PR で消す。

`kubectl delete -f manifests/rbac/` は使わない。名前を指定する。Flux は `ci-deployer` を管理していない（`flux-system` の ServiceAccount とは別）。

確認（Pi。消す前。Pod と Job は ServiceAccount の場所が違うので別々に見る）:

```bash
kubectl -n fishing get pods -o custom-columns=NAME:.metadata.name,SA:.spec.serviceAccountName | grep -c ci-deployer                       # 0
kubectl -n fishing get jobs -o custom-columns=NAME:.metadata.name,SA:.spec.template.spec.serviceAccountName | grep -c ci-deployer        # 0
kubectl -n fishing get sa,role,rolebinding,secret | grep -E 'ci-deployer'                                                                # 4 つ出る
```

削除（Pi。上の確認が期待どおりのときだけ）:

```bash
kubectl -n fishing delete rolebinding/ci-deployer secret/ci-deployer-token serviceaccount/ci-deployer role/ci-deployer
```

成功の見分け方（Pi）:

```bash
kubectl -n fishing get sa,role,rolebinding,secret | grep -c ci-deployer     # 0
kubectl auth can-i get pods -n fishing --as=system:serviceaccount:fishing:ci-deployer   # no
kubectl -n fishing get secret fishing-app-secret                                  # 残っている。fishing-api-secret と fishing-api-migrate-secret は、作ってあれば残っている
flux get kustomizations                                                      # 変わらず Ready
```

戻し方: `kubectl apply -f manifests/rbac/`（4 ファイルが main に残っている間。手順 7 の PR をマージする前）。
トークンは新しい値になるので、`scripts/make-kubeconfig.sh` で kubeconfig を作り直して GitHub の secret に入れる（1 を戻す場合）。
手順 7 の PR のあとは、git の revert で `manifests/rbac/` を戻してから適用する。

## 3. Cloudflare の CI 用 Access service token を失効させる【承認】

対象: CI が k8s API のトンネルに入るために使っていた service token（GitHub の `CF_ACCESS_CLIENT_ID` / `CF_ACCESS_CLIENT_SECRET` の元）。

**メニュー名は実画面で未確認**（Cloudflare の画面は変わる。見つからなければ検索かドキュメントで探す）。

操作: Cloudflare の Zero Trust ダッシュボード → Access → Service Auth（または Access controls → Service credentials）→ Service Tokens で、CI 用の token を選んで削除（Revoke）する。

消す前に確かめること:

- その token を**ほかの用途で使っていないか**。token の詳細に出る「Last seen」と、その token を許可している Access のポリシーを見る。CI 用のアプリ以外のポリシーに入っていたら、消さずにオーナーに戻す。
- 名前（と、あれば有効期限）を控える。値は控えない。

成功の見分け方:

- Service Tokens の一覧から、その token が消えている。
- Access のログ（Zero Trust → Logs → Access。**メニュー名は未確認**）に、失効後にその token での新しい認証の成功が出ない（失効の 1 日後に見る）。
- GitHub の secret はすでに 1 で消してあるので、CI からの通信は元から無い。

戻し方: 戻せない。新しい token を作り、Access のポリシーに入れ直す（プッシュ型に戻す場合だけ）。

## 4. CI 鍵を `.sops.yaml` の recipients から外す

PR で行う。**手順 7 の PR には含めない**: `.sops.yaml` だけ直すと `test_recipients_match_sops_yaml` が落ち、暗号文の更新（`sops updatekeys`。データ鍵の復号を伴う）と同じ PR でないと緑にならないため。
実施日にオーナーが、`.sops.yaml` の編集と下の 2 を 1 つの PR で出す。**値を読まない。** `sops -d` は使わない。

対象は [`.sops.yaml`](../.sops.yaml) の `manifests/` のルール（recipients は 開発者鍵 / CI 鍵 / recovery 鍵）。`apps/` のルールには CI 鍵は入っていない。
`manifests/` のルールに当たる暗号文は、cloudflared の Secret と監視の Secret の 2 ファイル。

1. `.sops.yaml` の `manifests/` のルールの `age` から、CI 鍵の行を消す。先頭のコメント（「recipient は開発者鍵・CI 鍵・recovery 鍵の3つ」）も直す。
   `README.md` の「シークレット運用」の recipients の説明（いまは 開発者鍵 / CI 鍵 / recovery 鍵 の 3 つで、実態と合っている）も、同じ PR で「開発者鍵 / recovery 鍵」に直す。`apps/` のルールの説明はそのままでよい。
2. Mac で、開発者鍵の秘密鍵が使える状態にして、2 ファイルの受取人を更新する。

```bash
# Mac。リポジトリのルートで。2 ファイルだけ
sops updatekeys -y manifests/cloudflared/secret.enc.yaml
sops updatekeys -y manifests/monitoring/secret.enc.yaml
git diff --stat       # 変わったファイルが .sops.yaml、README.md と、上の 2 ファイルだけ
```

成功の見分け方:

- `git diff --stat` に出るのが `.sops.yaml`、`README.md` と 2 つの暗号文だけ（暗号文の中身は開かない）。
- `python3 -m unittest discover -s scripts/ci` が通る（`test_recipients_match_sops_yaml` が、すべての暗号文の受取人を `.sops.yaml` と突き合わせる）。
- PR の `verify` と `test` が緑。
- Pi に再適用は要らない（復号した値は変わらない）。

注意: `sops updatekeys` は受取人を替えるだけで、**データ鍵も値も変えない**。過去のコミットの暗号文は、CI 鍵の秘密鍵を持つ人なら今も復号できる。
CI 鍵の秘密鍵が漏れた可能性が少しでもあるなら、CI 鍵で開けられる暗号文に入っている値の入れ替えが要る。一覧は次の 3 つ。

| 暗号文 | 入っているもの（キーの名前まで。値は書かない） | 入れ替え |
|---|---|---|
| `manifests/cloudflared/secret.enc.yaml` | cloudflared のトンネルの資格情報（キーは `credentials.json`） | Cloudflare の API `PATCH /accounts/{account_id}/cfd_tunnel/{tunnel_id}` の `tunnel_secret`（locally-managed tunnel を動かすためのパスワード。32 バイト以上を base64 で）を新しい値にし、`credentials.json` の `TunnelSecret` を同じ値にして暗号文を更新し、Pi に適用して cloudflared を再起動する。漏れたときは、つながっている接続も切る: `cloudflared tunnel cleanup <トンネル名>`（環境によっては `cloudflared tunnel login` で作る `cert.pem` が要りうる。公式で確認すること。API のトークンだけで済ませるなら、API の `DELETE /accounts/{account_id}/cfd_tunnel/{tunnel_id}/connections`）。Pi に新しい資格情報を適用して再起動した**あとに**打つと、新しい接続も一度切れる（新しい資格情報で自動で再接続する）。ダッシュボードの「Rotate token」と「Also disconnect existing replicas」は、remotely-managed tunnel の操作で、この Secret（`credentials.json` を使う locally-managed tunnel）の手順としては使わない。出典: [Edit a Cloudflare Tunnel（PATCH）](https://developers.cloudflare.com/api/resources/zero_trust/subresources/tunnels/subresources/cloudflared/methods/edit/)、[Delete connections（DELETE）](https://developers.cloudflare.com/api/resources/zero_trust/subresources/tunnels/subresources/cloudflared/subresources/connections/methods/delete/)、[Tunnel useful commands（`cleanup`）](https://developers.cloudflare.com/cloudflare-one/networks/connectors/cloudflare-tunnel/do-more-with-tunnels/local-management/tunnel-useful-commands/)。アカウント ID とトンネル ID は、この文書には書かない |
| `manifests/monitoring/secret.enc.yaml` | 監視のトークン（キーは `token`。同じ暗号文の `prometheus-username`、`loki-username`、`otlp-username` は利用者の識別子で、作り直す対象ではない） | 発行元でトークンを作り直して `token` を更新し、Pi に適用して、受け取る側（Alloy）が新しいトークンを読むように再起動する |
| FishingConditionsApp の `k8s/secret.enc.yaml` | アプリの値（`DATABASE_URL`、`DATABASE_URL_RW_DIRECT`、`DATABASE_URL_DIRECT`、`AUTH_SECRET`、`AUTH_GOOGLE_ID`、`AUTH_GOOGLE_SECRET`、`OPENWEATHERMAP_API_KEY`、`GOOGLE_MAPS_API_KEY`、`RESEND_API_KEY`、`EMAIL_FROM`） | DB の接続情報、認証の秘密、各 API のキーを、発行元でそれぞれ作り直す |

3 つ目は fishing-infra の `.sops.yaml` ではなく FishingConditionsApp 側の `.sops.yaml` が受取人を決めている。受取人は 3 つ（開発者鍵・CI 鍵・recovery 鍵）で、CI 鍵が入っている。
この文書の手順 4 の `updatekeys` では外れない。FishingConditionsApp の `k8s/` を消す前（#12 の 7 の「Next の段の進め方」の 7）は、このファイルも漏れの対象に入れる。
消したあとも git の履歴に暗号文が残るので、**漏れた疑いがあるなら一覧のすべてを入れ替える**。

**新しい値を入れる先**（入れ替えた値を、使われている側の暗号文にも反映しないとアプリが落ちる。暗号文の更新は復号を伴うので、オーナーが Mac で行う）:

| 入れ替えた値（FishingConditionsApp の暗号文のキー） | 反映する暗号文（キー名まで） |
|---|---|
| `DATABASE_URL`、`DATABASE_URL_RW_DIRECT`、`DATABASE_URL_DIRECT`、`AUTH_SECRET`、`AUTH_GOOGLE_ID`、`AUTH_GOOGLE_SECRET`、`OPENWEATHERMAP_API_KEY`、`GOOGLE_MAPS_API_KEY`、`RESEND_API_KEY`（`EMAIL_FROM` は秘密ではなく、作り直す対象でもない） | `apps/fishing-app/secrets/secret.enc.yaml`（同じキー名） |
| `DATABASE_URL` | 上に加えて `apps/fishing-api/secrets/secret.enc.yaml` の `DATABASE_URL`。DB の資格情報は fishing-api と共有なので、fishing-api も影響を受ける |
| `DATABASE_URL_DIRECT` | 上に加えて `apps/fishing-api/secrets/migrate-secret.enc.yaml` の `DATABASE_URL_DIRECT` |
| `OPENWEATHERMAP_API_KEY` | 上に加えて `apps/fishing-api/secrets/secret.enc.yaml` の **`OPENWEATHER_API_KEY`**（同じ値だが、**キー名が違う**） |
| cloudflared のトンネルの資格情報、監視のトークン | 上の表の 1 つ目と 2 つ目（それぞれの暗号文そのもの） |

`apps/` の暗号文を更新したら、`fishing-infra/secret-lastmodified` の注釈を、暗号文の `sops.lastmodified` にそろえる（`verify` が一致を確かめる。`apps/fishing-app/README.md`、`apps/fishing-api/README.md`）。

**`INTERNAL_TOKEN_SECRET` は、この一覧の対象ではない**。`apps/` の暗号文だけにあり（`apps/fishing-app/secrets/secret.enc.yaml` と `apps/fishing-api/secrets/secret.enc.yaml`）、FishingConditionsApp の暗号文には無く、`apps/` の受取人に CI 鍵は入っていないので、CI 鍵の漏れでは入れ替えない。
別の理由で入れ替えるときは、**両方の暗号文を同じ値にそろえる**。片方だけ変えると、fishing-app と fishing-api の内部認証が壊れる。

**過去の暗号文の扱いは、オーナーが別に決める**（#12 の 7 の表のとおり）。この文書では決めない。

戻し方: PR の revert。ただし CI 鍵の秘密鍵が GitHub から消えている（1）ので、戻す理由は無い。

## 5. トンネルの k8s API の経路と Access のアプリを消す【承認】

### 5-0. LAN の外から k8s API を使う運用がないか確かめる（オーナーに聞く）

#12 の「確認できていないこと」に残っている項目。**答えを聞くまで 5-1 に進まない。**

オーナーに次を聞く（はい / いいえ）:

- LAN の外（出先、モバイル回線、別の拠点）から、`kubectl` や Lens などで Pi の k8s API を使うことがあるか。
- CI 以外のスクリプト、他のマシン、他の人が、k8s API 用のホスト名を使っていないか。
- 今後、使う予定があるか。

判断:

- **すべて「いいえ」**: 5-1 に進む（承認を取る）。
- **どれか「はい」**: 経路は消さない。CI 用とは別の、人用の資格情報（別の service token と、人だけが入れる Access のポリシー、権限を絞った ServiceAccount）に分けて残す。#18 のこの項目は残して、別の issue にする。

### 5-1. cloudflared の設定から、k8s API の経路を消す

PR で [`manifests/cloudflared/configmap.yaml`](../manifests/cloudflared/configmap.yaml) の `ingress` から、`tcp://kubernetes.default.svc:443` を向く行（とそのコメント）を消す。公開サイトの行は残す。
cloudflared は手で適用する（CI は適用しない）。**LAN の SSH を開いたまま**行う。

**版が変わる点に注意する。** いま Pi で動いている cloudflared のイメージは `cloudflare/cloudflared:latest`（Grafana の `kube_pod_container_info` で確認）。
main の [`manifests/cloudflared/deployment.yaml`](../manifests/cloudflared/deployment.yaml) は #3 で版と digest に固定済みだが、Pi にはまだ当たっていない。
`configmap.yaml` だけを適用して `rollout restart` すると、`latest` を取り直すので**そのときの最新版に上がる**（固定した版とも、いまの版とも限らない）。
そこで `deployment.yaml` も同じ手順で適用し、固定した版で動かす。12/6 に Pi へ当てた版と main の `deployment.yaml` の差は `image` の 1 行だけ。

変更の前に、いま動いている版を控える（Pi。イメージの参照と digest だけが出る。値の入った出力ではない）:

```bash
kubectl -n cloudflared get pod -l app.kubernetes.io/name=cloudflared \
  -o jsonpath='{.items[*].spec.containers[0].image}{"\n"}{.items[*].status.containerStatuses[0].imageID}{"\n"}'
```

変更（Pi。PR をマージして、リポジトリを更新したあと）:

```bash
kubectl apply -f manifests/cloudflared/configmap.yaml
kubectl apply -f manifests/cloudflared/deployment.yaml   # image が変わるので、新しい Pod が作られる
```

`rollout restart` は**打たない**（apply で Pod が変わるので、もう 1 回更新が走るだけになる）。
`apply` の出力が `deployment.apps/cloudflared unchanged`（image がすでに固定版で、Pod が変わらなかった）のときだけ、設定の読み直しのために打つ:

```bash
kubectl -n cloudflared rollout restart deploy/cloudflared
```

確認（Pi。変更とは別に貼る）:

```bash
kubectl -n cloudflared rollout status deploy/cloudflared --timeout=180s
kubectl -n cloudflared get configmap cloudflared-config -o yaml | grep -c 'kubernetes.default'   # 0（0 件のときも、終了コードは 1）
# 動いている版が、固定した版と同じ（spec の image と、実際に動いている Pod の imageID の digest）
kubectl -n cloudflared get deploy cloudflared -o jsonpath='{.spec.template.spec.containers[0].image}{"\n"}'
kubectl -n cloudflared get pod -l app.kubernetes.io/name=cloudflared -o jsonpath='{.items[*].status.containerStatuses[0].imageID}{"\n"}'
```

成功の見分け方:

- `rollout status` が成功する。
- トンネルが張れた: `kubectl -n cloudflared logs deploy/cloudflared | grep -c 'Registered tunnel connection'` が 1 以上（件数だけを貼る。ログは、トンネル ID・コネクタ ID・IP が出うるので、そのまま貼らない。文言は版で変わりうる）。
- 公開サイトが届く: `curl -fsS -o /dev/null -w '%{http_code}\n' https://fishing.kazuma-lab.com/healthz` が `200`。
- 設定に経路が残っていない: 上の `grep -c` が `0`。**この時点では curl で経路の有無は確かめられない**（Access のアプリが残っているので、経路の有無にかかわらずログイン画面への転送になる）。curl は 5-2 のあとで確かめる。
- 動いている版が固定した版と同じ: 1 つ目の出力が `deployment.yaml` の `image` と同じ（`:2026.12.0@sha256:…`）で、2 つ目の `imageID` の `sha256:` 以降が、その digest と同じ。`latest` が出たら適用が漏れている。
  `rollout status` の直後は、終了処理中（Terminating）の古い Pod の `imageID`（`latest` のもの）も出うる。古い Pod が消えてから見る（`kubectl -n cloudflared get pod` で 1 つだけになったことを確かめる）。
- Grafana の `fishing-tunnel-down` が Normal のまま。`deployment.yaml` に `strategy` の指定は無いが、既定の RollingUpdate（`replicas: 1`）では、実効の `maxUnavailable` は 0（25% の切り捨て）で `maxSurge` は 1 になる。古い Pod は新しい Pod が Ready になるまで残る（イメージの取得も古い Pod が動いている間に行う）。
  通常の更新では鳴らない。**鳴ったら異常として扱う**（正常な揺れではない）。イメージの取得の時間は `rollout status` の待ちに効くだけ。
  **ただし `deployment.yaml` に `readinessProbe` は無い**（`livenessProbe` だけ）。コンテナが Running になれば Ready 扱いになり、古い Pod が先に終わる。
  古い Pod が残って `rollout status` が終わらない（`--timeout=180s` で失敗する）と言えるのは、イメージの取得の失敗と、コンテナを作れないときだけ。その時点で戻し方に進む。
  **起動してすぐ落ちる場合は、`readinessProbe` が無いので、古い Pod がもう消えていて、サイトが落ちる。** この場合も `rollout status` はタイムアウトするので、同じく戻し方に進む。
  一方、Running になったあとにトンネルが張れない（設定や資格情報の誤り）場合は、`rollout status` が成功しても、古い Pod が終わって `fishing-tunnel-down` が鳴りうる。
  このため、`rollout status` が成功しても、次の「トンネルが張れたこと」を確かめるまで完了にしない。

戻し方: `manifests/cloudflared/configmap.yaml` だけを、この変更の前の内容に戻して（`git show <変更前のコミット>:manifests/cloudflared/configmap.yaml | kubectl apply -f -`。Pi の作業ツリーを汚さない）、`rollout restart` する（`rollout undo` は ConfigMap を戻さない）。LAN の SSH は開いたままにしておく。
**PR 全体の revert はしない**: この PR は手順 7 の変更（`manifests/rbac/`、`scripts/make-kubeconfig.sh` の削除など）も含むので、全体を revert すると、git 上で `manifests/rbac/` などの定義が戻る。Pi に `ci-deployer` が入るのは `bootstrap.sh` を流したときなので、すぐには Pi に影響しないが、手順 7 で消した `ci-deployer` の定義が main に戻る。
**イメージは「元の版」には戻らない**: 元の `latest` は再起動のたびに最新版を取り直す形で、控えた digest を指していない。
版が原因で起動しないときは、控えた digest で一時的に指定する（ファイルは書き換えない。作業ツリーを汚さない）:
`kubectl -n cloudflared set image deploy/cloudflared cloudflared=cloudflare/cloudflared@sha256:<控えた digest>`
`deployment.yaml` を `latest` に戻すと、また最新版を取りにいく。固定版のままで設定だけを戻したい場合は、`deployment.yaml` には触れない。

### 5-2. Access のアプリを消す

**5-1 が済み、成功を確かめてから**行う（経路が残ったまま Access だけ消すと、保護の無い API が公開される）。

消す前に、アプリの設定（ドメイン、ポリシーの名前、セッションの長さ）を控える。値は控えない。

操作: Zero Trust → Access → Applications（**メニュー名は未確認**）で、k8s API 用のアプリを選んで削除。

成功の見分け方:

- Applications の一覧から消えている。公開サイト用のアプリが別にあれば、それが残っている。
- Mac で `curl -s -o /dev/null -w '%{http_code}\n' https://<k8s API 用のホスト名>/` が catch-all の `404`（DNS を消す前に確かめる）。**k8s API の応答（`401` の JSON など）が返ったら、経路が残っている。すぐ 5-1 に戻る。**

戻し方: 控えた設定でアプリを作り直す。

### 5-3. DNS のレコードを消す

操作: Cloudflare の DNS（**画面は未確認**）で、k8s API 用のホスト名のレコード（トンネルを向く CNAME）を消す。

成功の見分け方: `dig +short <k8s API 用のホスト名>` が空になる（キャッシュの時間がたつまで残ることがある）。公開サイトの名前は引ける。

戻し方: CNAME をトンネルに向けて作り直す。

## 6. CI 用の資格情報の写しが他に残っていないか確かめる

写しは、GitHub の secret（名前で確かめる）、オーナーの手元（ファイル、履歴、パスワードマネージャ）、Pi に分かれる。値は読まず、**有無と件数だけ**を確かめる。

### GitHub（名前だけが出る）

```bash
# Mac。3 リポジトリ × 種類ごと。出てはいけない名前: KUBECONFIG_B64、SOPS_AGE_KEY、CF_ACCESS_CLIENT_ID、CF_ACCESS_CLIENT_SECRET
for r in FishingConditionsApp Fishing-api fishing-infra; do
  echo "== $r"
  gh secret list -R kazumadev619-dev/$r
  gh secret list --app dependabot -R kazumadev619-dev/$r
  gh secret list --app codespaces -R kazumadev619-dev/$r
  for e in $(gh api repos/kazumadev619-dev/$r/environments -q '.environments[].name'); do
    echo "-- env: $e"; gh secret list --env "$e" -R kazumadev619-dev/$r
  done
done
gh secret list --org kazumadev619-dev 2>&1 | head   # org がある場合だけ
gh secret list --user                                 # ユーザーの Codespaces の secret
```

成功の見分け方: 4 つの名前がどこにも出ない。別の名前で入っているもの（`DEPLOY_KUBECONFIG` など）が出たら、中身をオーナーに確かめて消す。
Fishing-api に #69 で deploy 用の環境を作った場合も、ここで見える。

### オーナーの手元

- パスワードマネージャに、CI 用の kubeconfig、`ci-deployer` のトークン、CI 鍵の秘密鍵、Cloudflare の service token の項目が残っていないか。残っていれば削除する（CI 鍵の秘密鍵の控えは、4 を終えてから消す）。
- Mac の `~/.kube/config` に、CI 用のコンテキストや `ci-deployer` のユーザーが入っていないか: `kubectl config get-contexts -o name`、`kubectl config get-users`（名前だけが出る）。
- `make-kubeconfig.sh` の出力を保存したファイルが無いか: `ls -la ~/*kubeconfig* ~/Downloads/*kubeconfig* 2>/dev/null`。
- 開発者の age 鍵のファイルに、CI 鍵が混ざっていないか: `grep -c '^AGE-SECRET-KEY-' "${SOPS_AGE_KEY_FILE:-$HOME/.config/sops/age/keys.txt}"`（件数だけ。鍵の数がオーナーが持つはずの数と同じ）。
- シェルの履歴: `grep -c -E 'KUBECONFIG_B64|SOPS_AGE_KEY=|TUNNEL_SERVICE_TOKEN' ~/.zsh_history ~/.bash_history 2>/dev/null`（件数だけ。1 件以上なら、行番号だけを出して確かめる: `grep -n -E '…' ~/.zsh_history | cut -d: -f1`。行の中身を画面に出さない。確かめたら履歴から消す）。

### Pi

```bash
# Pi。件数だけ
grep -c '^AGE-SECRET-KEY-' ~/.config/sops/age/keys.txt          # 開発者鍵の数と同じ（CI 鍵が混ざっていない）
ls ~/.kube 2>/dev/null; kubectl config get-users                  # ci-deployer が出ない
kubectl get secrets -A --no-headers | grep -c -i -E 'ci-deployer|kubeconfig'   # 0
```

成功の見分け方: 件数がすべて期待どおり。見つけたものは消して、消したことを記録する（場所だけ。値は書かない）。

## 7. `bootstrap.sh` と README の記述を直す

PR で直す（4 は含めない。上の 4 のとおり）。この PR で消すファイルと、直す記述は次のとおり。

| 対象 | 直し方 |
|---|---|
| `scripts/make-kubeconfig.sh` | 消す |
| `manifests/rbac/`（4 ファイル） | 消す（2 で Pi から消した定義の元） |
| `bootstrap.sh` | 「RBAC」の `kubectl apply -f manifests/rbac/` と、「CI 用 ServiceAccount の実効権限」の `kubectl auth can-i ...ci-deployer` を消す。cloudflared の namespace は #14 で直っているので変えない |
| `README.md` の「所有の境界」 | 「Secret は `fishing-app-secret` だけで、いまの CI の Role では新規作成できない（#1）」を、Flux の形（Secret は `apps/`、初回の Secret の作成はオーナーが行う。[`clusters/pi/README.md`](../clusters/pi/README.md)）に直す。FishingConditionsApp が持つものの記述も、#16 のあとの実態に合わせる |
| `README.md` の「災害復旧」 3 | `make-kubeconfig.sh` と `KUBECONFIG_B64` の記述を消し、k3s を再構築したときは Flux の再導入と `sops-age` の Secret の再作成（`clusters/pi/README.md`）に向ける |
| `README.md` の「災害復旧」 4 | 「CI トークンを失効させる場合」を消す |
| `README.md` の「疎通確認済みの経路」 | 5 を実行した場合、節ごと消す（経路が無くなる） |
| `docs/README.md` の地図 | 「共有基盤の manifest」の行から `rbac/` を外す（`test_map_links_exist` はリンク先しか見ないので、テストでは気づけない） |
| `.sops.yaml` | 4 のとおり |
| `manifests/cloudflared/configmap.yaml` | 5-1 のとおり（5 を実行した場合のみ） |
| `docs/README.md`（この文書の行） | 後片付けが終わったら「実施済み」と書き足す |

`clusters/pi/README.md` の「トンネル経由の k8s API も確かめる」（#14 のときの確認）は、5 のあとは使わない。履歴として残してよいが、「#18 で経路を消したので不要」と一言足す。

成功の見分け方（Mac、PR の中で）:

```bash
git ls-files manifests/rbac scripts/make-kubeconfig.sh | wc -l       # 0
git grep -n -E 'ci-deployer|make-kubeconfig|KUBECONFIG_B64' -- . ':(exclude)*.enc.yaml' ':(exclude)docs/ci-credentials-cleanup.md'   # 0 件
python3 -m unittest discover -s scripts/ci                            # 通る
```

PR の `verify` と `test` が緑。`bootstrap.sh` は `bash -n bootstrap.sh` で構文だけ確かめる（実行しない）。

戻し方: PR の revert。

## 8. #1 を閉じる

[#1](https://github.com/kazumadev619-dev/fishing-infra/issues/1)（`ci-deployer` の Role の secrets create が効かない）は、`ci-deployer` が無くなれば対象が無くなる。
同じ制約（`resourceNames` は create に効かない）は Flux の ServiceAccount の Role にもあるが、「初回の Secret の作成はオーナーが行う」という決まりが
`clusters/pi/README.md` と `docs/fishing-api-secrets.md` に書いてあるので、#1 を開けておく理由は無い。

閉じる条件（すべて満たす）:

1. 2 が済んでいる: Pi で `kubectl -n fishing get role,rolebinding,sa,secret | grep -c ci-deployer` が 0。
2. 7 の PR が main に入っている: `git ls-files manifests/rbac` が空（main で確かめる）。
3. 上の「初回の Secret はオーナーが作る」の記述が、main の `clusters/pi/README.md` に残っている。

操作: #1 に、上の 3 点を確かめたことと、この文書の PR の番号を書いて閉じる。#11 は閉じ済み。

成功の見分け方: #1 が Closed。#18 のチェックリストが、手順どおりにすべて付いている。

## 完了の条件

GitHub にクラスタの資格情報と SOPS の鍵がない（#18）。具体的には、1・3・6 の確認で次の 4 つがすべて「無い」になること。

- GitHub の secret（どのリポジトリ、どの環境にも）に `KUBECONFIG_B64`、`SOPS_AGE_KEY`、`CF_ACCESS_CLIENT_ID`、`CF_ACCESS_CLIENT_SECRET` が無い。
- Pi に `ci-deployer` が無い。
- Cloudflare に CI 用の service token が無い。
- `.sops.yaml` の recipients に CI 鍵が無い。
