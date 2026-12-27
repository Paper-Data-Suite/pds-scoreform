# Changelog

All notable changes to ScoreForm will be documented in this file.

ScoreForm uses milestone-based development while it remains in early active development. It is not yet recommended for high-stakes grading without manual verification.

## Version Policy

While ScoreForm is in active pre-1.0 development, `pyproject.toml` tracks the current active development package version using PEP 440 development versions. For example, `0.7.0.dev0` means active development toward the `v0.7.0` milestone.

When a milestone is formally released/tagged, the package version should move to the final release number, such as `0.8.0`. When development resumes toward the next milestone, the version should move to the next development version, such as `0.9.0.dev0`.

GitHub milestones are project-management buckets. Package versions describe installable application/package state. Making the repository public is a visibility change and does not automatically require changing the package version from a development version to a final release version.

## [Unreleased]

## [v0.14.0] - Candidate

- Hand classroom changes and Notes to Core, checking the active workspace and school year on return. Require Core 0.6.9 or later within 0.6.x. Only 0.6.9 is approved for classroom writes.
- Add a second printed QR code and fallback reading for damaged scans. Keep manual review for ambiguous results.
- Exercise the assessment lifecycle using a repeatable 29-student synthetic classroom.

## [v0.13.0] - 2026-10-10

### Added

- Public `scoreform_academic_result_reader_v1` reader-contract support declared
  through Core v0.6.5 `PublicationReaderSupport`, bound to the unchanged
  `scoreform_academic_result_manifest_v1` manifest.
- Bounded, recoverable class-roster/metadata commits and durable create-only
  assignment persistence.

### Changed

- Raised the active Core requirement to `pds-core>=0.6.5,<0.7` and qualified
  producer-reader compatibility against the authenticated Core v0.6.5 wheel.
- Improved QR print readability through larger vector symbols, with OpenCV-first
  decoding and a bounded ZXing recovery fallback.

### Fixed

- Spreadsheet-formula injection escaping in teacher-facing CSV exports.
- Preserved failure-closed recovery and explicit supervision for scan handling.

### Compatibility

- Preserved the Academic Work and Academic Result Manifest v1 schemas and native
  Standards/Profile identities. Producer readers do not select attempts, grade,
  calculate proficiency, or implement Meridian/Vitrine policy.
- Historical ScoreForm v0.12.1 evidence remains tied to its original release.
- Physical printing/scanning: `physical_acceptance: not_claimed` unless an
  independent owner test is performed and recorded.

## [v0.12.1] - 2026-10-06

### Fixed

* Corrected `scoreform_academic_result_manifest_v1` so durable Core Standards
  Profile and Standard identities are validated in the Core Standards identity
  domain rather than through the unrelated generic routing/path identifier
  grammar. Punctuation-bearing identities are preserved exactly.
* Added regression coverage for model construction, canonical round-trip,
  Core-backed generation, guided Share Results publication, the public
  consumer-neutral reader, and clean installed-wheel publication paths.

### Compatibility

* Retains `scoreform_academic_result_manifest_v1`; this is a validation repair,
  not a structural manifest-v2 change. Existing v1 manifests remain valid.
* ScoreForm <=0.12.0 readers may reject corrected v1 manifests containing
  punctuation-bearing durable Standards identities. ScoreForm >=0.12.1 accepts
  and preserves those identities exactly.
* Runtime compatibility remains Python >=3.11 and `pds-core>=0.6.4,<0.7`, with
  exact release qualification against Core v0.6.4.
* Meridian remains downstream and must separately qualify the exact ScoreForm
  0.12.1 reader before broadening its supported producer-reader identity.
* Physical printer/scanner acceptance is unchanged by this manifest-only repair;
  automated qualification records `physical_acceptance: not_claimed`.

## [v0.12.0] - 2026-10-02

### Added

* Added descriptive Results Analysis with Assignment Overview, exact Student
  Detail, Question Analysis, and Standards Analysis while preserving every
  attempt and applying no best/official/Grade-bearing attempt policy.
* Added deterministic CSV, versioned JSON, and PDF Results Analysis reports;
  teacher-readable Standard labels/current-profile ordering; format-aware
  create-only destinations; and explicit safe post-export open actions.
* Added isolated installed-wheel Results Analysis acceptance and v0.12 combined
  installed qualification against exact released Core v0.6.4.
* Added privacy-bounded diagnostic-persistence warning events, guided aggregate
  reporting, and isolated installed-wheel qualification for ScoreForm scoring
  diagnostics.

