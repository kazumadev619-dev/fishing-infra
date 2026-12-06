"""verify_apps.py と update_images.py の確認。kustomize と git は本物、ほかは偽物を使う。

    python3 -m unittest discover -s scripts/ci
"""

import json
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent))
import update_images  # noqa: E402
import verify_apps  # noqa: E402

APP = "ghcr.io/kazumadev619-dev/fishing-app"
MIG = APP + "-migrator"
D1 = "sha256:" + "1" * 64
D2 = "sha256:" + "2" * 64
STAMP = "2026-01-01T00:00:00Z"

# 偽物の道具。FAKE_BAD を含む引数の cosign verify は失敗する
FAKES = {
    "cosign": '#!/bin/sh\nfor a; do case "$a" in *"${FAKE_BAD:-@@none}"*) exit 1;; esac; done\n',
    "kubeconform": "#!/bin/sh\ncat >/dev/null\n",
    "crane": """#!/usr/bin/env python3
import json, os, sys
data = json.loads(os.environ["FAKE_REGISTRY"])
if sys.argv[1] == "ls":
    print("\\n".join(data[sys.argv[2]]))
else:
    name, tag = sys.argv[2].rsplit(":", 1)
    print(data[name][tag])
""",
    "gh": """#!/usr/bin/env python3
import os, sys
with open(os.environ["FAKE_GH_LOG"], "a") as f:
    f.write(" ".join(sys.argv[1:3]) + "\\n")
if sys.argv[1:3] == ["pr", "list"]:
    print(os.environ.get("FAKE_PRS", "[]"))
""",
}


def secret(stamp=STAMP, value="ENC[AES256_GCM,data:x]"):
    return f"""apiVersion: v1
kind: Secret
metadata:
  name: fishing-app-secret
stringData:
  DATABASE_URL: {value}
sops:
  lastmodified: "{stamp}"
  mac: ENC[AES256_GCM,data:y]
"""


def workload(kind, name, image, stamp=STAMP, extra=""):
    return f"""apiVersion: {"apps/v1" if kind == "Deployment" else "batch/v1"}
kind: {kind}
metadata:
  name: {name}
spec:
  template:
    metadata:
      annotations:
        fishing-infra/secret-lastmodified: "{stamp}"
    spec:
      containers:
        - name: c
          image: {image}
{extra}"""


PROBE_AND_ENV = """          envFrom:
            - configMapRef:
                name: fishing-app-config
          livenessProbe:
            httpGet:
              path: /healthz
              port: 80
"""

CONFIG = "".join(
    f"{k}=https://example.test\n"
    for k in "NODE_ENV LOG_LEVEL AUTH_URL NEXTAUTH_URL AUTH_TRUST_HOST REDIS_URL".split()
)


def kustomization(resources, images=(), extra=""):
    out = "resources:\n" + "".join(f"  - {r}\n" for r in resources)
    if images:
        out += "images:\n" + "".join(
            f"  - name: {n}\n    newTag: sha-aaaaaaa-1-1\n    digest: {d}\n" for n, d in images
        )
    return out + extra


def good_tree():
    base = "apps/fishing-app/"
    return {
        base + "secrets/kustomization.yaml": kustomization(["secret.enc.yaml"]),
        base + "secrets/secret.enc.yaml": secret(),
        base + "pre/kustomization.yaml": kustomization(["job.yaml"], [(MIG, D1)]),
        base + "pre/job.yaml": workload("Job", "migrate", MIG),
        base + "app/kustomization.yaml": kustomization(
            ["deploy.yaml"], [(APP, D1)],
            "configMapGenerator:\n  - name: fishing-app-config\n    envs: [config.env]\n",
        ),
        base + "app/config.env": CONFIG,
        base + "app/deploy.yaml": workload("Deployment", "fishing-app", APP, extra=PROBE_AND_ENV),
        base + "flux/kustomizations.yaml": "kind: Kustomization\n",
    }


