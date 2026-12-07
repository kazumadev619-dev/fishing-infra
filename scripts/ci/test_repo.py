"""このリポジトリの定義が守る決まり。#19 の Verify の test ジョブ（unittest discover -s scripts/ci）が走らせる。

暗号化ファイルは値を読まず、失敗の出力にも出さない（public なログに残るため）。
"""

import json
import os
import re
import shutil
import subprocess
import tempfile
import unittest
from pathlib import Path

import yaml

ROOT = Path(__file__).resolve().parents[2]


def load(path):
    return [d for d in yaml.safe_load_all((ROOT / path).read_text()) if d]


def tracked(*patterns):
    out = subprocess.run(["git", "ls-files", "-z", "--", *patterns], cwd=ROOT,
                         capture_output=True, text=True, check=True).stdout
    return [p for p in out.split("\0") if p]


class ApplyScripts(unittest.TestCase):
    # CI から cloudflared を壊すと、CI 自身がクラスタに届かなくなる
    def test_refuse_to_run_in_ci(self):
        with tempfile.TemporaryDirectory() as bin_dir:
            # kubectl などが無い PATH で走らせる。ガードが壊れてもクラスタには触れない
            os.symlink(shutil.which("dirname"), Path(bin_dir, "dirname"))
            for script in ("bootstrap.sh", "scripts/install-monitoring.sh"):
                with self.subTest(script):
                    done = subprocess.run([shutil.which("bash"), str(ROOT / script)], capture_output=True,
                                          text=True, env={"PATH": bin_dir, "CI": "true"})
                    self.assertNotEqual(done.returncode, 0)
                    self.assertIn("CI からは実行しない", done.stdout + done.stderr)

    def test_shellcheck(self):
        done = subprocess.run(["shellcheck", *tracked("*.sh")], cwd=ROOT, capture_output=True, text=True)
        self.assertEqual(done.returncode, 0, done.stdout + done.stderr)


# curl の代わり。引数と、PUT する本文を記録する
FAKE_CURL = """#!/usr/bin/env bash
cat > /dev/null   # -H @- の Authorization
printf '%s\\n' "$*" >> "$LOG/args"
for a in "$@"; do
  case $a in
    @/*) cat "${a#@}" >> "$LOG/bodies" ;;
    */api/folders) echo "$FOLDERS" ;;
  esac
done
"""


class ImportAlerts(unittest.TestCase):
    def run_import(self, folders):
        tmp = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, tmp)
        (tmp / "curl").write_text(FAKE_CURL)
        (tmp / "curl").chmod(0o755)
        env = {**os.environ, "PATH": f"{tmp}:{os.environ['PATH']}", "LOG": str(tmp),
               "FOLDERS": json.dumps(folders), "GRAFANA_URL": "https://grafana.invalid",
               "DS_PROMETHEUS": "prom-uid", "DS_USAGE": "usage-uid", "DS_LOKI": "loki-uid"}
        done = subprocess.run(["bash", str(ROOT / "scripts/import-grafana-alerts.sh")], env=env,
                              input="dummy-token\n", capture_output=True, text=True)
        args = (tmp / "args").read_text()
        bodies = (tmp / "bodies").read_text() if (tmp / "bodies").exists() else ""
        return done, args, bodies

    def test_puts_every_rule_group(self):
        done, args, bodies = self.run_import([{"title": "fishing", "uid": "folder-uid"}])
        self.assertEqual(done.returncode, 0, done.stdout + done.stderr)
        decoder, groups, rest = json.JSONDecoder(), [], bodies.strip()
        while rest:
            group, end = decoder.raw_decode(rest)
            groups.append(group)
            rest = rest[end:].strip()
        self.assertEqual([g["title"] for g in groups], ["fishing-app", "fishing-infra", "fishing-service"])
        self.assertEqual({g["interval"] for g in groups}, {60})  # YAML の 1m
        self.assertEqual({g["folderUid"] for g in groups}, {"folder-uid"})
        self.assertTrue(all(r["for"] for g in groups for r in g["rules"]))
        self.assertEqual({d["datasourceUid"] for g in groups for r in g["rules"] for d in r["data"]},
                         {"prom-uid", "usage-uid", "loki-uid", "__expr__"})
        self.assertNotIn("${DS_", bodies)
        self.assertEqual([line.split()[-1] for line in args.splitlines() if "-X PUT" in line],
                         [f"https://grafana.invalid/api/v1/provisioning/folder/folder-uid/rule-groups/{g['title']}"
                          for g in groups])
        self.assertIn("X-Disable-Provenance: true", args)
        self.assertNotIn("dummy-token", args + done.stdout + done.stderr)

    def test_stops_without_the_folder(self):
        done, args, bodies = self.run_import([])
        self.assertNotEqual(done.returncode, 0)
        self.assertNotIn("PUT", args)