### Changed

* Raised the active Core dependency floor to `pds-core>=0.6.4,<0.7` because
  ScoreForm's next release relies on Core v0.6.4's bounded retained-source
  writer. Routine CI, Release Readiness, installed acceptance, and the local
  authoritative release gate now qualify against the exact published Core
  v0.6.4 wheel (`SHA-256: 48cea9317f2967bdc0f2d4c14349a56677c7c3f8211f0f33978ccb1a1c75859b`) rather than Core v0.6.2/v0.6.3
  endpoints or a locally rebuilt sibling Core wheel.

### Fixed

* Made optional scoring diagnostic artifacts non-authoritative: diagnostic
  filenames are bounded and opaque, diagnostic PNGs are encoded before
  ScoreForm-owned create-only persistence, and diagnostic write failures no
  longer invalidate otherwise valid routed page scoring or replace substantive
  OMR failure categories.

### Compatibility

* Preserves `scoreform_academic_work_v1`,
  `scoreform_academic_result_manifest_v1`, `academic_result_set`,
  `academic_results`, and the consumer-neutral exact-attempt reader.
* Results Analysis is descriptive only; Standards remain alignment metadata and
  do not become proficiency/mastery/Grade policy.
* Historical v0.10.0 and v0.11.0 release records remain immutable evidence.

### Testing

* Qualifies the release path against exact Core v0.6.4, the v0.12 combined
  installed workflow, and the dedicated Results Analysis installed-wheel gate.
* Automated qualification explicitly reports physical printer/scanner
  acceptance as `not_claimed`.

## [v0.11.0] - 2026-08-27

### Added

* Added safe assignment copying, reusable non-student setup presets, atomic
  bulk key/alignment entry, and semantic multi-class generation.
* Added task-oriented Assignment Management and session-scoped active/recent
  assignment context.
* Added guided retained PDS2 scan-to-results, teacher-facing recovery, one
  guided Share Results with Meridian path, privacy-minimal diagnostics, and
  Core module-operations attention/readiness integration.
* Added combined installed v0.11 acceptance and project-owner physical
  printer/scanner qualification, including duplicate idempotency, missing-page
  recovery, first publication, and exact successor supersession.
* Added a deterministic #195-to-v0.11.0 wheel-equivalence verifier so a
  metadata-only version promotion can be distinguished from a runtime change
  that requires physical retesting.

### Changed

* Finalized the live package/release identity at `scoreform 0.11.0`.
* Strengthened `SECURITY.md` for the v0.11 local-first data surface, including
  retained scans, generated physical materials, diagnostics, backups/sync,
  repository hygiene, incident response, and Core/ScoreForm/Meridian trust
  boundaries.
* Raised the supported Core operations floor to `pds-core>=0.6.2,<0.7` and
  qualified the complete release path against exact Core 0.6.3.
* Preserved `scoreform_academic_work_v1`,
  `scoreform_academic_result_manifest_v1`, `academic_result_set`,
  `academic_results`, and the exact consumer-neutral reader contract; the
  distribution-version change does not create a producer schema revision.

### Compatibility

* ScoreForm still preserves all attempts and selects none as official,
  latest/highest/best, Grade-bearing, or proficiency-bearing evidence.
* ScoreForm does not import or depend on Meridian, Vitrine, Quillan, Concord,
  Portia, or `paper-data-suite`.
* Meridian must separately qualify exact ScoreForm reader version `0.11.0`;
  its existing exact `0.10.0` adapter binding is not silently broadened.
* Paper Data Suite v0.1.0 remains an immutable released composition containing
  its exact ScoreForm 0.10.0 artifact.

### Testing

* Release readiness retains Core 0.6.2 floor qualification, exact Core 0.6.3
  full qualification, focused installed gates, combined installed acceptance,
  artifact inspection, clean wheel/sdist installs, and owner-controlled
  physical acceptance.


## [v0.10.0] - 2026-08-08

### Added

* Added `scoreform_academic_work_v1` Academic Work Registration and immutable
  `scoreform_academic_result_manifest_v1` generation for ScoreForm results.
* Added the installed `paper_data_suite.publication_producers` ScoreForm profile
  for `academic_result_set` with `points`, `question_evidence`, and
  `multiple_attempts` capabilities and no fabricated source record.
* Added Core-owned publication, exact replay, supersession, withdrawal, catalog,
  and registry-audit workflows while preserving immutable producer history.
* Added the consumer-neutral `scoreform.academic_result_reader` for canonical
  bytes and exact source/student/attempt/question/response lookup.
