# Point a repository at a custom PLATE process-docs endpoint

Use this guide when your team **customizes** PLATE process documentation and hosts it on
your own Cloudflare Worker (or compatible static host) instead of the default
`https://plateprocess.dev` service.

Parent epic [#1508](https://github.com/akasper/plate/issues/1508). Pointer and import
behavior [#1511](https://github.com/akasper/plate/issues/1511). This document tracks
[#1512](https://github.com/akasper/plate/issues/1512).

For the default hosted service and migrating off copied guides, see
[process-docs-service.md](./process-docs-service.md).

## What exists today

| Piece | Upstream default | Your deployment |
|---|---|---|
| Doc source | `akasper/plate` → `docs/` at a **git tag** | Your fork or branch, same tree layout |
| Website | `https://plateprocess.dev/` | `https://<your-host>/` |
| MCP (HTTP) | `https://plateprocess.dev/mcp` | `https://<your-host>/mcp` |
| Repo pointer | `.plate` → `process_docs` | Same object, your URLs and tag pin |
| Offline fallback | `docs/plate/PROCESS_SUMMARY.md` | Regenerated on import/upgrade unless locally edited |

There is **no** dedicated `gh plate …` subcommand to set a custom endpoint. You edit
`.plate` by hand (or merge during `gh plate import-payload --apply` /
`gh plate config upgrade --apply`).

**Not implemented** (do not assume these exist):

- Serving **multiple** release tags from one Worker URL (each deploy bundles **one** tag).
- CI/CD or repository secrets that deploy `plateprocess.dev` for you (operators deploy manually).
- MCP authentication or private-fork access controls (epic out of scope).
- Version prefixes in website URLs (paths are `/<doc-path>` only; version is chosen at bundle/deploy time and via MCP `version`).

## 1. Fork or keep your own docs source

### Option A — Fork `akasper/plate`

1. Fork [akasper/plate](https://github.com/akasper/plate) (or use a private mirror).
2. Land process changes under `docs/` through normal reviewed PRs, same as upstream.
3. Tag releases when you want adopters to pin a doc bundle, for example `v0.12.1` (upstream
   semver) or a team-specific tag such as `v0.12.1-acme` (see **Versions** below).

### Option B — Docs-only lineage

You may maintain `docs/` (and `AGENTS.md` if you want it in the bundle) in another
repository, but the **reference Worker** in `services/process-docs/` expects a checkout
whose repo root contains `docs/` the same way `akasper/plate` does. Adjust paths or fork
the Worker only if your layout differs.

The Worker implementation lives in **`services/process-docs/`** in the PLATE repository.
Copy that directory (and keep `wrangler.toml` / `package.json` in sync) if you deploy from
a non-`akasper/plate` repo.

## 2. Build and deploy your website + MCP endpoint

Publishing is **operator-local**: checkout the **exact git tag** you intend to serve,
bundle `docs/` into `generated/bundle.json`, then deploy with Wrangler.

```bash
git checkout vX.Y.Z    # or your team tag, e.g. v0.12.1-acme
cd services/process-docs
npm ci
npm run bundle:release   # REQUIRE_EXACT_TAG=1; writes generated/bundle.json
npm test
npx wrangler deploy    # or: npm run deploy
```

Alternatively set `RELEASE_TAG=your-tag` when running `npm run bundle` if your checkout is
not exactly on a tag (non-release builds only; `bundle:release` requires an exact tag).

Configure a custom domain on the Cloudflare Worker (for example `docs.example.com`). Do not
commit Cloudflare API tokens; credentials stay on the operator machine.

### What the Worker serves

| Route | Purpose |
|---|---|
| `GET /health` | Liveness (`ok`) |
| `GET /` and `GET /<path>` | HTML from bundled Markdown under `docs/` |
| `POST /mcp` | Streamable HTTP MCP with read-only tools |

MCP tools (names and arguments are fixed in code):

| Tool | Arguments | Behavior |
|---|---|---|
| `list_docs` | `version` (optional) | Doc paths and titles |
| `get_doc` | `path` (required), `version` (optional) | Full Markdown body |
| `search_docs` | `query` (required), `version` (optional) | Keyword snippets |

`version` defaults to `"latest"`, which means **this deployment’s** bundled tag—not a
separate “newest upstream tag” lookup.

### Smoke test after deploy

```bash
curl -sS "https://docs.example.com/health"
curl -sS "https://docs.example.com/migration/custom-process-docs-endpoint" | head

curl -sS "https://docs.example.com/mcp" \
  -H 'Content-Type: application/json' -H 'Accept: application/json' \
  -d '{"jsonrpc":"2.0","id":1,"method":"tools/list","params":{}}'
```

Operator details: `services/process-docs/README.md`.

## 3. Point your adopter repository at your endpoint

Schema version **1.4+** adds a top-level `process_docs` object in `.plate` (JSON).

Recognized fields (validated on config load):

| Field | Required | Meaning |
|---|---|---|
| `base_url` | default filled | Website origin (trailing slash optional) |
| `mcp_url` | default filled | MCP HTTP endpoint |
| `version` | default filled | Tag agents should pass to MCP tools |

Example override:

```json
{
  "version": "1.4",
  "platform": "posix",
  "process_docs": {
    "base_url": "https://docs.example.com",
    "mcp_url": "https://docs.example.com/mcp",
    "version": "v0.12.1-acme"
  }
}
```

**Extra keys** under `process_docs` (for example `"notes": "team-owned"`) are preserved
across `gh plate config upgrade`—only `base_url`, `mcp_url`, and `version` are merged
with defaults.

### Refreshing the pointer after plate-core upgrades

Run the same flows that reconcile payload artifacts:

```bash
gh plate import-payload --apply --strategy safe
# and/or
gh plate config upgrade --apply
```

Behavior (`plate_core.process_docs`):

- **Default host** (`base_url` = `https://plateprocess.dev` and default MCP URL):
  `process_docs.version` is reset to the **installed plate-core release tag** (`v{__version__}`)
  on each reconcile, even if you previously pinned an older upstream tag.
- **Custom host** (any non-default `base_url` or `mcp_url`): an explicit `version` string
  you set is **kept**; only a missing/empty `version` is filled from the installed tag.
- **`docs/plate/PROCESS_SUMMARY.md`** is rewritten to match the merged pointer unless you
  edited the generated file (content after the “Generated by `plate_core.process_docs`”
  marker); local edits are preserved on re-import.

There is no separate flag to “only update summary”—use import or config upgrade.

## 4. How versions map to tags

| Concept | Behavior |
|---|---|
| Bundle tag | `git describe --tags --exact-match` at `npm run bundle:release`, or `RELEASE_TAG` |
| Website | Always serves the **one** bundle baked into the running Worker |
| MCP `version` | Must be `latest`, the deployed tag, or a semver alias (`0.12.0` → `v0.12.0`) that matches the deployment |
| Non-semver team tags | Accepted by MCP when the string **exactly matches** the deployment’s bundled tag (semver regex does not apply) |
| `process_docs.version` in `.plate` | Doc pin for humans/agents; should match the tag you deployed for your custom host |
| plate-core install | `installed_plate_release_tag()` → `v{plate_core.__version__}` for default-endpoint version bumps |

**Implication:** To serve a new doc release on a custom host, check out the new tag, re-run
`bundle:release`, deploy again, then update each adopter repo’s `process_docs.version` (or
rely on reconcile only if you left `version` unset on a custom host).

Upstream `plateprocess.dev` follows the same Worker rules once an operator deploys from a
release tag; this repository does **not** include an automated deploy workflow.

## 5. When the endpoint is unreachable

Each adopter repo should contain **`docs/plate/PROCESS_SUMMARY.md`**, a short offline
summary with the pinned URLs, MCP tool names, and a compressed PLATE work loop table. It
is **not** a full replacement for the guide set on the website.

If the website or MCP fails (network, DNS, Worker outage, wrong tag):

1. Read `docs/plate/PROCESS_SUMMARY.md` and repository **`AGENTS.md`** (repo-specific rules).
2. After recovery, reconnect MCP clients to `process_docs.mcp_url` and use
   `get_doc("agents/…", version="<your pin>")`.
3. Optionally keep legacy **local** copies under `docs/agents/`, `docs/bootstrap/`, etc.;
   import no longer copies PLATE guides by default. See
   [process-docs-service.md](./process-docs-service.md) for cleanup guidance.

Air-gapped or long offline periods may warrant a static export of your bundle or keeping
forked docs in git—those are operational choices; tooling does not auto-sync them.

## 6. Publishing this guide on the default site

After an operator deploys a Worker bundle that includes this file, it is readable at:

`https://plateprocess.dev/migration/custom-process-docs-endpoint`

Until that deploy happens, use the copy in your PLATE checkout:
`docs/migration/custom-process-docs-endpoint.md`.

Closing [#1512](https://github.com/akasper/plate/issues/1512) in git does not by itself
publish to `plateprocess.dev`; publication is a separate approval-gated deploy step.