# メトリクスが無いこと自体が異常のルール。ほかは No data を OK にする
ALERTING_ON_NO_DATA = {"fishing-redis-down", "fishing-tunnel-down"}


class AlertRules(unittest.TestCase):
    def test_invariants(self):
        for path in tracked("manifests/monitoring/alerts/*.yaml"):
            for group in load(path)[0]["groups"]:
                self.assertEqual((group["folder"], group["interval"]), ("fishing", "1m"), path)
                for rule in group["rules"]:
                    with self.subTest(rule["uid"]):
                        # service=fishing が無いと、通知は Default（どこにも送らない）に落ちる
                        self.assertEqual(rule["labels"].get("service"), "fishing")
                        self.assertEqual(rule["execErrState"], "Error")
                        self.assertEqual(rule["noDataState"],
                                         "Alerting" if rule["uid"] in ALERTING_ON_NO_DATA else "OK")


class Secrets(unittest.TestCase):
    def test_no_plaintext_secret(self):
        # *.enc.yaml と apps/ は #19 の verify_apps.py が見る。ここは残りの YAML
        for path in tracked("*.yaml", "*.yml"):
            if path.endswith(".enc.yaml") or path.startswith(("apps/", ".github/")):
                continue
            for doc in load(path):
                if isinstance(doc, dict) and doc.get("kind") == "Secret":
                    plain = sorted(k for f in ("data", "stringData") for k, v in (doc.get(f) or {}).items()
                                   if not str(v).startswith("ENC["))
                    self.assertEqual(plain, [], f"{path}: 暗号化していないキーがある")

    def test_recipients_match_sops_yaml(self):
        # 増減したら sops updatekeys <file>
        rules = load(".sops.yaml")[0]["creation_rules"]
        for path in tracked("*.enc.yaml"):
            with self.subTest(path):
                rule = next(r for r in rules if re.search(r["path_regex"], path))
                expected = {k.strip() for k in rule["age"].split(",") if k.strip()}
                for doc in load(path):
                    self.assertEqual({a["recipient"] for a in doc["sops"]["age"]}, expected)

    def test_monitoring_secret_has_the_keys_values_refers_to(self):
        (secret,) = load("manifests/monitoring/secret.enc.yaml")
        destinations = load("manifests/monitoring/k8s-monitoring-values.yaml")[0]["destinations"].values()
        wanted = {d["auth"][k] for d in destinations for k in ("usernameKey", "passwordKey")}
        self.assertEqual(sorted(secret["stringData"]), sorted(wanted))
        for destination in destinations:
            for field in ("name", "namespace"):
                self.assertEqual(destination["secret"][field], secret["metadata"][field])


class Ingress(unittest.TestCase):
    # 外からの経路は /* → Next だけ（Fishing-api の ADR 0006）
    def test_no_ingress_to_fishing_api(self):
        for path in tracked("*.yaml", "*.yml"):
            for doc in load(path):
                if isinstance(doc, dict) and doc.get("kind") == "Ingress":
                    self.assertNotRegex(json.dumps(doc["spec"]), r'"name": "fishing-api"', path)


class DocsMap(unittest.TestCase):
    # docs/README.md の地図が、実在しないパスを指していない
    def test_map_links_exist(self):
        text = (ROOT / "docs/README.md").read_text()
        for link in re.findall(r"\]\((?!https?:)([^)#]+)\)", text):
            self.assertTrue((ROOT / "docs" / link).exists(), link)


if __name__ == "__main__":
    unittest.main()
