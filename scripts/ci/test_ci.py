"""verify_apps.py と update_images.py の確認。kustomize と git は本物、ほかは偽物を使う。

    python3 -m unittest discover -s scripts/ci
"""

import json
import os
import shutil
import socket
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
    f.write(" ".join(sys.argv[1:] if sys.argv[1] == "api" else sys.argv[1:3]) + "\\n")
if sys.argv[1] == "api":
    print("[%s]" % os.environ.get("FAKE_PRS", "[]"))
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
    for k in "NODE_ENV LOG_LEVEL AUTH_URL NEXTAUTH_URL AUTH_TRUST_HOST REDIS_URL OTEL_EXPORTER_OTLP_ENDPOINT".split()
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
        base + "smoke/kustomization.yaml": kustomization(["job.yaml"], [(APP, D1)]),
        base + "smoke/job.yaml": smoke_job("unset"),
    }


def smoke_job(files_hash):
    return workload("Job", "fishing-app-smoke", APP).replace(
        'secret-lastmodified: "%s"\n' % STAMP,
        'secret-lastmodified: "%s"\n        fishing-infra/app-files-sha256: "%s"\n' % (STAMP, files_hash))


API = "ghcr.io/kazumadev619-dev/fishing-api"
API_ENV = """          envFrom:
            - configMapRef:
                name: fishing-api-config
          livenessProbe:
            httpGet:
              path: /health
              port: 80
"""


