#!/usr/bin/env python3
"""apps/ を今の状態で確かめる（fishing-infra#12 の 2、3）。

クラスタはイメージの署名を確かめないので、この確認が署名を確かめる唯一の場所になる。
暗号化ファイルの値は、失敗の出力にも出さない（public なログに残るため）。
"""

import hashlib
import json
import os
import re
import shutil
import subprocess
import sys
from collections import Counter
from pathlib import Path

import yaml

# plugin の設定はその場にも書けて、中から何でも読みにいける。アプリでは使わないので禁止する
PLUGIN_FIELDS = ("generators", "transformers", "validators")
# kustomize は欄の名前の大文字と小文字を区別しないので、つづりがこのとおりでないものは落とす
PATH_KEYS = {k.casefold(): k for k in (
    "resources", "components", "bases", "patches", "patchesJson6902", "patchesStrategicMerge",
    "replacements", "crds", "configurations", "openapi", "configMapGenerator", "secretGenerator",
    "path", "env", "envs", "files", *PLUGIN_FIELDS)}
ISSUER = "https://token.actions.githubusercontent.com"
ANNOTATION = "fishing-infra/secret-lastmodified"
FILES_ANNOTATION = "fishing-infra/app-files-sha256"
REGISTRY = "ghcr.io/kazumadev619-dev/"

# ディレクトリごとの、許すイメージと署名者の組。ここに無い apps/<名前>/ はイメージを持てない。
APPS = {
    "fishing-app": {
        "images": [REGISTRY + "fishing-app", REGISTRY + "fishing-app-migrator"],
        "signer": "https://github.com/kazumadev619-dev/FishingConditionsApp"
        "/.github/workflows/deploy.yml@refs/heads/main",
        # この Secret は、読まない Pod テンプレート（スモークテスト）にも注釈が要る
        "secret_for_all": "fishing-app-secret",
        "deployment": "fishing-app",
        # probe が DB を叩くと Neon の autosuspend が止まる（FishingConditionsApp#187）
        "probe_path": "/healthz",
        "configmap": "fishing-app-config",
        # OTEL_EXPORTER_OTLP_ENDPOINT が無いと、トレースとメトリクスが静かに送られなくなる（FishingConditionsApp#283）
        "config_keys": ["NODE_ENV", "LOG_LEVEL", "AUTH_URL", "NEXTAUTH_URL",
                        "AUTH_TRUST_HOST", "REDIS_URL", "OTEL_EXPORTER_OTLP_ENDPOINT"],
        # この段のファイル全体の sha256 を、Pod テンプレートの注釈に持つ（fishing-infra#12 の 4）
        "files_hash_dir": "app",
        # 注釈を持つ Job（スモークテスト。app/ だけを変えた PR でも流れ直す）
        "files_hash_job": "fishing-app-smoke",
        # https でないとセッション Cookie の Secure が外れる（FishingConditionsApp#134）
        "https_keys": ["AUTH_URL"],
    },
    "fishing-api": {
        "images": [REGISTRY + "fishing-api"],
        "signer": "https://github.com/kazumadev619-dev/Fishing-api"
        "/.github/workflows/deploy.yml@refs/heads/main",
        "deployment": "fishing-api",
        # /health は DB などを見ない
        "probe_path": "/health",
        "configmap": "fishing-api-config",
        "config_keys": ["PORT", "GIN_MODE", "APP_BASE_URL", "REDIS_URL"],
        "https_keys": ["APP_BASE_URL"],
    },
}


def walk(node):
    """入れ子の中の dict をすべて返す。"""
    if isinstance(node, dict):
        yield node
        node = list(node.values())
    if isinstance(node, list):
        for child in node:
            yield from walk(child)


def load(text):
    # BaseLoader: 日時などを変換せず、書いてある文字列のまま比べる
    return [d for d in yaml.load_all(text, Loader=yaml.BaseLoader) if d]


