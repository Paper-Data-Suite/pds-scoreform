# Issues #231 / #232 — ScoreForm roster authority and synthetic workflow

## Scope

Development candidate only. Baseline is ScoreForm main
`2b8dc57c305daf2cd65892cd9c42e4faa5a10c75` (tree
`c5abae5516caa0c1e35e6f682c0e4c609e17e771`), after QR #233. No release,
dependency-floor promotion, Core vocabulary activation or native writer activation.
Keep #231 and #232 open until qualification and owner decisions are reconciled.

- Route shared class/roster administration to Core's v1 public menu contract;
  no ScoreForm fallback writes. Core v0.6.8 advertises the contract but has
  the known stale-selection defect [Core #263](https://github.com/Paper-Data-Suite/pds-core/issues/263).
  The classroom release allowlist is deliberately empty until the corrected
  released artifact is reviewed and approved. Test-only injection of an exact
  isolated candidate does not authorize operational activation.
- The Home and Assignment Management safe menu boundaries can invoke Notes
  through the public Core command parser and capability check. No interception
  at free-text, answer, path, or confirmation prompts. Core owns save status.
  Caller rechecks workspace, year, class, roster, assignment revision, and
  standards; uncertain or changed context is cleared rather than guessed.
- Do not write canonical roster CSVs through the standalone export helper,
  including resolved aliases, linked or redirected targets. No new
  metadata-first pair transaction. The old #227 transaction implementation is
  retained as a test-only historical journal fixture; the shipped recovery
  utility remains explicit and refuses when enrollment history exists.
- `generate --rosters` and `setup-assignment` retain their signatures, but
  require an existing matching canonical Core roster. Missing or conflicting
  state cannot create a class, overwrite a roster or create an assignment
  directory. Fresh synthetic classes are created by the Core writer, not an
  accidental ScoreForm setup side effect. Existing native scoring, assessment,
  QR/OMR, result correction, recovery and publication contracts stay module-owned.
- The interim policy is intentionally fail-closed, not a claim that the
  reviewed-roster API has been adopted or qualified. It does not promise an
  OS security sandbox or cross-process mutex. Revisit a direct reviewed writer
  only if a justified ScoreForm-specific use case remains after shared-menu
  adoption and an eligible Core contract is released.

## Synthetic Lab integration

Follow [Suite #72](https://github.com/Paper-Data-Suite/pds-paper-data-suite/issues/72)
and [Synthetic Lab SAFETY.md](https://github.com/Paper-Data-Suite/pds-synthetic-lab/blob/main/SAFETY.md).
Fixture family `pds-synthetic-lab-v1`. No production files, even enumeration,
hashing or read-only tests. The Lab supplies datasets/recipes, not module
release decisions. ScoreForm owns its tests and receipts. Do not require a new
central admission for every development run.

The standalone module recipe `scripts/verify_issue231_synthetic_workload.py`
generates 29 wholly fictional learners (including same names and leading-zero
IDs), a 15-question assignment and deterministic responses derived from a seed.
It uses native Core roster/metadata/standards writers and installed ScoreForm's
actual generate CLI, digitally marks the issued packet (including rotation),
routes through real scan dispatch and scoring, appends one manual successor,
validates history, generates a producer manifest and verifies a real Core
publication. The seed reproduces logical inputs, not timestamps, random route
IDs or rendered PDF bytes. Native/physical scanner acceptance and Suite
composition acceptance remain separate.

For each run the owner provisions a **fresh** non-sync synthetic lab with
`workspaces/`, a separate profile/temp directory and an authenticated
lab-local virtual environment. Create the marker only in that new lab:
```json
{"schema":"pds_scoreform_issue231_lab_v1","fixture_family":"pds-synthetic-lab-v1","synthetic_only":true}
```
Save as `.pds-scoreform-synthetic-lab.json`. Set HOME, USERPROFILE, APPDATA,
LOCALAPPDATA, XDG_CONFIG_HOME, TEMP, TMP and TMPDIR to existing lab-only
directories. Set PDS_WORKSPACE_ROOT to a **new absent** direct child of
lab/workspaces, named `scoreform-<unique-run>`. The guard refuses noncanonical
paths, redirected ancestry, incorrect marker, profile/runtime outside lab,
inherited mismatched workspace, or an existing run target. Authenticate exact
wheels and run pip check first. From the lab-only interpreter:

```text
python -I -B verify_issue231_synthetic_workload.py --lab <absolute-lab> --workspace <absolute-new-workspace> --seed 231
```

The recipe writes a JSON receipt and input expectation manifest within the run,
not to any shared or operational profile. No destructive cleanup, hosted CI,
installation in the normal PDS environment, printer/scanner or release action.
