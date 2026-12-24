# fishing-api の Secret を暗号化して足す（オーナーが実行する）

[fishing-infra#17](https://github.com/kazumadev619-dev/fishing-infra/issues/17)（設計は #12 の 2 章）。
値を扱う作業はすべてオーナーが、自分の Mac の自分の端末で行う。
**Claude Code の `!`、エージェントの端末、画面共有中の端末では実行しない。** エージェントや bot に値を貼らない。

## 始める前の条件

次が main に入っていること（2026-12-07 時点）。

1. #14 の【承認】: クラスタの age 鍵を作り、`.sops.yaml` の**先頭**に `apps/` 用のルールを足した PR
   （#23 の `clusters/pi/README.md` の手順 5・6）。**main に入った**（`.sops.yaml` の先頭に `apps/` のルールがある）
2. #19（`apps/` の検証の CI）。**main に入った**（`scripts/ci/verify_apps.py`）
3. #10（`apps/fishing-api/`）。**main に入った**
4. #25（`clusters/pi/README.md` の「fishing-api の段 1〜3 を適用する」）。**main に入った**（適用は #25 の手順。この文書の手順は #25 の適用の前に済ませる）

ほかに要るもの

- `sops`（3.9.0 以降）、`jq`（1.6 以降）、`ruby`、`openssl`、`kustomize`、`gh`
- 開発者の age 鍵
- FishingConditionsApp の clone
- Neon の `fishing_app_rw` とオーナーのロールの接続文字列

## 暗号化ファイルを入れる PR

| ファイル | 入れる PR |
|---|---|
| `apps/fishing-api/secrets/secret.enc.yaml`、`migrate-secret.enc.yaml` | main から作る新しい PR（#17 の Secret の PR）。#25 の適用の前にマージする |
| `apps/fishing-app/secrets/secret.enc.yaml` | #16 の `apps/fishing-app/` を足す PR |

`apps/` 用のルールが main に入る前には暗号化しない。クラスタの鍵が受取人に入らず、Flux が復号できない。
#10 の PR には入れていない（マニフェストのレビューと、オーナーが値を扱う作業を分ける）。

## キーの一覧

`fishing-api-secret`（`secrets/secret.enc.yaml`）

| キー | 意味 | 入手元 |
|---|---|---|
| `DATABASE_URL` | アプリの DB 接続。`fishing_app_rw` の **pooled**（ホスト名に `-pooler` が付く）。`sslmode=verify-full` | Neon のコンソール（手で貼る） |
| `JWT_ACCESS_SECRET` | アクセストークンの署名鍵。段9 まで使わないが、無いと起動しない | 手順の中で乱数を作る |
| `JWT_REFRESH_SECRET` | リフレッシュトークンの署名鍵（上とは別の値） | 同上 |
| `INTERNAL_TOKEN_SECRET` | Next が Go を呼ぶ内部トークンの鍵。32 バイト以上。**Next の Secret と同じ値** | 手順 A のファイルから写す |
| `OPENWEATHER_API_KEY` | OpenWeather の API キー | Next の Secret の `OPENWEATHERMAP_API_KEY`（名前が違う）から写す |
| `GOOGLE_MAPS_API_KEY` | Google Maps の API キー。場所の検索に使う | Next の Secret の `GOOGLE_MAPS_API_KEY`（同じ名前）から写す |

`fishing-api-migrate-secret`（`secrets/migrate-secret.enc.yaml`）

| キー | 意味 | 入手元 |
|---|---|---|
| `DATABASE_URL_DIRECT` | migration（goose）の接続。オーナーのロールの **direct**（`-pooler` が付かない）。`sslmode=verify-full` | Neon のコンソール（手で貼る） |

- 接続文字列は、Neon が出すものをそのまま貼る。手順 B がメモリ上で `sslmode=require` を `sslmode=verify-full` に直し、
  `channel_binding=require` を外す（Go の pgx がこの指定を受け付けるかは確かめていない）。手では直さない。
- `sslaccept`（Prisma 用）が付いた文字列は使わない。手順 B が `NG` にする。
- `fishing-api-secret` の6つはどれも必須。無いとき、空文字や空白だけのときは、fishing-api が起動しない。
  `OPENWEATHER_API_KEY` と `GOOGLE_MAPS_API_KEY` が必須になるのと、空白だけの値を未設定として扱うのは、
  [Fishing-api#108](https://github.com/kazumadev619-dev/Fishing-api/pull/108) を含むイメージから。
- `RESEND_API_KEY` は必須ではないので、今は入れない。

`fishing-app-secret`（#16。Next）は、FishingConditionsApp の `k8s/secret.enc.yaml` を丸ごと受取人を替えて移す。
キーは手で入れ直さない。足すのは `INTERNAL_TOKEN_SECRET` だけ（元のファイルに無い場合）。

## 手順

fishing-infra の clone のルートに `cd` してから、`bash --norc` を起動する。手順 0 から D の最後の `exit` まで、**同じ bash** で行う。
次の1行だけを先に実行する（後ろのコマンドとまとめて貼らない）。

```sh
bash --norc
```

値は平文のファイル、コマンドの引数、シェルの履歴、画面に出ない。bash のメモリとパイプだけを通る。
子プロセスの環境変数にも出ないが、それは手順 0 が値の変数を export 済みでない状態にした場合に限る。親シェルで定義済みの変数があると（export 済みなら）、同じ名前の値が子プロセスの環境に出うる。
`sops edit` は使わない（編集の間、平文の一時ファイルができる）。

### 0. 関数を読み込む

下の長いブロックは**貼らない**（macOS の bash 3.2 では、貼ると崩れて構文エラーになる）。
起動した bash で次を実行し、ブロックをファイルに取り出して読み込む。定義するだけで、何も実行されない。

```sh
ruby -e 'b = File.read("docs/fishing-api-secrets.md").split(/^### 0\./)[1].split("```bash\n")[1].split("```")[0]; File.write("/tmp/fishing-step0.sh", b)'
bash -n /tmp/fishing-step0.sh && source /tmp/fishing-step0.sh
declare -F | wc -l
rm /tmp/fishing-step0.sh
```

`declare -F | wc -l` が `11`（定義された関数の数）なら成功。
`11` でなければ先に進まず、`exit` して、新しい `bash --norc` で手順 0 からやり直す。

ブロックの先頭は、値の変数（`DATABASE_URL` など）が親シェルで定義済みなら、名前だけ出して解除する（値は出さない）。
解除できないとき（readonly）は `NG` を出し、**関数を 1 つも定義しない**。ブロック全体が 1 つの `if` になっている。
bash でないときも同じく何も定義しない。`NG` が出たら、手順 A 以降には進まず、新しい `bash --norc` を起動して手順 0 からやり直す。

```bash
if [ -z "${BASH_VERSION:-}" ]; then
  echo 'NG: bash でない。bash --norc を起動して、手順 0 を読み込み直す。何も定義していない' >&2
else
  set +x +H
  set +o history
  unset HISTFILE
  _bad=
  for n in DATABASE_URL DATABASE_URL_DIRECT JA JR INTERNAL OW GM T json src has v a b ts K; do
    if eval "[ -n \"\${$n+x}\" ]"; then
      if unset "$n" 2>/dev/null; then echo "解除: ${n}（親シェルで定義済み）" >&2
      else echo "NG: ${n} を解除できない（readonly）" >&2; _bad=1; fi
    fi
  done
  unset n
  if [ -n "$_bad" ]; then
    unset -f need_rule seal get make_app_secret ask check_url make_api_secrets add_maps_key check_enc check_same_token wire_api_secrets
    echo 'NG: ここで止める。何も定義していない。新しい bash（bash --norc）を起動して、手順 0 からやり直す' >&2
  else
    unset _bad
    export SOPS_AGE_KEY_FILE="${SOPS_AGE_KEY_FILE:-$HOME/.config/sops/age/keys.txt}"
    APP=apps/fishing-app/secrets/secret.enc.yaml
    API=apps/fishing-api/secrets/secret.enc.yaml
    MIG=apps/fishing-api/secrets/migrate-secret.enc.yaml

    need_rule() {
      ruby -ryaml -e 'exit YAML.load_file(".sops.yaml")["creation_rules"][0]["path_regex"].to_s.start_with?("^apps/")' ||
        { echo 'NG: .sops.yaml の先頭のルールが apps/ 用でない' >&2; return 1; }
    }

    # サブシェルにして、trap を呼び出し元に残さない
    seal() (
      tmp="$1.tmp"
      trap 'rm -f "$tmp"' EXIT
      trap 'exit 129' HUP; trap 'exit 130' INT; trap 'exit 143' TERM
      mkdir -p "$(dirname "$1")" || exit 1
      sops encrypt --filename-override "$1" --input-type json --output-type yaml /dev/stdin > "$tmp" ||
        { echo "NG: $1 を暗号化できない。置き換えていない" >&2; exit 1; }
      # ruby のエラー文には値が入りうるので捨てる
      out=$(check_enc "$tmp" 2>/dev/null) ||
        { printf '%s\n' "$out" "NG: $1 の暗号化の結果が正しくない。置き換えていない" >&2; exit 1; }
      mv "$tmp" "$1"
    )

    get() {
      sops -d --output-type json "$1" |
        K="$2" jq -j '.stringData[env.K] // (.data[env.K] // empty | @base64d)' 2>/dev/null ||
        { echo "NG: $1 の $2 を読めない" >&2; return 1; }
    }

    make_app_secret() (
      set -euo pipefail
      need_rule
      src=$(git -C "$1" show origin/main:k8s/secret.enc.yaml)
      json=$(printf '%s\n' "$src" | sops -d --input-type yaml --output-type json /dev/stdin)
      has=$(printf '%s' "$json" | jq -r '(.stringData.INTERNAL_TOKEN_SECRET // .data.INTERNAL_TOKEN_SECRET // "") != ""')
      T=
      if [ "$has" = false ]; then
        if [ -f "$API" ]; then T=$(get "$API" INTERNAL_TOKEN_SECRET); else T=$(openssl rand -base64 48 | tr -d '\n'); fi
        [ -n "$T" ]
      fi
      printf '%s' "$json" |
        jq --rawfile t <(printf '%s' "$T") 'if $t == "" then . else .stringData.INTERNAL_TOKEN_SECRET = $t end' |
        seal "$APP"
      echo "OK: $APP"
    )

    ask() {
      printf '%s: ' "$1" >&2
      IFS= read -rs "$1"
      echo >&2
      local v
      eval "v=\${$1}"
      v="${v/sslmode=require/sslmode=verify-full}"
      v="${v/\?channel_binding=require&/?}"
      v="${v/&channel_binding=require/}"
      printf -v "$1" '%s' "$v"
    }

    check_url() {
      local v host re='[?&]sslmode=verify-full(&|$)'
      eval "v=\${$1}"
      host="${v#*@}"; host="${host%%[/?]*}"
      [[ $v == postgres://* || $v == postgresql://* ]] || { echo "NG: $1 が postgresql:// で始まらない" >&2; return 1; }
      [[ $v != *[[:space:]\'\"]* ]] || { echo "NG: $1 に空白か引用符がある" >&2; return 1; }
      [[ $v =~ $re ]] || { echo "NG: $1 の sslmode が verify-full でない" >&2; return 1; }
      [[ $v != *sslaccept* ]] || { echo "NG: $1 に sslaccept がある" >&2; return 1; }
      [[ $v != *channel_binding* ]] || { echo "NG: $1 に channel_binding がある" >&2; return 1; }
      case "$2:$host" in
        pooled:*-pooler*) ;;
        direct:*-pooler*|pooled:*) echo "NG: $1 は $2 の接続でない" >&2; return 1 ;;
      esac
    }

    make_api_secrets() (
      set -euo pipefail
      trap 'pbcopy < /dev/null' EXIT
      unset DATABASE_URL DATABASE_URL_DIRECT
      need_rule
      [ -f "$APP" ] || { echo "NG: $APP が無い（手順 A）" >&2; exit 1; }
      INTERNAL=$(get "$APP" INTERNAL_TOKEN_SECRET)
      OW=$(get "$APP" OPENWEATHERMAP_API_KEY)
      GM=$(get "$APP" GOOGLE_MAPS_API_KEY)
      [ "$(printf '%s' "$INTERNAL" | wc -c)" -ge 32 ] && [[ $INTERNAL == *[![:space:]]* ]] ||
        { echo 'NG: INTERNAL_TOKEN_SECRET が 32 バイト未満か、無いか、空白だけ' >&2; exit 1; }
      [[ $OW == *[![:space:]]* ]] || { echo 'NG: OPENWEATHERMAP_API_KEY が無いか空白だけ' >&2; exit 1; }
      [[ $GM == *[![:space:]]* ]] || { echo 'NG: GOOGLE_MAPS_API_KEY が無いか空白だけ' >&2; exit 1; }
      ask DATABASE_URL; check_url DATABASE_URL pooled
      ask DATABASE_URL_DIRECT; check_url DATABASE_URL_DIRECT direct
      JA=$(openssl rand -base64 48 | tr -d '\n')
      JR=$(openssl rand -base64 48 | tr -d '\n')
      [ -n "$JA" ] && [ -n "$JR" ]

      jq -n --rawfile db <(printf '%s' "$DATABASE_URL") --rawfile ja <(printf '%s' "$JA") \
        --rawfile jr <(printf '%s' "$JR") --rawfile it <(printf '%s' "$INTERNAL") \
        --rawfile ow <(printf '%s' "$OW") --rawfile gm <(printf '%s' "$GM") '{
        apiVersion: "v1", kind: "Secret", type: "Opaque",
        metadata: {name: "fishing-api-secret", namespace: "fishing"},
        stringData: {
          DATABASE_URL: $db, JWT_ACCESS_SECRET: $ja, JWT_REFRESH_SECRET: $jr,
          INTERNAL_TOKEN_SECRET: $it, OPENWEATHER_API_KEY: $ow,
          GOOGLE_MAPS_API_KEY: $gm}}' | seal "$API"

      jq -n --rawfile db <(printf '%s' "$DATABASE_URL_DIRECT") '{
        apiVersion: "v1", kind: "Secret", type: "Opaque",
        metadata: {name: "fishing-api-migrate-secret", namespace: "fishing"},
        stringData: {DATABASE_URL_DIRECT: $db}}' | seal "$MIG"
      echo "OK: $API $MIG"
    )

    add_maps_key() (
      set -euo pipefail
      need_rule
      GM=$(get "$APP" GOOGLE_MAPS_API_KEY)
      [[ $GM == *[![:space:]]* ]] || { echo 'NG: GOOGLE_MAPS_API_KEY が無いか空白だけ' >&2; exit 1; }
      json=$(sops -d --output-type json "$API")
      json=$(printf '%s' "$json" | jq --rawfile gm <(printf '%s' "$GM") '.stringData.GOOGLE_MAPS_API_KEY = $gm')
      printf '%s' "$json" | seal "$API"
      echo "OK: $API"
    )

    check_enc() {
      ruby -ryaml -e '
        rule = YAML.load_file(".sops.yaml")["creation_rules"][0]
        abort "NG: .sops.yaml の先頭のルールが apps/ 用でない" unless rule["path_regex"].start_with?("^apps/")
        want = rule["age"].split(",").map(&:strip).sort
        ok = true
        ARGV.each do |f|
          d = YAML.load_file(f)
          s = d["sops"] || {}
          vals = %w[data stringData].flat_map { |k| (d[k] || {}).to_a }
          puts "#{f}: #{d["metadata"]["name"]} (#{d["metadata"]["namespace"]})"
          vals.each { |k, _| puts "  #{k}" }
          plain = vals.reject { |_, v| v.to_s.start_with?("ENC[AES256_GCM,") }.map(&:first)
          got = (s["age"] || []).map { |a| a["recipient"] }.sort
          bad = []
          bad << "キーが無い" if vals.empty?
          bad << "暗号化されていないキー: #{plain.join(" ")}" unless plain.empty?
          bad << "受取人が .sops.yaml の先頭のルールと違う" unless got == want
          bad << "mac か lastmodified が無い" unless s["mac"].to_s.start_with?("ENC[AES256_GCM,") && s["lastmodified"]
          ok &&= bad.empty?
          puts bad.empty? ? "  OK" : "  NG: #{bad.join(" / ")}"
        end
        exit ok
      ' "$@"
    }

    check_same_token() (
      set -euo pipefail
      a=$(get "$APP" INTERNAL_TOKEN_SECRET); b=$(get "$API" INTERNAL_TOKEN_SECRET)
      if [ -n "$a" ] && [ "$a" = "$b" ]; then echo 'INTERNAL_TOKEN_SECRET OK'; else echo 'INTERNAL_TOKEN_SECRET NG'; exit 1; fi
    )

    wire_api_secrets() (
      set -euo pipefail
      d=apps/fishing-api
      sed -i.bak -e 's/^resources: \[\]$/resources:/' -e 's/^#  - /  - /' "$d/secrets/kustomization.yaml"
      rm "$d/secrets/kustomization.yaml.bak"
      for pair in "$API:$d/app/deployment.yaml" "$MIG:$d/db-migrate/job.yaml"; do
        ts=$(sed -nE 's/^ *lastmodified: *"?([^"]+)"?$/\1/p' "${pair%%:*}")
        [ -n "$ts" ]
        sed -i.bak -E "s|(fishing-infra/secret-lastmodified: ).*|\1\"$ts\"|" "${pair#*:}"
        rm "${pair#*:}.bak"
      done
    )
  fi
fi
```

### A. Next の Secret を移す（#16 と共通）

`INTERNAL_TOKEN_SECRET` の元になるので、先に行う。FishingConditionsApp のファイルは変えない。

```bash
git switch main && git pull
git -C ../FishingConditionsApp fetch origin
make_app_secret ../FishingConditionsApp
check_enc "$APP"
```

`../FishingConditionsApp` は clone の場所に合わせる。`check_enc` の出力の1行目が
`apps/fishing-app/secrets/secret.enc.yaml: fishing-app-secret (fishing)`（Secret の名前と namespace）で、キー名に `INTERNAL_TOKEN_SECRET`、
`OPENWEATHERMAP_API_KEY`、`GOOGLE_MAPS_API_KEY` があり、`OK` であること。

`apps/fishing-app/` のファイルは **#17 の PR に入れない**。#16 の PR を作るまで、この clone に未追跡のまま残す
（`git add -A` を使わない）。#16 の PR を作るときに A をもう一度流すと、その時点の Next の値になる。
流し直すときは、`INTERNAL_TOKEN_SECRET` は fishing-api のファイルから写る。

### B. fishing-api の Secret を作る

```bash
git switch -c 'feat/#17_fishing-api-secrets'
make_api_secrets
```

2回聞かれる（`DATABASE_URL`、`DATABASE_URL_DIRECT`）。Neon からコピーして貼り、Enter を押す。
Neon の画面で **Connect** を押し、Database は `neondb` にして、次のとおりに選ぶ。

| 聞かれる順 | Role | Connection pooling | ホスト名 |
|---|---|---|---|
| 1本目 `DATABASE_URL` | `fishing_app_rw` | オン | `-pooler` が付く |
| 2本目 `DATABASE_URL_DIRECT` | `neondb_owner` | オフ | `-pooler` が付かない |

**Show password は押さない。** コピーのボタンでコピーする。
入力は表示されない。`make_api_secrets` は `OK` でも `NG` でも、終わるときにクリップボードを消す。
クリップボードの履歴を残すアプリを使っていれば、そちらも消す。`OK:` が出たら、ファイルをつなぐ。

```bash
wire_api_secrets
```

`NG` が出たら、原因を直して `make_api_secrets` を流し直す（接続文字列は Neon からコピーし直す）。

### C. 確認（キー名と OK / NG だけが出る）

```bash
check_enc "$API"
check_enc "$MIG"
check_same_token
kustomize build apps/fishing-api/secrets | grep -E '^  name:'
grep -n 'secret-lastmodified:' apps/fishing-api/app/deployment.yaml apps/fishing-api/db-migrate/job.yaml
git status --short
```

- `check_enc` のキー名が「キーの一覧」のとおりで、2ファイルとも `OK`
- `INTERNAL_TOKEN_SECRET OK`
- Secret の名前が `fishing-api-secret` と `fishing-api-migrate-secret`
- 注釈が `unset` でなく、時刻になっている
- 変わったのは次の5ファイルだけ（ほかに未追跡の `apps/fishing-app/`）
  - `apps/fishing-api/secrets/secret.enc.yaml`
  - `apps/fishing-api/secrets/migrate-secret.enc.yaml`
  - `apps/fishing-api/secrets/kustomization.yaml`
  - `apps/fishing-api/app/deployment.yaml`
  - `apps/fishing-api/db-migrate/job.yaml`
- `*.enc.yaml.tmp` と `*.yaml.bak`（途中で止めた残り）が出ていても、D の1行目で消える

### D. コミットと PR

```bash
find apps/fishing-api -type f \( -name '*.enc.yaml.tmp' -o -name '*.yaml.bak' \) -delete
git add apps/fishing-api
git commit -m '🔒️ feat: fishing-api の Secret を足す #17'
git push -u origin 'feat/#17_fishing-api-secrets'
gh pr create --draft --fill
exit
```

最後の `exit` で bash を終える。PR で `verify` の CI が成功することを確かめる。

適用は #25 の `clusters/pi/README.md`「fishing-api の段 1〜3 を適用する」（空の Secret を先に作り、
段1の Flux が値を入れる）。適用したあとの `sslmode` と `INTERNAL_TOKEN_SECRET` の確認は
`apps/fishing-api/README.md`。`sops -d` の出力を `kubectl apply` に渡さない。
`apps/fishing-api/README.md` の「Secret」の節は、この文書への参照にしてある。

本番の `fishing-app-secret` に `INTERNAL_TOKEN_SECRET` が入るのは、#16 の切り替えのときである。
それまでは、`apps/fishing-api/README.md` の2つの Secret の比較は `NG` になる。Next が Go への中継を
使い始める前にそろえる。

## 値を直すとき

`sops set` と `sops edit` は使わない（値が引数か一時ファイルに出る）。`bash --norc` を起動して手順 0 を行い、新しいブランチで
`make_api_secrets` → `wire_api_secrets` を流し直し、C と D を行う。JWT の2つは新しい値になる
（段9 までは使っていない）。`INTERNAL_TOKEN_SECRET`、`OPENWEATHER_API_KEY`、`GOOGLE_MAPS_API_KEY` は `$APP` から写るので、
手元に `$APP` が無ければ、先に A を流す（#16 のマージのあとは main にある。A は流さない）。

## `GOOGLE_MAPS_API_KEY` を足すとき

`secrets/secret.enc.yaml` を `GOOGLE_MAPS_API_KEY` なしで作ってある場合に行う。`add_maps_key` が、値を `$APP` から写して
このキーだけを足す。ほかの5つの値と `migrate-secret.enc.yaml` は変わらない。手では何も入力しない。

**このキーを足した PR が main に入るまで、Fishing-api#108 を含むイメージに上げる PR をマージしない。**
イメージを上げる PR（今は #34）は、`Update images` が #108 を含むタグに書き換えることがある。前に見たタグが #108 より前でも、マージしない。

1. main を最新にして、キーが入っているかを名前だけで確かめる（復号しない）。`1` なら入っているので、2〜4 は要らない。

   ```bash
   git switch main && git pull
   grep -cE '^ +GOOGLE_MAPS_API_KEY:' apps/fishing-api/secrets/secret.enc.yaml
   ```

2. 次の1行だけを先に実行して、bash を起動する（Mac の端末の初めのシェルは zsh）。

   ```sh
   bash --norc
   ```

   起動した bash で手順 0 を行い、関数を読み込む。4 の最後の `exit` まで、同じ bash で行う。
   続けて、新しいブランチを作ってキーを足す。途中でやめて同じ名前のブランチが残っていても、`-C` が main から作り直す。

   ```bash
   git switch -C feat/fishing-api-google-maps-key
   add_maps_key
   ```

   `OK:` が出たら 3 に進む。`NG` かエラーで止まったときは、ファイルは変わっていない。原因を直して `add_maps_key` を流し直す。

3. 注釈をそろえて、確かめる。`add_maps_key` を流し直したときは、ここも流し直す。

   ```bash
   wire_api_secrets
   check_enc "$API"
   check_same_token
   git status --short
   ```

   - `check_enc` のキー名が「キーの一覧」の6つで、`OK`
   - `INTERNAL_TOKEN_SECRET OK`
   - 変わったのは `apps/fishing-api/secrets/secret.enc.yaml` と `apps/fishing-api/app/deployment.yaml` の2ファイルだけ

4. コミットして、PR を作る（D のコマンドは #17 用なので使わない）。

   ```bash
   find apps/fishing-api -type f \( -name '*.enc.yaml.tmp' -o -name '*.yaml.bak' \) -delete
   git add apps/fishing-api
   git commit -m '🔒️ feat: fishing-api の Secret に GOOGLE_MAPS_API_KEY を足す'
   git push -u origin feat/fishing-api-google-maps-key
   gh pr create --draft --fill
   exit
   ```

   最後の `exit` で bash を終える。PR で `verify` の CI が成功することを確かめる。

5. キーを足した PR が main に入ってから、イメージを上げる PR をマージする。段1〜3を適用したあとなら、マージの前に Pi で
   `kubectl -n flux-system get kustomizations.kustomize.toolkit.fluxcd.io` で、段1〜3がキーを足したコミットで Ready になったことも確かめる。

## 戻し方

コマンドは、fishing-infra の clone のルートで実行する。

| 状態 | 戻し方 |
|---|---|
| 途中で止めて `*.enc.yaml.tmp` か `*.yaml.bak` が残った | `find apps/fishing-api apps/fishing-app/secrets -type f \( -name '*.enc.yaml.tmp' -o -name '*.yaml.bak' \) -delete`。そのあと、下の行に進む |
| コミットの前（暗号化ファイルが main にあるとき） | `git restore -SW apps/fishing-api` だけ。`git add` の前でもあとでも戻る。`rm` はしない |
| コミットの前（最初の追加のとき） | `git restore -SW apps/fishing-api && rm -f apps/fishing-api/secrets/secret.enc.yaml apps/fishing-api/secrets/migrate-secret.enc.yaml`。A のファイルは `rm -f apps/fishing-app/secrets/secret.enc.yaml` |
| コミットしたが push の前 | `git switch main` のあと `git branch -D <ブランチ名>` |
| push したが未マージ | PR を閉じる。`git switch main` のあと `git branch -D <ブランチ名>` で手元のブランチを、`git push origin --delete <ブランチ名>` でリモートのブランチを消す。push した暗号文は public に残りうる |
| マージしたが段1は未適用 | PR を revert する |
| 適用したあと（値を直した PR を戻す） | `clusters/pi/README.md` の「止める」の手順で3件を suspend してから、PR を revert する。Flux が revert のコミットを取り込んだら、同じ README の「手順」のとおり、段1から順に suspend を外す |
| 適用したあと（最初の追加を取り下げる） | 下の「適用したあとに最初の追加を取り下げる」の順で行う |
| 適用したあと（`GOOGLE_MAPS_API_KEY` を足した PR を戻す） | 下の「適用したあとに `GOOGLE_MAPS_API_KEY` を足した PR を戻す」の順で行う。suspend はしない |

### 適用したあとに最初の追加を取り下げる

まだ誰も fishing-api を使っていないときに限る。オーナーが行う。`kubectl` は Pi で実行する。

1. `clusters/pi/README.md` の「止める」の手順で、3件を suspend する。
2. Secret の PR を revert する。あとから Secret を変えた PR（`GOOGLE_MAPS_API_KEY` を足した PR など）があれば、
   新しいものから順に revert し、最初の追加の PR を最後にする。先に最初の追加の PR を revert すると衝突する。
   段1は `prune: false` なので、クラスタの Secret は残る。残しておくなら、3 は要らない。
3. Secret を消す場合は、先に Deployment を 0 にして、Pod が無くなってから消す。

   ```bash
   kubectl -n fishing scale deploy/fishing-api --replicas=0
   kubectl -n fishing get pods -l app.kubernetes.io/name=fishing-api   # Pod が無くなるまで待つ
   ```

   ```bash
   kubectl -n fishing delete secret fishing-api-secret fishing-api-migrate-secret
   ```

もう一度入れるときは、次の順で行う。1 の PR がすべて main に入るまで、suspend は外さない。

1. Secret の PR をもう一度 main に入れる。上の手順 2 で `GOOGLE_MAPS_API_KEY` を足した PR なども revert した場合は、
   最初の追加、そのあとの PR の順（古いものから順）に、一緒に入れ直す。
2. 上の手順 3 で Secret を消した場合は、suspend を外す前に、空の Secret を作る。Flux の Role は Secret を新しく作れない。

   ```bash
   kubectl -n fishing create secret generic fishing-api-secret
   kubectl -n fishing create secret generic fishing-api-migrate-secret
   ```

3. Flux が 1 の最後のコミットを取り込んでから、`clusters/pi/README.md` の「段1（Secret）」から順に suspend を外す。
   Deployment の数は、段3で Flux が定義の `replicas: 1` に戻す。

### 適用したあとに `GOOGLE_MAPS_API_KEY` を足した PR を戻す

Fishing-api#108 を含むイメージが動いている間にこの PR だけを revert すると、新しい Pod が起動しない。先にイメージを戻す。
3件とも suspend しない。止めると、イメージも Secret も戻らない。#108 より前のイメージはこのキーが無くても起動するので、
Secret が先に変わってもよい。3件のどれかが suspend 中なら、始める前に `clusters/pi/README.md` の「手順」のとおり、段1から順に外す。

1. `db-migrate/` と `app/` の `images` を、#108 より前の同じタグと digest に戻す PR を作り、マージする。
   #108 を含むイメージが一度も main に入っていなければ、3 に進む。
2. Pi で、3件とも 1 のコミットで `Ready` が `True` になり、Pod が入れ替わったことを確かめる。確かめるまで 3 に進まない。

   ```bash
   kubectl -n flux-system get kustomizations.kustomize.toolkit.fluxcd.io
   kubectl -n fishing rollout status deploy/fishing-api
   kubectl -n fishing get deploy fishing-api -o jsonpath='{.spec.template.spec.containers[0].image}{"\n"}'
   ```

3. キーを足した PR を revert する PR を作り、マージする。Flux が段1で Secret を、段3で Pod を入れ替える。
4. Pi で、3件とも 3 のコミットで `Ready` が `True` になったことと、クラスタの Secret からキーが消えたことを確かめる
   （キー名だけを出す）。`GOOGLE_MAPS_API_KEY` が出ず、残りの5つが出れば終わり。

   ```bash
   kubectl -n flux-system get kustomizations.kustomize.toolkit.fluxcd.io
   kubectl -n fishing rollout status deploy/fishing-api
   kubectl -n fishing get secret fishing-api-secret -o go-template='{{range $k,$v := .data}}{{$k}}{{"\n"}}{{end}}'
   ```

5. キーをもう一度足した PR が main に入るまで、#108 を含むイメージに上げる PR をマージしない。

平文の値か age の秘密鍵が漏れた場合は、revert では戻らない。Neon のパスワード、OpenWeather と Google Maps のキー、
乱数の鍵を作り直す。
