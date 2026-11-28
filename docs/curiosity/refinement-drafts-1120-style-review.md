# Refinement drafts: Style review stage (Epic #1120)

**Parent Epic:** [#1120](https://github.com/akasper/plate/issues/1120) (sibling lifecycle stage under [#1107](https://github.com/akasper/plate/issues/1107))  
**Pattern reference:** [#1159](https://github.com/akasper/plate/issues/1159) / [#1167](https://github.com/akasper/plate/issues/1167) (shipped via [#1325](https://github.com/akasper/plate/pull/1325))  
**Purpose:** Gaps-only refinement for the Epic and linked related issues—no second copy of full issue bodies  
**Status:** Docs-only companion; does **not** clear `status:stub` / `need:refinement`

---

## Discovery (2026-11-28)

Searched `gh pr list --state all --search "1120 in:body"`, sibling Epics [#1107](https://github.com/akasper/plate/issues/1107) / [#1118](https://github.com/akasper/plate/issues/1118) / [#1119](https://github.com/akasper/plate/issues/1119), Pretty PRs ([#1048](https://github.com/akasper/plate/issues/1048), [#1127](https://github.com/akasper/plate/issues/1127)), `plate-ui-pr-image-check.yml`, and `release-minor` tree. No `plate-lifecycle[bot]` refinement comments on this Epic family. **No numbered child issues are filed under #1120 yet** (unlike #1159).

| Issue / artifact | State | PRs (body refs) | Source of truth | Already on `release-minor` (evidence) |
| --- | :---: | --- | --- | --- |
| [#1120](https://github.com/akasper/plate/issues/1120) | OPEN stub | [#1325](https://github.com/akasper/plate/pull/1325) (hooks only) | Epic body | — |
| [#1107](https://github.com/akasper/plate/issues/1107) | OPEN stub | — | Epic body; lists #1118/#1119/#1120 as lifecycle children | Thesis→maintenance map in issue body |
| [#1118](https://github.com/akasper/plate/issues/1118) | OPEN stub | — | Epic body | — (no legal skill/checklist yet) |
| [#1119](https://github.com/akasper/plate/issues/1119) | OPEN stub | — | Epic body + [Andrew comment on modules](https://github.com/akasper/plate/issues/1119#issuecomment-6378026381) | Generic web scaffold; style defaults **not** packaged |
| [#1159](https://github.com/akasper/plate/issues/1159) | OPEN | [#1325](https://github.com/akasper/plate/pull/1325) | Epic + children | **`review-ai-discoverability`** skill + `docs/marketing/ai-discoverability-review-checklist.md`; explicitly modeled on #1118/#1120 |
| [#1144](https://github.com/akasper/plate/issues/1144) | OPEN stub | — | Issue body (links #1120) | — |
| [#1191](https://github.com/akasper/plate/issues/1191) | OPEN | — | Issue + [comment](https://github.com/akasper/plate/issues/1191#issuecomment-6397839349) (wanerfu) | Assessment only; proposed Tasks **not filed** |
| [#1048](https://github.com/akasper/plate/issues/1048) Pretty PRs | OPEN | [#1465](https://github.com/akasper/plate/pull/1465), [#1400](https://github.com/akasper/plate/pull/1400) | Epic decisions 2026-10-21 | `AGENTS.md` UI screenshot rules (#1050 closed); `docs/design/pr-description-conciseness.md` (#1053); optional **`ui-pr-image`** job (`.github/workflows/plate-ui-pr-image-check.yml`, `src/plate_core/pr_ui_pr_image_check.py`, `.agentic/ui-paths.yml`) |
| [#1051](https://github.com/akasper/plate/issues/1051) `gh plate evidence` | OPEN | [#1530](https://github.com/akasper/plate/pull/1530) in flight | Issue body | No stable wrapper yet |
| [#1127](https://github.com/akasper/plate/issues/1127) evidence table | OPEN | — | Issue body | Four-section PR guide only—no per-step evidence **table** |
| [#1091](https://github.com/akasper/plate/issues/1091) Copilot review | OPEN | — | Epic body | No style-specific Copilot skill extension; [#1092](https://github.com/akasper/plate/issues/1092) checklist is process/PLATE-only |
| Design skills (partial) | — | — | `baseline_catalog.yml` | **`define-unify-design-theme`**, **`mockup-ui`**, design-role agents—theme alignment, **not** a lifecycle review stage |
| Release note drift | — | v0.9.0 `release.json` | Historical packaging | Listed `#1120` in a bulk `Closes` block; **issue remains open**—do not treat as implemented |

**Sibling drafts:** [#1565](https://github.com/akasper/plate/pull/1565) (#1119 deployment packages), [#1566](https://github.com/akasper/plate/pull/1566) (#1118 legal review), [#1567](https://github.com/akasper/plate/pull/1567) (#1107 lifecycle umbrella).

**Related (Epic body, not children):** [#1109](https://github.com/akasper/plate/issues/1109) landing validation, [#1111](https://github.com/akasper/plate/issues/1111) marketing payload, [#1086](https://github.com/akasper/plate/issues/1086) STE (agent-facing text ≠ product voice).

---

## Where the stage sits (lifecycle + triggers)

```mermaid
flowchart LR
  subgraph dev [Development core]
    FEAT[Feature/Bug PRs]
  end
  subgraph prelaunch [Pre-launch cross-cuts #1107]
    LEGAL[#1118 Legal]
    STYLE[#1120 Style]
    AI[#1159 AI discoverability]
  end
  FEAT --> prelaunch
  STYLE --> LAUNCH[Launch / major release]
  LEGAL --> LAUNCH
  AI --> LAUNCH
```

| Dimension | Draft behavior (align #1118 / #1159; do not contradict #1325) |
| --- | --- |
| **When** | Before first public launch and before major marketing or UI releases; after meaningful UI, landing-page, or brand copy changes (parallel hooks already in `review-ai-discoverability` SKILL). |
| **Who** | Owning agents: `brand-designer`, `user-interface-designer`, `interaction-designer`, `motion-designer`, `designer` (per baseline catalog). Human approves voice, brand, and launch-blocking polish. |
| **Artifacts** | Per-project style guide (voice, type, color, motion, assets); completed checklist with evidence links; gap issues with `risk:*` / `need:*`. |
| **Labels / issue state** | v1: **manual**—no new `status:*` lifecycle label until #1385 issue lifecycle lands. Use `Design` or `Research` children plus `need:human-review` for brand approval. |
| **PR stage** | Style fixes ship as normal Feature/Documentation PRs with **Pretty PRs** visual evidence (#1048): `user-attachments` images via `gh --attach` or Copilot routing (#1050); optional warn/fail via `ui-pr-image` + `PLATE_UI_PR_IMAGE_ENFORCE`. |
| **Opt-in `.plate`** | Follow #1159 default: **core checklist in payload**, automation opt-in. Proposed flag `style_review.enabled` (default `true` for adopters with `docs/marketing/` or UI paths in `.agentic/ui-paths.yml`; `false` for headless libraries until #1119 module sets overrides). **No `.plate` edit in this doc-only pass.** |
| **Per-deployment (#1119)** | Each product-type module adds style **defaults** (game juiciness vs SaaS density vs marketing site rhythm)—style review consumes those defaults, does not redefine packaging. |

---

## Reviewer rubric outline (human + agent)

Work **surfaces** (what people see) and **craft** (how it feels) in separate passes—same table pattern as `ai-discoverability-review-checklist.md`.

1. **Hierarchy and typography** — Type scale, weight, and spacing make structure obvious without helper paragraphs; headings are not decoration.
2. **Color and identity** — Palette is intentional (not generic purple gradients); contrast meets practical readability; dark/light modes stay coherent.
3. **Layout and density** — No “explain the UI” copy where rearrangement would work ([#1191](https://github.com/akasper/plate/issues/1191) layout-first rule); spacing rhythm is consistent.
4. **Voice and microcopy** — Tone matches project voice ([#1144](https://github.com/akasper/plate/issues/1144)); empty/error/loading states sound human, not boilerplate; anti-slop heuristics from #1120 body (emoji spam, stock hero clichés).
5. **Motion and feedback** — Transitions and micro-interactions communicate state; loading feels responsive; game “juice” only where product type expects it (#1119).
6. **Assets and illustration** — Icons, screenshots, and art feel authored; no mismatched AI-stock look; attribution when using third-party packs (#1119 module comment on NOTICE).
7. **Accessibility basics** — Focus order, labels on controls, motion reduction—escalate formal WCAG gaps to `accessibility-specialist` / human Task, not improvised legal claims (#1118).
8. **UX / DX / AX together** — Changes should not trade agent clarity for user confusion or vice versa ([#1191](https://github.com/akasper/plate/issues/1191) three-way principle).

---

## Evidence style review needs (reuse shipped paths)

| Evidence type | Mechanism | Notes |
| --- | --- | --- |
| UI stills | `gh pr create|edit|comment --attach` (gh ≥ 2.99); embed `https://github.com/user-attachments/assets/...` | Desktop + **320px** widths; before/after when altering existing UI ([#1050](https://github.com/akasper/plate/issues/1050), `AGENTS.md`) |
| CI nudge | `ui-pr-image` workflow + `.agentic/ui-paths.yml` | Warn-first; enforce with repo var `PLATE_UI_PR_IMAGE_ENFORCE` |
| Third-party agents | Route UI capture to **Copilot cloud coding agent** | Cursor/Amp/Devin lack PAT for `--attach` (#1048 decision) |
| Checklist rows | Link to PR, issue, or `docs/audits/` note | Pair with #1127 evidence **table** when implemented—not model confidence |
| Video / GIF | Out of scope for #1048 v1 | Optional manual links in checklist; no new capture Epic |
| `gh plate evidence` | #1051 / #1530 in flight | Style stage should call wrapper when stable—not duplicate attach logic |

Style review **does not** replace `ui-pr-image`; it **consumes** the same attachments as proof that polish landed.

---

## Gaps-only scope (Epic + linked issues)

### Epic #1120 — gaps

| Gap | Draft acceptance criteria |
| --- | --- |
| Research corpus | `docs/research/style-review-sources.md` with cited HIG/Material/brand sources; no scraped paywalled dumps |
| Style guide template | `docs/design/style-guide-template.md` + payload mirror; sections: voice, type, color, motion, assets, anti-slop |
| Review skill + checklist | Catalog skill `review-style` (name TBD) + `docs/design/style-review-checklist.md`, registered like #1167 (`baseline_catalog.yml`, generator, template payload) |
| Copilot hook | Extend [#1092](https://github.com/akasper/plate/issues/1092) checklist with style rows **or** sibling `.github/skills` skill—cite skill in review comments |
| Dogfood | One real UI or landing page reviewed, issues filed, ≥1 improvement merged with visual evidence |
| Per-deployment defaults | Document consumption of #1119 overlays; no duplicate package mechanism |

**Dependencies:** #1159 pattern ([#1325](https://github.com/akasper/plate/pull/1325)); #1048 evidence rails; #1111/#1144 voice; #1086 STE-lite for **PR/agent** copy only; #1544/#1536/#1538/#1541 for any new **stable** CLI/MCP (`gh plate style review` only if promoted to stable surface).

### #1144 — brand voice (gaps only)

Human rewrites required before publish; agent output is draft. **Gap:** wire voice file path into style guide template and checklist “voice” section; do not auto-sync to social posts.

### #1191 — Voxyz / UX-DX-AX lines (gaps only)

**Source of truth:** issue assessment + comments. **Gaps:** payload `AGENTS.md` principles and checklist rows for “cut secondary copy” and layout-first; carve-outs for a11y names, legal text (#1118), errors. **Do not** conflate with #1086 STE experiment.

---

## Recommended land order

| Phase | Work | Rationale |
| --- | --- | --- |
| 1 | Question child (scope, core vs opt-in, first product types) | Unblocks research depth |
| 2 | Research doc + style guide template | Templates-first per #1107 |
| 3 | Checklist + `review-style` skill (mirror #1167) | Manual stage usable before automation |
| 4 | #1191 Tasks + #1144 voice template link | Cheap anti-slop wins |
| 5 | Copilot / #1092 extension | Catches style regressions on UI PRs |
| 6 | #1119 module defaults + optional `.plate` flag | Packaging; depends on module decision |

---

## Proposed child issue split (file when refinement closes)

| # (TBD) | Type | Title sketch |
| --- | --- | --- |
| Q1 | Question | Style review scope: product types, opt-in, regions/platforms first |
| R1 | Research | Credible style guidance corpus + anti-slop heuristics |
| T1 | Design | Style guide template (payload + `docs/design/`) |
| F1 | Feature | `review-style` skill + checklist (pattern #1167) |
| F2 | Feature | Register checklist in `.agentic/marketing.yml` or new `design.yml` artifact index |
| F3 | Feature | Copilot style checks (extends #1092) |
| T2 | Task | Dogfood style review on one Andrew UI/landing page |
| R2 | Research | Per-deployment style defaults spec (feeds #1119) |

Reuse **Tasks** from [#1191](https://github.com/akasper/plate/issues/1191) proposed children instead of duplicating copy-rule work.

---

## Epic done when (draft AC)

- [ ] Adopter-facing style guide template exists and one real project filled it in-repo.
- [ ] `review-style` skill + checklist complete with evidence-linked rows on a dogfood pass.
- [ ] At least one checklist-driven improvement merged with Pretty PRs visual evidence (#1048).
- [ ] Copilot or agent review cited the style skill or checklist on a seeded anti-slop defect.
- [ ] No contradiction with shipped #1159 hooks; legal/a11y escalations point to #1118 / human Tasks.

---

## Open questions for Andrew

1. **Core vs opt-in** — Is style review required for every adopter, or only UI/marketing repos?  
   **Default:** Opt-out via `.plate`; default **on** when repo has UI paths or marketing docs (same detection as `ui-paths.yml`).

2. **Checklist home** — `docs/design/style-review-checklist.md` vs `docs/marketing/`?  
   **Default:** **`docs/design/`** (product craft); marketing checklist stays separate from #1159.

3. **Voice vs STE** — Does #1086 adoption change product microcopy rules?  
   **Default:** **No**—STE-lite applies to agent/PR text; product voice follows #1144 human-approved guide.

4. **Enforcement** — Should style gaps block launch like legal blockers?  
   **Default:** **`risk:high` + human Task** for launch blockers; otherwise file Feature issues—no CI gate in v1.

5. **Games vs web** — First dogfood target?  
   **Default:** **Web landing** (ties #1109) before game juice (#1184), unless a Godot adopter is ready. This web-first *style-review dogfood* default is distinct from the MVP package order in [#1565](https://github.com/akasper/plate/pull/1565), which is Godot first, then web-app; it does not change that order.

6. **Copilot surface** — Extend #1092 skill vs separate `style-review` Copilot skill?  
   **Default:** **Extend #1092** with a “Visual & voice” subsection to limit skill sprawl.

7. **Evidence table (#1127)** — Require style checklist rows in PR evidence table?  
   **Default:** **Yes** for style-review PRs once #1127 lands; until then, checklist in PR comment or `docs/audits/`.

8. **Relation to `define-unify-design-theme`** — Replace, wrap, or coexist?  
   **Default:** **Coexist**—theme skill creates the guide; `review-style` audits against it.

---

## References

- Lifecycle parent: [#1107](https://github.com/akasper/plate/issues/1107)  
- Shipped parallel stage: [#1325](https://github.com/akasper/plate/pull/1325), `plugin/skills/review-ai-discoverability/SKILL.md`  
- Visual evidence: `docs/agents/github-actions-and-copilot.md`, `AGENTS.md` UI screenshots (#1050)  
- Design agents/skills: `src/plate_core/data/baseline_catalog.yml`, `plugin/AGENTS.md`  
- Refinement pattern: `docs/curiosity/refinement-drafts-1121-harness-alignment.md` ([#1561](https://github.com/akasper/plate/pull/1561))