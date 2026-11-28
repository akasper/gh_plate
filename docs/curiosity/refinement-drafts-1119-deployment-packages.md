# Refinement drafts: Per-deployment-type packages (Epic #1119)

**Parent Epic:** [#1119](https://github.com/akasper/plate/issues/1119) (`status:stub`, `need:refinement`)  
**Parent lifecycle:** [#1107](https://github.com/akasper/plate/issues/1107)  
**Module umbrella:** [#1199](https://github.com/akasper/plate/issues/1199) — per [#1119 comment](https://github.com/akasper/plate/issues/1119#issuecomment-6378026381) and [#1199 body](https://github.com/akasper/plate/issues/1199), deployment packages are **one layer inside** product-type modules, not a fork of the base template.  
**Prepared:** 2026-11-28 — planning only; does **not** clear stub labels, edit issues, or add release fragments.

---

## Discovery — in-flight and shipped (`release-minor`)

Evidence: `gh issue view 1119 --comments`, `gh pr list --state all --search "1119 in:body"` (sibling drafts [#1564](https://github.com/akasper/plate/pull/1564), [#1566](https://github.com/akasper/plate/pull/1566), [#1567](https://github.com/akasper/plate/pull/1567) only), sibling Epic/PR search, `src/plate_core/data/template_payload_manifest.yml`, `import_payload.py`, `bootstrap.py`, merged curiosity drafts [#1008](https://github.com/akasper/plate/pull/1555), [#1116](https://github.com/akasper/plate/pull/1562).

| Artifact / concern | Shipped today | In flight | Gaps (#1119) |
|--------------------|---------------|-----------|--------------|
| **Base payload** (`import-payload` / bootstrap) | Single canonical tree under `src/plate_core/template_payload/`; manifest v2 in `data/template_payload_manifest.yml` ships **web-default** assets (`package.json`, `playwright.config.ts`, `tests/e2e/**`) with `path_rules` that **conflict** on product roots (#617). | [PR #1528](https://github.com/akasper/plate/pull/1528) adoption_complete messaging | No `--package` flag; no overlay merge; Godot/game adopters still receive Playwright scaffold ([#1116](https://github.com/akasper/plate/issues/1116), zoodrop / bugflow-clone). |
| **`.plate` config** | Schema v1.3 (`methodology`, `extensions`, `autonomy`, `platform`) — **no** deployment/module field. | — | Declare chosen package without forking base payload (coordinate [#1113](https://github.com/akasper/plate/issues/1113) registry note: prefer Andrew-approved `.plate` `product` block vs ad-hoc paths). |
| **CI / discovery Epic [#1008](https://github.com/akasper/plate/issues/1008)** | Merged index `docs/curiosity/refinement-drafts-1008-new-repo-workflows.md`; plate-lifecycle refinement on #1031–#1038. | `gh plate setup-ci` / encode-team **not** implemented | Package-owned **test layer defaults** must compose with #1038 bootstrap story, not duplicate full workflow generation in #1119. |
| **Adoption defects [#1116](https://github.com/akasper/plate/issues/1116)** | Merged `refinement-drafts-1116-adopt-bootstrap.md`. | #1528 | Package apply should respect adopt PR path (S2) and seed idempotency (S3) before dogfood. |
| **Game skills [#1184](https://github.com/akasper/plate/issues/1184)** | Full assessment in issue body (source of truth for game package contents). | — | Godot package: upstream router + engine bundle, pinned attribution ([#1199](https://github.com/akasper/plate/issues/1199) must-haves), headless test CI, export workflow — **not** PLATE-authored engine skills. |
| **Deploy surfaces [#1165](https://github.com/akasper/plate/issues/1165)** | Stub only. | — | Per-type OpenAPI / llms.txt / none — attach to package **docs**, not base payload. |
| **Deployment targets [#1113](https://github.com/akasper/plate/issues/1113)** | Stub; ties to #659/#641 scheduled deploy. | — | Store/host checklists referenced by packages; registry location still open. |
| **Legal [#1118](https://github.com/akasper/plate/issues/1118)** | Stub Epic; [sibling-Epics comment on #1118](https://github.com/akasper/plate/issues/1118#issuecomment-6110024500). | Draft PR [#1566](https://github.com/akasper/plate/pull/1566) | Package may **link** type-specific legal checklist paths; legal Epic owns content. |
| **Style [#1120](https://github.com/akasper/plate/issues/1120)** | Stub Epic; [#1325](https://github.com/akasper/plate/pull/1325) merged AI discoverability checklist (marketing-adjacent). | Draft PR [#1564](https://github.com/akasper/plate/pull/1564) (refinement drafts, not yet merged) | Package carries **pointers** to style defaults (#1184 → game art-direction for #1120); style Epic owns skills/checklists. |
| **Skip generic seeds [#1186](https://github.com/akasper/plate/issues/1186)** | Not implemented. | — | Type-specific Epic/Question seeds require skip/replace semantics with bootstrap. |
| **PRs body-search `1119`** | — | — | **No implementation PR** (greenfield Epic); sibling drafts only. |

**Public surface:** New flags/commands (`--package`, `package list|detect|apply`, MCP) must follow [PR #1544](https://github.com/akasper/plate/pull/1544) handler map, [PR #1536](https://github.com/akasper/plate/pull/1536) inventory, [PR #1538](https://github.com/akasper/plate/pull/1538) CLI/MCP reference, [PR #1541](https://github.com/akasper/plate/pull/1541) stable snapshot — after those land.

---

## Gaps-only scope

| In scope (this Epic) | Out of scope (sibling / later) |
|----------------------|--------------------------------|
| Overlay packages: product CI templates, docs, checklists, seeds, skills **install hooks** | Rewriting upstream skill packs (#1184) |
| `import-payload` / bootstrap **merge** base + one package | Full #1199 module lifecycle (thesis→maintenance per module) |
| Detection fingerprints (reuse awesome-gamedev router idea) + explicit `--package` | #1118 legal copy, #1120 style skills content |
| Dogfood Godot mobile + web-app packages | Steam/Roblox/desktop/mobile store packages until MVP passes |
| Health/docs attribution checks for third-party packs | `.plate` registry schema for #1113 without Andrew sign-off |

---

## Package model (base payload unforked)

```text
plate_core/
  template_payload/          # unchanged PLATE process scaffold (issues, AGENTS, plate workflows)
  data/deployment_packages/
    <package_id>/
      manifest.yml           # globs, path_rules, excludes (mirror template_payload pattern)
      payload/               # overlay files merged after base import
```

**Declaration (adopter repo):**

| Mechanism | Purpose |
|-----------|---------|
| `.plate` → `product.deployment_package` (string id, e.g. `godot-mobile-game`) | Durable record for health, release, and agents; written on successful apply. **Recommended default** over a separate ad-hoc file. |
| `.plate` → `product.module` (string, e.g. `game`) | Optional link to [#1199](https://github.com/akasper/plate/issues/1199) module; package id may be finer-grained (engine + deploy target). |
| Detection | Fingerprint files per [#1184](https://github.com/akasper/plate/issues/1184) (`project.godot`, etc.) → suggested package in plan output; human confirms unless `--package` set. |

**What each package adds (overlay only):**

| Layer | Examples |
|-------|----------|
| Workflows | Product `ci.yml` / game headless test job templates; **not** replacing `plate-ci.yml` |
| Docs / checklists | `docs/plate/deploy/<target>.md`, marketing/launch slices, #1165 agent surfaces |
| Seeds | Replacement starter Epic + Questions (via #1186 or idempotent bootstrap) |
| Skills | Install upstream bundles with NOTICE + pinned ref ([#1199](https://github.com/akasper/plate/issues/1199)); PLATE-owned process skills only |
| Release | Links into `.agentic/releases/` conventions; store steps as human **Tasks** via #1113 |

**Apply order:** `import-payload` (base, existing strategies) → `merge_deployment_package` (package manifest + path_rules; **omit** web files when game package selected). Bootstrap adopt/greenfield calls the same composer.

---

## MVP order (recommended first type: **Godot mobile game**)

| Phase | Deliverable | Rationale |
|------:|-------------|-----------|
| 0 | **Question** — format, detection vs flag, attribution rules | Unblocks implementation; echoes #1119 unchecked children |
| 1 | **Design** — `docs/plate/design/deployment-packages.md` + package manifest schema | Mirrors #1008 design-before-feature pattern |
| 2 | **Feature** — overlay merge in `import_payload` / bootstrap; `--package`; write `.plate` `product` | Core mechanism |
| 3 | **Feature** — `godot-mobile-game` package | Real adopter pain (#1119 motivation); #1184 AC; Epic Done-when half |
| 4 | **Feature** — `web-app` package (extract today's Playwright default **out of** implicit base) | Second Done-when package; base payload eventually drops bare `package.json`/`playwright` from default apply |
| 5 | **Hardening** — sample-repo CI per package | Epic child "package testing" |

**Defer:** Steam/desktop, Roblox package ([#1184](https://github.com/akasper/plate/issues/1184)), CLI/lib packages, static sites — after MVP dogfood.

---

## Draft acceptance criteria (implementation)

**Mechanism (child Feature)**

- `gh plate import-payload --package <id>` plan lists base actions + package overlay paths; dry-run distinguishes skip/conflict per package `path_rules`.
- Unknown id exits non-zero with enumerated `gh plate package list` ids.
- Successful apply sets `.plate` `product.deployment_package` (and optional `product.module`) without breaking existing v1.3 keys.
- Bootstrap adopt/greenfield accepts same flag; type-specific seeds replace generic web starter when package defines `seed_profile`.
- Attribution: a check that fails if attribution (NOTICE) is missing, and for upstream pin when package declares `third_party_skills` — aligns #1199.

**Godot mobile game package**

- Overlay **excludes** Playwright/`package.json` from effective adopter tree when safe strategy and no pre-existing product files.
- Ships workflow template for headless GDScript tests (GUT/gdUnit4 pointer per #1184); export preset checklist doc.
- Runs `npx skills add` (or documented equivalent) for upstream engine bundle only, with pinned commit and LICENSE/NOTICE paths.
- Dogfood: documented run on bugflow-clone or zoodrop-shaped fixture repo.

**Web app package**

- Content matches current template_payload web scaffold; applying to empty repo reproduces today's behavior.
- Document migration: existing adopters keep files until explicit `import-payload --package web-app` or refresh Task.

**Dependencies:** Land #1528 before claiming `adoption_complete` with packages; sequence after #1008 #1038 design if `setup-ci` nudges reference package id.

---

## Suggested child split (file as GitHub issues)

| Id | Type | Title sketch |
|----|------|----------------|
| Q1 | Question | Package format, selection (flag vs detection), first packages |
| D1 | Design | Deployment package manifest and `.plate` `product` block |
| F1 | Feature | Overlay merge + `--package` on import-payload/bootstrap |
| F2 | Feature | Package: `godot-mobile-game` |
| F3 | Feature | Package: `web-app` (extract default scaffold) |
| H1 | Hardening | Sample-repo CI matrix per shipped package |
| T1 | Task | Andrew: approve `.plate` `product` fields + dogfood sign-off on two repos |

[#1165](https://github.com/akasper/plate/issues/1165) and [#1186](https://github.com/akasper/plate/issues/1186) remain separate; link from F1/F2 rather than folding into #1119.

---

## Open questions for Andrew

| # | Question | Recommended default |
|---|----------|---------------------|
| Q1 | Is `.plate` `product.deployment_package` acceptable for declaration (vs separate manifest file)? | **Yes** — single health-readable source; #1113 registry can reference the same id. |
| Q2 | Should base `template_payload` stop shipping Playwright **before** `web-app` package exists? | **No** — ship F3 first, then thin base in a follow-up PR to avoid breaking greenfield. |
| Q3 | Detection auto-apply package on adopt, or suggestion-only? | **Suggestion in plan**; require explicit `--package` or confirmed Q&A for apply. |
| Q4 | Godot MVP scope: iOS+Android export checklists in v1, or Godot CI + skills only? | **CI + skills + export doc checklist**; store Tasks via #1113 without full store automation. |
| Q5 | Close #1119 when two packages dogfooded, or when #1199 module command ships? | **Two packages dogfooded** per Epic Done-when; modules Epic tracks broader lifecycle packaging. |

---

## Epic Done-when mapping

| #1119 Done-when | Owner |
|------------------|--------|
| `adopt --package <type>` installs type-appropriate scaffold | F1 + flags on bootstrap |
| Godot mobile + web app dogfooded | F2, F3, T1 |

**References:** `docs/curiosity/refinement-drafts-1008-new-repo-workflows.md`, `docs/curiosity/refinement-drafts-1116-adopt-bootstrap.md`, `src/plate_core/import_payload.py`, `src/plate_core/data/template_payload_manifest.yml`, [#1184](https://github.com/akasper/plate/issues/1184) assessment table.