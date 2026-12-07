#!/usr/bin/env python3
# SPDX-License-Identifier: Apache-2.0
"""Hermetic tests for install_nika.sh: fake curl, gh and uname on a closed
PATH, real release archives and SHA256SUMS. Nothing reaches the network."""

import hashlib
import io
import os
import pathlib
import shutil
import subprocess
import tarfile
import tempfile
import unittest


ROOT = pathlib.Path(__file__).resolve().parent.parent
INSTALLER = ROOT / "scripts" / "install_nika.sh"
BASH = shutil.which("bash")
REAL_TOOLS = ("awk", "cat", "chmod", "cp", "grep", "gzip", "mkdir", "sha256sum", "shasum", "tar")

FAKE_UNAME = """#!/bin/sh
case "$1" in
  -s) echo Linux ;;
  -m) echo x86_64 ;;
  *) exit 2 ;;
esac
"""

FAKE_CURL = """#!/bin/sh
out=""
url=""
while [ "$#" -gt 0 ]; do
  case "$1" in
    -o) out="$2"; shift ;;
    https://*) url="$1" ;;
  esac
  shift
done
printf '%s\\n' "$url" >> "$CURL_LOG"
src="$FAKE_RELEASE_DIR/${url##*/}"
[ -f "$src" ] || exit 22
cp "$src" "$out"
"""

FAKE_GH = """#!/bin/sh
printf '%s\\n' "$*" >> "$GH_LOG"
exit "${FAKE_GH_RC:-0}"
"""

NEW_IDENTITY = (
    "--repo nika-open/nika "
    "--signer-workflow nika-open/nika/.github/workflows/release.yml"
)
LEGACY_IDENTITY = "--owner supernovae-st --signer-repo supernovae-st/nika"


def archive_bytes(version):
    body = f"#!/bin/sh\necho 'nika {version}'\n".encode()
    buffer = io.BytesIO()
    with tarfile.open(fileobj=buffer, mode="w:gz") as tar:
        info = tarfile.TarInfo("nika")
        info.mode = 0o755
        info.size = len(body)
        tar.addfile(info, io.BytesIO(body))
    return buffer.getvalue()


