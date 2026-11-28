# Refinement drafts: STE evaluation (Epic #1086)

**Parent Epic:** [#1086](https://github.com/akasper/plate/issues/1086)  
**Binding Q&A:** [#1087](https://github.com/akasper/plate/issues/1087) (closed) — [answer comment](https://github.com/akasper/plate/issues/1087#issuecomment-6543576450); recorded by [PR #1299](https://github.com/akasper/plate/pull/1299), but **that merge is lost**: #1299 merged into `release` on 2026-11-02, and `release` was later rewritten without it. The research and answer files exist on none of `release`, `release-minor` or `main`. Until they are restored, the issue comment is the only source of truth  
**Purpose:** Gaps-only refinement for Tasks #1088–#1090; does **not** clear `status:stub` / `need:refinement`  
**Status:** Docs-only companion

---

## Discovery (2026-11-28)

Searched `gh pr list --state all --search "1086 in:body"`, `"STE"`, `"simplified English"`, issue comments (`gh issue view N --comments`), and `docs/curiosity/` / `docs/design/` on `release-minor`.

| Issue | State | PRs (body refs) | Source of truth | Already on `release-minor` |
|------:|:-----:|-----------------|-----------------|----------------------------|
| [#1086](https://github.com/akasper/plate/issues/1086) | OPEN | #1299 (scope only) | Epic body + STE-lite prompt | Partial: `docs/design/pr-description-conciseness.md` STE-lite tone (#1053) |
| [#1087](https://github.com/akasper/plate/issues/1087) | CLOSED | [#1299](https://github.com/akasper/plate/pull/1299) (merge lost) | Issue comment + Epic § Evaluation decisions | **Lost merge:** #1299's files are on no branch (its merge commit is not an ancestor of `release`) |
| [#1088](https://github.com/akasper/plate/issues/1088) | OPEN | — | Stub body | Gap: no STE baseline harness or checked-in table |
| [#1089](https://github.com/akasper/plate/issues/1089) | OPEN | — | Stub body | Gap: no side-by-side STE sample tree |
| [#1090](https://github.com/akasper/plate/issues/1090) | OPEN | — | Stub body | Gap: no A/B report or wiki decision page |

**Related (not Epic children):** [#1126](https://github.com/akasper/plate/issues/1126) locked CASES harness ([refinement](refinement-drafts-1121-harness-alignment.md)); [#1040](https://github.com/akasper/plate/issues/1040) / [#1047](https://github.com/akasper/plate/issues/1047) KG token methodology ([#1010](refinement-drafts-1010-knowledge-graph.md)); [#1122](https://github.com/akasper/plate/issues/1122) slim AGENTS + briefs; [#1141](https://github.com/akasper/plate/issues/1141) STE-lite compliance scoring (Jev); [#1053](../design/pr-description-conciseness.md) PR STE-lite default.

**ASD-STE100 (credit, no spec text):** ASD-STE100 is a controlled-language standard for technical maintenance documentation: limited vocabulary (one sense per approved word), short sentences, active voice, and one procedural step per sentence. PLATE tests a relaxed **STE-lite** variant (Epic prompt), not full dictionary compliance.

---

## Gaps-only scope

Do **not** reopen #1087 decisions. Implementation work fills these gaps only:

1. **Harness:** One benchmark path for STE, shared with [#1126](https://github.com/akasper/plate/issues/1126), not a second ad-hoc task list (#1088 stub’s “5–10 tasks”).
2. **Sample rewrites (#1089):** Align sample list with #1087 — **drop issue template** from the rewrite set (stub still lists it; Epic + #1087 exclude templates for v1).
3. **Licensing:** Human check of ASD-STE100 terms of use **before** committing spec excerpts, dictionary entries, or an STE linter ([#1087](https://github.com/akasper/plate/issues/1087) answer).
4. **Shipping:** STE variants live in a branch-local or `docs/plate/research/ste-eval/` mirror until #1090 recommends adopt/partial/drop; no production AGENTS/skills/MCP swap on `release-minor` without a follow-up Feature.

---

## Experiment design

### Arms (binding)

| Arm | Agent-facing text |
|-----|-------------------|
| **Baseline** | Current `AGENTS.md` (as loaded by host), `.agentic/skills.yml` entries used by cases, MCP tool `description` fields exposed to the agent |
| **STE-lite** | Same paths rewritten per Epic style prompt + rewrites in #1089; style prompt also injected in the STE arm’s system/rule bundle |

No strict-STE arm. No v1 rewrite of CLI `--help`, issue/PR templates, wiki, or mandatory STE on agent output ([#1087](https://github.com/akasper/plate/issues/1087)).

### What gets rewritten (#1089)

| Surface | Representative slice | Rationale |
|---------|---------------------|-----------|
| `AGENTS.md` | **Required Work Loop** table for `Feature` + **Merge and feedback gates** (~two dense sections) | High token load every turn; judgment-heavy rules |
| Skills | **2–3** entries from `.agentic/skills.yml` that cases invoke (e.g. stub refinement, PR babysit, Q&A follow-through) | Proposed here (#1087 scopes skills but doesn't name them) |
| MCP | **Stable** tool descriptions for tools used in the case set (from `docs/cli-mcp-reference.md` / registry once [#1544](https://github.com/akasper/plate/pull/1544) lands; interim: descriptions in `src/plate_core/mcp_server.py` or generated reference) | #1087 scope; avoid rewriting full 202-tool inventory |

Record per-file **input token count** (tokenizer: same as host billing or `tiktoken` cl100k_base documented in protocol) and a short “meaning risk” note where STE-lite flattened nuance.

### Tasks and metrics (#1126 case set)

**Primary cases:** Use the **locked CASES** catalog from [#1126](https://github.com/akasper/plate/issues/1126) when it exists. Until then, **interim frozen set of 8** replays (seed issues #1115, #1083; local-review seeds [#1171](https://github.com/akasper/plate/issues/1171); plus stub refinement, Feature PR path, Q&A pack, release-fragment Feature, one babysit tick) — same list must be named in #1088 artifact and not change mid-A/B.

| Metric | Role | Measurement |
|--------|------|-------------|
| **Input tokens per task** | **Deciding** (#1087) | Sum prompt + rule + tool-schema tokens attributed to in-scope surfaces per case run |
| **Task success rate** | **Guardrail** | Case rubric: checklist / process-rule pass (per #1126 scorer); binary per case |
| **Rework** | Secondary | Re-runs or correction-loop turns after first failed checklist step (pairs with [#1124](https://github.com/akasper/plate/issues/1124) correction-cap concept) |
| Output tokens / cost | Report only | Log for wiki; not adoption gate |
| Human clarity | #1090 qualitative | Short human rating on one PR-body + one issue-comment sample per arm (optional 1–5 rubric) |

**Baseline definition:** Run **baseline arm** on the locked set with current text; commit `baseline-<date>.json` + summary table under `docs/plate/research/ste-eval/` (path chosen in #1088).

**Sample size:** **3 independent runs per case per arm** (24 runs/arm at 8 cases) unless harness cost forces 2 — document variance; adoption test uses **mean input tokens per task** across cases. Confidence: report 95% CI on mean token difference; gate remains Andrew’s **≥15%** mean reduction with **no drop in success rate** (binding: STE-lite success rate ≥ baseline). The #1126 case set, the interim 8 cases and 3 runs per case are **new proposals in this draft**, not #1087 decisions. Whether to read success with a statistical test is an open question (Q8).

**Instrumentation:** Reuse [#1040](https://github.com/akasper/plate/issues/1040) order (synthetic harness first) and `src/plate_core/costs.py` USAGE REPORT fields where hosts emit them; do **not** reuse the seven KG queries as STE cases. Share runner skeleton with #1126 `#1040` hook points from [harness refinement](refinement-drafts-1121-harness-alignment.md).

### Hypothesis traceability (#1086)

| Epic hypothesis | Evidence in this design |
|-----------------|-------------------------|
| STE lowers input tokens | Mean input tokens per task, baseline vs STE-lite |
| Success not harmed | Guardrail success rate + rework count |
| Shorter agent output to humans | Output token + optional clarity score (#1090) |

Epic’s “prompt in AGENTS.md alone” probe is **out of v1 arms** per #1087; file as follow-up Research only if STE-lite arm is inconclusive.

---

## Draft acceptance criteria (add to stubs at implementation)

### #1088 — Baseline benchmark

- [ ] Protocol doc `docs/plate/research/ste-eval/baseline-protocol.md` naming locked case IDs, rubric, tokenizer, and one-command runner entry point
- [ ] Checked-in `baseline-<date>.json` and markdown summary table (tokens, success, rework per case)
- [ ] Explicit dependency note: converges with #1126 CASES file when landed; interim list frozen in repo

### #1089 — Sample rewrites

- [ ] Directory `docs/plate/research/ste-eval/samples/` with `original/` and `ste-lite/` mirrors for AGENTS sections, chosen skills, MCP descriptions
- [ ] Token diff table and “meaning risk” notes; no merge to live AGENTS/skills/MCP on integration branch
- [ ] Licensing comment on PR: spec/dictionary **not** copied into repo

### #1090 — A/B and decision

- [ ] STE-lite arm run on same locked set and sample size as baseline
- [ ] Report `docs/plate/research/ste-eval/ab-report.md` + wiki summary: % input token change, success/rework, adopt/partial/drop recommendation against **15% / no success drop** rule
- [ ] Andrew decision recorded on #1086; follow-up Features filed only if adopt/partial

---

## Dependencies and land order

```mermaid
flowchart LR
  L1087[#1087 closed] --> R1088[#1088 baseline]
  R1126[#1126 CASES] --> R1088
  R1040[#1040 methodology] --> R1088
  R1088 --> T1089[#1089 rewrites]
  T1089 --> T1090[#1090 A/B report]
  T1090 --> Fship[Optional adopt Feature]
```

| Blocker | Why |
|---------|-----|
| #1126 catalog (or signed-off interim 8) | Single task set for STE, tool harness ([#1198](https://github.com/akasper/plate/issues/1198)), and regression gate |
| #1088 baseline artifact | #1090 needs frozen baseline file |
| ASD-STE100 terms-of-use review | Before dictionary/linter/spec excerpts in repo |
| #1544 MCP map (soft) | Stable description source for MCP slice; can start from reference doc |

**Do not contradict:** PR STE-lite guidance ([#1053](../design/pr-description-conciseness.md)); #1122 policy (hooks/CI for mechanical rules, not AGENTS prose bloat).

---

## Suggested child Task split

| Task | Owner | When |
|------|-------|------|
| **#1088** (existing) | Agent + human review of harness | After interim case list or #1126 v0 catalog |
| **#1089** (existing) | Agent rewrites + human skim for meaning risk | Parallel after protocol skeleton; before A/B |
| **#1090** (existing) | Agent runs + Andrew decision | After baseline + samples |
| **New human Task (optional):** ASD-STE100 licensing sign-off | Andrew / legal | Before any spec or dictionary artifact in repo |
| **New Feature (only if adopt):** Promote STE-lite mirrors to live surfaces + optional #1141 lint | Post-#1090 | Out of Epic v1 |

Re-type optional licensing row as `Task` when opened; do not fold into #1089 without Andrew confirmation.

---

## Open questions for Andrew

Recommended defaults apply if you do not override.

1. **Interim vs #1126 CASES** — Run STE baseline on the 8-case interim set before #1126 lands?  
   **Default:** Yes, but **re-run** A/B on #1126 v1 catalog before any adopt Feature; interim results are exploratory only.

2. **#1089 AGENTS slice** — Rewrite whole `AGENTS.md` vs the two sections in the table above?  
   **Default:** **Two sections only** for v1 sample; full-file rewrite only in an adopt Feature.

3. **MCP description scope** — Only tools invoked in cases (~10–15) or all **stable** tools in inventory?  
   **Default:** **Case-invoked tools only** for rewrite labor; measure input tokens from full tool list the host actually registers.

4. **Sample size 2 vs 3 runs** — Cut runs if cloud cost is high?  
   **Default:** **3 runs** for STE Epic; allow 2 only with documented budget cap and wider CI in the report.

5. **“Partial adopt” meaning** — STE-lite on skills+MCP only, or AGENTS sections only?  
   **Default:** Partial = **skills + MCP descriptions**; keep always-loaded `AGENTS.md` prose changes for a separate Feature after slimming policy (#1122).

6. **Wiki artifact path** — Epic says wiki report; repo prefers `docs/plate/research/`.  
   **Default:** Canonical report in **`docs/plate/research/ste-eval/`**; wiki page links to it (same pattern as other research).

7. **Prompt-only STE-lite arm** — Epic mentions measuring AGENTS prompt without rewritten docs.  
   **Default:** **Defer** — #1087 locked arms to baseline vs STE-lite with rewrites; open Research stub if results are borderline.

8. **Statistical reading of the success gate**: should “no drop in success rate” be read literally (STE-lite ≥ baseline) or with a paired test (McNemar or a sign test) given small n?  
   **Default:** literal ≥ baseline stays binding; report a paired test as information only.

---

## References

- Epic STE-lite prompt: [#1086](https://github.com/akasper/plate/issues/1086) body  
- Scope answers: [#1087 comment](https://github.com/akasper/plate/issues/1087#issuecomment-6543576450), [PR #1299](https://github.com/akasper/plate/pull/1299)  
- Harness alignment: [refinement-drafts-1121-harness-alignment.md](refinement-drafts-1121-harness-alignment.md)  
- Token measurement pattern: [refinement-drafts-1010-knowledge-graph.md](refinement-drafts-1010-knowledge-graph.md) (#1040, #1047)  
- PR STE-lite default: [pr-description-conciseness.md](../design/pr-description-conciseness.md)