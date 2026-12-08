# Security

## Reporting

Please report vulnerabilities privately via
[GitHub security advisories](https://github.com/nika-open/nika-action/security/advisories/new)
— not in public issues. You'll get an acknowledgment within 72 hours.

## What this action does and does not do

- **Static by default.** The `check` lane parses your workflow file and
  renders a report. No workflow executes, no provider is called, no secret
  is read. The `test` lane runs `nika test` against the offline mock
  provider — still zero keys.
- **There is no run lane.** An unknown `mode` is refused by name. Executing
  workflows belongs in your own job steps, deliberately.
- **Checksum- and provenance-verified install.** The engine archive is
  downloaded from the pinned GitHub release, checked against the release's
  `SHA256SUMS`, and its GitHub build attestation is verified before it is
  extracted: the engine's `release.yml` built it at that exact tag, on a
  GitHub-hosted runner (fail-closed; gh 2.68.0 or later is required, and
  GitHub-hosted runners include it). Pin the action
  itself by full SHA for the strongest supply-chain posture:
  `uses: nika-open/nika-action@<commit-sha> # v1.x.y`. The README's
  quick start shows the current release's pin, kept up to date by the
  release workflow.
- **Fork PRs degrade, never escalate.** The default fork token is
  read-only: the sticky comment falls back to the step summary. Do not
  grant `pull_request_target` to work around this — the README says the
  same, on purpose.
- **What the provenance check covers.** It binds the archive to the engine
  repository, its release workflow and the release tag. The engine release
  also publishes SLSA provenance (`multiple.intoto.jsonl`); this action does
  not verify that statement. To check a tarball by hand:
  `gh attestation verify <tarball> --repo nika-open/nika`. Releases from
  0.107.0 to 0.124.4, and 0.105.0, were attested by `supernovae-st/nika`,
  the engine's name before it moved: the action verifies those, and you can
  by hand, with `--owner supernovae-st --signer-workflow
  supernovae-st/nika/.github/workflows/release.yml`.
- **Which engine versions install.** Only a release whose provenance can be
  verified: 0.105.0, and 0.107.0 or later. Releases before 0.105.0 carry no
  build attestation, and 0.106.0 and 0.106.1 none made at their release
  tag, so an `engine-version` set to one of them stops the job before any
  download. A pre-release of an allowed version is checked the same way and
  installs only if its own provenance verifies at its tag. There is no way
  to install an engine without the check.

## Supported versions

The `v1` major tag tracks the latest v1.x.y release. Older tags stay
available but only the newest v1 receives fixes.