def is_manifest(path):
    # Path.suffix は、名前が拡張子だけのファイル（.yaml など）で空になる
    return path.name.lower().endswith((".yaml", ".yml", ".json")) and path.is_file()


def read_docs(path):
    text = path.read_text()
    # タブで字下げした JSON は YAML として読めないので、JSON は JSON として読む
    return [json.loads(text)] if path.name.lower().endswith(".json") else load(text)


def resource_ids(docs):
    return Counter((d.get("kind"), (d.get("metadata") or {}).get("name")) for d in docs)


def text_or_empty(value):
    """文字列でないイメージは空にして、許されていないイメージとして落とす。"""
    return value if isinstance(value, str) else ""


def images_in(docs):
    for node in walk(docs):
        for key in ("containers", "initContainers", "ephemeralContainers"):
            for container in node.get(key) or []:
                if isinstance(container, dict):
                    yield text_or_empty(container.get("image"))
        # ImageVolume（volumes[].image.reference）もイメージを取ってくる
        for volume in node.get("volumes") or []:
            if isinstance(volume, dict) and "image" in volume:
                image = volume["image"]
                yield text_or_empty(image.get("reference") if isinstance(image, dict) else None)


def repo_of(ref):
    name = ref.split("@")[0]
    return name.rsplit(":", 1)[0] if ":" in name.rsplit("/", 1)[-1] else name


def verified(ref, signer):
    return subprocess.run(
        ["cosign", "verify", "--certificate-oidc-issuer", ISSUER,
         "--certificate-identity", signer, ref],
        stdout=subprocess.DEVNULL,
    ).returncode == 0


def check_secret_files(root):
    errors = []
    files = set(root.rglob("*.enc.yaml")) | set(root.rglob("*.enc.yml"))
    files |= {p for p in (root / "apps").rglob("*") if is_manifest(p)}
    for path in sorted(files):
        name = path.relative_to(root)
        try:
            docs = read_docs(path)
        except (yaml.YAMLError, ValueError):
            errors.append(f"{name}: YAML か JSON として読めない")  # 例外の文は中身を含むので出さない
            continue
        if path.name.endswith((".enc.yaml", ".enc.yml")) and not all("sops" in d for d in docs):
            errors.append(f"{name}: sops のメタデータが無い。暗号化されていない")
        errors += check_secrets(docs, name)
    return errors


def check_secrets(docs, where):
    errors = []
    for doc in walk(docs):
        if doc.get("kind") != "Secret":
            continue
        sops = doc.get("sops") or {}
        plain = [
            key
            for field in ("data", "stringData")
            for key, value in (doc.get(field) or {}).items()
            if not str(value).startswith("ENC[AES256_GCM,")
        ]
        if plain or not sops.get("mac") or not sops.get("lastmodified"):
            errors.append(f"{where}: Secret が暗号化されていない（キー: {', '.join(plain) or '-'}）")
    return errors


def local_refs(kustomization):
    """kustomization が読みにいく先をすべて返す。"""
    refs = []
    for field in ("resources", "components", "bases", "patches", "patchesJson6902",
                  "patchesStrategicMerge", "replacements", "crds", "configurations"):
        for item in kustomization.get(field) or []:
            # patchesStrategicMerge だけは、パスの代わりに中身（複数行）を書ける
            if not (field == "patchesStrategicMerge" and "\n" in str(item)):
                refs.append(item.get("path") if isinstance(item, dict) else item)
    refs.append((kustomization.get("openapi") or {}).get("path"))
    for field in ("configMapGenerator", "secretGenerator"):
        for generator in kustomization.get(field) or []:
            refs += generator.get("envs") or []
            refs.append(generator.get("env"))
            refs += [str(f).split("=", 1)[-1] for f in generator.get("files") or []]
    return [str(r) for r in refs if r]


def ambiguous_yaml(text, docs):
    """こことkustomize で読み方が違う書き方（マージキー、明示タグ、欄の名前の大文字と小文字）があるか。"""
    return (any(isinstance(t, yaml.TagToken) for t in yaml.scan(text))
            or any(k == "<<" or PATH_KEYS.get(str(k).casefold(), k) != k
                   for node in walk(docs) for k in node))


