#!/usr/bin/env python3
"""ghcr の新しい署名付きタグを見つけ、アプリごとに1本の PR を作る（fishing-infra#12 の 3）。

main を checkout した状態で、GH_TOKEN（GitHub App のトークン）を渡して実行する。
タグの一覧と digest は匿名で読める。
"""

import hashlib
import json
import re
import subprocess
from pathlib import Path

from verify_apps import APPS, FILES_ANNOTATION, files_sha256, load, verified

TAG = re.compile(r"sha-[0-9a-f]{7}-(\d+)-(\d+)")
MAX_CANDIDATES = 10


def run(*args, cwd=None):
    return subprocess.run(args, cwd=cwd, check=True, stdout=subprocess.PIPE, text=True).stdout.strip()


def order(tag):
    match = TAG.fullmatch(tag)
    return (int(match[1]), int(match[2])) if match else None


def pick(app, current):
    """全イメージにそろっていて署名を確かめられる最新の (tag, {name: digest})。current より古いものは選ばない。"""
    rule = APPS[app]
    common = set.intersection(*(set(run("crane", "ls", n).split()) for n in rule["images"]))
    candidates = sorted((t for t in common if order(t)), key=order, reverse=True)
    for tag in candidates[:MAX_CANDIDATES]:
        if current and order(tag) < current:
            break
        digests = {n: run("crane", "digest", f"{n}:{tag}") for n in rule["images"]}
        # 先に digest を求め、その digest を確かめて、同じ digest を書く
        if all(verified(f"{n}@{d}", rule["signer"]) for n, d in digests.items()):
            return tag, digests
    return None


def image_entries(root, app):
    """各段の kustomization.yaml の images。(ディレクトリ, name, newTag)"""
    for path in sorted((root / "apps" / app).rglob("kustomization.yaml")):
        for doc in load(path.read_text()):
            for entry in doc.get("images") or []:
                if entry["name"] in APPS[app]["images"]:
                    yield path.parent, entry["name"], entry.get("newTag", "")


FILES_LINE = re.compile(
    rf"^([ \t-]*[\"']?{re.escape(FILES_ANNOTATION)}[\"']?:[ \t]*)([\"']?)[^\s\"'#]*\2[ \t]*$", re.M)


def refresh_files_hash(root, app):
    """app/ の digest を書き換えたので、注釈 app-files-sha256 を今の値にそろえる（verify が確かめる）。
    ハッシュの計算元（app/ など）と、コメント行は書き換えない。"""
    sub = APPS[app].get("files_hash_dir")
    source = root / "apps" / app / sub if sub else None
    if not source or not source.is_dir():
        return
    now = files_sha256(source)
    for path in (p for suffix in ("*.yaml", "*.yml") for p in (root / "apps" / app).rglob(suffix)):
        if source in path.parents:
            continue
        text = path.read_text()
        new = FILES_LINE.sub(lambda m: f"{m[1]}{m[2]}{now}{m[2]}", text)
        if new != text:
            path.write_text(new)


def marker(digests):
    joined = "\n".join(f"{n}@{d}" for n, d in sorted(digests.items()))
    return f"<!-- images:{hashlib.sha256(joined.encode()).hexdigest()} -->"


def update(root, app):
    entries = list(image_entries(root, app))
    if not entries:
        return
    current = max(filter(None, (order(tag) for _, _, tag in entries)), default=None)
    picked = pick(app, current)
    if not picked:
        print(f"{app}: 採れるタグが無い")
        return
    tag, digests = picked
    for directory, name, _ in entries:
        run("kustomize", "edit", "set", "image", f"{name}:{tag}@{digests[name]}", cwd=directory)
    if not run("git", "status", "--porcelain", "--", f"apps/{app}", cwd=root):
        print(f"{app}: {tag} は適用済み")
        return
    refresh_files_hash(root, app)

    branch = f"chore/update-{app}"
    # head=<owner>:<branch> で自分のリポジトリのブランチだけを、全ページ読む。
    # gh pr list は fork の同じ名前のブランチも数え、件数に上限がある
    pages = run("gh", "api", "--paginate", "--slurp",
                "repos/{owner}/{repo}/pulls?state=all&base=main&per_page=100"
                "&head={owner}:" + branch, cwd=root)
    prs = [p for page in json.loads(pages) for p in page]
    # 閉じた PR も数える。revert や却下のあとに、同じ digest の PR を作り直し続けないため。
    # ponytail: 同じ digest をもう一度出したいときは手で PR を作る
    if any(marker(digests) in (p["body"] or "") for p in prs):
        print(f"{app}: {tag} の PR は既にある")
        return

    title = f"🚀 chore: {app} のイメージを {tag} に上げる"
    body = "\n".join(
        [marker(digests), "タグを上げる workflow が作った PR。マージがデプロイの承認になる。", ""]
        + [f"- `{n}:{tag}@{d}`" for n, d in sorted(digests.items())]
    )
    run("git", "switch", "-C", branch, cwd=root)
    run("git", "commit", "-m", title, "--", f"apps/{app}", cwd=root)
    run("git", "push", "--force", "origin", branch, cwd=root)
    opened = [p for p in prs if p["state"] == "open"]
    if opened:
        run("gh", "pr", "edit", str(opened[0]["number"]), "--title", title, "--body", body, cwd=root)
    else:
        run("gh", "pr", "create", "--base", "main", "--head", branch,
            "--title", title, "--body", body, cwd=root)
    print(f"{app}: {tag} の PR を出した")


def main(root):
    root = Path(root)
    base = run("git", "rev-parse", "HEAD", cwd=root)
    for app in APPS:
        update(root, app)
        run("git", "checkout", "--force", "--detach", base, cwd=root)


if __name__ == "__main__":
    main(Path(__file__).resolve().parents[2])