* Added clean-wheel end-to-end producer acceptance from native synthetic results
  through registration, manifests, publication, reader verification,
  supersession, withdrawal, catalog reconciliation, and Core audit.
* Added a v0.10.0 release compatibility audit that mechanically enforces the
  Core range, exact producer profile, explicit-attempt reader boundary, and
  sibling-module isolation required by downstream consumers.

### Changed

* Upgraded the runtime/release contract from PDS Core 0.5 to
  `pds-core>=0.6,<0.7`, qualified against the exact released Core 0.6.0 wheel.
* Assigned the Core 0.6 publication/reader implementation the unique
  `scoreform 0.10.0` distribution identity instead of reusing the historical
  `0.9.1` identity.

### Compatibility

* ScoreForm preserves every producer attempt and non-score response state and
  applies no latest/highest/best/official attempt policy.
* Standards IDs remain alignments; ScoreForm does not infer proficiency,
  mastery, course Grades, or portfolio eligibility.
* ScoreForm has no Meridian, Vitrine, Quillan, Concord, or Portia runtime
  dependency. Meridian may bind to the exact released 0.10.0 reader identity,
  while Vitrine Candidate discovery remains downstream policy.

### Testing

* Release readiness validates the exact Core 0.6 dependency range, artifact
  contents, clean wheel/sdist installations, installed producer profiles,
  installed reader origin, and the full installed producer lifecycle.
* The mandatory real printed-and-scanned release acceptance remains an
  owner-operated gate before v0.10.0 publication.

## [v0.9.1] - 2026-07-17

### Added

* Added post-generation menu actions that can open the generated class packet,
  individual-sheets folder, class ScoreForm work folder, or blank template
  through PDS Core after explicit teacher selection; direct commands remain
  prompt-free.

* Added assignment and per-question standards-alignment validation against the
  shared PDS Core standards-library contract.
* Added `check_dependencies.ps1` to verify the repository-local environment,
  the `pds-core>=0.5,<0.6` package contract, third-party imports, and Poppler
  availability.
* Added read-only assignment-results viewing with per-student recent score,
  total, and attempt-count summaries without changing grading policy or
  historical rows.
* Added staged assignment editing for title, per-question answer keys, and
  existing-standard-ID alignment. Identity, question count, and choices remain
  locked, and editing does not regenerate sheets, rescore scans, or rewrite
  results.
* Added staged roster editing through shared Core roster APIs, preserving
  optional columns, immutable student IDs, and historical generated materials.
* Added CLI and menu controls for showing, opening, and closing the shared
  active school year without moving, archiving, or rewriting classroom data.
* Added side-effect-free standards-usage event construction plus a separate
  explicit recording helper. Usage recording remains opt-in.
* Added standards alignment during assignment creation, including selection
  from and creation within the shared standards library; assignments store
  standard IDs only.
* Added plain-paper result entry as a separate route-free workflow.
* Added copy, move, and off scan-filing modes with full-success,
  single-assignment eligibility, retained-source preservation, safe original
  handling, and assignment-local scored copies.
* Added module-qualified ScoreForm work under
  `classes/<class_id>/modules/scoreform/work/<assignment_id>/`.
* Added immutable answer-sheet issuance and page records, unique Core PDS2 route
  registrations created before rendering, and separate identities for
  individual and class-packet print copies.
* Added the installed `paper_data_suite.modules` ScoreForm profile and
  defensive route handler for PDS Core 0.5.
* Added retained-source Core dispatch, issuance-based multi-page attempt
  assembly, and routed-results schema version 2.
* Added Core schema-v2 scan-review failure persistence and append-only
  resolution workflows.
* Added active standard and compact registered layouts plus managed
  regeneration with fresh immutable identities.

### Changed

* Reordered new schema-v2 managed result files for teacher use: identity,
  `Score`, `Total`, and contiguous question pairs now precede page, attempt, and
  provenance metadata. Existing pre-release v2 files retain read compatibility
  and normalize atomically on their next successful export transaction.
* Changed PDS2 attempt idempotency to `source_sha256 + issuance_id`, so a renamed
  or newly retained copy of identical scan bytes does not add another attempt;
  retained-source and assignment-filed audit evidence remain governed by their
  existing layers.

* Extracted workspace, school-year, help/version, scoring, scan-menu, roster,
  assignment, standards, generation, and QR workflows into focused modules
  while preserving the public CLI entry point and teacher-facing behavior.