def check_remote(root, directories):
    """リモートの参照を落とす。検証のあとで中身を差し替えられるため（kustomize build より前に見る）。"""
    errors, seen, queue = [], set(), list(directories)
    while queue:
        directory = queue.pop().resolve()
        if directory in seen:
            continue
        seen.add(directory)
        for name in ("kustomization.yaml", "kustomization.yml", "Kustomization"):
            path = directory / name
            if not path.is_file():
                continue
            where = path.relative_to(root.resolve())
            try:
                text = path.read_text()
                docs = load(text)
            except (yaml.YAMLError, UnicodeDecodeError):
                errors.append(f"{where}: YAML として読めない")
                continue
            if ambiguous_yaml(text, docs):
                errors.append(f"{where}: 使えない書き方（マージキー、明示タグ、欄の名前の大文字と小文字）")
                continue
            errors += [f"{where}: {f} は使えない" for d in docs for f in PLUGIN_FIELDS if d.get(f)]
            for ref in (r for d in docs for r in local_refs(d)):
                target = directory / ref
                # kustomize は同じ名前のローカルがあっても、github.com/ などを先にリモートと読む
                # "@" は user@host/...、"?" は git の参照の指定
                if (any(c in ref for c in ":@?") or ref.startswith("/")
                        or ref.lower().startswith("github.com/") or not target.exists()
                        or not target.resolve().is_relative_to(root.resolve())):
                    errors.append(f"{where}: リモートの参照か、リポジトリに無いパス {ref!r}")
                elif target.is_dir():
                    queue.append(target)
    return errors


def stage_dirs(root):
    """YAML があるディレクトリ。"""
    dirs = set()
    for path in (root / "apps").rglob("*"):
        if is_manifest(path) or path.name == "Kustomization":
            dirs.add(path.parent)
    return sorted(dirs)


def offline(command):
    """GitHub Actions では、ネットワークの無い名前空間で、呼んだユーザーのまま command を動かす。

    check_remote の読み方に抜けがあっても、kustomize がリモートを取れないようにする。
    ponytail: 手元（Actions の外）では切らない。sudo と unshare がある Linux のランナー前提。
    """
    if os.environ.get("GITHUB_ACTIONS") != "true":
        return command
    program = shutil.which(command[0]) or command[0]  # sudo は PATH を引き継がない
    return ["sudo", "-n", "unshare", "--net", "--",
            "setpriv", f"--reuid={os.getuid()}", f"--regid={os.getgid()}", "--clear-groups", "--",
            program, *command[1:]]


def build(root):
    """({アプリ名: build の出力の文書}, errors)"""
    apps = {}
    # リンクの先は下の走査に出ないので、置かせない
    errors = [f"{p.relative_to(root)}: シンボリックリンクは置けない"
              for p in sorted((root / "apps").rglob("*")) if p.is_symlink()]
    for directory in stage_dirs(root):
        name = directory.relative_to(root)
        # Flux は kustomization.yaml が無いと中の YAML を全部適用するので、必須にする
        if not (directory / "kustomization.yaml").is_file():
            errors.append(f"{name}: kustomization.yaml が無い")
            continue
        # kustomize が使うのは1つ目の文書だけ。リソースのファイルは resources からだけ入る
        docs = read_docs(directory / "kustomization.yaml")[:1]
        refs = {(directory / r).resolve() for d in docs for r in d.get("resources") or []}
        errors += [f"{p.relative_to(root)}: kustomization.yaml が参照していない" for p in sorted(directory.iterdir())
                   if is_manifest(p) and p.name != "kustomization.yaml" and p.resolve() not in refs]
        built = subprocess.run(offline(["kustomize", "build", str(directory)]), capture_output=True, text=True)
        if built.returncode:
            errors.append(f"{name}: kustomize build に失敗\n{built.stderr.strip()}")
            continue
        if conform(built.stdout):
            errors.append(f"{name}: kubeconform に失敗")
        output = load(built.stdout)
        lost = resource_ids(d for p in refs if p.is_file() for d in read_docs(p)) - resource_ids(output)
        errors += [f"{name}: resources の {kind}/{resource} が build の出力に無い" for kind, resource in lost]
        apps.setdefault(name.parts[1] if len(name.parts) > 1 else "", []).extend(output)
    return apps, errors


