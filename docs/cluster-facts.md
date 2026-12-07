# クラスタ実測値（2026-08-12 時点）

| 項目 | 値 |
|------|-----|
| メモリ総量 | 7.8Gi |
| メモリ空き | 6.7Gi（available） |
| CPU コア数 | 4 |
| k3s バージョン | v1.34.6+k3s1 |
| Traefik | 有効（Service `traefik` = LoadBalancer, 192.168.0.48） |
| metrics-server | 有効（`kubectl top node` が数値を返す。アイドル時 104m / 2%, 1190Mi / 14%） |
| apiserver 証明書に 127.0.0.1 | あり（SAN に `IP Address:127.0.0.1` を確認済み） |

## メモリ予算の方針

アプリ Pod のメモリ limit の合計は、(総量 − 共有の基盤と monitoring の limit − k3s/Traefik の実測) の
半分以下に収める。ローリング更新中は limit × 2 を要求するため。

## 補足

- `/etc/rancher/k3s/config.yaml` は存在せず、既定構成のまま（`--disable=traefik` 等は未設定）。
- kubectl 実行には kubeconfig の権限修正が必要だった（`/etc/rancher/k3s/k3s.yaml` は root:root 600）。
  Pi 上で以下を実行して `~/.kube/config` に複製し `KUBECONFIG` を設定済み：
  ```bash
  mkdir -p ~/.kube
  sudo cp /etc/rancher/k3s/k3s.yaml ~/.kube/config
  sudo chown $(id -u):$(id -g) ~/.kube/config
  chmod 600 ~/.kube/config
  echo 'export KUBECONFIG=~/.kube/config' >> ~/.bashrc
  ```