* Removed transitional monkeypatch and synchronization bridges after workflow
  ownership moved to the focused modules.
* Replaced signature-inspection-based scoring dispatch with explicit call
  paths.
* Hardened routed and manual scoring failure accounting so full success,
  partial success, zero success, export failure, processed pages, scored pages,
  and failed/skipped pages are reported explicitly.
* Hardened routed-result writes with destination preflight checks,
  idempotent schema-v2 identity, and failure-aware export reporting.
* Privacy-minimized QR diagnostics and result `source_file` values by default
  while retaining enough provenance for audit and review.
* QR payloads now contain only canonical PDS2 locator identity. Student,
  logical-page, question-range, layout, answer-key, attempt, and result
  semantics come from authoritative records.
* Routed results now preserve aligned route, page, logical-page, source-page,
  retained-path, source-scan, digest, and intake provenance.
* Manual answer-key scoring, plain-paper entry, and routed PDS2 scoring are
  explicitly separate workflows.
* Current routed histories and persisted Core metadata require aware
  timestamps.

### Removed

* Removed active PDS1 and OMR1 parsing and generation.
* Removed QR-carried ScoreForm semantics and obsolete QR compatibility APIs.
* Removed unqualified work-root discovery and universal assignment paths.
* Removed schema-v1 routed-results migration, `legacy_scan`, generic migration
  gates, and obsolete schema-v1 scan-review creation paths.
* Removed remaining transitional CLI/workflow compatibility bridges that no
  longer owned behavior.

### Documentation

* Moved normal-use source-menu rehearsal and generated-PDF inspection ahead of
  merge, the authoritative release gate, and artifact building. Clarified that
  Python 3.11 verifies the supported minimum while the owner may run the menu
  and physical test on any interpreter satisfying Python 3.11 or newer.

* Documented the development and release Core dependency contracts, including
  separate noneditable Core and ScoreForm wheels.
* Established `run_tests.ps1` as the authoritative local release-readiness
  gate.
* Updated Windows, PowerShell, Poppler, setup, teacher workflow, QR outcome,
  scan filing, privacy, diagnostics, and local-output guidance.
* Added release packaging, artifact inspection, clean-install, installed
  profile, and physical-paper acceptance procedures.

### Compatibility

PDS1 and OMR1 sheets are unsupported. Historical schema-v1 routed-result files
are not migrated. Assignments must use canonical module-qualified work.
Previously printed legacy sheets cannot be assigned fabricated PDS2 routes;
generate new v0.9.1 PDS2 sheets for routed scoring.

### Testing

* Added coverage for assignment and roster editing, result viewing, school-year
  controls, standards alignment and usage helpers, scan-filing safeguards,
  explicit failure accounting, privacy boundaries, and release metadata.
* Added coverage for registered one-page and multi-page generation and scoring,
  compact layout, regeneration, duplicate/conflict/missing observations,
  rescan idempotence, manual workflows, scan review and resolution, module
  isolation, retained provenance, mixed-module dispatch, unsupported schemas,
  schema-v1 rejection, and filing modes.
* Added nonpublishing Python 3.11 release-readiness CI, deterministic artifact
  checks, clean wheel/sdist install validation, and installed end-to-end smoke
  tests.
* The mandatory real printed two-page acceptance test remains pending until the
  project owner records its result; publication is blocked until it passes.

## [v0.8.1] - 2026-06-06

### Changed

* Reorganized the terminal menu around teacher-centered workflows.
* Moved generation, scoring, QR decoding, assignment creation, and assignment validation under Assignment Management.
* Kept `setup-assignment` available through direct CLI while removing it from the normal teacher-facing menu.
* Standardized interactive menu headers so `ScoreForm` appears consistently above main menu and submenu screens.
* Added restrained green title styling for supported interactive terminals, with plain-text fallback for captured or non-interactive output.
* Tightened `scripts/update_version.py` so generated version assertions distinguish final release versions from matching development versions.

### Testing

* Updated menu workflow tests for the reorganized menu structure.
* Added tests for menu header formatting and color fallback behavior.
* Added tests for strict version updater assertion generation.

## [v0.8.0] - 2026-06-05

### Added

* Added interactive terminal-menu screen clearing and pauses after important output.
* Added read-only roster viewing through the roster management menu.
* Added a scan picker for supported files in `scans_inbox/`.
* Made QR-aware routed scoring the recommended/default terminal-menu scoring workflow.
* Added QR-aware batch failure summaries.
* Added non-overwriting debug image filenames for repeated scoring runs.
* Added `run_fast_tests.ps1` for fast pytest, whitespace, and generated/private artifact checks.