def conform(manifest):
    # Secret は sops のフィールドがあるので -strict を通らない。中身は check_secrets が見る
    return subprocess.run(
        ["kubeconform", "-strict", "-summary", "-kubernetes-version", "1.34.0", "-skip", "Secret"],
        input=manifest, text=True,
    ).returncode


def check_images(app, docs):
    errors, digests = [], {}
    rule = APPS.get(app, {"images": []})
    for ref in sorted(set(images_in(docs))):
        repo = repo_of(ref)
        match = re.fullmatch(r"[^@]+@(sha256:[0-9a-f]{64})", ref)
        if repo not in rule["images"]:
            errors.append(f"apps/{app}: 許されていないイメージ {ref}")
        elif not match:
            errors.append(f"apps/{app}: digest で固定されていない {ref}")
        else:
            digests.setdefault(repo, set()).add(match[1])
            if not verified(f"{repo}@{match[1]}", rule["signer"]):
                errors.append(f"apps/{app}: 署名を確かめられない {ref}")
    errors += [f"apps/{app}: 段の間で digest が違う {repo}" for repo, d in digests.items() if len(d) > 1]
    return errors


def pod_templates(docs):
    for doc in walk(docs):
        kind, spec = doc.get("kind"), doc.get("spec")
        if kind in ("Deployment", "StatefulSet", "DaemonSet", "Job"):
            yield doc, spec["template"]
        elif kind == "CronJob":
            yield doc, spec["jobTemplate"]["spec"]["template"]
        elif kind == "Pod":
            yield doc, doc


def check_annotations(app, docs):
    rule = APPS.get(app, {})
    stamps = {
        d["metadata"]["name"]: (d.get("sops") or {}).get("lastmodified")
        for d in walk(docs) if d.get("kind") == "Secret"
    }
    common = rule.get("secret_for_all")
    errors = []
    if common and common not in stamps:
        errors.append(f"apps/{app}: Secret {common} がどの段の build にも無い")
    for doc, template in pod_templates(docs):
        used = {common} if common else set()
        for node in walk(template.get("spec")):
            for key, field in (("secretRef", "name"), ("secretKeyRef", "name"),
                               ("secret", "secretName"), ("secret", "name")):
                if isinstance(node.get(key), dict):
                    used.add(node[key].get(field))
        actual = ((template.get("metadata") or {}).get("annotations") or {}).get(ANNOTATION)
        for secret in sorted(used & stamps.keys()):
            if actual != stamps[secret]:
                errors.append(
                    f"apps/{app}: {doc['kind']}/{doc['metadata']['name']} の注釈 {ANNOTATION} が"
                    f" {secret} の sops.lastmodified と違う"
                )
    return errors


def files_sha256(directory):
    """directory のファイル全体の sha256。
    (cd <dir> && find . -type f | LC_ALL=C sort | xargs shasum -a 256 | shasum -a 256) と同じ値。"""
    lines = "".join(
        f"{hashlib.sha256(p.read_bytes()).hexdigest()}  ./{p.relative_to(directory).as_posix()}\n"
        for p in sorted((q for q in directory.rglob("*") if q.is_file() and not q.is_symlink()),
                        key=lambda q: ("./" + q.relative_to(directory).as_posix()).encode())
    )
    return hashlib.sha256(lines.encode()).hexdigest()


