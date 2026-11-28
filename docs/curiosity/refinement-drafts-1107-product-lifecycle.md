# Refinement drafts: Full product lifecycle (Epic #1107)

**Parent Epic:** [#1107](https://github.com/akasper/plate/issues/1107) (`status:stub`, `need:refinement`)  
**Vision anchor:** [#654](https://github.com/akasper/plate/issues/654) / legacy pointer [#627](https://github.com/akasper/plate/issues/627)  
**Prepared:** 2026-11-28 — planning only; does **not** clear stub labels, edit issues, or add release fragments.

This document is the **umbrella** refinement: it maps lifecycle stages to existing Epics and records **gaps only for cross-stage orchestration**. Per-stage scope lives in child issues and in sibling drafts [PR #1564](https://github.com/akasper/plate/pull/1564) (#1120), [PR #1565](https://github.com/akasper/plate/pull/1565) (#1119), [PR #1566](https://github.com/akasper/plate/pull/1566) (#1118); do not contradict them.

---

## Discovery — in-flight and shipped (`release-minor`)

Evidence: `gh issue view 1107 --comments`, `gh pr list --state all --search "1107 in:body"`, child issue bodies, merged curiosity drafts, `SPEC.md` §Beta/v1.0, template payload inventory.

| Artifact / concern | Shipped | In flight | Umbrella gap (#1107) |
| ---------------- | ------- | --------- | -------------------- |
| **Development core** | Release/PR ceremony, Q&A, research template, `docs/research/`, issue types, autonomy engine (#470) | Issue lifecycle (#1385 family) | Already PLATE's center — umbrella **indexes**, does not re-spec |
| **Adoption / onboarding** [#633](https://github.com/akasper/plate/issues/633) | First-slice surfaces merged (#935–#962 chain); live &lt;30m proof → [#1070](https://github.com/akasper/plate/issues/1070) | [#1528](https://github.com/akasper/plate/pull/1528) adoption_complete | Lifecycle path not ranked in `what_next` yet |
| **New-repo CI philosophy** [#1008](https://github.com/akasper/plate/issues/1008) | Merged index [#1555](https://github.com/akasper/plate/pull/1555); plate-lifecycle comments on #1031–#1038 | `setup-ci` / encode-team not implemented | Compose with #1119 packages (#1038 first per #1008 draft) |
| **Adopt/bootstrap defects** [#1116](https://github.com/akasper/plate/issues/1116) | Merged `refinement-drafts-1116-adopt-bootstrap.md` | #1528 | Type-specific scaffold belongs in #1119, not #1107 |
| **Scheduled ops + deploy** [#641](https://github.com/akasper/plate/issues/641) / [#659](https://github.com/akasper/plate/issues/659) | Catalog [#717](https://github.com/akasper/plate/pull/717); residual [#821](https://github.com/akasper/plate/pull/821) merged | Dry-run / risk-off handoffs | Store/app targets still via #1113 |
| **Thesis / landing / marketing / prototype** | — | Stubs #1108–#1112 only | Thesis/landing/prototype: no payload artifacts. Marketing: payload ships [launch checklist](../../src/plate_core/template_payload/docs/marketing/launch-checklist.md), [site brief](../../src/plate_core/template_payload/docs/marketing/marketing-site-brief.md), [experiments](../../src/plate_core/template_payload/docs/marketing/experiments.md), [ai-discoverability](../../src/plate_core/template_payload/docs/marketing/ai-discoverability/). **Build-first** per #1107 body |
| **Research adopters** [#1110](https://github.com/akasper/plate/issues/1110) | `research.yml` + convention in payload | Skill packaging open | Strong base — gap is adopters skill only |
| **Deployment targets** [#1113](https://github.com/akasper/plate/issues/1113) | — | Stub | Registry + human Tasks |
| **Maintenance** [#1114](https://github.com/akasper/plate/issues/1114) | Payload `.agentic/audit.yml`, `platform-monitor.yml`, `cost-tracking.yml` | — | Adopter defaults + scheduled audit wiring |
| **Legal** [#1118](https://github.com/akasper/plate/issues/1118) | — | **PR #1566** draft (like #1119/#1120) | Umbrella tracks dependency; legal Epic owns checklist |
| **Style** [#1120](https://github.com/akasper/plate/issues/1120) | #1159/#1325 AI-discoverability pattern | **PR #1564** draft | Style Epic owns skills; see open PR |
| **Per-type packages** [#1119](https://github.com/akasper/plate/issues/1119) | Web-default payload only | **PR #1565** draft; umbrella [#1199](https://github.com/akasper/plate/issues/1199) | Modules wrap lifecycle per Andrew [#1119 comment](https://github.com/akasper/plate/issues/1119#issuecomment-6378026381) |
| **PRs body-search `1107`** | — | Matches: [#1565](https://github.com/akasper/plate/pull/1565), [#1566](https://github.com/akasper/plate/pull/1566) (siblings); this doc | No dedicated Feature PR yet |

---

## Lifecycle stage map

Stages follow #1107 ordering. **Owner** is the issue that implements the stage; **status** is repo truth on `release-minor`, not aspiration.

| Stage | Owning Epic / issue | Status | Gap (pointer — detail in owner) |
| ----- | ------------------- | ------ | -------------------------------- |
| Thesis | [#1108](https://github.com/akasper/plate/issues/1108) | stub | No `docs/thesis.md` template or Q&A pack in payload |
| Research | [#1110](https://github.com/akasper/plate/issues/1110) (+ shipped templates) | partial / stub | Adopter research **skill**; convention exists |
| Landing validation | [#1109](https://github.com/akasper/plate/issues/1109) | stub | Skill + Pages template + experiments log |
| Marketing (adopters) | [#1111](https://github.com/akasper/plate/issues/1111) | partial (payload ships marketing docs, see Discovery) | Skill + adopter wiring; docs exist |
| Prototype | [#1112](https://github.com/akasper/plate/issues/1112) | stub | Lighter ceremony track + graduation checklist |
| Development | PLATE core (#1008, #633, ceremonies) | **shipped** (incremental) | Ongoing; not #1107 implementation work |
| Legal review | [#1118](https://github.com/akasper/plate/issues/1118) | stub | [**#1566**](https://github.com/akasper/plate/pull/1566) gaps doc; templates still open |
| Style review | [#1120](https://github.com/akasper/plate/issues/1120) | stub | [**#1564**](https://github.com/akasper/plate/pull/1564) gaps doc |
| Product-type packaging | [#1119](https://github.com/akasper/plate/issues/1119) / [#1199](https://github.com/akasper/plate/issues/1199) | stub | [**#1565**](https://github.com/akasper/plate/pull/1565); overlay not fork |
| Deployment execution | [#1113](https://github.com/akasper/plate/issues/1113), [#659](https://github.com/akasper/plate/issues/659), [#641](https://github.com/akasper/plate/issues/641) | partial / stub | Per-target checklists; stores human Tasks |
| Maintenance & scaling | [#1114](https://github.com/akasper/plate/issues/1114), [#638](https://github.com/akasper/plate/issues/638), [#649](https://github.com/akasper/plate/issues/649), [#1059](https://github.com/akasper/plate/issues/1059) | partial | Adopter maintenance pack; link security draft |

```mermaid
flowchart TB
  T[#1108 Thesis] --> R[#1110 Research]
  T --> L[#1109 Landing]
  L --> M[#1111 Marketing]
  M --> P[#1112 Prototype]
  P --> D[Development core]
  D --> X[#1119 / #1199 Type module]
  X --> LEG[#1118 Legal]
  X --> STY[#1120 Style]
  LEG --> DEP[#1113 Deploy + #641/#659]
  STY --> DEP
  DEP --> MAINT[#1114 Maintenance]
```

---

## Gaps-only scope (umbrella #1107)

| In scope (#1107 umbrella) | Out of scope (children) |
| ------------------------- | ------------------------- |
| Published **stage map** + handoff contracts (which artifact unlocks the next stage) | Thesis template (#1108), landing skill (#1109), legal copy (#1118), package overlays (#1119) |
| `docs/plate/lifecycle/README.md` (or wiki mirror) linked from adoption guide | Rewriting development/release ceremony or issue lifecycle (#1385) |
| Optional **lifecycle Q&A pack** routing founders through stages (delegates to child skills) | Full #1199 module implementation |
| Dogfood **one** real idea end-to-end (human Task + traceability issues) | Store submission automation |
| Align `what_next` / health hints with “you are in stage X” once #1528 lands | `.plate` schema changes without Andrew sign-off |

---

## Draft acceptance criteria (umbrella)

| ID | Criterion | Verification |
| -- | --------- | ------------ |
| AC1 | Stage map doc in repo + payload mirror names every stage, owner issue, and status column consistent with this file | Doc PR; `test_process_docs` or link check if present |
| AC2 | Handoff table: for each edge in the mermaid diagram, one **required artifact path** (e.g. thesis → landing uses `docs/thesis.md` sections) | Doc review; no code required in AC1-only slice |
| AC3 | Adoption guide subsection: “Lifecycle stages” points to AC1 doc and #1108/#1109 **first** build order | Doc PR |
| AC4 | Dogfood record: one Andrew idea traced across ≥3 stages with GitHub issue links (may be Documentation only) | Issue comments + wiki or `docs/curiosity/` note |
| AC5 | Umbrella does not duplicate ACs in #1564/#1565; those PRs merge independently | PR review |

---

## Dependencies

| Dependency | Why |
| ---------- | --- |
| [#633](https://github.com/akasper/plate/issues/633) + [#1528](https://github.com/akasper/plate/pull/1528) | Health/`what_next` must see adoption complete before lifecycle nudges |
| [#1008](https://github.com/akasper/plate/issues/1008) / #1038 | Product CI belongs in packages, not duplicate bootstrap |
| [#1116](https://github.com/akasper/plate/issues/1116) | Clean adopt before type overlays (#1119) |
| **PR #1565** (#1119) | Module overlay model for mid/late stages |
| **PR #1564** (#1120) | Pre-launch review pattern (#1159) |
| [#654](https://github.com/akasper/plate/issues/654) | v1.0 readiness language; #1107 is product path, not release ceremony |

**Recommended land order (product path, from #1107 body + #1008):** #1108 → #1109 (parallel #1110) → #1111 → #1112 → existing development → #1119/#1199 module → #1118 + #1120 pre-launch → #1113 deploy Tasks → #1114 maintenance.

---

## Suggested child Tasks (umbrella — file as `Task` when refining)

| Task | Scope | Blocks |
| ---- | ----- | ------ |
| U1 — Lifecycle map + handoffs doc | AC1–AC3 Documentation PR under #1107 | — |
| U2 — Lifecycle Q&A pack stub | Question issue + skill outline; delegates per stage | U1 |
| U3 — `what_next` stage hint design | Design doc only; implementation Feature after #1528 | #1528 |
| U4 — Legal refinement draft | Docs-only sibling to #1564/#1565 for **#1118** — **drafted in [#1566](https://github.com/akasper/plate/pull/1566)**; remaining work is review/merge | — |
| U5 — Dogfood traceability | Human Task: run one idea thesis→landing→dev; AC4 evidence | U1, #1108/#1109 minimum |

---

## Open questions for Andrew

| # | Question | Recommended default |
| - | -------- | ------------------- |
| Q1 | Is **#1199** the long-term owner of mid-lifecycle stages, with #1107 as the conceptual map only? | **Yes** — #1107 stays umbrella + doc; modules (#1199) implement per-type variance; #1119 is deployment overlay inside modules. |
| Q2 | Should lifecycle stage appear in **`.plate`** (e.g. `product.lifecycle_stage`) or only in docs/issues? | **Issues + docs first**; `.plate` field after #1113 registry decision. |
| Q3 | Mandatory order: must landing (#1109) follow thesis (#1108), or allow parallel research (#1110)? | **Thesis before landing**; research may parallel thesis per #1107 “build first” list. |
| Q4 | #1118 draft is open as #1566 — merge it before or after #1565? | **After #1565** so legal checklists reference package paths from #1565; no hard dependency. |
| Q5 | Close #1107 when all children close, or when AC1–AC4 + dogfood done? | **Keep Epic open until children land**; mark umbrella doc + dogfood (AC4) as first milestone. |
| Q6 | Relationship to **#654** v1.0: is full lifecycle required for 1.0.0 tag? | **No** — #654 is autonomy/adoption bar; #1107 is adopters' **product** path (per SPEC §Beta, complementary). |

---

## Issue Done-when mapping (#1107 body)

| Done-when line | Refinement owner |
| -------------- | ---------------- |
| Adopter: thesis Q&A → live landing → measured experiment → existing dev flow | **#1108 + #1109 + #1111** (not umbrella code) |
| Dogfooded on Andrew real idea | **U5** Task |
| Cross-stage durable artifacts in GitHub | **U1** handoff doc + child Features |

**Principles (unchanged):** templates/skills before automation; human-only steps → Tasks; GitHub-owned artifacts; cost rules on every stage (#1107 body).