### Changed

* Kept direct CLI scoring script-friendly with explicit path support and existing scoring modes.
* Clarified that routed `results.csv` files are audit logs, not final gradebook exports.
* Updated README, roadmap, changelog, and development-plan documentation for the completed `v0.8.0` workflow state.
* Finalized the package version at `0.8.0`.

### Testing

* Updated version assertions for `0.8.0`.
* Preserved full regression coverage through `run_tests.ps1` and fast development checks through `run_fast_tests.ps1`.

## [v0.7.0] - Robustness, Cleanup, and Public Readiness

### Added

* Added a synthetic scoring accuracy fixture for deterministic known-answer OMR checks.
* Added CLI failure-mode tests for invalid commands, missing files, invalid assignment files, invalid roster files, and nonexistent score inputs.
* Added public `ROADMAP.md` while preserving `docs/development_plan.md` as the detailed working document.
* Added public `CHANGELOG.md` for milestone history and current work.

### Changed

* Organized generated local artifacts under ignored `local_outputs/` folders.
* Completed an initial general cleanup pass covering PowerShell helper names, score command help text, and confirmed unused imports.
* Configured pytest collection so generated artifact folders are not collected as tests.

### Documentation

* Continued public-readiness documentation work while keeping active-development limitations explicit.

## [v0.6.0] - Flexible Form Configuration and Standards Metadata

### Added

* Added the initial pytest suite for focused module-level checks.
* Added support for single-page assignments with 1-15 questions.
* Added an optional question-level standards metadata foundation in assignment JSON.
* Added preservation of optional roster columns when roster CSV files are loaded.

### Changed

* Kept assignment files without standards metadata valid.
* Kept standards metadata separate from scoring behavior, QR payloads, result routing, and roster CSV output.

### Testing

* Added pytest coverage for QR validation, assignment validation, roster validation, folder helpers, template filename helpers, variable question counts, and CSV export behavior.

## [v0.5.0] - Roster and Assignment Management

### Added

* Added menu-driven roster creation without manual CSV editing.
* Added menu-driven assignment creation without manual JSON editing.
* Added parent-directory creation for roster and assignment output paths.
* Added validation after roster and assignment files are saved.
* Added overwrite confirmation before replacing existing roster or assignment files.

### Changed

* Expanded the terminal menu into basic roster and assignment management workflows.

### Testing

* Added regression coverage for menu-driven roster creation and assignment creation.

## [v0.4.0] - Installable Command

### Added

* Added editable installation support.
* Added the `scoreform` console command.
* Added `scoreform/cli.py` as the package CLI entry point.
* Added `pyproject.toml` packaging metadata.

### Changed

* Preserved backward-compatible `python main.py` commands.
* Made `scoreform` with no arguments launch the terminal menu by default.

### Testing

* Added regression coverage for editable install and the `scoreform` command.

## [v0.3.0] - Teacher-Friendly Terminal Menu

### Added

* Added a basic terminal menu.
* Wrapped existing CLI workflows for generating sheets, scoring scans, decoding QR codes, validating files, and setting up assignment folders.

### Changed

* Preserved direct CLI commands while adding a menu-based workflow.

## [v0.2.0] - Scan Workflow and Auditability

### Added

* Added scan source tracking in result rows.
* Added project-level `scans_inbox/` creation.
* Added QR-aware debug image routing into assignment folders.
* Added duplicate and attempt handling with per-attempt metadata.
* Added assignment collision protection using semantic assignment JSON comparison.

### Changed

* Improved routed result auditability with source file, timestamp, and attempt metadata.
* Preserved generated scan files instead of adding destructive scan movement behavior.

### Fixed

* Prevented mismatched assignment JSON files from silently overwriting existing assignment folders.

### Testing

* Added regression coverage for assignment collision protection and duplicate/attempt handling.

## [v0.1.0] - QR-Aware Scoring With Routed Results

### Added

* Added QR-coded personalized answer sheets.
* Added QR-coded class packet PDFs.
* Added QR-aware scoring metadata extraction.
* Added QR-aware class packet and mixed-scan scoring.
* Added routed results into class and assignment folders.
* Added roster-enriched routed results.

### Changed

* Preserved legacy/manual scoring workflows when an explicit answer key is provided.

### Testing

* Added regression coverage for QR decoding, QR-aware scoring, mixed scans, routed results, and roster-enriched routed results.
