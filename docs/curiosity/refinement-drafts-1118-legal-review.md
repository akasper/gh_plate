# Refinement drafts: Legal review stage (Epic #1118)

**Parent Epic:** [#1118](https://github.com/akasper/plate/issues/1118) (sibling lifecycle stage under [#1107](https://github.com/akasper/plate/issues/1107))  
**Pattern reference:** [#1159](https://github.com/akasper/plate/issues/1159) / [#1167](https://github.com/akasper/plate/issues/1167) / [#1325](https://github.com/akasper/plate/pull/1325) (shipped parallel stage)  
**Sibling refinements:** draft PRs [#1564](https://github.com/akasper/plate/pull/1564) (#1120), [#1565](https://github.com/akasper/plate/pull/1565) (#1119)  
**Purpose:** Gaps-only refinement for **adopter products**—not PLATE core licensing  
**Status:** Docs-only companion; does **not** clear `status:stub` / `need:refinement`

**Hard exclusion:** Epic [#390](https://github.com/akasper/plate/issues/390) (PLATE repository LICENSE, Commons Clause, CONTRIBUTING, CLA/DCO) is **out of scope**. This stage audits **adopter apps** only. Agents prepare checklists and draft policy text; a human owner or lawyer approves. **This is not legal advice.**

---

## Discovery (2026-11-28)

Searched `gh pr list --state all --search "1118 in:body"` → [#1565](https://github.com/akasper/plate/pull/1565), [#1564](https://github.com/akasper/plate/pull/1564), [#1567](https://github.com/akasper/plate/pull/1567) (sibling drafts only); sibling Epics [#1107](https://github.com/akasper/plate/issues/1107) / [#1119](https://github.com/akasper/plate/issues/1119) / [#1120](https://github.com/akasper/plate/issues/1120); [#1159](https://github.com/akasper/plate/issues/1159) shipped path; `release-minor` tree. **No numbered child issues filed under #1118 yet** (checklist items in Epic body only).

| Issue / artifact | State | PRs / refs | Source of truth | On `release-minor` |
| --- | :---: | --- | --- | --- |
| [#1118](https://github.com/akasper/plate/issues/1118) | OPEN stub | — | Epic body + [sibling-Epics comment on #1118](https://github.com/akasper/plate/issues/1118#issuecomment-6110024500) | No legal skill/checklist |
| [#1107](https://github.com/akasper/plate/issues/1107) | OPEN stub | — | Epic body | Lists #1118/#1119/#1120 as lifecycle children |
| [#1119](https://github.com/akasper/plate/issues/1119) | OPEN stub | [#1565](https://github.com/akasper/plate/pull/1565) | Epic + module comment | Packages **link** legal checklist paths; #1118 owns content |
| [#1120](https://github.com/akasper/plate/issues/1120) | OPEN stub | [#1564](https://github.com/akasper/plate/pull/1564) | Epic body | Escalates legal/a11y to #1118 |
| [#1113](https://github.com/akasper/plate/issues/1113) | OPEN stub | — | Issue body | Store/registry Tasks; consumes legal gate rows |
| [#1159](https://github.com/akasper/plate/issues/1159) | OPEN | [#1325](https://github.com/akasper/plate/pull/1325) | Epic + children | **`review-ai-discoverability`** + checklist; defers legal copy to #1118 |
| [#1183](https://github.com/akasper/plate/issues/1183) | OPEN | — | Issue body | Production-readiness map; many legal rows → #1118 / human |
| [#1184](https://github.com/akasper/plate/issues/1184) | OPEN | — | Assessment | Game package; COPPA/age ratings tie to mobile checklist |
| [#1091](https://github.com/akasper/plate/issues/1091) / [#1092](https://github.com/akasper/plate/issues/1092) | Epic open / Feature closed | — | Epic #1091; #1092 is a closed Feature | Process review skill—not adopter legal policies |
| [#390](https://github.com/akasper/plate/issues/390) | OPEN | — | Epic (PLATE LICENSE) | **Out of scope** for #1118 |

---

## Where the stage sits (lifecycle + triggers)

Same pre-launch cross-cut as [#1564](https://github.com/akasper/plate/pull/1564) style model:

```mermaid
flowchart LR
  subgraph dev [Development core]
    FEAT[Feature/Bug PRs]
  end
  subgraph prelaunch [Pre-launch #1107]
    LEGAL[#1118 Legal]
    STYLE[#1120 Style]
    AI[#1159 AI discoverability]
  end
  FEAT --> prelaunch
  LEGAL --> LAUNCH[Launch / major release]
  STYLE --> LAUNCH
  AI --> LAUNCH
```

| Dimension | Draft behavior (align #1120 / #1159; do not contradict #1325) |
| --- | --- |
| **When** | Before first public launch and before **major** releases; after material changes to privacy, payments, email, data collection, store listings, or third-party assets (parallel to `review-ai-discoverability` hooks). |
| **Who** | Agents: `marketing-specialist`, `security-auditor`, `go-to-market-lead`, `research-agent` (baseline catalog). **Human:** product owner or counsel approves all policy text and launch blockers. |
| **Artifacts** | Completed legal checklist (evidence links); draft policy docs in `docs/legal/` (adopter repo); gap issues with `risk:*`; launch blockers as **`Task`** with `need:human-review`. |
| **Triggers** | Manual skill invocation v1; optional `.plate` flag `legal_review.enabled` later (default **on** for adopters with `docs/legal/` or deployment package from #1119—**no `.plate` edit in this pass**). |
| **Per-deployment (#1119)** | Base checklist + **overlay rows** per package id (`web-app`, `godot-mobile-game`, …); packages ship **paths**, not duplicate legal Epic scope ([#1565](https://github.com/akasper/plate/pull/1565)). |
| **Regions** | Checklist sections tagged EU/UK, US, Canada, global-default; v1 dogfood **US + EU** toggles on one Andrew app—full matrix deferred to Question child. |

---

## Human-approval gate (non-negotiable)

| Step | Agent may | Human must |
| --- | --- | --- |
| Checklist | Fill rows, cite repo evidence, flag gaps | — |
| Policy drafts | Produce **draft** privacy/terms/EULA/cookie notice in `docs/legal/drafts/` | Approve before publish to site/store |
| Store forms | Pre-fill answers from repo facts; list mismatches | Submit Apple/Google/Steam disclosures |
| Findings | File issues; label `risk:high` for launch blockers | Close blockers or accept documented risk |
| Release gate | Attach completed checklist to launch/release doc | Sign off in issue comment or Task completion |

Every skill/checklist header and output includes: **“Preparation only—not legal advice. Escalate to a qualified attorney for your product and jurisdiction.”**

---

## Checklist outline by deployment type

Work **universal** rows first, then enable the package overlay. Legal-stage proposal: **web-app** rows first, then **godot-mobile-game** (this is not the #1119/[#1565](https://github.com/akasper/plate/pull/1565) package MVP order, which is Godot first).

### Universal (all adopters)

1. **Documents** — Published privacy policy, terms/EULA, cookie/tracking notice if applicable; third-party **open-source** notices and attributions in repo (not PLATE’s own license).
2. **Email/marketing** — Unsubscribe path, sender identity, consent/audit trail where email is used (see rule summaries below).
3. **Data rights** — Documented opt-out of non-essential tracking; account deletion and export paths if accounts exist; retention summary.
4. **IP / assets** — Inventory third-party art/audio/fonts; clone/homage risk notes; asset-pack licenses; trademark “similar name” sanity flag (human decides).

### `web-app` overlay

- Cookie/consent UX matches stated policy; subprocessors listed if GDPR-style transparency expected.
- SaaS: subscription/refund language; consumer-facing payment disclosures.
- Accessibility-related **legal** copy (required disclosures)—formal WCAG program stays `accessibility-specialist` + human.

### `godot-mobile-game` (and mobile generally)

- Age rating and **children’s data** posture (COPPA-style questions → human Task if under-13 collection).
- Apple **privacy nutrition labels** / Google **Data safety** alignment with actual SDK/network behavior.
- In-app purchases: store-mandated subscription/cancel disclosures; link to #1113 store Tasks for account deletion rule.

### Steam / desktop (deferred post-MVP)

- Steam content survey honesty; regional rating boards as human Tasks.

### `headless-lib` / no-PII API

- Minimal overlay: OSS notices, dependency licenses, no false privacy-policy URL—explicit N/A rows required.

---

## External rule summaries (credit only—not reproduced)

Agents summarize in checklist **hint** cells; never paste statute text.

| Topic | Plain-language hint (credit) |
| --- | --- |
| **GDPR / UK GDPR** | Lawful basis, transparency, data-subject requests, cross-border transfers—[EU GDPR portal](https://gdpr.eu/), [ICO guidance](https://ico.org.uk/). |
| **CAN-SPAM / CASL** | Identify sender, honor opt-out promptly, honest subject lines—[FTC CAN-SPAM](https://www.ftc.gov/business-guidance/resources/can-spam-act-compliance-guide-business), [CRTC CASL](https://crtc.gc.ca/eng/internet/anti.htm). |
| **COPPA** | Parental consent and limited collection for kids’ apps—[FTC COPPA](https://www.ftc.gov/legal-library/browse/rules/childrens-online-privacy-protection-rule-coppa). |
| **Apple / Google stores** | Privacy labels, data safety, account deletion, IAP rules—[Apple App Review Guidelines](https://developer.apple.com/app-store/review/guidelines/), [Google Play policy](https://play.google.com/about/developer-content-policy/). |

---

## Gaps-only scope

| Gap | Draft acceptance criteria |
| --- | --- |
| Research corpus | `docs/research/legal-review-sources.md` — jurisdiction notes, store pointers; no scraped policy dumps |
| Checklist templates | `docs/legal/legal-review-checklist.md` + payload mirror; universal + overlay ids matching #1119 packages |
| Review skill | Catalog skill `review-legal-compliance` (name TBD) registered like #1167; points to checklist + human gate |
| Policy drafting skill | Separate skill: drafts only to `docs/legal/drafts/`; requires `need:human-review` Task before publish |
| Launch/release gate | Rows in adopter launch checklist + release ceremony doc; link #1113 registry Tasks |
| IP audit module | Checklist section + optional `docs/audits/ip-asset-review-<date>.md` for clones/homages |
| Dogfood | One Andrew app: completed checklist, human-approved policy path or documented gaps, no open `risk:high` legal Tasks |

**Out of scope:** PLATE [#390](https://github.com/akasper/plate/issues/390); automated “compliance pass” CI; jurisdiction-specific legal automation; replacing counsel.

**Dependencies:** #1325 checklist pattern; #1119 package paths ([#1565](https://github.com/akasper/plate/pull/1565)); #1113 store Tasks; #1120/#1159 escalation paths; #1544/#1536/#1538/#1541 before any stable `gh plate legal review` CLI.

---

## Proposed child issue split (file when refinement closes)

| # (TBD) | Type | Title sketch |
| --- | --- | --- |
| Q1 | Question | Legal review scope: regions, deployment types, opt-in |
| R1 | Research | Legal/source corpus for adopters (summaries + credits) |
| D1 | Design | Legal checklist template + overlay schema |
| F1 | Feature | `review-legal-compliance` skill + checklist (pattern #1167) |
| F2 | Feature | Policy-draft skill with human-approval Task flow |
| F3 | Feature | Pre-launch legal gate hooks in launch/release checklists |
| F4 | Feature | IP/asset licensing audit section + audit doc template |
| T1 | Task | Human counsel/owner sign-off on dogfood app policies |
| T2 | Task | Andrew: dogfood legal stage on one real app |

---

## Epic done when (draft AC)

- [ ] Adopter-facing legal checklist exists; universal + one deployment overlay exercised on dogfood.
- [ ] Review skill registered; agents complete checklist with evidence links and disclaimers.
- [ ] At least one policy doc draft human-approved or gap accepted via documented Task.
- [ ] Launch-blocking legal findings use `Task` + `need:human-review`, not silent merge.
- [ ] #1119 packages link checklist paths without duplicating content; #1159/#1120 still defer legal copy here.

---

## Open questions for Andrew

1. **Core vs opt-in** — Required for every adopter?  
   **Default:** Opt-out via `.plate`; **on** when `docs/legal/` exists or a #1119 package is set (same spirit as style [#1564](https://github.com/akasper/plate/pull/1564)).

2. **First deployment overlay** — Web SaaS vs Godot mobile?  
   **Default:** **`web-app`** first (privacy/cookies/email); **godot-mobile-game** second (store + COPPA rows).

3. **Regions in v1** — Full matrix vs US+EU?  
   **Default:** Checklist tags all regions; **dogfood US+EU** only; CASL/other rows manual N/A until product ships there.

4. **Policy hosting** — GitHub Pages vs in-app only?  
   **Default:** Canonical markdown in repo; published URL recorded on checklist row.

5. **Counsel workflow** — External lawyer vs owner-only sign-off?  
   **Default:** **Owner sign-off** for dogfood; checklist supports attaching external review as optional evidence.

6. **Relation to #1183 production-readiness** — Merge lists?  
   **Default:** **Cross-link** rows; #1183 stays assessment; #1118 owns legal checklist artifacts.

7. **Enforcement** — CI block on missing privacy URL?  
   **Default:** **No CI block v1**—`risk:high` + human Task; optional warn-only health field after `.plate` flag lands.

8. **Payments** — Stripe/Apple IAP depth in v1?  
   **Default:** Disclosure **checklist rows** only; payment integration compliance stays human + store Tasks (#1113).

---

## References

- Lifecycle parent: [#1107](https://github.com/akasper/plate/issues/1107)  
- Shipped parallel stage: [#1325](https://github.com/akasper/plate/pull/1325), `plugin/skills/review-ai-discoverability/SKILL.md`  
- Sibling drafts: [#1564](https://github.com/akasper/plate/pull/1564), [#1565](https://github.com/akasper/plate/pull/1565)  
- Deployment Tasks: [#1113](https://github.com/akasper/plate/issues/1113)  
- Refinement pattern: `docs/curiosity/refinement-drafts-1121-harness-alignment.md`