class InstallNika(unittest.TestCase):
    def setUp(self):
        self.tmp = pathlib.Path(tempfile.mkdtemp(prefix="install-nika-test-"))
        self.addCleanup(shutil.rmtree, self.tmp)
        self.bin = self.tmp / "bin"
        self.bin.mkdir()
        for tool in REAL_TOOLS:
            found = shutil.which(tool)
            if found:
                (self.bin / tool).symlink_to(found)
        self.write_tool("uname", FAKE_UNAME)
        self.write_tool("curl", FAKE_CURL)
        self.write_tool("gh", FAKE_GH)
        self.release = self.tmp / "release"
        self.release.mkdir()
        self.runner_temp = self.tmp / "runner"
        self.runner_temp.mkdir()
        self.github_path = self.tmp / "github_path"
        self.github_path.write_text("")
        self.gh_log = self.tmp / "gh.log"
        self.curl_log = self.tmp / "curl.log"

    def write_tool(self, name, body):
        path = self.bin / name
        path.write_text(body)
        path.chmod(0o755)

    def publish(self, version, tamper=False):
        asset = f"nika-linux-x64-{version}.tar.gz"
        data = archive_bytes(version)
        (self.release / asset).write_bytes(data)
        digest = hashlib.sha256(data + (b"x" if tamper else b"")).hexdigest()
        other = hashlib.sha256(b"other").hexdigest()
        (self.release / "SHA256SUMS").write_text(
            f"{other}  nika-macos-arm64-{version}.tar.gz\n{digest}  {asset}\n"
        )
        return asset

    def run_installer(self, version, gh_rc=0):
        env = {
            "PATH": str(self.bin),
            "RUNNER_TEMP": str(self.runner_temp),
            "GITHUB_PATH": str(self.github_path),
            "GH_LOG": str(self.gh_log),
            "CURL_LOG": str(self.curl_log),
            "FAKE_RELEASE_DIR": str(self.release),
            "FAKE_GH_RC": str(gh_rc),
            "GH_TOKEN": "test-token",
        }
        return subprocess.run(
            [BASH, str(INSTALLER), version],
            env=env,
            capture_output=True,
            text=True,
            timeout=60,
        )

    def log(self, path):
        return path.read_text().splitlines() if path.exists() else []

    def installed(self):
        return self.runner_temp / "nika-bin" / "nika"

    def test_verified_archive_installs_and_runs(self):
        asset = self.publish("0.126.1")
        result = self.run_installer("0.126.1")
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assertEqual(
            self.log(self.gh_log),
            [
                f"attestation verify {asset} {NEW_IDENTITY} "
                "--source-ref refs/tags/v0.126.1 --deny-self-hosted-runners"
            ],
        )
        self.assertEqual(
            self.log(self.curl_log),
            [
                f"https://github.com/nika-open/nika/releases/download/v0.126.1/{asset}",
                "https://github.com/nika-open/nika/releases/download/v0.126.1/SHA256SUMS",
            ],
        )
        self.assertTrue(self.installed().is_file())
        self.assertEqual(
            self.github_path.read_text().splitlines(),
            [str(self.runner_temp / "nika-bin")],
        )
        self.assertIn("(SHA256 and build provenance verified)", result.stdout)
        self.assertIn("nika 0.126.1", result.stdout)

    def test_unverified_provenance_refuses_before_extraction(self):
        self.publish("0.126.1")
        result = self.run_installer("0.126.1", gh_rc=1)
        self.assertEqual(result.returncode, 1)
        self.assertIn(
            "::error::the build provenance of nika-linux-x64-0.126.1.tar.gz "
            "did not verify for v0.126.1; refusing to install",
            result.stdout,
        )
        self.assertEqual(len(self.log(self.gh_log)), 1)
        self.assertFalse(self.installed().exists())
        self.assertEqual(self.github_path.read_text(), "")

    def test_checksum_mismatch_refuses_before_the_provenance_check(self):
        self.publish("0.126.1", tamper=True)
        result = self.run_installer("0.126.1")
        self.assertNotEqual(result.returncode, 0)
        self.assertEqual(self.log(self.gh_log), [])
        self.assertFalse(self.installed().exists())
        self.assertEqual(self.github_path.read_text(), "")

    def test_signer_identity_follows_the_repository_move(self):
        cases = {
            "0.99.0": LEGACY_IDENTITY,
            "0.123.9": LEGACY_IDENTITY,
            "0.124.4": LEGACY_IDENTITY,
            "0.124.5": NEW_IDENTITY,
            "0.125.0": NEW_IDENTITY,
            "0.126.1": NEW_IDENTITY,
            "1.0.0": NEW_IDENTITY,
            "0.127.0-rc.1": NEW_IDENTITY,
        }
        for version, identity in cases.items():
            with self.subTest(version=version):
                self.gh_log.unlink(missing_ok=True)
                asset = self.publish(version)
                result = self.run_installer(version)
                self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
                self.assertEqual(
                    self.log(self.gh_log),
                    [
                        f"attestation verify {asset} {identity} "
                        f"--source-ref refs/tags/v{version} --deny-self-hosted-runners"
                    ],
                )

    def test_missing_gh_refuses_before_any_download(self):
        (self.bin / "gh").unlink()
        self.publish("0.126.1")
        result = self.run_installer("0.126.1")
        self.assertEqual(result.returncode, 1)
        self.assertIn("::error::gh is required to verify the nika build provenance", result.stdout)
        self.assertEqual(self.log(self.curl_log), [])
        self.assertFalse(self.installed().exists())

    def test_invalid_version_refuses_before_any_download(self):
        for version in ("latest", "v0.126.1", "0.126", "0.126.1/../x", "0.126.1 extra", ""):
            with self.subTest(version=version):
                result = self.run_installer(version)
                self.assertNotEqual(result.returncode, 0)
                self.assertEqual(self.log(self.curl_log), [])
                self.assertEqual(self.log(self.gh_log), [])


if __name__ == "__main__":
    unittest.main()
