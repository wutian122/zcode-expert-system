# ZCode Expert System v3.5.2

**English** · [简体中文](README_CN.md)
## 🏗️ Plugin Architecture

### System Overview

ZCode Expert System v3.5.2 is an expert-routing system for ZCode. It ships the full persona prompts of specialists (installed per domain) from [dsh-agency-agents](https://github.com/MichengAI/dsh-agency-agents), fused with **Superpowers engineering discipline** and **OpenSpec spec-driven development**. The plugin uses **two-axis orthogonal routing**:

| Axis | Question | Implementation |
|---|---|---|
| **Scale axis** | How long to run (which stages, how many gates) | `zcode_dev_workflow.py` → readonly/light/medium/large/bug, `trim_matrix` + `minimum_gates` |
| **Domain axis** | Which expert handles it | `zcode_expert_system.py` → domain categories → specialists (installed per domain), `subagent_type` |

**Two axes are independent**: scale decides stage trimming, domain decides `subagent_type`. All tasks (including readonly and mechanical tasks) must complete both-axis triage — domain routing cannot be skipped (W10).

```
User task
  │
  ├─── Scale axis (zcode_dev_workflow.py) ─────────────────────┐
  │    readonly / light / medium / large / bug                 │
  │    → which of the 9 stages to run (trim_matrix)            │
  │    → how many gates must pass (minimum_gates)              │
  │                                                            │
  └─── Domain axis (zcode_expert_system.py) ──────────────────┐
       domain categories → specialists (per-domain install)  │
       → subagent_type (expert display name)                  │
                                                              ▼
                                       Two-axis dispatch plan
```

### Three-Layer Routing (Domain Axis)

Within the domain axis, routing happens in three layers:

```
User task
  │
  ▼
┌─────────────────────────────────┐
│  Layer 1: Task Classification   │
│  categories (install per domain) │
└──────────┬──────────────────────┘
           │
           ▼
┌─────────────────────────────────┐
│  Layer 2: Domain Manager        │
│  Task decomposition & dispatch  │
│  addressed by slug `manager-<cat>`│
└──────────┬──────────────────────┘
           │
           ▼
┌─────────────────────────────────┐
│  Layer 3: Specialist            │
│  Registered as host sub-agents  │
│  addressed by Chinese display   │
│  name, e.g. "后端架构师"            │
└─────────────────────────────────┘
```

**Dispatch flow**:

1. **Classify** the task into one of the configured domain categories (`zcode_expert_system.classify_task_detailed`)
2. **Route** to the matching domain manager (`manager-<category>`)
3. **Coarse-screen** candidate specialists in that category (Top-5 by embedding or token-overlap)
4. **Semantic selection** — the controller (host model) must review `top_candidates[].score_detail` and make the final judgment; Python's choice is only token-counting heuristic, not semantic judgment
5. **Dispatch** via `Agent(subagent_type="<specialist display name>")` with a process-contract prefix
6. **Propagate** context across stages via return values

> **Semantic selection contract**: The plugin deliberately does not configure an external LLM/Embedding service — it depends on the model already active in the session. `scripts/llm_client.py` `_call_llm` and `embedding_client.py` `get_embedding` return `None`, so coarse screening degrades to local token-overlap scoring. When `semantic_selection_required=true`, the controller must review `score_detail` and may override with `build_dispatch_for_expert("<specialist name>", task)`. A wrong specialist name raises `ValueError` with the closest matches (difflib suggestion) rather than silently degrading.

**Confidence guard rails** (applied during plan generation):

| Condition | Behaviour |
|---|---|
| `confidence ≥ 0.5` and sufficient margin | Dispatch proceeds, with a `semantic_recheck` action; the controller must inspect `score_detail`. **No blocking is emitted alongside dispatch** |
| `confidence < 0.5` **and** `selection_basis: heuristic` | **Analyst/implementer dispatch is blocked** (`action: blocked_low_confidence` + `plan.blocking` + `clarify_options`); clarify the domain first |
| `confidence_detail.margin < 0.15` | Treated as low confidence — top1/top2 are too close; the winner is only declaration-order / noise |
| `confidence < 0.5`, semantic review already done | Dispatch proceeds, but a `semantic_recheck` action is emitted so the controller re-checks `score_detail` |
| `confidence = 0` | `domain.no_signal = true` — the category is only the `business-support` default, not a real domain judgement |

> `confidence` now means **absolute evidence × top1-top2 margin**: a single 2-character keyword caps at 0.5, a true tie caps at 0.45, and only long composite keywords / multiple evidence can approach 1.0.

> **Word-boundary guards**: `返回500` does not fire on `返回5000行数据` (a trailing numeric segment must not be followed by another digit), and zero-width characters (ZWSP / BOM / soft hyphen) are stripped before matching, so they cannot be used to slip past Bug detection.

### Role × Specialist Matrix (Workflow Roles)

Workflow roles are **responsibilities**; specialists are **domain capabilities**. They combine orthogonally:

| Role | Dispatched by | Core constraints |
|---|---|---|
| **Orchestrator** | ❌ Controller self-tasks | Sole state writer, runs verification, records Rulings |
| **Implementer** | ✅ Domain specialist | No sub-delegation; cannot exceed brief scope; TDD required |
| **Reviewer** | ✅ **Different-domain** specialist | Read-only; does not trust self-assessment; must give spec + quality dual conclusions |
| **Investigator** | ✅ Domain specialist | Read-only; conclusions carry `file:line` evidence |
| **Analyst** | ✅ Domain specialist | Read-only analysis; four-part "phenomenon → cause → impact → suggestion"; domain judgment not left to controller; view-only tools, no create/delete/modify |

**Process contract takes precedence over specialist persona** — the dispatch prompt's first segment hard-declares this, otherwise architecture-type specialists will re-architect on their own.

### Seven-State State Machine (Single Source of Truth)

`PENDING → IN_PROGRESS → REVIEW → NEEDS_FIX → DONE`, plus `BLOCKED` and `PARKED`. SDD's four statuses (`DONE` / `DONE_WITH_CONCERNS` / `NEEDS_CONTEXT` / `BLOCKED`) are **edge labels**, not states — they convert to state transitions immediately.

Key transitions:

| Transition | Trigger | Evidence |
|---|---|---|
| `IN_PROGRESS → REVIEW` | Implementer reports DONE / DONE_WITH_CONCERNS | Non-empty change set + report contains command exit codes |
| `REVIEW → DONE` | Reviewer gives spec ✅ + quality pass | Dual conclusions + controller runs full test suite green |
| `NEEDS_FIX → PARKED` | 5 fix rounds still open, controller decision | Ruling line with cost |
| `DONE → NEEDS_FIX` | Regression breakage found before archive | Real RED output + tasks.md rollback |

Invariants: one task has exactly one state at a time; `DONE` iff tasks.md shows `- [x]`; non-DONE is always `- [ ]` (including PARKED); ledger first line must be `# SDD ledger — plan: <path>`; every DONE traces back to non-empty change set + review conclusions.

### Conflict Resolutions (10 Rulings, `workflow.json` → `conflict_rulings`)

| # | Ruling |
|---|---|
| W1 | No worktree → no implementation parallel; keep read-only investigation & review parallel |
| W2 | Medium/large task `design.md` is the single source of truth; stage-one does not persist; small tasks land in `docs/superpowers/specs/` marked "non-authoritative" |
| W3 | `apply-change` straight-through and SDD mode are **mutually exclusive**; same change must not mix |
| W4 | Baseline red does not block starting, but must be recorded; later red-item comparison: in-list = pre-existing, out-of-list = introduced by this task |
| W5 | Three evidences: change set + report with command exit codes + **controller runs full suite personally** |
| W6 | Dispatch prompt's first segment hard-declares "process contract takes precedence over specialist persona" |
| W7 | Git detection failure → snapshot evidence + controller self-review (record L1), declare downgrade in delivery |
| W8 | PARKED defaults to **no archive**; "accept not fix" must migrate to a new change |
| W9 | Agent dispatch has no `model` parameter; control cost by **specialist granularity + task granularity**; "upgrade" = switch to a more specialized expert |
| W10 | Two-axis strong serial: all tasks (including readonly and mechanical) scale-then-domain, domain routing not skipped; exemptions only two levels — chit-chat/greeting, boss explicitly exempts and records Ruling |

### Nine-Stage Workflow (Detailed)

Each stage has a clear owner role, gate, evidence level, artifacts, and stop-for-owner checkpoint. `trim_matrix` marks `必` (required), `简` (simplified), `条` (conditional, currently treated as required), `-` (skipped). Scale can only be upgraded, never downgraded.

#### S0 — Requirement Triage (G0, P4)
- **Owner**: Orchestrator (controller)
- **Artifacts**: category conclusion, domain routing result (category + expert name), impact scope identification
- **Gate**: Requirement clear, classified, impact identified, domain routing completed and stated
- **Exit criteria**: Classification stated in session; impact scope identified; no blocking ambiguity; git/openspec root detected and branched accordingly; domain routing completed and stated
- **Fail return**: S0

#### S1 — Requirement Clarification & Design (G1, no evidence level, stop for owner)
- **Owner**: Orchestrator (controller)
- **Components**: zes-brainstorming
- **Artifacts**: 2-3 options comparison + recommendation, acceptance criteria, explicit exclusions (not persisted to design.md, shown in conversation only)
- **Gate**: Boss explicitly approves (yes); acceptance criteria written; exclusions explicit
- **Fail return**: S1

#### S2 — OpenSpec Spec Planning (G2, P2, stop for owner)
- **Owner**: Orchestrator (controller)
- **Components**: zes-openspec-propose, zes-openspec-update-change
- **Artifacts**: `openspec/changes/<change>/proposal.md`, `design.md`, `tasks.md`, `.openspec.yaml`, `openspec/changes/<change>/specs/<capability>/spec.md`
- **Gate**: OpenSpec artifacts complete and boss-reviewed; applyRequires and reachable products via requires edges all done/skipped; seven spec reviews passed
- **Fail return**: S2

#### S3 — Implementation Plan (G3, P3)
- **Owner**: Orchestrator (controller)
- **Components**: zes-writing-plans
- **Artifacts**: `docs/superpowers/plans/<date>-<feature>.md` containing Goal / Architecture / Tech Stack / Spec / Review Focus / Global Constraints / Dependencies / File Scope
- **Gate**: Task decomposition reasonable, dependencies clear, no placeholders (TBD/TODO/"appropriate error handling"); each tasks.md entry has Task承接; execution mode declared (sdd | apply-change)
- **Fail return**: S2

#### S4 — Environment & Baseline Test (G4, P3+P4, stop for owner when baseline red)
- **Owner**: Orchestrator (controller)
- **Components**: baseline-test
- **Artifacts**: `.superpowers/sdd/<plan>/.gitignore`, `progress.md` (first line `# SDD ledger — plan:`)
- **Gate**: Baseline test recorded; baseline failure list persisted (if any); baseline master copy written into plan `## Baseline` section; ledger first line is account identity
- **Fail return**: S4

#### S5 — Code Implementation & Multi-Agent Collaboration (G5 per task, P4→P2)
- **Owner**: Implementer (domain specialist)
- **Components**: zes-sdd + zes-tdd + zes-openspec-apply-change
- **Artifacts**: `task-<N>-brief.md`, `task-<N>-report.md`, `snapshot-before-/after-<N>.json` (no-git: downgraded to non-required)
- **Gate**: brief + report + change-set all ready; review dual conclusions ready (spec conformance + code quality); ledger has Task N done line; tasks.md entry checked; every deviation recorded as Ruling
- **Fail return**: S5; max_fix_rounds 5

#### S6 — Verification & Review (G6+G7, P3)
- **Owner**: Reviewer (different-domain specialist)
- **Components**: zes-verification + zes-code-review
- **Artifacts**: `review-<range>.diff` (git only), `review-<N>.md`
- **Gate**: Five-layer verification passed per task property; verification gate 5 steps executed in this session; reviewer independence marked L0/L1/L2 (L2 prohibits delivery); Rulings list generated and written into plan `## Rulings` section; Critical/Important fixed or ruled
- **Fail return**: S5

#### S7 — Delivery & Integration (G8a, P3, stop for owner)
- **Owner**: Orchestrator (controller)
- **Components**: zes-finishing
- **Artifacts**: `docs/superpowers/plans/<plan>#Integration Verification` section
- **Gate**: Post-integration re-test green (must not reuse old results); delivery method chosen by boss; re-test command and exit code written into `## Integration Verification`
- **Fail return**: S5

#### S8 — Spec Sync & Archive (G8b, P2, stop for owner)
- **Owner**: Orchestrator (controller)
- **Components**: zes-openspec-sync-specs, zes-openspec-archive-change
- **Artifacts**: `openspec/specs/<capability>/spec.md`, `openspec/changes/archive/<date>-<change>/`
- **Gate**: delta unique source = artifactPaths.specs.existingOutputPaths; main spec merged and `openspec validate --specs` passed; completedTasks == totalTasks (only x/X counted); archive dates don't overlap; openspec/ has no uncommitted artifacts
- **Fail return**: S8

#### Scale Trim Matrix (`trim_matrix`)

| Scale | S0 | S1 | S2 | S3 | S4 | S5 | S6 | S7 | S8 |
|---|---|---|---|---|---|---|---|---|---|
| readonly | 必 | - | - | - | - | - | - | - | - |
| light | 必 | 简 | 条 | 简 | 必 | 必 | 简 | 必 | 条 |
| medium | 必 | 必 | 必 | 必 | 必 | 必 | 必 | 必 | 必 |
| large | 必 | 必 | 必 | 必 | 必 | 必 | 必 | 必 | 必 |
| bug | 必 | 条 | 条 | 条 | 条 | 必 | 必 | 必 | 条 |

> `必` = full execution, `简` = simplified, `条` = conditional (currently treated as `必`, see workflow-fusion-design.md section 3), `-` = skipped. **Scale can only be upgraded, never downgraded.**

#### Bug Special Method (zes-systematic-debugging core)

**Iron rule: no root cause, no fix; no failing test, no code change.**

- **Phase 1 Root Cause Investigation** (before touching code): ① Read error & stack trace (line/path/error code); ② Stable reproduction (if can't reproduce, collect more data, don't guess); ③ Check recent changes (git diff/new deps/config changes); ④ In multi-component systems record in/out data at each layer boundary, locate which layer breaks; ⑤ Trace back along call chain to the bad value source (root-cause-tracing), **fix at source not symptom**
- **Phase 2 Pattern Analysis**: Find similar working code in same repo, diff every condition, don't dismiss any difference, clarify dependencies and assumptions
- **Phase 3 Hypothesis & Verification**: State single hypothesis "I believe X is root cause because Y" → minimal test (one variable at a time) → verify; if fails, switch to **new hypothesis**, don't stack fixes on old fix
- **Phase 4 Implementation**: Write failing test first (reproduce) → single fix (no stacking refactoring) → verify (test passes + other tests not broken + problem solved, verification-before-completion before claiming success)
- **3 Failures → Question Architecture**: 3 failed fixes, stop fixing — "every fix exposes a new problem somewhere else" is an architecture signal, discuss with boss whether to refactor, not a 4th attempt
- **Double Confirmation Gate** (boss item): ① Boss picks A/B/C option, no code change before selection; ② After selection, confirm execution ("okay"/"OK" doesn't count, needs explicit verb like "execute/start/fix")
- **Red Flags** (appear → back to Phase 1): "quick fix first", "try changing X see if works", "skip test manual verify", "I roughly know where" — guesswork fixing is the mother of failure

### 32 categories

The full registry ships all categories; `--domains` installs a subset. The second-layer domain menu, the internal `--domains` parameter, the `installed-domains.json` registry, the hard block on uninstalled domains, and the 6-domain workflow adaptation are all covered here. Per-category expert counts below are for reference only — the authoritative source is `config/categories.json` + `config/experts.json`.

| Category | Experts | Category | Experts |
|---|---|---|---|
| frontend-client | 8 | supply-chain | 5 |
| backend-architecture | 18 | legal-compliance | 6 |
| data-database | 8 | hr | 7 |
| devops-operations | 7 | finance-tax | 14 |
| ai-llm | 9 | academic-research | 10 |
| embedded-iot | 6 | government-public | 1 |
| network-engineering | 3 | business-support | 6 |
| engineering-quality | 10 | data-knowledge | 2 |
| security-compliance | 19 | game-dev | 21 |
| data-testing | 15 | spatial-computing | 6 |
| design-creative | 14 | gis | 13 |
| marketing-growth | 45 | project-management | 9 |
| paid-media | 7 | product-management | 6 |
| sales-customer | 10 | customer-support | 10 |
| business-strategy | 18 | language-translation | 2 |
| healthcare | 7 | agent-governance | 9 |

## 📦 Installation

The CLI exposes exactly two commands:

```bash
zcode-expert-system install
zcode-expert-system uninstall
```

### install

```bash
npm install -g zcode-expert-system
zcode-expert-system install
```

An install confirmation menu appears:

```text
ZCode
```

Use `Space` to select, then `Enter`. Non-interactive terminals default to ZCode.

A second menu then lets you pick **which domains to install** (per-domain
install, v3.5.2). The full registry ships all 32 categories; the menu
pre-checks the domains already recorded in the installed-domains registry
(`~/.zcode/expert-system/installed-domains.json`), so upgrades are
incremental — add or remove domains without a silent full overwrite.
`Space` toggles, `a` selects/clears all, `Enter` confirms (at least one
domain required). A missing/corrupt registry is treated as "full install"
for backward compatibility, and non-interactive terminals fall back to all
32 domains. An internal `--domains=slug1,slug2` parameter (not part of the
public CLI surface) drives scripted installs.

> **Uninstalled-domain hard block (strategy B).** Routing never falls back
> to `business-support` for a domain you did not install: the task reports
> `domain_not_installed=true`, confidence is capped at 0.45, and
> `build_dispatch_for_expert` raises `ValueError` for an uninstalled
> specialist. Install the domain or route to an installed specialist.

> **Workflow applies to 6 domains only (W11).** The nine-stage workflow
> (ledger anchors, reviewer independence) runs only for
> `workflow_domains.applies_to` — frontend-client / backend-architecture /
> data-testing / engineering-quality / design-creative / game-dev. The other
> 26 domains keep domain routing, semantic selection and low-confidence
> blocking, but do not enter the nine stages (readonly tasks go to the
> analyst allow-list, never downgraded to general-purpose).

```bash
zcode-expert-system install      # interactive target selection
zcode-expert-system uninstall    # interactive target selection
```

`--dry-run` prints the planned actions without touching disk.

From a cloned source tree, `npm install` only fetches dependencies — it does **not**
create a `zcode-expert-system` binary in `node_modules/.bin`. Run the CLI through
`node` (or `npx .`) instead:

```bash
git clone https://github.com/wutian122/zcode-expert-system.git
cd zcode-expert-system
npm install                 # dependencies only
node bin/cli.js install     # same as `npx . install`
node bin/cli.js uninstall   # same as `npx . uninstall`
```

> **Breaking change:** the CLI is now exactly two commands — `install` and
> `uninstall` — and targets the ZCode host only (Claude Code / Qoder support has been removed).

Host deployment:

| Host | What is installed |
|---|---|
| ZCode | plugin cache + skill (`~/.zcode/skills/zcode-expert-system`) + commands + hooks + domain-filtered agents (per installed domain) + plugin registration + icon marketplace |

The deployment carries the full runtime set — `scripts/workflow_check.py`
(mechanical gate checker, including the dispatch-evidence gate),
`config/categories.json` (32 category profiles with descriptions),
`config/experts.json`, `config/workflow.json`, `templates/`, `references/`,
`hooks/`, `SKILL.md` and the three root Python entry points.

Every installer **verifies the deployed copy** and exits non-zero if a runtime
component is missing — a partial copy never reports success:

```text
✅ ZCode 技能部署校验通过：workflow_check / categories(32 类) / templates / references 均在位
```

`--dry-run` runs the same source-tree preflight (missing `templates/`,
`references/`, `scripts/workflow_check.py` or category descriptions fail with a
non-zero exit) but only prints planned actions — it never claims an install
completed.

Restart the selected host after installation (the Agent list is loaded at session start).

Then verify the guard (the **first line** is the verdict):

```bash
node "<pluginRoot>/hooks/guard-dispatch.mjs" --doctor --host=zcode
```

Only `MOUNTED=true` means the guard actually runs; `MOUNTED=false` is zero protection
(the reason is in `MOUNTED_BASIS`). You must additionally enable hooks in Settings → Plugins,
grant trust to the plugin root, and restart the session.

### uninstall

```bash
zcode-expert-system uninstall
```

An uninstall confirmation menu appears:

```text
ZCode
```

Detected hosts are pre-selected. Press `Enter` to remove the plugin
files, commands, Agents and Hook/registration entries.

- **ZCode**: manifest-driven deletion only (never prefix sweeps), with the old
  skill directory backed up before overwrite. User data is judged at
  **content-level**: every file in a skill directory or backup is compared
  against the current install source (size + sha256; `SKILL.md` is normalized on
  the *source* side to produce the expected bytes while the live copy is read
  raw, so frontmatter you add counts as a change). Extra files or any changed
  content count as your data. So `skills/zcode-expert-system.bak-*` is cleaned
  automatically only when it is a pure plugin copy; a backup holding an added
  file or an **in-place edit** of a plugin file is kept and its path is printed.
  The live `skills/zcode-expert-system` directory is checked the same way: if it
  holds your data it is renamed to `.bak-<ts>` and kept instead of being deleted
  (the rename happens before the plugin cache is removed and aborts the uninstall
  if it fails). **Commands and agents** follow the same rule: before an install
  overwrite or a manifest-driven uninstall delete, their bytes are compared with
  the install source; edited files are moved to
  `expert-system/backups/<host>-<kind>-<ts>/<relative path>` (for example
  `zcode-commands-<ts>/wf/plan.md`) and printed, while unchanged files leave no
  backup litter. Legacy `.bak-*` sidecar backups are cleaned only when they are
  pure plugin copies. `--purge` is the only path that removes those backups, the
  backup area and `~/.zcode/expert-system/context/`.

Non-interactive terminals default to ZCode.

Retention rules (the unified `install.js` entry; `--purge` is the only exception):

| Item | Default uninstall | `--purge` |
|---|---|---|
| Plugin files / registration / hooks | removed | removed |
| `expert-system/guard/guard.key` | **kept** (reinstall keeps the key; existing anchors stay valid) | removed |
| `expert-system/guard/mode.default` | **kept** (your manual mode choice survives reinstall) | removed |
| `expert-system/guard/guard-audit.jsonl`, `audit-sidecar-*.jsonl` | **kept** (audit evidence) | removed |
| `expert-system/guard/guard-probe.jsonl`, `guard-audit-failures.json` | removed (otherwise the doctor keeps reporting `PROBE=ok` after uninstall) | removed |
| `expert-system/context/` runtime data | kept | removed |
| Live skill dir `skills/zcode-expert-system` | removed when it is a pure plugin copy; holds your data (extra file / in-place edit) → renamed to `.bak-<ts>` and kept, path printed | removed |
| Skill backups `skills/*.bak-*` | pure plugin copies removed; backups holding user data (extra file / changed content) kept and printed | all removed |
| Commands and agents (`commands/**`, `agents/*.md`) | bytes compared with the install source before overwrite/delete; edited files move to `expert-system/backups/zcode-<kind>-<ts>/` and are printed, unchanged files produce no backup | backup area removed too |

```bash
node scripts/install.js --uninstall --zcode
node scripts/install.js --uninstall --zcode --purge
node scripts/install.js --uninstall --zcode --dry-run  # zero writes
```

After uninstalling, verify: the **first line must be `MOUNTED=false`**, and
`MOUNTED_BASIS` explains why:

```
node "<pluginRoot>/hooks/guard-dispatch.mjs" --doctor --host=zcode
```

- `hooks_enabled_missing` — the host never enabled `hooks.enabled` (normal).
- `hooks_enabled_true_plugin_missing:<path>` — `hooks.enabled` is still true but
  the plugin is gone. Turn hooks off in Settings → Plugins, or reinstall; do not
  read this as "still protected".

### Guard key / mode retention scope

The installer writes `guard.key` and `mode.default` into
`~/.zcode/expert-system/guard/` once and **never overwrites them on reinstall**
(so a regenerated key does not invalidate existing anchors, and your manual mode
choice survives reinstalling).

## 🧩 Claude Code Desktop Orchestration Adapter

The nine-stage workflow and expert library can drive Claude Code Desktop's Workflow (Ultracode) orchestration: `agent()` in a Workflow dispatches registered experts via `agentType`.

- **Expert registration**: `node scripts/claude-agents.js install --domains <slug,...|all> --experts <id,...|all>`
  exports experts to the project-level `.claude/agents/<expert-id>.md` (ASCII id as the subagent
  name, Chinese display name kept in `description`). Per-domain install, per-expert selection,
  registry-driven uninstall, `--dry-run`.
- **Workflow script generation**: `python scripts/workflow_emit.py <stage> ...` renders 8 stage
  scripts (S1 design / S2 spec / S5 implement / S6 review / S8 archive / Bug investigate /
  Bug solutions / Bug evidence). Expert ids are baked in as **literal** `agentType` values,
  satisfying the dispatch guard's static check.
- **Gates unchanged**: run `scripts/workflow_check.py` after each Workflow segment (rc 0/1/2);
  the ledger, task checkboxes and state machine stay with the orchestrator (sole writer).
- **Guard (optional)**: `docs/claude-code-settings.example.json` is a PreToolUse
  (matcher `Agent|Task|Workflow`) sample — observe in shadow before switching to enforce.
- **Note**: the agent registry is snapshotted at session start, so open a new session after
  deploying; `.claude/agents/` and `.claude/workflows/` are local artifacts (gitignored).

Full design and trade-offs: `docs/claude-code-ultracode-fusion.md`.

## 📄 License

Released under the [MIT License](LICENSE).

Expert persona prompts come from the [dsh-agency-agents](https://github.com/MichengAI/dsh-agency-agents) project, which is the same author's own project and is distributed under this repository's MIT license (copyright held by the author). The 15 vendored skills under `vendor/skills/` have their own provenance — see the third-party notice in [LICENSE](LICENSE) and [vendor/skills/PROVENANCE.md](vendor/skills/PROVENANCE.md).

**ZCode Expert System v3.5.2** — smarter collaboration between AI experts 🚀
