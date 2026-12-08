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
REAL_TOOLS = (
    "awk", "cat", "chmod", "cp", "env", "grep", "gzip", "mkdir", "rm", "sed", "sha256sum", "shasum",
    "tar",
)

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
if [ "$1" = --version ]; then
  echo "gh version $FAKE_GH_VERSION (2026-12-03)"
  exit 0
fi
printf '%s\\n' "$*" >> "$GH_LOG"
exit "${FAKE_GH_RC:-0}"
"""

NEW_IDENTITY = (
    "--repo nika-open/nika "
    "--signer-workflow nika-open/nika/.github/workflows/release.yml"
)
LEGACY_IDENTITY = (
    "--owner supernovae-st "
    "--signer-workflow supernovae-st/nika/.github/workflows/release.yml"
)
UNVERIFIABLE = (
    "0.1.0", "0.90.0", "0.99.0", "0.104.0", "0.104.9", "0.104.0-rc.1", "0.106.0", "0.106.1",
    "0.106.0-rc.1",
)


def archive_bytes(version, members=None):
    """A gzip tarball. `members` lists (name, bytes) for files and
    (name, None, target) for symbolic links; by default one runnable nika."""
    if members is None:
        body = f"#!/bin/sh\necho \"nika {version} token=${{GH_TOKEN:-unset}}\"\n".encode()
        members = (("nika", body),)
    buffer = io.BytesIO()
    with tarfile.open(fileobj=buffer, mode="w:gz") as tar:
        for name, data, *link in members:
            info = tarfile.TarInfo(name)
            if data is None:
                info.type = tarfile.SYMTYPE
                info.linkname = link[0]
                tar.addfile(info)
            else:
                info.mode = 0o755
                info.size = len(data)
                tar.addfile(info, io.BytesIO(data))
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

    def publish(self, version, wrong_digest=False, members=None, listed_as=None, mode=" "):
        """`mode` is the character before the name: " " for text, "*" for binary."""
        asset = f"nika-linux-x64-{version}.tar.gz"
        data = archive_bytes(version, members)
        (self.release / asset).write_bytes(data)
        digest = hashlib.sha256(data + (b"x" if wrong_digest else b"")).hexdigest()
        other = hashlib.sha256(b"other").hexdigest()
        (self.release / "SHA256SUMS").write_text(
            f"{other}  nika-macos-arm64-{version}.tar.gz\n{digest} {mode}{listed_as or asset}\n"
        )
        return asset

    def run_installer(self, version, gh_rc=0, gh_version="2.106.1"):
        env = {
            "PATH": str(self.bin),
            "RUNNER_TEMP": str(self.runner_temp),
            "GITHUB_PATH": str(self.github_path),
            "GH_LOG": str(self.gh_log),
            "CURL_LOG": str(self.curl_log),
            "FAKE_RELEASE_DIR": str(self.release),
            "FAKE_GH_RC": str(gh_rc),
            "FAKE_GH_VERSION": gh_version,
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
        self.assertIn("nika 0.126.1 token=unset", result.stdout)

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
        self.publish("0.126.1", wrong_digest=True)
        result = self.run_installer("0.126.1")
        self.assertNotEqual(result.returncode, 0)
        self.assertEqual(self.log(self.gh_log), [])
        self.assertFalse(self.installed().exists())
        self.assertEqual(self.github_path.read_text(), "")

    def test_an_asset_not_named_exactly_in_the_sums_is_refused_by_name(self):
        # Dots are not wildcards: a look-alike name does not stand for the asset.
        self.publish("0.126.1", listed_as="nika-linux-x64-0x126x1xtarxgz")
        result = self.run_installer("0.126.1")
        self.assertEqual(result.returncode, 1)
        self.assertIn(
            "::error::nika-linux-x64-0.126.1.tar.gz is not listed in the release's"
            " SHA256SUMS; refusing to install",
            result.stdout,
        )
        self.assertEqual(self.log(self.gh_log), [])
        self.assertFalse(self.installed().exists())

    def test_a_binary_mode_line_in_the_sums_is_read(self):
        self.publish("0.126.1", mode="*")
        result = self.run_installer("0.126.1")
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assertTrue(self.installed().is_file())

    def test_a_binary_mode_line_with_another_digest_is_refused(self):
        self.publish("0.126.1", wrong_digest=True, mode="*")
        result = self.run_installer("0.126.1")
        self.assertNotEqual(result.returncode, 0)
        self.assertNotIn("is not listed", result.stdout)
        self.assertEqual(self.log(self.gh_log), [])
        self.assertFalse(self.installed().exists())

    def test_an_earlier_install_is_cleared_first(self):
        stale = self.runner_temp / "nika-bin"
        stale.mkdir()
        (stale / "nika").write_text("#!/bin/sh\necho stale\n")
        (stale / "leftover").write_text("old\n")
        self.publish("0.126.1", members=(("README", b"no engine here\n"),))
        result = self.run_installer("0.126.1")
        self.assertEqual(result.returncode, 1)
        self.assertIn(
            "::error::nika-linux-x64-0.126.1.tar.gz holds no regular file named nika;"
            " refusing to install",
            result.stdout,
        )
        self.assertFalse(self.installed().exists())
        self.assertFalse((stale / "leftover").exists())
        self.assertEqual(self.github_path.read_text(), "")

    def test_a_linked_nika_is_refused(self):
        self.publish("0.126.1", members=(("engine", b"#!/bin/sh\n"), ("nika", None, "engine")))
        result = self.run_installer("0.126.1")
        self.assertEqual(result.returncode, 1)
        self.assertIn("holds no regular file named nika; refusing to install", result.stdout)
        self.assertNotIn("installed nika", result.stdout)
        self.assertEqual(self.github_path.read_text(), "")

    def test_signer_identity_follows_the_repository_move(self):
        cases = {
            "0.105.0": LEGACY_IDENTITY,
            "0.107.0": LEGACY_IDENTITY,
            "0.123.0-preview.1": LEGACY_IDENTITY,
            "0.123.9": LEGACY_IDENTITY,
            "0.124.4": LEGACY_IDENTITY,
            "0.105.0-rc.1": LEGACY_IDENTITY,
            "0.124.4-rc.1": LEGACY_IDENTITY,
            "0.124.5-rc.1": NEW_IDENTITY,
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

    def test_unverifiable_releases_are_refused_by_name_before_any_download(self):
        for version in UNVERIFIABLE:
            with self.subTest(version=version):
                self.publish(version)
                result = self.run_installer(version)
                self.assertEqual(result.returncode, 1)
                self.assertEqual(
                    result.stdout,
                    f"::error::nika {version} has no build provenance this action can verify;"
                    " set engine-version to 0.105.0, or to 0.107.0 or later\n",
                )
                self.assertEqual(self.log(self.curl_log), [])
                self.assertEqual(self.log(self.gh_log), [])
                self.assertFalse(self.installed().exists())

    def test_gh_older_than_2_68_is_refused_before_any_download(self):
        self.publish("0.126.1")
        for version in ("2.45.0", "2.67.1", "1.99.9"):
            with self.subTest(gh=version):
                result = self.run_installer("0.126.1", gh_version=version)
                self.assertEqual(result.returncode, 1)
                self.assertEqual(
                    result.stdout,
                    f"::error::nika-action needs gh 2.68.0 or later to verify the engine"
                    f" (found {version}); upgrade gh on this runner\n",
                )
                self.assertEqual(self.log(self.curl_log), [])
                self.assertFalse(self.installed().exists())

    def test_gh_2_68_and_later_install(self):
        self.publish("0.126.1")
        for version in ("2.68.0", "2.102.0", "3.0.0"):
            with self.subTest(gh=version):
                result = self.run_installer("0.126.1", gh_version=version)
                self.assertEqual(result.returncode, 0, result.stdout + result.stderr)

    def test_an_unreadable_gh_version_is_refused(self):
        self.publish("0.126.1")
        result = self.run_installer("0.126.1", gh_version="DEV")
        self.assertEqual(result.returncode, 1)
        self.assertIn("(found an unreadable version); upgrade gh on this runner", result.stdout)
        self.assertEqual(self.log(self.curl_log), [])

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
