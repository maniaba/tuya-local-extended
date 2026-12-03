# Compatibility

Tuya Local Extended `0.1.0-alpha.2` uses Home Assistant 2026.11.0 as its HACS minimum. Automated tests cover the following exact combinations on Python 3.14.8. The companion can also run by itself on the tested Home Assistant versions. [Machine-readable compatibility matrix](../compatibility.yaml)

| Tuya Local | Exact commit | Home Assistant releases | TinyTuya |
| --- | --- | --- | --- |
| `2026.11.2` | `9f3493f0a76384c6d2b1297bab41ac5c8cb550b8` | `2026.11.0`, `2026.11.3` | `1.21.2` |

The upstream `main` snapshot on December 1, 2026 pointed to the same commit as the stable release. CI tests `main` as a moving experimental target. The compatibility promise applies to the exact stable release above. [Tuya Local release 2026.11.2](https://github.com/make-all/tuya-local/releases/tag/2026.11.2)

The coexistence test loads an unmodified Tuya Local switch and a companion entry in one Home Assistant instance. It checks the switch state, device and entity IDs, upstream config and options, cache invalidation, protocol rotation, and unload behavior. All 102 extension tests and 119 selected upstream tests passed on each listed Home Assistant version. The extension suite measured 91% line coverage on 2026.11.3. A separate TinyTuya wire suite passed 49 tests at the corresponding library commit.

## Runtime checks

The companion reads the installed Tuya Local manifest through Home Assistant’s integration loader. It checks the reported integration version, the shared TinyTuya requirement and the version and method signatures of the installed TinyTuya transport hooks. An installation from HACS may contain only release files, so the exact commit is verified in the test checkout. The companion uses Home Assistant’s config entry APIs to prevent concurrent ownership of the same physical device and to read connection settings from eligible, fully unloaded upstream entries. [Architecture decision](architecture/ADR-001-extension-strategy.md)

If the manifest version or TinyTuya requirement differs, the companion reports a repair issue and declines setup. The original Tuya Local integration continues using its own runtime. If you update Tuya Local first, expect companion measurement collection to pause until a compatible extension release is installed. Device registration fields, the installed TinyTuya API, and the version constraints shared by both integrations are the primary risks from future releases.

## Upstream release monitoring

The scheduled workflow checks GitHub’s latest stable Tuya Local release and resolves its tag to a commit. When that exact revision is absent from the supported matrix, the workflow checks the manifest and dependency contract, runs the tests against the candidate, and writes a report in the job summary. The coexistence test first checks that the runtime rejects an unknown version, then evaluates the candidate using a test-only allowlist override. Matrix updates go through review. [Monitoring workflow](../.github/workflows/upstream-check.yml)

These are software compatibility results. Local TCP support, actual DPS mappings, and reporting with sensor internet access blocked require physical-device verification.
