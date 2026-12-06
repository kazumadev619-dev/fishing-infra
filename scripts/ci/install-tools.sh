#!/usr/bin/env bash
# CI で使う道具を、版と SHA256（linux arm64）を固定して入れる。版を上げるときは一緒に書き換える。
set -euo pipefail

dest="$(mktemp -d)"

fetch() { # <出力> <SHA256> <URL>
  curl -fsSL --retry 3 --retry-all-errors -o "$dest/$1" "$3"
  echo "$2  $dest/$1" | sha256sum -c -
}

fetch kustomize.tar.gz 9867b76482cfc6d25b546abc1d2b5a32bd137505aba640649b4b378f64f6d68f \
  https://github.com/kubernetes-sigs/kustomize/releases/download/kustomize%2Fv5.8.3/kustomize_v5.8.3_linux_arm64.tar.gz
fetch kubeconform.tar.gz 1f53fc8e81258197a35e8603054162a5af1de8c5af13746c71ab680d9534ed87 \
  https://github.com/yannh/kubeconform/releases/download/v0.8.0/kubeconform-linux-arm64.tar.gz
fetch cosign bbb2ebc765f483cf9fac42da8763dddc2b55b350ee12ea0c44a520a6d6d52334 \
  https://github.com/sigstore/cosign/releases/download/v3.1.6/cosign-linux-arm64
fetch crane.tar.gz 898c0cff975f898a33e8c4580bdafb0e7c02c7faa33374e946762f97c4ab7110 \
  https://github.com/google/go-containerregistry/releases/download/v0.22.1/go-containerregistry_Linux_arm64.tar.gz

mkdir "$dest/bin"
tar xzf "$dest/kustomize.tar.gz" -C "$dest/bin" kustomize
tar xzf "$dest/kubeconform.tar.gz" -C "$dest/bin" kubeconform
tar xzf "$dest/crane.tar.gz" -C "$dest/bin" crane
install -m 0755 "$dest/cosign" "$dest/bin/cosign"
echo "$dest/bin" >> "$GITHUB_PATH"