def check_files_hash(root, app, docs):
    """スモークテストの Job の Pod テンプレートの注釈が、段のファイルの今のハッシュと同じか。
    config.env だけを変えた PR でも、Pod テンプレートが変わってスモークテストが流れ直すようにする。"""
    rule = APPS.get(app) or {}
    sub, job = rule.get("files_hash_dir"), rule.get("files_hash_job")
    directory = root / "apps" / app / sub if sub else None
    if not directory or not directory.is_dir():
        return []
    target = next((t for d, t in pod_templates(docs)
                   if d.get("kind") == "Job" and d["metadata"]["name"] == job), None)
    if target is None:
        return [f"apps/{app}: Job/{job} が無い（{FILES_ANNOTATION} を持たせる）"]
    seen = ((target.get("metadata") or {}).get("annotations") or {}).get(FILES_ANNOTATION)
    if seen != files_sha256(directory):
        return [f"apps/{app}: Job/{job} の注釈 {FILES_ANNOTATION} が apps/{app}/{sub}/ の今の sha256 と違う（または無い）"]
    return []


def check_workload(app, docs):
    rule = APPS.get(app)
    if not rule:
        return []
    deployment = next((d for d in docs if d.get("kind") == "Deployment"
                       and d["metadata"]["name"] == rule["deployment"]), None)
    if not deployment:
        return [f"apps/{app}: Deployment/{rule['deployment']} が無い"]
    errors = []
    containers = deployment["spec"]["template"]["spec"]["containers"]
    paths = {
        c[p]["httpGet"].get("path")
        for c in containers for p in ("startupProbe", "livenessProbe", "readinessProbe")
        if "httpGet" in (c.get(p) or {})
    }
    if paths != {rule["probe_path"]}:
        errors.append(f"apps/{app}: probe は {rule['probe_path']} だけを指す（今: {sorted(paths)}）")
    # configMapGenerator の書き間違い（files: や固定名）は静かに壊れる（FishingConditionsApp#133）
    pattern = re.escape(rule["configmap"]) + r"-[a-z0-9]{10}"
    maps = {d["metadata"]["name"]: d.get("data") or {} for d in docs
            if d.get("kind") == "ConfigMap" and re.fullmatch(pattern, d["metadata"]["name"])}
    refs = {e["configMapRef"]["name"] for c in containers for e in c.get("envFrom") or []
            if "configMapRef" in e}
    used = sorted(refs & maps.keys())
    if not used:
        return errors + [f"apps/{app}: Deployment がハッシュ付きの {rule['configmap']} を参照していない"]
    data = maps[used[0]]
    errors += [f"apps/{app}: ConfigMap に {k} が無い" for k in rule["config_keys"] if not data.get(k)]
    errors += [f"apps/{app}: {k} が https:// で始まらない" for k in rule["https_keys"]
               if not data.get(k, "").startswith("https://")]
    return errors


def verify(root):
    root = Path(root)
    errors = check_secret_files(root)
    errors += [f"{p.relative_to(root)}: .sourceignore は置けない"
               for p in sorted(root.rglob("*")) if p.name == ".sourceignore"]
    if errors:
        return errors  # 暗号化していないファイルがあるうちは build の出力をログに出さない
    errors = check_remote(root, stage_dirs(root))
    if errors:
        return errors  # kustomize にリモートを取りにいかせない
    apps, errors = build(root)
    for app, docs in sorted(apps.items()):
        errors += check_secrets(docs, f"apps/{app} の build の出力")
        errors += check_images(app, docs)
        errors += check_annotations(app, docs)
        errors += check_workload(app, docs)
        errors += check_files_hash(root, app, docs)
    return errors


if __name__ == "__main__":
    # CI は main の版のこのスクリプトで、PR の checkout を引数に渡して確かめる
    found = verify(Path(sys.argv[1]).resolve() if len(sys.argv) > 1 else Path(__file__).resolve().parents[2])
    for message in found:
        print(f"NG: {message}")
    print(f"{len(found)} 件の失敗" if found else "OK")
    sys.exit(1 if found else 0)
