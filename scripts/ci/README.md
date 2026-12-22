# 検証の CI と、タグを上げる workflow

設計は [fishing-infra#12](https://github.com/kazumadev619-dev/fishing-infra/issues/12) の 3、5、7。

| workflow | 動くとき | すること |
|---|---|---|
| `Verify`（`verify.yml`） | すべての PR | `verify` ジョブ: main の `verify_apps.py` で PR の中身を確かめる。`test` ジョブ: PR の `scripts/ci` の自己テスト |
| `Update images`（`update-images.yml`） | 1時間ごと、手動（main だけ） | `update_images.py` |

`verify` は main の `scripts/ci`（道具の版を含む）を使う。`scripts/ci` の変更は、マージした次の PR から効く。
`APPS` にあるのは `fishing-app` と `fishing-api`。`apps/<名前>/` がまだ無いアプリは、検証もタグの更新も飛ばす。
新しいアプリを足すときは、`APPS` に追記する PR を先にマージし、`apps/` を足す PR をそのあとに出す
（`verify` は main の `APPS` を使うので、`APPS` に無いアプリのイメージは「許されていないイメージ」で落ちる）。
`fishing-app` と `fishing-api` は追記済みなので、この手順は要らない。
workflow ファイル自体は PR 側の内容で動くので、`.github/` の変更はオーナーのレビューで確かめる。

定期実行は、リポジトリに60日間動きが無いと GitHub が止める。Actions の画面で有効に戻す。

## 確かめる内容

- `apps/`（`.yaml`、`.yml`、`.json`）と `*.enc.yaml`、`*.enc.yml` の Secret が SOPS で暗号化されている
- `apps/` の YAML か JSON があるディレクトリに `kustomization.yaml` がある。Flux の Kustomization は `apps/` ではなく
  `clusters/pi/` に置く
- そのディレクトリの YAML と JSON（`.yaml`、`.yml`、`.json`。大文字の拡張子と、名前が拡張子だけのファイルも含む）は、
  すべて同じ場所の `kustomization.yaml` の `resources` にあり、中のリソースが build の出力にも出る。
  `patches` や `configMapGenerator` などからの参照は数えない。パッチは `kustomization.yaml` の中に直接書く
- リポジトリに `.sourceignore` が無い
- kustomization がファイルやディレクトリを指す欄は、すべてリポジトリの中の実在するパス（リモートの参照は無い）。
  `generators`、`transformers`、`validators` は使えない。kustomization では、YAML のマージキーと明示タグ、
  欄の名前の大文字と小文字の書き換えも使えない。GitHub Actions では `kustomize build` をネットワークなしで動かす。
  クラスタ側でも kustomize-controller に `--no-remote-bases=true` を付ける（fishing-infra#14 の担当）
- 各段の `kustomize build` の出力が kubeconform を通る
- 出力のすべてのイメージが、digest 固定で、`verify_apps.py` の `APPS` の名前と署名者の組に合い、`cosign verify` が通る
- 段の間で digest がそろっている
- Pod テンプレートの注釈 `fishing-infra/secret-lastmodified` が、読む Secret の `sops.lastmodified` と同じ
- fishing-app は、Pod テンプレートの注釈 `fishing-infra/app-files-sha256` が `apps/fishing-app/app/` のファイル全体の今の sha256
  と同じ（`(cd apps/fishing-app/app && find . -type f | LC_ALL=C sort | xargs shasum -a 256 | shasum -a 256 | cut -c1-64)` と同じ値）。
  注釈を持つ Pod テンプレートが無くても落とす。`apps/fishing-app/app/` が無いうちは確かめない
- probe は fishing-app が `/healthz`、fishing-api が `/health` だけ。ConfigMap はハッシュ付きの名前で、必要なキーがある

## タグを上げる PR

- ブランチは `chore/update-<アプリ>`。開いている PR があれば force push で更新するので、手で足したコミットは消える
- 同じ digest の PR が過去にあれば（閉じたもの、マージしたものも含む）作らない
- 必須チェックは「main に追いついていること」も求めるので、main が進むと開いている PR はマージできなくなる。
  workflow は同じ digest の PR を作り直さないので、オーナーが画面の「Update branch」か
  `gh pr update-branch <番号> -R kazumadev619-dev/fishing-infra` で追いつかせ、`verify` と `test` が緑になってから承認する。
  衝突して追いつかせられないときは、そのブランチで手で解消する（PR を閉じると、同じ digest の PR は作られない）
- タグは `sha-<7桁>-<run_number>-<run_attempt>`。今の `images` より古いタグは選ばない

## 有効にする手順（オーナー）

マージしたあと、上から順に行う。2 と 3 が終わるまで 4 を入れない。

1. **GitHub App**: Settings → Developer settings → GitHub Apps → New。権限は Repository の
   Contents と Pull requests の Read and write だけ。Webhook は無効。fishing-infra だけにインストールする。
2. **Environment**: fishing-infra の Settings → Environments で `image-update` を作り、
   「Deployment branches and tags」を「Selected branches and tags」にし、追加するルールは Ref type を Branch、
   名前を `main` の1つだけにする。先に
   `gh api repos/kazumadev619-dev/fishing-infra/environments -q '.environments[].name'` を実行し、
   `image-update` が保護の無いまま自動で作られていたら、作り直さずに同じ設定にする。
3. その Environment に、secret `APP_PRIVATE_KEY`（App の秘密鍵。画面で貼り、手元のファイルは消す）と
   variable `APP_CLIENT_ID` を登録する。
4. リポジトリの variable `IMAGE_UPDATE_ENABLED` を `true` にする:
   `gh variable set IMAGE_UPDATE_ENABLED -R kazumadev619-dev/fishing-infra --body true`
5. **ルールセットを2つ作る**（Settings → Rules → Rulesets、対象は default branch、Active）。
   バイパスはルールセット単位なので、分けておくとオーナーのマージでも (a) は効く。
   - (a) `main-required-checks`: ルールは Require status checks to pass だけ。`verify` と `test` を足し、
     どちらも出どころ（source）を GitHub Actions にする（ほかの App や API が付けた同じ名前の結果を受け付けない）。
     **Require branches to be up to date before merging を有効にする**。**Bypass list は空**。
   - (b) `main-require-pr`: Require a pull request before merging（承認 1、Require review from Code Owners、
     Dismiss stale approvals）、Block force pushes、Restrict deletions。
     Bypass list は Repository admin を「For pull requests only」。自分の PR は承認できないので、
     オーナーはここをバイパスしてマージする。

   #19 をマージしてから作る。main に `verify.yml` が無いうちに (a) を有効にすると、ほかの PR はチェックが走らず止まる。
   マージの前から開いている PR にチェックが出ていなければ、ブランチを更新（push）する。

   (a) はバイパスが無いので、チェックが通らないと直す PR も止まる。`verify` は main の `scripts/ci` を使うため、
   main の検証コードや `install-tools.sh` が壊れると、直す PR の `verify` も落ちる。次の順で戻す:
   1. 原因が main 側にあり、PR の中では直せないことをログで確かめる。
   2. Settings → Rules → Rulesets で `main-required-checks` を開き、Enforcement status を Disabled にして保存する。
      無効にするのはこれだけで、`main-require-pr` と `main-update-admin-only` は Active のままにする。
   3. 直す PR だけをマージする。`test` と差分は自分で確かめる。
   4. 同じ画面で Active に戻して保存する。下の「確かめ方」のルールセットのコマンドで、`rules`、`bypass_actors`、
      `include` が表のとおり残っていることを確かめ、次の PR で `verify` と `test` が走ることも確かめる。

   ジョブ名を変えるときも同じで、(a) の必須のチェックの名前を合わせて直す。
6. **マージをオーナーだけにする**: ルールセット `main-update-admin-only` は設定済みなので、作らずに中身を確かめる。
   ルールは Restrict updates だけ、Bypass list は Repository admin で、モードは `exempt`
   （このルールセットは管理者に適用されず、バイパスの操作も要らない）。`exempt` はこのルールセットの中だけに効き、
   5 の (a) と (b) は外れない。管理者以外（手順1の App を含む）は main を更新できない。
   どのルールセットの Bypass list にも App を足さない。
   例外は Renovate アプリだけで、(b) と `main-update-admin-only` に「For pull requests only」で足す
   （`renovate.json` の自動マージに要る。(a) には足さない）。足したあとは、下の表の `bypass_actors` に1件ずつ増える。
7. Settings → Actions → General の「Allow GitHub Actions to create and approve pull requests」は
   無効のままにする。

確かめ方:

```bash
gh api repos/kazumadev619-dev/fishing-infra/environments/image-update -q .deployment_branch_policy  # {"custom_branch_policies":true,"protected_branches":false}
gh api repos/kazumadev619-dev/fishing-infra/environments/image-update/deployment-branch-policies -q '.branch_policies[] | "\(.type):\(.name)"'  # branch:main
gh api repos/kazumadev619-dev/fishing-infra/rules/branches/main -q '.[].type'
for id in $(gh api repos/kazumadev619-dev/fishing-infra/rulesets -q '.[].id'); do
  gh api "repos/kazumadev619-dev/fishing-infra/rulesets/$id" \
    -q '{name, enforcement, include: .conditions.ref_name.include, bypass_actors, rules}'
done
gh api repos/kazumadev619-dev/fishing-infra/actions/permissions/workflow -q .can_approve_pull_request_reviews  # false
gh workflow run update-images.yml -R kazumadev619-dev/fishing-infra
sleep 10   # 新しい run が一覧に出るまで待つ
id=$(gh run list -R kazumadev619-dev/fishing-infra --workflow update-images.yml --event workflow_dispatch -L 1 --json databaseId -q '.[0].databaseId')
gh run watch "$id" -R kazumadev619-dev/fishing-infra --exit-status
gh run view "$id" -R kazumadev619-dev/fishing-infra --json conclusion -q .conclusion  # success。skipped は手順4が効いていない
```

ルールセットは次のとおりになる（`actor_id` 5 は Repository admin、`integration_id` 15368 は GitHub Actions）。

| name | rules の type | bypass_actors |
|---|---|---|
| `main-required-checks` | `required_status_checks`（`verify` と `test`、どちらも `integration_id` 15368。`strict_required_status_checks_policy` は `true`） | 空 |
| `main-require-pr` | `pull_request`、`non_fast_forward`、`deletion` | `actor_id` 5、`bypass_mode` は `pull_request` |
| `main-update-admin-only` | `update` | `actor_id` 5、`bypass_mode` は `exempt` |

画面では、オーナーの PR で (b) をバイパスでき、`verify` か `test` が緑でなければマージできないことを確かめる。

`apps/` にアプリが無いうちは、PR を作らずに成功する。App で PR を作れることは、
最初の署名付きタグが出たときに確かめる。

戻し方:

1. 更新を止める: `gh variable delete IMAGE_UPDATE_ENABLED -R kazumadev619-dev/fishing-infra`
2. Settings → Rules → Rulesets で `main-required-checks` と `main-require-pr` を1つずつ開き、
   Enforcement status を Disabled にして保存する。`main-update-admin-only` は、この PR の前からあるので残す。
3. 有効に戻すときは同じ画面で Active にし、「確かめ方」のコマンドで `rules`、`bypass_actors`、`include` が
   表のとおり残っていることを確かめる。

鍵が漏れた疑いがあれば、App の画面で鍵を消し、インストールを外す。
