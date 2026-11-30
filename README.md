# PLATE

**PLATE** (Product Lifecycle Automation Toolkit and Engine) is a GitHub-native methodology and tooling monorepo for agent-driven software delivery. Humans keep judgment; agents do the toil; GitHub preserves truth.

This repository (`akasper/plate`) is the **implementation monorepo**. The installable Python package on PyPI is still named **`plate-core`** (import path `plate_core`); the product name is PLATE.

| Surface | Target User | How to Install |
|---|---|---|
| `gh plate` extension | Humans and scripts — terminal PLATE operations | `gh extension install akasper/gh-plate` (pins `plate-core` via extension `PLATE_CORE_VERSION`) |
| `plate-mcp` MCP server | AI agents — first-class tool calls via MCP | `pip install 'plate-core==0.12.1'` then `plate-mcp` (or `python -m plate_core.mcp_server`) |
| CLI agent plugin (Copilot CLI, Grok Build, …) | Interactive sessions — plate persona + MCP wiring | same runtime pin, then marketplace install from this repo (see below) |

All surfaces share the same library code under `src/plate_core/`, so CLI, MCP, and plugins stay in parity.

**Current public pin (v0.12.1):** prefer an explicit pip pin and a current `gh-plate` extension so agents do not mix 0.7.x runtime with 0.8.x docs.

**Licensing**

This project is licensed under a source-available model (MIT base + Commons Clause License Condition v1.0). Free for non-commercial/personal/internal use and modification. Commercial use, resale, or SaaS offerings require a separate license. See the [LICENSE](LICENSE) file for the full text.

## What It Does

PLATE tooling reads GitHub + local `.plate` / `.agentic/` state and drives process loops:

- **Health & routing** — `gh plate health`, `gh plate what-next` / `plate_what_next` (priority ladder: budget, open PRs, adoption, self-migrate, ready work, PM, epics)
- **Autonomy** — budgeted AutonomyEngine (`.plate` `autonomy.risk_tolerance`), procedures, checkpoints, ledger, shadow/simulate for high-impact actions
- **Project Manager** — long-running orchestrator (`gh plate pm`, fleet handoffs, loop ticks); browser UI deferred
- **Endless feed + Q&A planning** — Questions/Tasks feed; product/feature/release planning sessions with approval
- **Adoption & self-migrate** — under-30m local path (`gh plate adopt`, import-payload, session timer); pin/payload self-migrate plan + offline verify
- **Release ceremony** — multi-track release status, fragments, cut/finalize helpers
- **PR green loop** — `gh plate pr babysit` with feedback resolution and base sync strategies
- **Epic / feature / bug loops** — status, stubs, feature/bug stage machines, media + design contracts
- **Baseline agents & skills** — catalog via `gh plate agents` / `gh plate skills`
- **E2E Playwright helpers** — scaffold/validate/record via MCP
- **CLI agent plugin** — default plate persona when PLATE signals are present (`AGENTS.md`, `.plate/`)

See `AGENTS.md`, `SPEC.md`, and `docs/wiki/V1-Autonomy-Surfaces-Epic-Closeouts.md` for operating rules and first-slice surface status. Release **#654** tracks v1.0.0 readiness (do not claim 1.0 without checklist E2E).

## Quick Start

