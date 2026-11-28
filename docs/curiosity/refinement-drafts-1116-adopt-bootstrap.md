# Refinement draft: Bug #1116 — adopt/bootstrap operator defects

**Parent:** [#1116](https://github.com/akasper/plate/issues/1116) (`Bug`, `status:stub`, `need:refinement`)  
**Reported on:** plate-core 0.8.4 (adopter `akasper/bugflow-clone`); expanded in issue comments (zoodrop, coacharino).  
**Epic context:** [#633](https://github.com/akasper/plate/issues/633) frictionless adoption  
**Prepared:** 2026-11-28 — planning only; does **not** clear stub labels, edit issues, or add release fragments.

Implementers must not contradict merged bootstrap/adoption behavior or in-flight PRs listed below.

---

## Discovery — in-flight and shipped (release-minor)

Evidence base: `gh issue view 1116 --comments`, `gh pr list --state all --search "1116 in:body"`, targeted PR/issue lookup, and sources on `release-minor` (`src/plate_core/bootstrap.py`, `adoption.py`, `github_labels.py`, `health.py`, payload workflows). The `gh plate` command surface lives in `src/plate_core/cli.py` (gh-plate extension delegates here).

| Symptom (#1116) | Shipped on `release-minor` | In flight | Still open |
|-----------------|---------------------------|-----------|------------|
| **S1** Dry-run plan omitted label sync | **`sync-label` actions** in `run_bootstrap()` for plan and apply via `sync_repository_labels_from_registry()` when `.github/labels.yml` exists locally or in the template bundle (`bootstrap.py` ~L1188–1234). Merged [#1273](https://github.com/akasper/plate/pull/1273) (`tests/test_bootstrap_label_sync_1255_1266.py`). Legacy shell path `template_payload/scripts/bootstrap_github.sh` still documents optional `--remove-default-labels`. | [#1528](https://github.com/akasper/plate/pull/1528) (stacked on [#1517](https://github.com/akasper/plate/pull/1517)) tightens `adoption_complete` / mandatory bootstrap messaging — does not replace label sync but will fail incomplete adoption in `gh plate health`. | Default-label **removal** (vs rename-on-collision only in `github_labels.py`); dry-run **test assertion** for registry `sync-label` rows (`test_dry_run_reports_planned_actions` does not cover registry sync); operator confusion when adopters run only the shell script. |
| **S2** `bootstrap --adopt --apply` writes payload straight to **default branch** | Adoption messaging prefers `import-payload` first (`adoption-guide.md`, `bootstrap.py` adoption next_steps ~L1170–1175). | [#1528](https://github.com/akasper/plate/pull/1528) documents required sequence; [#1448](https://github.com/akasper/plate/issues/1448) / parked [#1450](https://github.com/akasper/plate/pull/1450) target merge **policy** on PRs, not bootstrap commit routing. | Apply path still calls `_commit_repository_files(..., default_branch, ...)` for remote template copies (`bootstrap.py` ~L1126–1134). No PR-branch bootstrap for GitHub-side files on mature adopters. |
| **S3** Duplicate starter Epic / Questions after `import-payload` | Skip when `health.open_epic_count > 0` (Epic **label** search) and when open issues carry `Question` label + `[Question]:` prefix (`bootstrap.py` ~L1272–1369). Fragment [#619](https://github.com/akasper/plate/issues/619) adoption notes. | Stub [#1186](https://github.com/akasper/plate/issues/1186) (skip-seed flag); [#1528](https://github.com/akasper/plate/pull/1528) health checks reference bootstrap-seeded artifacts. | **Unlabeled** seed issues do not increment `open_epic_count` (`health.py` L486–487) → duplicate Epic still possible (documented in v0.8.7 release notes). `write_first_qa_seed_marker()` writes **local** `.agentic/adoption/*` only — zoodrop comment: dirty tree after adopt. |
| **S4** Pages deploy workflow runs on non-default branches / PRs | Payload `src/plate_core/template_payload/.github/workflows/pages.yml` and plate repo `.github/workflows/pages.yml` use `on.push.branches: [main]` only (no `pull_request` deploy). | — | Andrew comment Done-when also asked for `workflow_dispatch`, optional PR **build-only** job, and a **payload test** rejecting bare `on: [push]` deploy workflows — **no test** in `tests/test_template_payload_ci_yml.py` / `test_payload_surface.py` yet. Older adopters may still carry pre-fix workflow until import/bootstrap refresh. |

**Related open work (not duplicate scope):** Epic [#633](https://github.com/akasper/plate/issues/633); Feature [#1448](https://github.com/akasper/plate/issues/1448); Task [#1193](https://github.com/akasper/plate/issues/1193) (implementation tracked in [#1528](https://github.com/akasper/plate/pull/1528)). **No open PR implements #1116 (merged #1522 notes that #1116 owns Pages trigger behavior).**

**Public surface constraints:** Any new CLI flags or MCP tools for adoption PR routing or seed control must follow [#1544](https://github.com/akasper/plate/pull/1544) handler registry, [#1536](https://github.com/akasper/plate/pull/1536) inventory, [#1538](https://github.com/akasper/plate/pull/1538) CLI/MCP reference, [#1541](https://github.com/akasper/plate/pull/1541) stable snapshot — do not add `elif` dispatch or undocumented commands.

---

## Recommended implementation order

1. Land **#1528** (after #1517) — adoption_complete baseline; refine child ACs below against its health fields.  
2. **S4** payload guard test (small, template-only) — prevents regression of coacharino symptom.  
3. **S3** idempotent seed detection + local marker hygiene (Bug, `bootstrap.py` / `health.py`).  
4. **S2** adoption apply via PR branch (Feature; likely child of #633 / #1448 alignment, not #1450 alone).  
5. **S1** residual label operator story (optional default-label cleanup, dry-run test, docs parity with `bootstrap_github.sh`).

---

## S1 — Label sync visibility and registry completeness (gaps only)

**Root-cause hypothesis:** On 0.8.4, label sync lived primarily in `scripts/bootstrap_github.sh`. Current `run_bootstrap` syncs from `labels.yml` but never deletes GitHub stock labels (`duplicate`, `enhancement`, …) unless operators pass shell `--remove-default-labels`. Case collisions rename (`bug`→`Bug`) in `github_labels.py`; missing registry entries still fail label-check (zoodrop: required type labels absent when sync skipped or registry not found).

| Gap | Draft acceptance criteria | Test |
|-----|---------------------------|------|
| Plan surfaces labels | `gh plate bootstrap --adopt` (no `--apply`) JSON/human output includes one `sync-label` row per missing registry label with `state=planned`. | Extend `tests/test_bootstrap.py` or `test_bootstrap_label_sync_*` with registry fixture + `apply_mode=False`. |
| Required type labels after adopt | After mocked apply, repo has `Bug`, `Documentation`, `Feedback Response`, `Epic`, `Question` from bundled `template_payload/.github/labels.yml`. | Existing registry sync tests + assert names present post-apply. |
| Default-label policy | Documented single path: either bootstrap invokes optional removal aligned with shell script, or adoption guide requires `bootstrap_github.sh --remove-default-labels` after `gh plate bootstrap`. | Doc test or `test_platform_scripts.py` parity string (if policy = script). |

**Dependencies:** #1273 behavior (keep). #1528 health must treat missing labels as `adoption_complete` gap.

---

## S2 — Remote writes via PR, not default-branch push (gaps only)

**Root-cause hypothesis:** `run_bootstrap` apply always groups template payload into a commit on `default_branch` (`_commit_repository_files`), while mature adoption expects humans/agents to review payload in a PR (`import-payload` covers **local** files only). Re-running apply after import duplicates remote commits.

| Gap | Draft acceptance criteria | Test |
|-----|---------------------------|------|
| Adoption apply does not push to default branch | When `adoption_mode=True`, apply creates a named branch (e.g. `plate/adoption-bootstrap`) and opens or updates a PR; default branch receives changes only via merge. | Integration test with mock `GhClient`: assert branch ref + PR create, no direct `default_branch` commit for payload copy in adopt mode. |
| Plan states PR intent | Dry-run lists `create-adoption-pr` (or equivalent) with branch name and file count. | Plan-mode unit test. |
| Docs alignment | `docs/migration/adoption-guide.md` step 3 matches implemented branch/PR flow (update after code lands). | `test_process_docs` or doc link check if pattern exists. |

**Dependencies:** #633 operator story; coordinate with [#1448](https://github.com/akasper/plate/issues/1448) so bootstrap PR targets correct integration base (`gh plate release status`). **Do not** wait on parked [#1450](https://github.com/akasper/plate/pull/1450) for bootstrap routing — that PR is CI merge policy, not bootstrap write path.

---

## S3 — Idempotent seeds and clean working tree (gaps only)

**Root-cause hypothesis:** Duplicate Epic when `import-payload` or manual issues exist **without** `Epic` label (`open_epic_count` uses `label:Epic` search). Questions dedupe requires `Question` label. `write_first_qa_seed_marker` runs after API seed but leaves `.agentic/adoption/` untracked (zoodrop).

| Gap | Draft acceptance criteria | Test |
|-----|---------------------------|------|
| Title/heuristic dedupe | If any open issue matches bootstrap Epic title pattern or starter Question titles, skip create (not only label search). | Mock issues without labels; assert `create-initial-epic` state `already-configured`. |
| Marker commit guidance | Apply output `next_steps` includes `git add .agentic/adoption` + commit when marker written, or bootstrap stages marker in the same PR branch as S2. | CLI output assertion / integration test. |
| Re-run safety | Second `bootstrap --adopt --apply` does not increase Epic or starter Question counts. | Regression test with pre-seeded labeled issues. |

**Dependencies:** [#1186](https://github.com/akasper/plate/issues/1186) if explicit `--skip-seed` flag is preferred over heuristic; align with #1528 health expectations for seeded artifacts.

---

## S4 — Pages deploy trigger guard (gaps only)

**Root-cause hypothesis:** Pre-0.8.5 template used unrestricted `on: [push]`, deploying docs from every branch. Template on `release-minor` is fixed; drift is unguarded without inventory/ci tests.

| Gap | Draft acceptance criteria | Test |
|-----|---------------------------|------|
| Payload policy | `pages.yml` in template keeps deploy job on `push.branches: [main]` (and optional `workflow_dispatch` if Andrew approves). | YAML parse test in `tests/test_template_payload_ci_yml.py` or `test_payload_surface.py`. |
| Reject bare push deploy | Payload surface validator fails workflows named like Pages deploy that use `on: [push]` without branch filter (or with `pull_request` deploy job). | New negative fixture in payload surface tests. |
| PR-time docs | Optional non-deploy `workflow_call` / `pull_request` job only builds static site — **separate** small Feature if wanted; not required to close #1116 if Done-when satisfied by branch filter + test. | — |

**Dependencies:** None blocking; safe to land before S2.

---

## Suggested child Tasks (GitHub issues)

| Task | Scope | Blocks |
|------|--------|--------|
| T1 — Payload Pages deploy guard | S4 test + template tweak (`workflow_dispatch` optional) | — |
| T2 — Bootstrap adopt PR path | S2 apply/plan branch + PR; adoption-guide update | #1528 messaging |
| T3 — Seed idempotency + adoption markers | S3 heuristics + dirty-tree fix | T2 if markers ride adoption PR |
| T4 — Label dry-run + default-label policy | S1 tests + policy doc or code | #1528 |
| T5 — Stub refinement closure | Human: accept this doc, split Tasks, clear #1116 stub labels when children exist | Andrew |

Use `Bug` for T1–T4 unless PR-path bootstrap is explicitly a `Feature` under #633.

---

## Open questions for Andrew

| # | Question | Recommended default |
|---|----------|---------------------|
| Q1 | Should `gh plate bootstrap --adopt --apply` remain a supported path after S2, or become plan-only with PR apply mandatory? | **Plan-only for remote file copies in adopt mode**; keep `--apply` for greenfield. |
| Q2 | Default GitHub labels: rename-only (current) vs delete stock labels during bootstrap? | **Opt-in delete** mirroring `bootstrap_github.sh --remove-default-labels`, surfaced as a planned bootstrap action when adopt detects stock labels. |
| Q3 | Pages: add `workflow_dispatch` and a non-deploy PR build job now, or only branch-filter + payload test? | **Branch filter + payload test only** for #1116; dispatch/build as follow-up Feature. |
| Q4 | Unlabeled duplicate Epic fix: title heuristic vs require `import-payload` to label seed issues? | **Heuristic + encourage import-payload to apply `Epic`/`Question` labels** on any seed issues it creates. |
| Q5 | Close #1116 when all four Done-when items land, or keep open until #633 adoption E2E on a third-party repo? | **Close when T1–T4 merge with tests**; track #633 separately for PM/30m metrics. |

---

## Issue Done-when mapping (#1116 body)

| Done-when line | Refinement owner |
|----------------|------------------|
| Bootstrap adopt plan includes label sync | **Mostly shipped** — T4 for tests/policy gaps |
| Writes go through branch and PR | **Open** — T2 |
| Re-running does not duplicate seed issues | **Partially shipped** — T3 |
| Pages deploys only from default branch | **Shipped in template** — T1 for guard test + adopter refresh note |

**Plus issue comments:** all required labels after adopt (T4 + #1528 health); clean working tree after adopt (T3).