class Base(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.tmp = Path(tmp.name)
        bin_dir = self.tmp / "bin"
        bin_dir.mkdir()
        for name, body in FAKES.items():
            (bin_dir / name).write_text(body)
            (bin_dir / name).chmod(0o755)
        old = dict(os.environ)
        self.addCleanup(lambda: (os.environ.clear(), os.environ.update(old)))
        os.environ["PATH"] = f"{bin_dir}{os.pathsep}{os.environ['PATH']}"
        self.root = self.tmp / "repo"
        self.root.mkdir()

    def write(self, files):
        for path, body in files.items():
            p = self.root / path
            p.parent.mkdir(parents=True, exist_ok=True)
            p.write_text(body)


class Verify(Base):
    def errors(self, change=None):
        files = good_tree()
        files.update(change or {})
        self.write(files)
        return "\n".join(verify_apps.verify(self.root))

    def test_no_apps_passes(self):
        self.assertEqual(verify_apps.verify(self.root), [])

    def test_good_tree_passes(self):
        self.assertEqual(self.errors(), "")

    def test_tag_only_image_fails(self):
        out = self.errors({"apps/fishing-app/pre/kustomization.yaml": kustomization(["job.yaml"])})
        self.assertIn("digest", out)

    def test_image_not_allowed_fails_even_in_init_container(self):
        init = f"      initContainers:\n        - name: i\n          image: docker.io/x@{D1}\n"
        out = self.errors({"apps/fishing-app/pre/job.yaml": workload("Job", "migrate", MIG, extra=init)})
        self.assertIn("許されていないイメージ", out)

    def test_image_volume_is_checked(self):
        vol = f"      volumes:\n        - name: v\n          image:\n            reference: docker.io/x@{D1}\n"
        out = self.errors({"apps/fishing-app/pre/job.yaml": workload("Job", "migrate", MIG, extra=vol)})
        self.assertIn("許されていないイメージ", out)

    def test_unknown_app_with_image_fails(self):
        out = self.errors({
            "apps/other/kustomization.yaml": kustomization(["job.yaml"]),
            "apps/other/job.yaml": workload("Job", "j", f"{APP}@{D1}"),
        })
        self.assertIn("許されていないイメージ", out)

    def test_signature_failure_fails(self):
        os.environ["FAKE_BAD"] = MIG
        self.assertIn("署名", self.errors())

    def test_digest_differs_between_stages_fails(self):
        out = self.errors({"apps/fishing-app/other/kustomization.yaml": kustomization(["job.yaml"], [(MIG, D2)]),
                           "apps/fishing-app/other/job.yaml": workload("Job", "again", MIG)})
        self.assertIn("段の間", out)

    def test_plaintext_secret_fails_without_printing_value(self):
        out = self.errors({"apps/fishing-app/secrets/secret.enc.yaml": secret(value="hunter2")})
        self.assertIn("暗号化されていない", out)
        self.assertNotIn("hunter2", out)

    def test_unparsable_yaml_does_not_echo_content(self):
        out = self.errors({"manifests/x/secret.enc.yaml": "a: [hunter2\n"})
        self.assertIn("secret.enc.yaml", out)
        self.assertNotIn("hunter2", out)

    def test_stale_secret_annotation_fails(self):
        out = self.errors({"apps/fishing-app/pre/job.yaml": workload("Job", "migrate", MIG, stamp="old")})
        self.assertIn("注釈", out)

    def test_yaml_without_kustomization_fails(self):
        self.assertIn("kustomization.yaml が無い", self.errors({"apps/fishing-app/loose/x.yaml": "a: 1\n"}))

    def test_extensionless_kustomization_and_symlink_fail(self):
        (self.root / "apps/fishing-app").mkdir(parents=True)
        (self.root / "apps/fishing-app/link").symlink_to(self.tmp)
        out = self.errors({"apps/fishing-app/alt/Kustomization": "resources: []\n"})
        self.assertIn("alt: kustomization.yaml が無い", out)
        self.assertIn("シンボリックリンク", out)

    def test_remote_references_fail_before_build(self):
        for ref in ("https://example.test/base", "github.com/o/r", "GitHub.com/o/r//k?ref=main",
                    "git@example.test:o/r.git", "git::https://example.test/r", "../missing"):
            for field in ("resources", "components", "bases"):
                with self.subTest(ref=ref, field=field):
                    # 同じ名前のディレクトリがあっても、kustomize はリモートを先に取りにいく
                    out = self.errors({"apps/fishing-app/x/kustomization.yaml": f'{field}:\n  - "{ref}"\n',
                                       "apps/fishing-app/x/github.com/o/r/kustomization.yaml": "resources: []\n"})
                    self.assertIn("リモートの参照", out)
                    self.assertNotIn("kustomize build", out)

    def test_remote_reference_in_nested_base_fails(self):
        out = self.errors({
            "apps/fishing-app/x/kustomization.yaml": "resources:\n  - ../../../shared\n",
            "shared/kustomization.yaml": "resources:\n  - https://example.test/base\n",
        })
        self.assertIn("shared/kustomization.yaml: リモートの参照", out)

    def test_remote_patch_path_fails(self):
        out = self.errors({"apps/fishing-app/x/kustomization.yaml":
                           "resources: []\npatches:\n  - path: https://example.test/p.yaml\n"})
        self.assertIn("リモートの参照", out)

    def test_remote_or_outside_refs_fail_in_every_field(self):
        (self.tmp / "outside.yaml").write_text("a: 1\n")
        for ref in ("github.com/o/r", "git@example.test:o/r", "../missing", "../../../../outside.yaml"):
            for body in (f"crds:\n  - {ref}\n",
                         f"patchesStrategicMerge:\n  - {ref}\n", f"configurations:\n  - {ref}\n",
                         f"patches:\n  - path: {ref}\n", f"replacements:\n  - path: {ref}\n",
                         f"openapi:\n  path: {ref}\n",
                         f"configMapGenerator:\n  - name: c\n    envs: ['{ref}']\n",
                         f"configMapGenerator:\n  - name: c\n    files: ['k={ref}']\n"):
                with self.subTest(body=body):
                    out = self.errors({"apps/fishing-app/x/kustomization.yaml": body})
                    self.assertIn("リモートの参照", out)
                    self.assertNotIn("kustomize build", out)

    def test_plugin_fields_are_rejected(self):
        inline = "  - |-\n    kind: ConfigMapGenerator\n    envs: [https://example.test/e]\n"
        for field in ("generators", "transformers", "validators"):
            for item in (inline, "  - local.yaml\n"):
                with self.subTest(field=field, item=item):
                    out = self.errors({"apps/fishing-app/x/kustomization.yaml": f"{field}:\n{item}",
                                       "apps/fishing-app/x/local.yaml": "a: 1\n"})
                    self.assertIn(f"{field} は使えない", out)
                    self.assertNotIn("kustomize build", out)

    def test_multiline_path_is_not_skipped(self):
        value = '"https://example.test/a\\nb"'
        for body in (f"resources:\n  - {value}\n", f"openapi:\n  path: {value}\n",
                     f"patches:\n  - path: {value}\n",
                     f"configMapGenerator:\n  - name: c\n    envs: [{value}]\n"):
            with self.subTest(body=body):
                out = self.errors({"apps/fishing-app/x/kustomization.yaml": body})
                self.assertIn("リモートの参照", out)

    def test_inline_patch_is_not_treated_as_a_path(self):
        out = self.errors({"apps/fishing-app/x/kustomization.yaml":
                           "resources: []\npatches:\n  - patch: |-\n      a: https://example.test\n"
                           "    target: {kind: Job}\n"
                           "patchesStrategicMerge:\n  - |-\n    kind: Job\n    a: https://example.test\n"})
        self.assertNotIn("リモートの参照", out)

    def test_script_checks_the_directory_given(self):
        self.write({"apps/fishing-app/x/job.yaml": "a: 1\n"})
        script = Path(__file__).parent / "verify_apps.py"
        done = subprocess.run([sys.executable, str(script), str(self.root)], capture_output=True, text=True)
        self.assertEqual(done.returncode, 1)
        self.assertIn("kustomization.yaml が無い", done.stdout)

    def test_other_probe_path_fails(self):
        bad = PROBE_AND_ENV.replace("/healthz", "/readyz")
        out = self.errors({"apps/fishing-app/app/deploy.yaml": workload("Deployment", "fishing-app", APP, extra=bad)})
        self.assertIn("probe", out)

    def test_configmap_as_files_fails(self):
        out = self.errors({"apps/fishing-app/app/kustomization.yaml": kustomization(
            ["deploy.yaml"], [(APP, D1)],
            "configMapGenerator:\n  - name: fishing-app-config\n    files: [config.env]\n")})
        self.assertIn("ConfigMap に", out)


class Update(Base):
    TAGS = ["sha-aaaaaaa-1-1", "sha-bbbbbbb-9-1", "sha-ccccccc-10-1", "sha-ccccccc-10-2", "sha256-ff.sig"]

    def setUp(self):
        super().setUp()
        reg = {n: {t: "sha256:" + str(i) * 64 for i, t in enumerate(self.TAGS)} for n in (APP, MIG)}
        del reg[MIG]["sha-ccccccc-10-2"]  # migrator の push がまだ
        os.environ["FAKE_REGISTRY"] = json.dumps(reg)
        os.environ["FAKE_GH_LOG"] = str(self.tmp / "gh.log")
        self.write(good_tree())
        origin = self.tmp / "origin.git"
        self.git("init", "-q", "--bare", str(origin), cwd=self.tmp)
        self.git("init", "-q", "-b", "main")
        self.git("config", "user.email", "t@example.test")
        self.git("config", "user.name", "t")
        self.git("config", "commit.gpgsign", "false")
        self.git("add", "-A")
        self.git("commit", "-qm", "init")
        self.git("remote", "add", "origin", str(origin))
        self.git("push", "-q", "origin", "main")

    def git(self, *args, cwd=None):
        return subprocess.run(["git", *args], cwd=cwd or self.root, check=True,
                              capture_output=True, text=True).stdout

    def gh_calls(self):
        return Path(os.environ["FAKE_GH_LOG"]).read_text().split("\n")

    def test_picks_newest_by_number_present_in_both(self):
        tag, _ = update_images.pick("fishing-app", None)
        self.assertEqual(tag, "sha-ccccccc-10-1")

    def test_unsigned_is_skipped_and_never_downgrades(self):
        os.environ["FAKE_BAD"] = "2" * 64
        self.assertEqual(update_images.pick("fishing-app", None)[0], "sha-bbbbbbb-9-1")
        self.assertIsNone(update_images.pick("fishing-app", (10, 0)))

    def test_creates_pr_with_all_stages_updated(self):
        update_images.main(self.root)
        self.assertIn("pr create", self.gh_calls())
        for stage in ("app", "pre"):
            body = self.git("show", f"origin/chore/update-fishing-app:apps/fishing-app/{stage}/kustomization.yaml")
            self.assertIn("sha-ccccccc-10-1", body)
            self.assertIn("2" * 64, body)

    def test_same_digest_pr_does_nothing(self):
        _, digests = update_images.pick("fishing-app", None)
        os.environ["FAKE_PRS"] = json.dumps([{"number": 1, "state": "MERGED", "isCrossRepository": False,
                                              "body": update_images.marker(digests)}])
        update_images.main(self.root)
        self.assertNotIn("pr create", self.gh_calls())
        self.assertEqual(self.git("ls-remote", "--heads", "origin", "chore/*"), "")

    def test_open_pr_is_updated_and_fork_pr_is_ignored(self):
        _, digests = update_images.pick("fishing-app", None)
        os.environ["FAKE_PRS"] = json.dumps([
            {"number": 1, "state": "OPEN", "isCrossRepository": False, "body": "old"},
            {"number": 2, "state": "OPEN", "isCrossRepository": True, "body": update_images.marker(digests)},
        ])
        update_images.main(self.root)
        self.assertIn("pr edit", self.gh_calls())
        self.assertNotIn("pr create", self.gh_calls())


if __name__ == "__main__":
    unittest.main()