def api_tree():
    base = "apps/fishing-api/"
    return {
        base + "secrets/kustomization.yaml": "resources: []\n",
        base + "app/kustomization.yaml": kustomization(
            ["deploy.yaml"], [(API, D1)],
            "configMapGenerator:\n  - name: fishing-api-config\n    envs: [config.env]\n",
        ),
        base + "app/config.env": "PORT=8080\nGIN_MODE=release\n"
                                 "APP_BASE_URL=https://example.test\nREDIS_URL=redis://r:6379/1\n",
        base + "app/deploy.yaml": workload("Deployment", "fishing-api", API, extra=API_ENV),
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
        if "apps/fishing-app/smoke/job.yaml" not in (change or {}):
            # app/ を変えるテストでも、注釈は今の app/ の値にそろえておく
            self.write({"apps/fishing-app/smoke/job.yaml":
                        smoke_job(verify_apps.files_sha256(self.root / "apps/fishing-app/app"))})
        return "\n".join(verify_apps.verify(self.root))

    def test_no_apps_passes(self):
        self.assertEqual(verify_apps.verify(self.root), [])

    def test_good_tree_passes(self):
        self.assertEqual(self.errors(), "")

    def test_fishing_api_tree_passes_with_its_own_signer(self):
        self.assertEqual(self.errors(api_tree()), "")
        self.assertEqual(
            verify_apps.APPS["fishing-api"]["signer"],
            "https://github.com/kazumadev619-dev/Fishing-api/.github/workflows/deploy.yml@refs/heads/main")

    def test_fishing_api_cannot_use_another_apps_image(self):
        files = api_tree()
        files["apps/fishing-api/app/kustomization.yaml"] = files[
            "apps/fishing-api/app/kustomization.yaml"].replace(API, APP)
        files["apps/fishing-api/app/deploy.yaml"] = workload("Deployment", "fishing-api", APP, extra=API_ENV)
        self.assertIn("許されていないイメージ", self.errors(files))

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

    def test_plaintext_secret_in_json_and_enc_yml_fails_before_build(self):
        as_json = json.dumps({"apiVersion": "v1", "kind": "Secret", "metadata": {"name": "s"},
                              "stringData": {"A": "hunter2"}}, indent="\t")
        for path, body in (("apps/fishing-app/x/s.json", as_json),
                           ("manifests/x/s.enc.yml", secret(value="hunter2"))):
            with self.subTest(path=path):
                self.write({path: body})
                out = "\n".join(verify_apps.check_secret_files(self.root))
                self.assertIn("暗号化されていない", out)
                self.assertNotIn("hunter2", out)
                (self.root / path).unlink()

    def test_enc_yml_without_sops_and_broken_json_fail(self):
        self.write({"manifests/x/a.enc.yml": "a: hunter2\n", "apps/x/b.json": '{"a": hunter2'})
        out = "\n".join(verify_apps.check_secret_files(self.root))
        self.assertIn("a.enc.yml: sops のメタデータが無い", out)
        self.assertIn("b.json: YAML か JSON として読めない", out)
        self.assertNotIn("hunter2", out)

    def test_tab_indented_json_that_is_not_a_secret_passes(self):
        self.write({"apps/x/dashboard.json": json.dumps({"panels": [1]}, indent="\t")})
        self.assertEqual(verify_apps.check_secret_files(self.root), [])

    def test_image_value_that_is_not_a_string_fails(self):
        for value in ("", "[a]", "{a: b}"):
            for extra in (f"      initContainers:\n        - name: i\n          image: {value}\n",
                          f"      volumes:\n        - name: v\n          image:\n            reference: {value}\n"):
                with self.subTest(extra=extra):
                    docs = list(verify_apps.yaml.safe_load_all(workload("Job", "migrate", MIG, extra=extra)))
                    self.assertIn("許されていないイメージ", "\n".join(verify_apps.check_images("fishing-app", docs)))

    def test_unparsable_yaml_does_not_echo_content(self):
        out = self.errors({"manifests/x/secret.enc.yaml": "a: [hunter2\n"})
        self.assertIn("secret.enc.yaml", out)
        self.assertNotIn("hunter2", out)

    def test_stale_secret_annotation_fails(self):
        out = self.errors({"apps/fishing-app/pre/job.yaml": workload("Job", "migrate", MIG, stamp="old")})
        self.assertIn("注釈", out)

    def test_yaml_without_kustomization_fails(self):
        self.assertIn("kustomization.yaml が無い", self.errors({"apps/fishing-app/loose/x.yaml": "a: 1\n"}))

    def test_sourceignore_anywhere_fails(self):
        for path in (".sourceignore", "docs/x/.sourceignore", "apps/fishing-app/app/.sourceignore"):
            with self.subTest(path=path):
                self.assertIn(f"{path}: .sourceignore は置けない", self.errors({path: ""}))
                (self.root / path).unlink()

    def test_yaml_not_referenced_by_kustomization_fails(self):
        for name in ("extra.yaml", "extra.yml", "job-db-seed.yaml", ".yaml", ".yml", ".x.yaml",
                     "extra.YAML", "extra.Yml", "extra.json", ".json"):
            with self.subTest(name=name):
                path = f"apps/fishing-app/pre/{name}"
                self.assertIn(f"{path}: kustomization.yaml が参照していない", self.errors({path: '{"a": 1}\n'}))
                (self.root / path).unlink()

    def test_directory_with_any_manifest_name_needs_kustomization(self):
        for name in (".yaml", "x.YML", ".json"):
            with self.subTest(name=name):
                path = f"apps/fishing-app/loose/{name}"
                self.assertIn("loose: kustomization.yaml が無い", self.errors({path: '{"a": 1}\n'}))
                (self.root / path).unlink()

    def test_plaintext_secret_is_found_under_any_manifest_name(self):
        for name in (".yaml", "s.YAML", "s.Yml", ".json", "s.JSON"):
            with self.subTest(name=name):
                path = f"apps/fishing-app/x/{name}"
                self.write({path: json.dumps({"kind": "Secret", "stringData": {"A": "hunter2"}}, indent="\t")
                            if name.lower().endswith("json") else secret(value="hunter2")})
                out = "\n".join(verify_apps.check_secret_files(self.root))
                self.assertIn("暗号化されていない", out)
                self.assertNotIn("hunter2", out)
                (self.root / path).unlink()

    def test_resources_in_any_form_pass(self):
        config_map = {"apiVersion": "v1", "kind": "ConfigMap", "metadata": {"name": "c"}}
        self.assertEqual(self.errors({
            "apps/fishing-app/pre/kustomization.yaml": kustomization(["./job.yaml", "c.json"], [(MIG, D1)]),
            "apps/fishing-app/pre/c.json": json.dumps(config_map, indent="\t")}), "")

    def test_references_other_than_resources_do_not_count(self):
        patch = "apiVersion: batch/v1\nkind: Job\nmetadata:\n  name: migrate\n  labels: {a: b}\n"
        for extra in ("patches:\n  - path: x.yaml\n",
                      "patches:\n  - path: x.yaml\n    target: {kind: Other}\n",
                      "patchesStrategicMerge:\n  - x.yaml\n",
                      "openapi:\n  path: x.yaml\n",
                      "configMapGenerator:\n  - name: c\n    files: [x.yaml]\n",
                      "---\nresources:\n  - x.yaml\n"):
            with self.subTest(extra=extra):
                out = self.errors({
                    "apps/fishing-app/pre/kustomization.yaml": kustomization(["job.yaml"], [(MIG, D1)], extra),
                    "apps/fishing-app/pre/x.yaml": patch})
                self.assertIn("pre/x.yaml: kustomization.yaml が参照していない", out)

    def test_resource_missing_from_build_output_fails(self):
        job = workload("Job", "extra", MIG)
        local = job.replace("  name: extra\n", "  name: extra\n  annotations:\n"
                            "    config.kubernetes.io/local-config: 'true'\n", 1)
        delete = ("patches:\n  - patch: |-\n      apiVersion: batch/v1\n      kind: Job\n"
                  "      metadata: {name: extra}\n      $patch: delete\n")
        for body, extra in ((local, ""), (job, delete)):
            with self.subTest(extra=extra):
                out = self.errors({
                    "apps/fishing-app/pre/kustomization.yaml": kustomization(
                        ["job.yaml", "x.yaml"], [(MIG, D1)], extra),
                    "apps/fishing-app/pre/x.yaml": body})
                self.assertIn("apps/fishing-app/pre: resources の Job/extra が build の出力に無い", out)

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

    def assert_rejected_before_build(self, body, message, extra=None):
        out = self.errors({"apps/fishing-app/x/kustomization.yaml": body, **(extra or {})})
        self.assertIn(message, out)
        self.assertNotIn("kustomize build", out)

    def test_yaml_features_read_differently_are_rejected(self):
        for body in ("commonAnnotations: &a {path: x}\npatches:\n  - <<: *a\n",
                     "openapi:\n  !!merge <<: {path: x}\n",
                     "resources:\n  - !!binary eA==\n",
                     "patches:\n  - path: !!str x\n"):
            with self.subTest(body=body):
                self.assert_rejected_before_build(body, "使えない書き方", {"apps/fishing-app/x/eA==": ""})

    def test_field_names_in_other_case_are_rejected(self):
        for body in ("Resources: [x]\n", "patches:\n  - Path: x\n", "OpenAPI: {path: x}\n",
                     "configMapGenerator:\n  - name: c\n    Envs: [x]\n", "re\u017fources: [x]\n"):
            with self.subTest(body=body):
                self.assert_rejected_before_build(body, "使えない書き方")

    def test_user_query_and_absolute_refs_fail(self):
        local = self.root / "apps/fishing-app/x/inside.yaml"
        for ref, made in (("git@example.test/o/r", "git@example.test/o/r/kustomization.yaml"),
                          ("a/b?ref=main", "a/b?ref=main/kustomization.yaml"),
                          (str(local), "inside.yaml")):
            with self.subTest(ref=ref):
                self.assert_rejected_before_build(
                    f"resources:\n  - '{ref}'\n", "リモートの参照",
                    {f"apps/fishing-app/x/{made}": "resources: []\n"})

    def test_flux_directory_is_not_exempt(self):
        out = self.errors({"apps/fishing-app/flux/x.yaml": "a: 1\n"})
        self.assertIn("flux: kustomization.yaml が無い", out)

    def test_image_volume_that_is_not_a_mapping_fails(self):
        for value in ("docker.io/x", "[a]"):
            with self.subTest(value=value):
                vol = f"      volumes:\n        - name: v\n          image: {value}\n"
                job = workload("Job", "migrate", MIG, extra=vol)
                docs = verify_apps.load(job)
                self.assertIn("", list(verify_apps.images_in(docs)))
                self.assertIn("許されていないイメージ", "\n".join(verify_apps.check_images("fishing-app", docs)))

    def test_build_command_drops_network_only_on_actions(self):
        os.environ["GITHUB_ACTIONS"] = "false"
        self.assertEqual(verify_apps.offline(["kustomize"]), ["kustomize"])
        os.environ["GITHUB_ACTIONS"] = "true"
        command = verify_apps.offline(["kustomize", "build"])
        self.assertEqual(command[:4], ["sudo", "-n", "unshare", "--net"])
        self.assertEqual(command[-1], "build")

    @unittest.skipUnless(os.environ.get("GITHUB_ACTIONS") == "true", "ランナーでだけ確かめる")
    def test_offline_command_cannot_connect_on_runner(self):
        with socket.create_server(("127.0.0.1", 0)) as server:
            code = f"import socket; socket.create_connection(('127.0.0.1', {server.getsockname()[1]}), 2)"
            subprocess.run(["python3", "-c", code], check=True)
            done = subprocess.run(verify_apps.offline(["python3", "-c", code]), capture_output=True, text=True)
        self.assertIn("OSError", done.stderr)
        who = subprocess.run(verify_apps.offline(["id", "-u"]), capture_output=True, text=True, check=True)
        self.assertEqual(who.stdout.strip(), str(os.getuid()))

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

    def test_missing_otel_endpoint_fails(self):
        out = self.errors({"apps/fishing-app/app/config.env": CONFIG.replace("OTEL_EXPORTER_OTLP_ENDPOINT", "OTEL_X")})
        self.assertIn("ConfigMap に OTEL_EXPORTER_OTLP_ENDPOINT が無い", out)

    def test_stale_files_hash_fails(self):
        # config.env だけを変えて、注釈を書き換え忘れた PR
        self.errors()
        (self.root / "apps/fishing-app/app/config.env").write_text(CONFIG + "EXTRA=1\n")
        out = "\n".join(verify_apps.verify(self.root))
        self.assertIn("Job/fishing-app-smoke の注釈", out)

    def test_missing_files_hash_annotation_fails(self):
        out = self.errors({"apps/fishing-app/smoke/job.yaml": workload("Job", "fishing-app-smoke", APP)})
        self.assertIn("Job/fishing-app-smoke の注釈", out)

    def test_files_hash_only_on_another_workload_fails(self):
        # 注釈が smoke 以外にあっても、smoke に無ければ落ちる
        files = good_tree()
        self.write(files)
        want = verify_apps.files_sha256(self.root / "apps/fishing-app/app")
        out = self.errors({
            "apps/fishing-app/smoke/job.yaml": workload("Job", "fishing-app-smoke", APP),
            "apps/fishing-app/pre/job.yaml": smoke_job(want).replace("fishing-app-smoke", "migrate"),
        })
        self.assertIn("Job/fishing-app-smoke の注釈", out)

    def test_smoke_job_missing_fails(self):
        out = self.errors({"apps/fishing-app/smoke/job.yaml": smoke_job("x").replace("fishing-app-smoke", "other")})
        self.assertIn("Job/fishing-app-smoke が無い", out)

    def test_empty_config_value_fails(self):
        out = self.errors({"apps/fishing-app/app/config.env": CONFIG.replace(
            "OTEL_EXPORTER_OTLP_ENDPOINT=https://example.test", "OTEL_EXPORTER_OTLP_ENDPOINT=")})
        self.assertIn("ConfigMap に OTEL_EXPORTER_OTLP_ENDPOINT が無い", out)

    def test_files_hash_covers_subdirectories_and_dotfiles_but_not_symlinks(self):
        d = self.tmp / "h"
        (d / "sub").mkdir(parents=True)
        (d / "a").write_text("1")
        before = verify_apps.files_sha256(d)
        (d / "sub" / ".hidden").write_text("2")
        with_hidden = verify_apps.files_sha256(d)
        self.assertNotEqual(before, with_hidden)
        (d / "link").symlink_to(d / "a")
        self.assertEqual(verify_apps.files_sha256(d), with_hidden)

    def test_files_hash_equals_the_documented_shell_command(self):
        tool = shutil.which("sha256sum") or shutil.which("shasum")
        if not tool:
            self.skipTest("sha256sum も shasum も無い")
        self.errors()
        directory = self.root / "apps/fishing-app/app"
        cmd = f"find . -type f | LC_ALL=C sort | xargs {tool}{'' if 'sha256sum' in tool else ' -a 256'} | " \
              f"{tool}{'' if 'sha256sum' in tool else ' -a 256'} | cut -c1-64"
        done = subprocess.run(cmd, shell=True, cwd=directory, capture_output=True, text=True, check=True)
        self.assertEqual(done.stdout.strip(), verify_apps.files_sha256(directory))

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

    def test_files_hash_annotation_follows_the_new_digest(self):
        update_images.main(self.root)
        out = self.tmp / "branch"
        out.mkdir()
        archive = subprocess.run(["git", "archive", "origin/chore/update-fishing-app", "apps"],
                                 cwd=self.root, capture_output=True, check=True).stdout
        subprocess.run(["tar", "x", "-C", str(out)], input=archive, check=True)
        want = verify_apps.files_sha256(out / "apps/fishing-app/app")
        self.assertIn(want, (out / "apps/fishing-app/smoke/job.yaml").read_text())
        self.assertEqual(verify_apps.verify(out), [])

    def test_files_hash_rewrite_handles_quotes_empty_and_comments(self):
        base = self.root / "apps/fishing-app/smoke/job.yaml"
        base.write_text(
            "# fishing-infra/app-files-sha256: keep-this-comment\n"
            "a:\n  fishing-infra/app-files-sha256: 'old'\n"
            "  \"fishing-infra/app-files-sha256\": \"old2\"\n"
            "  fishing-infra/app-files-sha256:\n")
        # app/ 自身にあるコメント（計算元）は書き換えない
        src = self.root / "apps/fishing-app/app/note.yaml"
        src.write_text("fishing-infra/app-files-sha256: untouched\n")
        update_images.refresh_files_hash(self.root, "fishing-app")
        now = verify_apps.files_sha256(self.root / "apps/fishing-app/app")
        out = base.read_text()
        self.assertIn("# fishing-infra/app-files-sha256: keep-this-comment", out)
        self.assertIn(f"fishing-infra/app-files-sha256: '{now}'", out)
        self.assertIn(f'"fishing-infra/app-files-sha256": "{now}"', out)
        self.assertEqual(out.count(now), 3)
        self.assertEqual(src.read_text(), "fishing-infra/app-files-sha256: untouched\n")

    def test_no_pr_when_only_the_annotation_is_stale(self):
        update_images.main(self.root)
        self.git("switch", "-q", "--detach", "origin/chore/update-fishing-app")
        job = self.root / "apps/fishing-app/smoke/job.yaml"
        job.write_text(job.read_text().replace(verify_apps.files_sha256(self.root / "apps/fishing-app/app"), "stale"))
        self.git("commit", "-qam", "stale annotation")
        Path(os.environ["FAKE_GH_LOG"]).write_text("")
        update_images.main(self.root)
        self.assertNotIn("pr create", self.gh_calls())
        self.assertIn("stale", job.read_text())

    def test_lists_only_own_branch_without_a_cap(self):
        update_images.main(self.root)
        call = next(c for c in self.gh_calls() if c.startswith("api "))
        self.assertIn("--paginate --slurp", call)
        self.assertIn("head={owner}:chore/update-fishing-app", call)
        self.assertIn("state=all", call)

    def test_app_without_directory_is_skipped(self):
        self.assertFalse((self.root / "apps/fishing-api").exists())
        update_images.update(self.root, "fishing-api")
        self.assertFalse(Path(os.environ["FAKE_GH_LOG"]).exists())

    def test_same_digest_pr_does_nothing(self):
        _, digests = update_images.pick("fishing-app", None)
        os.environ["FAKE_PRS"] = json.dumps([{"number": 1, "state": "closed",
                                              "body": update_images.marker(digests)}])
        update_images.main(self.root)
        self.assertNotIn("pr create", self.gh_calls())
        self.assertEqual(self.git("ls-remote", "--heads", "origin", "chore/*"), "")

    def test_open_pr_is_updated(self):
        os.environ["FAKE_PRS"] = json.dumps([{"number": 1, "state": "open", "body": None}])
        update_images.main(self.root)
        self.assertIn("pr edit", self.gh_calls())
        self.assertNotIn("pr create", self.gh_calls())


if __name__ == "__main__":
    unittest.main()