**Install → adopt → first PR:** **[docs/quickstart.md](docs/quickstart.md)** (#1066 user-docs quickstart; rehearsal path for #1070).

**New repository?** See **[docs/bootstrap/starting-a-new-repository.md](docs/bootstrap/starting-a-new-repository.md)** (empty `gh repo create`, then `gh plate bootstrap --greenfield`). Existing codebase: `docs/migration/adoption-guide.md`.

### Adopting PLATE (existing codebase)

Adoption is a **two-step required path**, not optional scaffolding:

1. **Local payload:** `gh plate import-payload --dry-run --strategy conservative`, then `gh plate import-payload --apply --strategy conservative` when the plan is clean.
2. **GitHub baseline (required):** `gh plate bootstrap --repo OWNER/REPO --adopt --apply`

Bootstrap is mandatory for the canonical **label registry**, **seed Epic**, **starter Questions**, **standing release tracks** (`release-major` / `release-minor` / `release-patch` and/or legacy `release`), and the standing **Next Release** issue. Skipping bootstrap means the repo is not operating under PLATE.

Verify with **`gh plate health`**: the **`adoption_complete`** verdict must pass (it reports gaps and a fix command when anything is missing). Full walkthrough: [docs/migration/adoption-guide.md](docs/migration/adoption-guide.md).

### Install versions (pip + gh-plate pin)

After the **v0.12.1** cut, public surfaces are:

| Surface | Expected version | Verify |
|---|---|---|
| PyPI `plate-core` | **0.12.1** (latest) | `python -c "import plate_core; print(plate_core.__version__)"` |
| `gh` extension `akasper/gh-plate` | **v0.12.1** (ships `PLATE_CORE_VERSION=0.12.1`) | `gh extension list` · extension dir `PLATE_CORE_VERSION` |
| This monorepo (dev) | `pyproject.toml` / `plate_core.__version__` **0.12.1** | `PYTHONPATH=src python -c "import plate_core; print(plate_core.__version__)"` |

```bash
# Runtime (recommended pin for adopters and CI)
pip install -U 'plate-core==0.12.1'
python -c "import plate_core; print(plate_core.__version__)"   # expect 0.12.1

# gh extension: install or upgrade so the thin shim pin matches
gh extension install akasper/gh-plate        # first time
gh extension upgrade plate                   # later (or: gh extension upgrade gh-plate)
# If upgrade leaves an old pin, or fails non-fast-forward after the 2026-10-23
# gh-plate history rewrite (2e0b9b6 → cf0630c), reinstall:
gh extension remove plate && gh extension install akasper/gh-plate

# Optional: confirm the extension pin file (path varies by gh install layout)
#   cat "$(dirname "$(which gh-plate 2>/dev/null || true)")/PLATE_CORE_VERSION"
```

**Pin mismatch symptom:** `gh plate` prints `plate-core version lock active ... ensuring plate-core==0.7.2` (or another older pin) while docs assume 0.12.1. Fix with extension upgrade/reinstall + `pip install -U 'plate-core==0.12.1'`. Self-migrate with an **explicit** target should not report false drift when pin already equals that target (`gh plate self-migrate --plan --json` / `--verify`).

**History rewrite (2026-10-23):** If `gh extension upgrade plate` cannot fast-forward, your local extension clone predates the scrub of `akasper/gh-plate` `main`. Use the reinstall command above; details in [docs/wiki/Troubleshooting.md](docs/wiki/Troubleshooting.md) (#1187).

### As a Python package (`plate-core` on PyPI + MCP)

```bash
pip install -U 'plate-core==0.12.1'
plate-mcp   # stdio MCP server for agents
python -c "import plate_core; print(plate_core.__version__)"  # 0.12.1
```

### As a `gh` extension

```sh
gh extension install akasper/gh-plate   # or: gh extension upgrade plate
gh plate health --json
gh plate what-next --json
gh plate autonomy --status
gh plate pm --status
gh plate feed --json
gh plate release status
gh plate adopt --json
gh plate self-migrate --verify --json
gh plate epic status --repo akasper/plate --json
gh plate bootstrap --repo OWNER/REPO --adopt --json
gh plate pr babysit 112 --repo akasper/plate --json
```

The `gh plate` extension is published from a dedicated thin repository (`akasper/gh-plate`) so the GitHub CLI name starts with `gh-`. Implementation, the `plate-core` package, MCP entrypoint, plugins, and source live in this monorepo (`akasper/plate`). The extension **version-locks** runtime via sibling `VERSION` / `PLATE_CORE_VERSION` (#614) — keep it on **v0.12.1** for post-cut work.

### As an MCP server (v1 baseline; works in Copilot CLI, Grok Build, and other compatible agents)

```sh
# In a supported CLI agent session (e.g. Copilot CLI):
/mcp connect /absolute/path/to/plate/plate-mcp
# plate-mcp uses tool profiles: only the default lean set (~20 tools) is listed unless you opt in.
# See docs/mcp.md — e.g. PLATE_MCP_TOOL_PROFILES=default,release,qanda plate-mcp or plate-mcp --tool-profiles=all
# Default-profile examples: plate_health, plate_epic_status, plate_pr_babysit, plate_delegate_to_agent, plate_what_next
```

### As a CLI agent plugin (Copilot CLI, Grok Build, and other standards-compliant CLIs)

```sh
# Install the runtime prerequisite first so the plugin's MCP command is available.
pip install -U 'plate-core==0.12.1'

# Register this repository as a marketplace, then install the plugin from it.
copilot plugin marketplace add akasper/plate
copilot plugin install plate-core@plate-marketplace

# Grok Build (TUI / CLI):
grok plugin marketplace add akasper/plate
grok plugin install plate-core@plate-marketplace --trust
# Then enable the plugin, reload the TUI (`r` in Plugins), and verify:
#   grok inspect   # expect plate-core skills, plate agent, and plate-core (stdio) MCP
# Or reinstall from a local checkout during development:
#   grok plugin install /absolute/path/to/plate/.plugin --trust

# In a new session with your CLI agent, invoke the plate agent (see your agent's docs for the exact command, e.g. /agent plate)
```

For local development or direct-source installation, these equivalent commands also work (adjust for your CLI):

```sh
copilot plugin install /absolute/path/to/plate
# or
copilot plugin install akasper/plate:plugin
# Grok equivalent: grok plugin install /absolute/path/to/plate --trust
```

The marketplace flow is the supported public install path. The plugin still expects the `plate-mcp` command to be available on `PATH`, which is why `pip install plate-core` remains a prerequisite until publication/runtime provisioning is further automated. There is no separate GitHub-run submission process for Copilot CLI or Grok Build marketplaces: this repository itself becomes the marketplace once the manifest is merged to the default branch and you treat that path as the supported public install channel.

#### Marketplace release checklist

Full maintainer checklist (surfaces, smoke, human Tasks): [`docs/bootstrap/marketplace-install-checklist.md`](docs/bootstrap/marketplace-install-checklist.md) (#378 / #379).

Before cutting a release that ships marketplace install:

1. Confirm `.github/plugin/marketplace.json` (Copilot → `source: "plugin"`) and `.grok-plugin/marketplace.json` (Grok → `./.plugin`) still point at the intended plugin payloads; versions match `plate-core`.
2. If baseline catalog skills changed, run `python3 scripts/generate-plugin-skills.py` (and commit) so `plugin/SKILLS.md`, `plugin/skills/*/SKILL.md`, and the mirrored `.plugin/` copies stay in sync; then `python3 scripts/generate-plugin-skills.py --check`.
3. Re-run `python3 scripts/generate-grok-plugin-index.py` (and commit) if `plugin/agents/`, `plugin/skills/`, `.mcp.json`, or manifest keys changed; then `python3 scripts/generate-grok-plugin-index.py --check`.
4. Verify the runtime prerequisite is available with `pip install -U 'plate-core==0.12.1'` (`plate-mcp` on `PATH`; print `__version__`).
5. Smoke-test the pre-launch install flows (Copilot + generator for Grok):
   ```sh
   copilot plugin marketplace add akasper/plate
   copilot plugin install plate-core@plate-marketplace
   python3 scripts/generate-plugin-skills.py --check
   python3 scripts/generate-grok-plugin-index.py --check
   pytest tests/test_copilot_cli_marketplace_packaging.py -q
   ```
6. Complete the human-owned publication tasks tracked in #380 and #381 (and #625/#626 when PyPI pins require them). Agents must not complete those Tasks.
7. Fold marketplace work into the active **Next Release** issue (#612) and cut through the normal PLATE release ceremony.

See the grok-build epic for full CLI-agnostic details and verification that no vendor-specific language remains in the plugin files. (This release also closes the Grok marketplace discovery gap reported in #570.)


## Playwright E2E Testing

PLATE includes tools for scaffolding, validating, and managing Playwright E2E tests:

### MCP Tools

- **`init_playwright`** — Initialize Playwright E2E setup in a repository
  ```sh
  # Copy config, test specs, and recording scripts from plate's template payload
  @copilot init-playwright repo_path="/path/to/repo"
  ```

- **`validate_e2e_tests`** — Verify Playwright setup and detect missing configuration
  ```sh
  @copilot validate-e2e-tests repo_path="/path/to/repo"
  ```

- **`record_e2e_gif`** — Record and generate demo GIF from a Playwright E2E test
  ```sh
  @copilot record-e2e-gif repo_path="/path/to/repo" test_name="feature-name" quality="medium"
  ```

### CLI Feature Detection

Check if a repo has Playwright E2E setup:

```sh
gh plate features --repo owner/repo
```

Output example:
```
Repo: akasper/plate

Autonomous Mode.................... ✅ ENABLED
Platform Monitor Workflow.......... ⏹️  NOT CONFIGURED
Copilot Plugin (.plugin)........... ✅ ENABLED
Copilot Plugin (plugin)............ ✅ ENABLED
MCP Manifest (.plugin)............. ✅ ENABLED
MCP Manifest (plugin).............. ✅ ENABLED
Per-feature change files........... ✅ ENABLED
Release notes..................... ✅ ENABLED
Baseline Agents Catalog........... ✅ ENABLED
Playwright E2E Testing............. ✅ ENABLED
```

## Runtime layout (v1 baseline)

```text
plate/                     # monorepo (product: PLATE)
├── AGENTS.md              # operating rules (source of truth with GitHub)
├── SPEC.md                # product intent
├── .plate                 # local autonomy/release config (JSON)
├── .agentic/              # fragments, procedures, costs, PM queue, …
├── .plugin/               # root plugin discovery + MCP config
├── .github/plugin/        # Copilot CLI marketplace manifest
├── plugin/                # plugin source (agents, skills)
├── src/plate_core/        # Python package (PyPI name: plate-core)
│   ├── health.py, what_next.py, autonomy.py, pm.py, feed.py, …
│   ├── adoption.py, self_migrate.py, release.py, pr_babysit.py, …
│   ├── cli.py, mcp_server.py
│   └── data/baseline_catalog.yml
├── docs/wiki/             # durable epic closeouts, Goals, …
├── gh-plate               # gh extension entrypoint
└── plate-mcp              # MCP server entrypoint
```

## Contributing

This repository follows the [PLATE methodology](https://github.com/akasper/plate/tree/main/docs). See `AGENTS.md` for agent operating rules and the full PLATE workflow.

---

## Keeping Your Fork Current

If your repository started from an older `plate_template` release and has local process customizations, avoid full-file replacement during upgrades.

<!-- PLATES-CORE:BEGIN keeping-your-fork-current -->
Use this sync flow (via `plate-core`, not `akasper/plate_template`):

1. Run `gh plate self-migrate --plan` and review planned scaffold / marker changes for `AGENTS.md`, `.agentic/skills.yml`, `.agentic/releases/`, and workflows with `PLATES-CORE` markers.
2. Apply scaffold updates with `gh plate import-payload` (dry-run first) and marker merges via `gh plate self-migrate` as needed.
3. Preserve local sections outside `PLATES-CORE` markers.
4. Open an atomic PR with the correct PR type label and issue linkage (`Closes #N` when applicable).
5. Update per-feature change files in `.agentic/releases/` with imported behavior and evidence.
6. Run required checks before merge.

This keeps downstream repos aligned with new core PLATE behavior without erasing project-specific policy.
<!-- PLATES-CORE:END keeping-your-fork-current -->
