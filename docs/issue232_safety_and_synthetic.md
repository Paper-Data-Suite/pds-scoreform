# Issues #231 / #232 — ScoreForm roster authority and synthetic workflow

## Scope

The 0.14.0 candidate requires Core >=0.6.9,<0.7. The classroom write gate
accepts exactly 0.6.9. See the [candidate audit](v0.14.0_release_audit.md)
for the distinction between feature rehearsals and final release qualification.

The original development rehearsal started from ScoreForm main
`2b8dc57c305daf2cd65892cd9c42e4faa5a10c75` (tree
`c5abae5516caa0c1e35e6f682c0e4c609e17e771`), after QR #233. That rehearsal left the dependency floor unchanged.
Suite deployment and ScoreForm-native roster writes remain disabled for this candidate.
Keep #231 and #232 open until qualification and owner decisions are reconciled.

- Route shared class/roster administration to Core's v1 public menu contract;
  no ScoreForm fallback writes. Core v0.6.8 advertises the contract but has
  the known stale-selection defect [Core #263](https://github.com/Paper-Data-Suite/pds-core/issues/263).
  The successor candidate allowlists only the reviewed corrected Core 0.6.9
  release (wheel SHA256
  `1a0dd68593106c74a7dcb159cc642d424199f52708ea04385df129a430d3a9f4`).
  Unreviewed releases still refuse; native ScoreForm writes remain disabled.
  This is candidate qualification, not operational or managed Suite activation.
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

## Core 0.6.9 successor: combined installed rehearsal

Use the exact candidate ScoreForm wheel and the authenticated released Core
0.6.9 wheel in a lab-only environment. Do not alter any existing Claw
development or operational environment. Keep managed Suite 0.2.0 on its
supported pins unless Suite #75 separately admits the new composition.

Execute the combined runner alongside the seed recipe in the same directory:

```text
python -I -B verify_issue232_core069_handoff.py --lab <absolute-lab> --workspace <absolute-new-workspace> --seed 231
```

This uses real installed ScoreForm Home option 3, Core's classroom controller,
and Notes & Tasks at Home and Assignment Management under scripted interactive
terminal I/O. The ten original cases exercise Back, actual roster addition,
cancellation, environment/saved-preference/year drift at confirmation, Notes
Back and save, assignment-menu Notes Back, and native ScoreForm roster-write
refusal. Two additional cases establish Core enrollment baselines for two
identically named students, then edit or remove the second by ID. They check
that the first student and assignment files remain unchanged, the enrollment
history stays coherent, and stale context clears. The verifier checks canonical bytes and assignment-context retention or
invalidation; each case has two independently seeded synthetic workspaces
and an isolated profile. The digital lifecycle remains separate from the
menu cases. Do not enable native ScoreForm writes on the basis of this run.
The optional `--menu-only` is for focused troubleshooting, not the combined
qualification receipt. Physical paper, native ARM64, and managed Suite remain
separate gates.
