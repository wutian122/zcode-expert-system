# ZCode Expert System v3.3.0

**English** · [简体中文](README_CN.md)

## 📋 Overview

**ZCode Expert System** is an expert-routing system that runs on **ZCode, Claude Code, and Qoder Desktop**. It ships the full persona prompts of **331 specialists** from [dsh-agency-agents](https://github.com/MichengAI/dsh-agency-agents), adapted with **two-axis routing**: the *scale axis* decides how long a workflow runs, the *domain axis* decides which expert handles it.

The same package deploys to all three hosts. ZCode reads `.zcode-plugin/` and `hooks/hooks.json`; Claude Code reads `.claude-plugin/` and `hooks/claude-hooks.json`; Qoder uses user-level Skills, Commands, Agents, and a merged `settings.json` Hook. All three deployments are isolated — installing on one never modifies the other two.

| Host | Manifest | Hooks config | Sub-agent location | Dispatch name |
|---|---|---|---|---|
| ZCode | `.zcode-plugin/plugin.json` | `hooks/hooks.json` (`type: process`) | `~/.zcode/agents/` | `后端架构师` (Chinese bare name) |
| Claude Code | `.claude-plugin/plugin.json` | `hooks/claude-hooks.json` (`type: command`) | `agents/` inside plugin | `zcode-expert-system:后端架构师` (qualified name) |
| Qoder Desktop | user-level dirs + deployment manifest | `~/.qoder/settings.json` → `UserPromptSubmit` + `PreToolUse` guard | `~/.qoder/agents/` | `后端架构师` (Chinese bare name) |

## 🆕 What's new in v3.3.0

> v3.3.0 is a cumulative release: it bundles the v3.2.7 / v3.2.8 hardening below **plus** the
> 2026-12-01 fix round (host detection, signature v3, routing judgment, Qoder record layer,
> CLI narrowing — see [§ v3.3.0 Fix Round](#-v330-fix-round-2026-12-01-driven-by-the-full-function-test)).

- **Scale-axis fail-open fixed (A1)**: `classify_scale` had zero English write verbs and
  treated "no write signal hit" as `readonly` — the widest privilege in the system. English
  verb table + whole-word matching (`_word_hit`), the missing Chinese verbs, and the default
  now falls back to `light` instead of `readonly`. Pure questions (question marker, no write
  signal) stay `readonly`; `reasons` records the `fallback=` basis so every downgrade is
  explainable.
- **Guard contract matches its documentation (C3 / P1-2)**: empty, blank, unparsable,
  non-object and `tool_name`-less stdin are no longer normalized to `{}` (which returned
  rc=0 silently); all five shapes deny under `enforce` as `unparsable_stdin` and record
  `input_shape` + `stdin_len` (never the payload). Audit write failures no longer disappear
  into `catch {}`: retry → sidecar → one stderr line → counter, with an `enforce` breaker
  after 3 consecutive failures (`audit_unavailable`) and automatic recovery on the next
  successful write.
- **Anchor hardening**: HMAC-SHA256 signed anchors (canonical v2/v3: light/readonly use v3
  with `degrade_scope`, others v2; adds `project_hash` +
  `agent`), ledger `plan_id` double-link, 24h TTL, project-root-scoped search replacing
  `depth<8`, and per-host key order (`~/.qoder` before `~/.qoder-cn`, matching the installer).
- **Routing/evidence fixes**: `weak_single` (one 2-char keyword hit) now forces semantic
  re-review instead of being silently trusted at exactly the 0.5 threshold (B2); Bug-evidence
  checks reject placeholder-filled sections and require minimum information (D4).
- **Mount surface**: `node hooks/guard-dispatch.mjs --doctor [--host=zcode|claude-code|qoder]`
  (also `python zcode_dev_workflow.py doctor`) is read-only and prints **MOUNTED on the
  first line**, then per-host `MOUNTED[zcode|claude|qoder]` (each host reads only its own
  evidence, so a Qoder install can no longer vouch for ZCode), `HOST` / `HOST_SOURCE`
  (`explicit|legacy`) / `TARGET_HOST`, `PLUGIN_ROOT` / `HOOK_FILE` / `MODE` / `MODE_SOURCE` /
  `MODE_DEFAULT_PATH` / `AUDIT_DIR` / `KEY` / `PROBE` + `PROBE_SUPPORTED`. Installers write the
  user-level `mode.default` (default `shadow`, never overwritten) and generate `guard.key`;
  `PROBE=ok` requires a `guard-probe.jsonl` line whose `guard_version` matches, so a declared
  `SessionStart` alone stays `degraded`. Host detection is explicit: `ZES_GUARD_HOST` beats
  host env (`ZCODE_*` / `CLAUDE_*` / `QODER_*`), then host-home evidence — a stray empty
  `~/.qoder` no longer steals the verdict.

The v3.2.7 baseline (three-host `PreToolUse` guard, qoder-cn detection, evidence emission)
is unchanged; v3.2.8 tightens the same contract.

## 🩹 v3.3.0 Fix Round (2026-12-01, driven by the full-function test)

> Based on `docs/fulltest-prompt-pack-v3.2.8.md` (33 A / 10 B / 22 C / 5 D cases) plus two
> independent expert reviews.

**Guard & deployment**

- **Host detection (P0)**: `HOST_ENV_SIGNALS` reordered to `zcode > qoder > claude-code`, and
  zcode now matches `ZCODE_SESSION_ID` / `ZCODE_RUNTIME_ENV` / `ZCODE_APP_VERSION`. Before the
  fix, a ZCode session (injecting `CLAUDE_PROJECT_DIR` without `ZCODE_PLUGIN_ROOT`) was
  systematically misdetected as `claude-code` — audit went to `~/.claude` and the default
  `doctor` reported `MOUNTED=false`. Now `HOST=zcode`, `MOUNTED=true`, audit under `~/.zcode`.
- **Degrade-gate binding (P1-2 / BP-18)**: signatures upgraded to **v3**, with
  `degrade_scope=general-purpose` appended to the HMAC canonical string. `general-purpose`
  degradation now requires v3 + that field + light/readonly + plan_id double-link +
  project_hash; **v2 anchors still verify (expert dispatch unaffected) but no longer authorize
  degradation** — rejected as `degrade_scope_missing`. Re-running `plan` emits v3 anchors.
- **`doctor --strict` (P3-8)**: new optional flag emitting `STRICT=pass/fail` with `rc=2` on
  failure; default output and exit code are byte-identical.

**Routing & scale**

- **Router-meta phrase tiers (P2-2)**: strong meta terms (两轴路由 / 专家体系 / 路由准确率 /
  路由误判 / 词元路由) cap immediately; weak terms (路由机制 / 路由算法 / 路由策略 / 路由分类)
  cap **only when a plugin-context word co-occurs**. Previously unconditional capping pushed
  genuine network tasks (`BGP 路由策略调整`, `分析 OSPF 的路由机制`) from 0.75–1.0 down to 0.45.
- **`weak_single` 27-domain whitelist**: because `weak_single` keys off character count, it
  effectively punished Chinese two-character terms — `静态路由` / `等保` / `发票` / `微调` /
  `固件` were all hard-blocked. Now refined to "strong-term whitelist × in-domain context
  co-occurrence": **27 domains / 124 strong terms** enabled, 5 domains (hr / paid-media /
  product-management / data-knowledge / agent-governance) explicitly excluded. The exemption
  **only lifts the hard block**: `confidence` stays capped at 0.5 and
  `semantic_selection_required` stays True, preserving B2's intent. Context matching goes
  through `_keyword_hits` (ASCII word boundaries) so `src`/`k8s`/`sql` no longer match inside
  `special`/`demand`/`compose`.
- **Output visibility (P2-1 / P3-1)**: `triage` text output now prints tied candidates and
  `routing_warning` when present (previously `conf=1.0` with tied candidates showed only top-1);
  file-count / multi-module / fallback branches append "观测到写信号（…），意图未确认" so
  `fallback=write_signal` is auditable.
- **Low-confidence readonly wording**: the `blocked_low_confidence` remedy now points at a
  path that actually works — re-classify then dispatch **directly against the whitelist**
  (`build_dispatch_for_expert` → `subagent_type`, no anchor) — and states explicitly that
  re-running `plan` after re-classification does **not** produce an anchor.

**Other**

- **Qoder agent-record layer**: uninstall now **deletes** records (`DELETE FROM
  agent_profiles`) instead of archiving. Qoder's agent list reads the `agent_profiles` table
  in `%APPDATA%/<app>/main.sqlite`; deleting only `~/.qoder*/agents/*.md` leaves ghost entries
  ("definition file was deleted externally"). Uninstall step `[0/4]` removes records first and
  aborts on failure, so "files deleted but records remain" can no longer happen.
- **CLI surface narrowed** to exactly `install` / `uninstall` (both `node bin/cli.js` and the
  npm `zcode-expert-system` form); platform selection happens in the interactive menu.
  Scripting flags such as `--targets` remain internal (used for script-to-script delegation)
  and are no longer documented.
- `openspec_engine.py` no longer reports archive failure when backup cleanup fails (emits
  `warnings`, `rc=0`).
- Test pack `docs/fulltest-prompt-pack-v3.2.8.md` corrected 6 documentation drifts (`add-on`
  word boundary, two-line `## Scale`, 1–2 anchors per plan, `--host` allowlist, top-level
  `agent` field, zero-vote assertion) plus a new `add-on` behaviour lock test.

## 🏗️ Plugin Architecture

### System Overview

ZCode Expert System v3.3.0 is an expert-routing system for ZCode, Claude Code, and Qoder Desktop. It ships the full persona prompts of **331 specialists** from [dsh-agency-agents](https://github.com/MichengAI/dsh-agency-agents), fused with **Superpowers engineering discipline** and **OpenSpec spec-driven development**. The plugin uses **two-axis orthogonal routing**:

| Axis | Question | Implementation |
|---|---|---|
| **Scale axis** | How long to run (which stages, how many gates) | `zcode_dev_workflow.py` → readonly/light/medium/large/bug, `trim_matrix` + `minimum_gates` |
| **Domain axis** | Which expert handles it | `zcode_expert_system.py` → 32 categories → 331 specialists, `subagent_type` |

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
       32 categories → 331 specialists                        │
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
│  32 top-level categories        │
└──────────┬──────────────────────┘
           │
           ▼
┌─────────────────────────────────┐
│  Layer 2: Domain Manager (32)   │
│  Task decomposition & dispatch  │
│  addressed by slug `manager-<cat>`│
└──────────┬──────────────────────┘
           │
           ▼
┌─────────────────────────────────┐
│  Layer 3: Specialist (331)      │
│  Registered as host sub-agents  │
│  addressed by Chinese display   │
│  name, e.g. "后端架构师"            │
└─────────────────────────────────┘
```

**Dispatch flow**:

1. **Classify** the task into one of 32 categories (`zcode_expert_system.classify_task_detailed`)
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

### Routing quality (batches 1–4) and the dispatch-evidence gate

Routing accuracy was hardened in four batches; the eval set that pins it lives in
`tests/test_routing_eval.py` (**64 positive cases = 32 categories × 2**, plus
5 hard negatives and 9 specialist top-1 cases; gates are top-1 ≥ 0.95 and
hard-negative correct/blocked ≥ 0.8).

| Batch | What it fixed |
|---|---|
| 1 | Explanation intent ("explain / compare / what is") prefers readonly; a lone "fix" verb with no second fault signal no longer becomes a Bug; quoted meta-labels (≤12 chars, no action verb) stop participating in signal matching |
| 2 | `confidence = absolute evidence × top1-top2 margin` (single 2-char keyword caps at 0.5, a true tie at 0.45); `confidence < 0.5` or `margin < 0.15` emits `blocked_low_confidence` + `clarify_options` and **no** analyst/implementer/reviewer dispatch row; high confidence emits `semantic_recheck` only (the old "blocking text next to a dispatch row" contradiction is gone) |
| 3 | IDF weighting and field de-noising (expert prompt read capped at 800 chars; generic words such as 专家/测试/评估/审计 are filtered in context; `score_detail` exposes `name_idf`/`desc_idf`/`prompt_idf`); composite keywords added (搜索相关性 / 评测集 / 专家路由 / 安装注册 / CLI 工具 …) without harvesting bare 搜索/插件/安装; **category profiles** read from `config/categories.json` — all **32 categories now carry a `description`** (previously only `frontend-client`) |
| 4 | Keyword length weighting: 2 chars 1.0 / 3 chars 1.5 / 4 chars 2.0 / 5+ chars +0.2 each (cap 3.0), so "客户成功流程" outranks "客户成功" |

**Dispatch-evidence gate** (`scripts/workflow_check.py`): the ledger's
`## Dispatches` section and the plan's `## Review` identity lines are now parsed
mechanically, with seven checks — `S5.DISPATCH_IMPLEMENTER` (a completed task with
no implementer dispatch row fails: "the controller edited code itself" cannot
count as done), `S5.DISPATCH_ORPHAN_REPORT`, `S5.IMPLEMENTER_IS_EXPERT`,
`S6.REVIEWER_DISPATCH`, `S6.REVIEWER_DIFFERENT_EXPERT` (same registered expert
name = self-review, regardless of the self-declared category),
`S6.L0_REQUIRES_DISPATCH` and `S6.REVIEW_IDENTITIES`. Deleting the ledger while
briefs/reports remain is itself a failure — deleting evidence is not cleanup.
Covered by `tests/test_dispatch_evidence.py`.

### Scale-axis residual risks (fix round 4)

The readonly branch no longer relies on sequencing words alone: the task text is
split on `[，。；、,.;\n：:—－（）()|]`, and any clause that stands apart from a readonly-context
clause and still carries a non-nominalized write signal vetoes readonly
(`审查这个 PR，重启服务`, `分析这个方案。部署到生产` → light). Remaining, accepted
limitations:

- **Fixed (round 5): in-clause sequential handoff**: a readonly word no longer exempts
  the execution that follows it — inside one clause, `readonly word → sequential marker
  (后/完/之后/再/并) → write verb` is a two-beat task. `分析这个方案并部署到生产`,
  `评估这个方案，分析后部署到生产`, `看看这个报告，分析并重启服务`,
  `评审这个方案，评估后上线` are all light (they were readonly in round 4).
  Residual: `分析这个方案，后续工作再谈` stays readonly (no table signal in beat 2).
- **Fixed (round 5): separator completion**: `分析这个方案：部署到生产`,
  `分析这个方案——部署到生产`, `分析这个方案（部署到生产）`,
  `分析这个方案|部署到生产` are now light (full-width/half-width colon, dashes,
  parentheses and pipe are clause separators).
- **Residual (round 5): enumeration mistaken for a clause boundary**: the ideographic
  comma is not a clause boundary in Chinese enumerations, so write verbs inside list
  items read as a second beat — `评估一下这个方案，从部署、监控、回滚几个方面` is light,
  `分析这个模块，架构、部署、测试都讲讲` is large. Accepted mis-injury (readonly → more
  gates, fail-closed); fixing it needs enumeration detection.
- **Residual (round 5): verbs missing from the table**: `看一下这个报告，敲定最终版本`
  stays readonly (`敲定` is not in `WRITE_SIGNALS`) — same family as the noun/attributive
  gap above, pending a vocabulary decision.
- **Noun / attributive usage cannot be exhausted**: 预案 / 日志 / 准确率 / field names
  are not covered by the nominal-suffix table, so write verbs in the same clause as
  readonly context stay exempt and may still cost a readonly verdict
  (`应急响应预案帮我评估一下`, `看看 update 日志里有什么风险`). The design/plan family
  (设计 / 规划 / 起草 / 制定) likewise never forms a second beat on its own, so
  `分析这个模块并设计提高准确率` stays readonly.
- **Close/open asymmetry**: `这个开关怎么关` is readonly (bare 关 is not a signal) while
  `怎么关闭这个开关` is light — kept deliberately, pending a vocabulary decision.
- **English verbs**: `review the deploy plan` is light (`deploy` is matched as a whole
  word; there is no English readonly-context table).

### Role × Specialist Matrix (Workflow Roles)

Workflow roles are **responsibilities**; 331 specialists are **domain capabilities**. They combine orthogonally:

| Role | Dispatched by | Core constraints |
|---|---|---|
| **Orchestrator** | ❌ Controller self-tasks | Sole state writer, runs verification, records Rulings |
| **Implementer** | ✅ Domain specialist | No sub-delegation; cannot exceed brief scope; TDD required |
| **Reviewer** | ✅ **Different-domain** specialist | Read-only; does not trust self-assessment; must give spec + quality dual conclusions |
| **Investigator** | ✅ Domain specialist | Read-only; conclusions carry `file:line` evidence |
| **Analyst** | ✅ Domain specialist | Read-only analysis; four-part "phenomenon → cause → impact → suggestion"; domain judgment not left to controller; view-only tools, no create/delete/modify |

**Process contract takes precedence over specialist persona** — the dispatch prompt's first segment hard-declares this, otherwise architecture-type specialists will re-architect on their own.

### Reviewer Independence

Only 1 of the 331 specialists is "Code Reviewer", so independence cannot rely on "more types". Three guarantees:

1. `type ≠` Implementer (different specialist)
2. `instance ≠` independently dispatched, independent context
3. `input isolation` — only brief / report / change-set, no dialogue context

Independence level must be recorded: **L0** (independent sub-agent, deliverable) / **L1** (controller self-review downgrade, must be declared) / **L2** (no review, delivery prohibited).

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

### Evidence Levels (Anti-Loss)

| Level | Location | Content | Lifecycle |
|---|---|---|---|
| **P1** | File snapshot hash or git commit | What actually changed | Archived after delivery |
| **P2** | `openspec/changes/<n>/tasks.md` + plan `## Rulings` | Completion, ADR decisions | Permanent after archive |
| **P3** | Plan doc `## Bug Investigation` / `## Baseline` / `## Review` / `## Rulings` / `## Integration Verification` | Root cause, baseline, review, ruling, delivery re-test | With repository |
| **P4** | `.superpowers/sdd/<plan>/` | ledger / brief / report / snapshot | **Deleted after final review; must export to P3 first** |

> **Iron rule: P4 not exported, workspace not deleted.** Otherwise baseline, rulings, and re-test records vanish — this is the spec's most dangerous loss point.

### No-Git-Worktree Parallel Model

The system **does not use Git Worktree**. Conserved relationship:

| Kept parallel | Cancelled parallel |
|---|---|
| ✅ Read-only investigation parallel (multiple unrelated failure investigations by domain) | ❌ **Multi-agent implementation parallel** |
| ✅ Review parallel (multiple Reviewers same batch, read-only, no conflict) | — |

**Reason**: without an isolated workspace there cannot be two writers. Implementation is **always serial** — this is conservation, not conservatism.

**Git is an optional enhancement layer**:

| Detection | Change-set source | Wrap-up |
|---|---|---|
| Has git | `review-package` `BASE..HEAD` diff | Finishing: one of three options |
| No git (default) | File snapshot sha256 difference + changed file full text | Change-list acceptance |

**Snapshot mechanism**: before dispatch, sha256 of each file in the task Files list; after implementation, recompute; difference = added / modified / deleted. The change-set is computed independently by the controller, **not** by the implementer's self-report — this is what makes it trustworthy in a no-git environment.

The controller does **not** run `git init` for the boss's project without permission.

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

#### Seven-State State Machine (Single Source of Truth)

`PENDING → IN_PROGRESS → REVIEW → NEEDS_FIX → DONE`, plus `BLOCKED` and `PARKED`. SDD's four statuses (`DONE` / `DONE_WITH_CONCERNS` / `NEEDS_CONTEXT` / `BLOCKED`) are **edge labels**, not states — they convert to state transitions immediately.

Invariants: exactly one state per task at a time; `DONE` iff tasks.md shows `- [x]`; non-DONE always `- [ ]` (including PARKED); sole state writer = controller; no sub-agent writes state.

### Mechanical Checks (No Reliance on Consciousness)

```bash
python "${CLAUDE_PLUGIN_ROOT:-${ZCODE_PLUGIN_ROOT:-$QODER_PLUGIN_ROOT}}/skills/zcode-expert-system/scripts/workflow_check.py" --change <change> --plan <plan.md> --scale medium
```

Check items: environment detection / spec artifacts / plan required sections / task title format / placeholders / dual-ledger alignment / baseline dual-write / ledger identity / three-element alignment / independence marking / Ruling persistence / post-integration re-test / archive completeness.

Exit code: `0` no FAIL, `1` has FAIL (must not proceed to next stage).

`--expect-archive` supports post-archive verification: when the active
`openspec/changes/<change>/` is gone but the archived copy exists, S2 switches
to `openspec/changes/archive/YYYY-MM-DD-<change>/` instead of failing
`S2.CHANGE_DIR` permanently.

> A pure Markdown checklist will be skipped — it must be mechanically verifiable.

### 32 categories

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

A multi-select menu appears:

```text
ZCode
Claude Code
Qoder
```

Use `Space` to select one or more targets, then `Enter`. Non-interactive
terminals default to ZCode + Claude Code; select Qoder in the menu.

> **Qoder international vs. Qoder CN.** The installer auto-detects `~/.qoder`
> (international) and `~/.qoder-cn` (CN). `QODER_HOME` takes precedence when the
> host injects it. If **both** directories exist and `QODER_HOME` is unset, the
> installer prefers international `~/.qoder`; to target CN, set
> `QODER_HOME=~/.qoder-cn` (install and uninstall both honor this).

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
> `uninstall`. The per-platform subcommands (`cc-install`, `cc-uninstall`,
> `qoder-install`, `qoder-uninstall`, `qoder-status`, `version`, `help`) and the
> `npm run cc:install` / `qoder:install` script aliases have been removed.
> Platform selection happens inside the `install` / `uninstall` interactive menu.

Host deployment:

| Host | What is installed |
|---|---|
| ZCode | plugin cache + skill (`~/.zcode/skills/zcode-expert-system`) + commands + hooks + 363 agents + plugin registration + icon marketplace |
| Claude Code | local marketplace `zcode-local` → `claude plugin install` + 363 agents (plugin root `agents/`) |
| Qoder Desktop | user-level `~/.qoder/skills`, `~/.qoder/commands/wf`, `~/.qoder/agents`, merged `UserPromptSubmit` + `PreToolUse` hooks in `~/.qoder/settings.json` |

Each host deployment carries the full runtime set — `scripts/workflow_check.py`
(mechanical gate checker, including the dispatch-evidence gate),
`config/categories.json` (32 category profiles with descriptions),
`config/experts.json`, `config/workflow.json`, `templates/`, `references/`,
`hooks/`, `SKILL.md` and the three root Python entry points. Claude Code
additionally ships `context/` and `bin/`; Qoder additionally merges the
`UserPromptSubmit` hook and the `PreToolUse` dispatch guard into `settings.json`.

Every installer **verifies the deployed copy** and exits non-zero if a runtime
component is missing — a partial copy never reports success:

```text
✅ ZCode 技能部署校验通过：workflow_check / categories(32 类) / templates / references 均在位
```

> Claude Code registration requires the `claude` CLI. The installer builds a local
> marketplace and runs `claude plugin marketplace add` / `claude plugin install`;
> copying files without registration will not make the plugin appear in `/plugin`.
> If the CLI is missing, files are copied to the legacy cache but a warning is printed —
> that copy is **not** loaded by Claude Code. After a successful install, run
> `/reload-plugins` or restart Claude Code.

`--dry-run` runs the same source-tree preflight (missing `templates/`,
`references/`, `scripts/workflow_check.py` or category descriptions fail with a
non-zero exit) but only prints planned actions — it never claims an install
completed. The Claude Code path also fails closed when the plugin is registered
but absent from `settings.json.enabledPlugins`: you get a non-zero exit with the
hint to enable it via `/plugin` (or `/reload-plugins`) instead of a success banner.
The preflight also rejects `.claude-plugin/plugin.json` when it declares an
`agents` field: Claude Code requires that field to be a single `.md` path, and a
directory declaration makes the whole plugin fail to load; the 363 agents are
registered by convention-based scanning of `agents/`.

Restart the selected host after installation (the Agent list is loaded at session start).

Then verify the guard on every host (same command shape; the **first line** is the verdict):

```bash
node "<pluginRoot>/hooks/guard-dispatch.mjs" --doctor --host=zcode
node "<pluginRoot>/hooks/guard-dispatch.mjs" --doctor --host=claude-code
node "<Qoder skill dir>/hooks/guard-dispatch.mjs" --doctor --host=qoder
```

Only `MOUNTED=true` means the guard actually runs; `MOUNTED=false` is zero protection
(the reason is in `MOUNTED_BASIS`, and each `MOUNTED[zcode|claude|qoder]` line reads only
its own evidence). On ZCode you must additionally enable hooks in Settings → Plugins,
grant trust to the plugin root, and restart the session; on Claude Code run
`/reload-plugins` or restart; on Qoder restart or start a new task.

### uninstall

```bash
zcode-expert-system uninstall
```

The same multi-select menu appears:

```text
ZCode
Claude Code
Qoder
```

Detected hosts are pre-selected. Press `Enter` to remove the selected plugin
files, commands, Agents and Hook/registration entries.

- **Claude Code**: unregisters the plugin, removes the `zcode-local` marketplace
  registration and directory, then deletes this plugin's two cache
  subdirectories (`cache/zcode-local/zcode-expert-system` and the legacy
  `cache/claude-plugins-official/zcode-expert-system`). Other plugins' caches
  are never touched. If the `claude` CLI is unavailable or the uninstall command
  fails, the installer falls back to editing `installed_plugins.json`,
  `settings.json.enabledPlugins` and `known_marketplaces.json` directly (this
  plugin's keys only); if any registration entry survives, it exits non-zero and
  does **not** claim completion.
- **Qoder**: removes only files this plugin owns (deployment manifest, or the
  `<!-- zcode-expert-system:qoder-adapter -->` ownership marker when the
  manifest is lost). User commands/agents with the same name are preserved, and
  only this plugin's `UserPromptSubmit` and `PreToolUse` guard entries are removed
  from `~/.qoder/settings.json`. Skill directories are judged at **content
  level** (baseline = the install source reproduced for that skill): notes you
  added or in-place edits get the directory **renamed** to `.bak-<ts>` and the
  path is printed; `--purge` is the only path that deletes it. Commands/agents
  you edited (content differs from the install source) are archived to
  `expert-system/backups/qoder-<kind>-<ts>/` before removal. Backups and the
  runtime context store are kept by default; `--purge` deletes them.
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

In a non-interactive terminal the historical default remains Claude Code + ZCode.

All three hosts share the same retention rules (the unified `install.js` entry;
`--purge` is the only exception):

| Item | Default uninstall | `--purge` |
|---|---|---|
| Plugin files / registration / hooks / marketplace dir | removed | removed |
| `expert-system/guard/guard.key` | **kept** (reinstall keeps the key; existing anchors stay valid) | removed |
| `expert-system/guard/mode.default` | **kept** (your manual mode choice survives reinstall) | removed |
| `expert-system/guard/guard-audit.jsonl`, `audit-sidecar-*.jsonl` | **kept** (audit evidence) | removed |
| `expert-system/guard/guard-probe.jsonl`, `guard-audit-failures.json` | removed (otherwise the doctor keeps reporting `PROBE=ok` after uninstall) | removed |
| `expert-system/context/` runtime data | kept | removed |
| Live skill dir `skills/zcode-expert-system` | removed when it is a pure plugin copy; holds your data (extra file / in-place edit) → renamed to `.bak-<ts>` and kept, path printed | removed |
| Skill backups `skills/*.bak-*` | pure plugin copies removed; backups holding user data (extra file / changed content) kept and printed | all removed |
| Commands and agents (`commands/**`, `agents/*.md`) | bytes compared with the install source before overwrite/delete; edited files move to `expert-system/backups/<host>-<kind>-<ts>/` and are printed, unchanged files produce no backup | backup area removed too |
| **Qoder agent records** (`main.sqlite.agent_profiles`) | archived by exact display name on uninstall (`archived_at` + `enabled=0` + `revision+1`), so the UI list drops them; a consistent `VACUUM INTO` snapshot is written to `expert-system/backups/qoder-db-<ts>/` first and archived row IDs go to `qoder-agent-records.json`; **reinstall restores only those rows** (`archived_at=NULL`, `enabled=1`) | records stay archived; the DB snapshot is removed with the backup area, while the row-ID restore state is kept (reinstall still restores) |

> Qoder's agent list reads database records, not `agents/*.md`; deleting only the
> files leaves "deleted externally" ghosts in the UI. Record archiving runs
> **before any file deletion**; a locked DB, schema mismatch, affected-row count
> mismatch, or **zero matching rows** aborts the uninstall (`--skip-agent-records`
> opts out explicitly). Only rows with `definition_source_kind='user'`, owner
> `qoder`/`qoder-cn`, and an exactly matching name are touched. Reinstall restores
> by the **row IDs** archived at uninstall, so experts you archived manually stay
> archived. Restart Qoder after uninstall to refresh the list. Quit Qoder before
> install/uninstall: a running Qoder may overwrite the DB, and detection aborts
> the operation (`--skip-agent-records` bypasses the record layer).

```bash
node scripts/install.js --uninstall --zcode        # one host
node scripts/install.js --uninstall --all          # all hosts
node scripts/install.js --uninstall --zcode --purge
node scripts/install.js --uninstall --all --dry-run  # zero writes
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
- `settings_registered_plugin_missing` (Claude / Qoder) — `settings.json` still
  registers `guard-dispatch.mjs`, but the deployed guard file is gone (neither the
  skills copy nor the plugin cache holds it). Registration is a *declaration*, not
  proof it runs; reinstalling clears this basis.
- `audit_stale_plugin_missing` (Claude / Qoder) — the audit log is retained by
  design while the plugin files are deleted; this is the normal post-uninstall state.

### Guard troubleshooting

| Symptom | Check / fix |
|---|---|
| First line `MOUNTED=false` | The guard is **not running** (zero protection). ZCode: `hooks_enabled_missing` means enable hooks in Settings → Plugins, grant trust, then restart the session; `hooks_enabled_true_plugin_missing` is explained above. Claude/Qoder: `no_mount_evidence` means reinstall and confirm the hook registration exists. Each `MOUNTED[zcode|claude|qoder]` line reads only its own evidence. |
| `anchor_error` / anchor signature failure | Missing or rotated key: `guard.key` lives at `~/.<host>/expert-system/guard/guard.key` (kept by default uninstall; `--purge` deletes it). Without a key the guard treats the anchor as absent — `general-purpose` downgrade is refused, `anchor_error` is recorded, and no half-trusted evidence is emitted. Re-generate the anchor after a key change; `--purge` invalidates old anchors by definition. |
| Before switching to `enforce` | Run `shadow` for a full 48h: every audit line's `input_shape` must be `ok` (not `empty`/`unparsable`/`non_object`/`missing_tool_name`) and `reason_code` must not pile up. Then set `mode.default` to `enforce`. Mode resolution is strictest-wins: any host writing `enforce` takes effect and `ZES_GUARD_MODE=off` cannot lower it. |
| `PROBE=degraded` | `SessionStart` is declared but no probe line for this version exists yet (no new session since install), or the host does not support it (`PROBE_SUPPORTED=false`, as with Qoder). The first `PreToolUse` audit line serves as fallback evidence. |

## ⚙️ Configuration

### Enabling the dispatch guard on ZCode (3 manual steps)

ZCode loads plugin hooks **only** from `<pluginRoot>/hooks/hooks.json`, and the host's hook
runner is constructed behind `config.hooks?.enabled` — which is off by default. The plugin
cannot flip that switch (writing unverified user-level settings would fake protection), so
after `zcode-expert-system install` do these three steps:

1. Settings → Plugins → `zcode-expert-system`: enable hooks (`hooks.enabled=true`).
2. Grant trust for the plugin root (`trust grant` on the printed path); untrusted workspace
   hooks are skipped by the host.
3. Restart the ZCode session (hooks load at session start; hot reload does not apply).

Then verify — the **first line** must read `MOUNTED=true` (the per-host
`MOUNTED[zcode]` line is the authoritative one when several hosts are installed):

```
node "<pluginRoot>/hooks/guard-dispatch.mjs" --doctor --host=zcode
python zcode_dev_workflow.py doctor        # same output, forwarded
```

`MOUNTED=false` means the guard is **not** running (zero protection): the doctor reports it
rather than pretending. `MOUNTED[zcode|claude|qoder]` are evaluated independently (ZCode only
reads `~/.zcode/cli/config.json` `hooks.enabled` — `~/.zcode/config.json` and
`~/.zcode/settings.json` are non-authoritative files other tools may write, so they are **not**
mount evidence and an `enabled:true` there cannot turn the doctor green; when mounted,
`MOUNTED_BASIS=hooks_enabled_true:<path>` names the winning file. Claude/Qoder accept a
registered `guard-dispatch.mjs` in their settings (provided the deployed copy is present —
otherwise `settings_registered_plugin_missing`) or their own growing audit), and `MOUNTED`
repeats the target host, which is `unknown` (hence `false`) when no host signal exists.
`MODE_SOURCE` answers "who chose this mode": `host_env` / `installer_default` /
`builtin_shadow`, with `MODE_DEFAULT_PATH` naming the winning file.

### Mode default (no env injection on process hooks)

`process`-type hooks have no `env` field, so `ZES_GUARD_MODE` cannot be injected through
`hooks.json`. The installers write `<hostHome>/expert-system/guard/mode.default` (default
`shadow`, **never overwritten** on reinstall) — this holds for the **standard** install only
(Claude Code via local marketplace registration, plus the ZCode/Qoder installers). The
`ZES_CLAUDE_INSTALL=legacy` fallback, or a run without the `claude` CLI, only copies files
into the old cache directory: the legacy fallback install does not write guard.key/mode.default,
so "reinstall keeps the key" has nothing to keep there. The effective mode is
`strictest(host env, every existing <hostHome>/expert-system/guard/mode.default)` over
`off < shadow < enforce` — tightening only: `ZES_GUARD_MODE=off` cannot downgrade an
installer-written `enforce`, and a stricter default written by one host is honoured even when
another host (or a stray empty host directory) is detected first. No
`guard-config.json` is added inside the plugin: nothing writable by the controlled side may
look like a trust root.

### No separate LLM/Embedding service needed

The plugin uses **the model already active in your session**:

- **Classification**: current session model
- **Expert selection**: current session model
- **Coarse screening**: Embedding when available, otherwise token-overlap scoring

> Accuracy improves automatically as your session model improves — nothing to configure.

### Fallback behaviour

- **LLM unavailable** → longest-keyword match + token-overlap scoring
- **Embedding unavailable** → token-overlap scoring (name weighted 3×, plus description and prompt content)

Both fallbacks run locally with no network dependency; routing never fails.

**Runtime context is host-scoped**:

| Host | Context directory |
|---|---|
| ZCode | `~/.zcode/expert-system/context/` |
| Claude Code | `~/.claude/expert-system/context/` |
| Qoder | `$QODER_HOME/expert-system/context/` |

`ZCODE_EXPERT_CONTEXT_DIR` can override the location for tests or custom deployments.
The test suite sets it per test, so pytest never writes into a real user context store.

**Expert name visibility**: every dispatch plan includes `display_name` / `display_label`;
the controller must announce `正在调用专家：<专家名>` and pass
`description = "专家：<专家名>"` to `Agent` / `Task`. Plans, dispatch orders and
readonly audit artifacts all carry the same expert name.

## 🚀 Usage

### Invoking the expert system

Just describe a professional task in any supported host session (ZCode, Claude Code, or
Qoder Desktop) — the `UserPromptSubmit` hook injects the routing rules automatically and
the skill triggers on domain keywords.

**Dispatch guard (`PreToolUse`).** All three hosts also register a `PreToolUse` guard
(`hooks/guard-dispatch.mjs`) that inspects `Agent`/`Task`/`Workflow` calls and blocks
dispatches whose `subagent_type` is not a registered expert or manager slug (whitelist =
`config/experts.json` ∪ `config/categories.json`; `general-purpose` is allowed only at
readonly/light scale). It runs in one of three modes via `ZES_GUARD_MODE`:
`shadow` (default — audit only, never blocks), `enforce` (deny + exit 2), or `off`.
Failures are fail-closed under `enforce`. Every decision is appended to
`<host-home>/expert-system/guard/guard-audit.jsonl`. It never reads `tool_input.prompt`.
If the audit write fails it retries once (two attempts total); a persistent failure falls
back to a sidecar and arms a consecutive-failure breaker. **Each invocation writes exactly
one audit row and at most one stderr line.**

**Guard-side residual risks (round-7/8 measurements, accepted biases):**

- **Counter read/write landing zones could disagree (fixed this round)**: the failure
  counter `guard-audit-failures.json` has two candidate landing zones (audit dir and
  `os.tmpdir()/zes-guard-sidecar/`). Reading used to take only the *first existing* file while
  a failed write fell back to TMP, so a stale read-only/locked counter (consecutive=0) left in
  the audit dir was read forever: every call computed 0+1, the breaker never armed and
  `enforce` returned rc=0 indefinitely (a permanent fail-open); a stale value ≥3 caused the
  mirror-image permanent deny. `readFailureState` now takes `max(consecutive)` across **all**
  landing zones, and a successful write (including reset-to-zero) removes the stale file at the
  other landing zone (best effort). Measured on the locked-stale-counter reproduction: before
  the fix 4 consecutive calls returned 0,0,0,0; after it 0,0,2,2. With a stale value of 2, the
  pre-fix build reset nothing and stayed at rc=2 after one successful audit write; the fixed
  build recovers (0,0).
- **`tool_name` surrounding whitespace is now normalized (case stays sensitive)**:
  `" Agent"` / `"Agent "` were outside the three-tool set, so they returned rc=0 with zero
  audit rows — a whitespace-padded dispatch slipped past the guard. The guard now `trim()`s
  `tool_name` and compares exactly against `Agent`/`Task`/`Workflow`, so padded values enter
  the normal dispatch decision and audit (the row records the trimmed name). Case variants
  such as `"agent"` are still treated as non-dispatch and allowed without audit — the host
  matcher only emits the three exact spellings, so no such variant can be a real dispatch.
- **Non-atomic counter read-modify-write**: `guard-audit-failures.json` is read, incremented
  and rewritten without a lock, so concurrent `PreToolUse` calls can overwrite each other and
  delay the breaker. This only shifts *when* a long-running audit outage is detected; single
  decisions stay correct.
- **A working sidecar does not clear the breaker**: only a successful *main* audit write
  resets the counter. While the main audit stays unwritable, `enforce` keeps denying with
  `audit_unavailable` even though `audit-sidecar-<date>.jsonl` records every call.
- **Both landing zones unwritable ⇒ `enforce` denies immediately (fixed this round)**: when
  `ZES_GUARD_LOG_DIR` is a regular file and `TMP/TEMP/TMPDIR` points below it, the counter
  cannot be persisted and the breaker would never grow. Now "audit failed **and** failure
  state is not persistable" denies on the **first** call under `enforce` (the reason states
  it explicitly); under `shadow` it only warns on one stderr line and allows. Measured:
  before the fix 4 consecutive calls returned rc=0 with empty stderr; after it, 3 calls all
  return rc=2 with exactly one stderr line each.
- **tmp sidecar is shared across hosts**: `os.tmpdir()/zes-guard-sidecar/` and its counter are
  shared by every host/session on the machine, so one host's failures can trip another host's
  breaker early (timing only, never wrong allows). Set `ZES_GUARD_LOG_DIR` per host to isolate.
- **A host that omits `tool_name` is denied across the board**: the shape check requires
  `tool_name` to be a non-empty string; missing / numeric / boolean / array / blank values all
  map to `missing_tool_name`, which under `enforce` rejects **every** tool call, not just
  `Agent`/`Task`/`Workflow`. Before switching to `enforce`, run `shadow` for a full 48h and
  confirm every `input_shape` in `guard-audit.jsonl` is `ok`.
- **Signed anchors (v3.2.8, canonical v2/v3): the signature raises the bar, it is not a
  trust boundary.** A `general-purpose` dispatch is released only when all of these hold:
  the ledger `progress.md` carries `<!-- plan_id: <12hex> -->` in its first 60 lines, the
  `dispatch.json` anchor verifies with HMAC-SHA256 over
  `v2|plan_id|dispatch_id|scale|role|task_hash|issued_at|nonce|project_hash|agent`,
  `anchor.plan_id === ledger.plan_id`, and `anchor.project_hash === sha256(normalized
  project root)`. Anchors older than 24h (or dated >5min in the future) are rejected as
  `anchor_expired`; a valid signature bound to another project root is rejected as
  `anchor_project_mismatch`, so copying a whole "valid anchor + valid ledger" bundle from
  another project no longer works. The "anchor and ledger share one `.superpowers/sdd`
  root" clause is **structurally always true** under root-scoped enumeration and is no
  longer counted as an independent defence: C5 (cross-plan / cross-project stitching) is
  closed by `project_hash + plan_id + root-scoped enumeration`.
  **Old anchors without `signature`/`sig_version`, or with any `sig_version` other than
  v2, no longer release `general-purpose`** — that is deliberate (a grace window would
  keep a known exploitable path open); re-run `plan` and copy the emitted `ledger.marker`
  into the ledger to recover. The key lives at
  `~/.<host>/expert-system/guard/guard.key` (override with `ZES_GUARD_KEY_FILE`, create
  with `python zcode_dev_workflow.py keygen` — never overwritten). **Any process running
  as the same OS account can read that key**, so the signature only turns "write three
  lines of JSON" into "locate the key, reproduce the canonical string, compute the HMAC".
  The real boundary remains the whitelist gate (registered expert names). With no key the
  CLI writes **no** anchor and records `anchor_error` instead of emitting a half-trusted
  one. Search stops at the project root (`.git`, else `.superpowers`, else cwd).
- **Residual risk: an anchor is visible to descendants of its project root.** Same root,
  different cwd is the same project — that is intended (dispatching from a subdirectory
  must not look "anchor-less"). If a shared, world-writable directory such as `%TEMP%`
  becomes the project root (a leftover `.superpowers` below it), its descendants can
  borrow the anchor: the risk is still there. **Avoid generating anchors in shared
  locations like `%TEMP%`.** A nested directory that is itself a project root (has
  `.git`) still does not inherit ancestor anchors. Separately, **when the ledger has no
  valid plan_id marker in its first 60 lines, `general-purpose` is denied outright
  (fail-closed)**; the template placeholder `<!-- plan_id: 待 plan 输出填写 -->` is not a
  marker until it is replaced.
- **Residual risk (D4): mechanical evidence checks prove information is present, not true.**
  The Bug-evidence gate rejects placeholder-filled sections and requires at least one of
  command / number / backticked fragment per token, but it cannot tell whether the command
  was ever run or the root cause is correct. Semantic review stays with the S6 review expert.

Explicit entry points that actually exist:

| Entry | What it does |
|---|---|
| `Skill(zcode-expert-system)` | Invoke the skill with a task description |
| `/wf:triage <task>` | Dual-axis triage: scale + domain routing in one call (readonly/light/medium/large/bug; readonly dispatches analyst with view-only tools) |
| `/wf:plan <task>` | Full dispatch plan (role × expert) |
| `/wf:check` | Mechanical gate check on the current change/plan |

> Note: there is **no** `/zcode-expert-system` slash command. The plugin's `commands/`
> namespace only contains the `/wf:*` family (`commands/wf/*.md`).

What happens:

1. Task is classified (e.g. `backend-architecture`)
2. Domain manager is resolved (`manager-backend-architecture`)
3. Best-matching specialist is selected from that category
4. An executable dispatch order is returned (`status: pending_dispatch`)
5. The controller dispatches via `Agent(subagent_type="后端架构师")`
6. Context flows across stages

### Categories covered

| Category | Description |
|---|---|
| frontend-client | Frontend & client apps |
| backend-architecture | Backend & architecture |
| data-database | Data & databases |
| devops-operations | DevOps & operations |
| ai-llm | AI & large models |
| embedded-iot | Embedded & IoT |
| network-engineering | Network engineering |
| engineering-quality | Engineering quality |
| security-compliance | Security & compliance |
| data-testing | Data & testing |
| design-creative | Design & creative |
| marketing-growth | Marketing & growth |
| paid-media | Paid media |
| sales-customer | Sales & customer |
| business-strategy | Business & strategy |
| healthcare | Healthcare |
| supply-chain | Supply chain & logistics |
| legal-compliance | Legal & compliance |
| hr | Human resources |
| finance-tax | Finance & tax |
| academic-research | Academic research |
| government-public | Government & public service |
| business-support | Business support services |
| data-knowledge | Knowledge services |
| game-dev | Game development |
| spatial-computing | Spatial computing & XR |
| gis | Geographic information systems |
| project-management | Project management |
| product-management | Product management |
| customer-support | Customer support |
| language-translation | Language & translation |
| agent-governance | Agent identity & governance |

Full rosters live in each manager's "管辖范围" (scope) table, or in `config/experts.json`.

## 🤖 Registered sub-agents

After installation, all three hosts can dispatch **363 sub-agents**:

| Host | Managers | Specialists | Location | Dispatch |
|---|---|---|---|---|
| ZCode | 32 | 331 | `~/.zcode/agents/` | `Agent(subagent_type="后端架构师")` |
| Claude Code | 32 | 331 | plugin `agents/` | `Agent(subagent_type="zcode-expert-system:后端架构师")` |
| Qoder Desktop | 32 | 331 | `~/.qoder/agents/` | `Agent(subagent_type="后端架构师")` |

> Note: managers are addressed by their **slug** (`manager-<category>`), because
> the installers write `name: "<slug>"` into the deployed agent frontmatter.
> Specialists are addressed by their **Chinese display name**. Mixing the two up
> makes the `Agent` call fail to resolve. Claude Code additionally uses the
> plugin-qualified form `zcode-expert-system:<name>`.

> `subagent_type` takes the **display name** (the `name:` field in the agent markdown).
> If a name is missing from the session's agent list, fall back to reading that expert's
> prompt file and adopting its persona directly.

⚠️ **Restart the selected host after changing agent files** — the agent list is a snapshot
taken at session start; additions or edits made mid-session are not picked up.

## 📁 Project layout

```
zcode-expert-system/
├── .zcode-plugin/plugin.json           # Plugin manifest
├── .claude-plugin/plugin.json          # Claude Code manifest
├── SKILL.md                            # Skill entry (all hosts)
├── README.md / README_CN.md            # English / Chinese docs
├── zcode_expert_system.py              # Domain axis (32 categories → 331 experts)
├── zcode_dev_workflow.py               # Scale axis (triage → stages → dispatch plan)
├── skill_entry.py                      # Skill invocation wrapper
├── package.json                        # npm package config
├── src/
│   └── auth/                           # jwt-auth-system (openspec, in progress; not shipped — UNPACKED_COMPONENTS)
├── scripts/
│   ├── install.js                      # Unified deploy / uninstall (ZCode + Claude + Qoder target)
│   ├── install-claude-code.js          # Claude Code deploy (preflight + backup + rollback)
│   ├── cc-uninstall.js                 # Claude Code uninstall
│   ├── install-qoder.js                # Qoder user-level deploy / status / uninstall
│   ├── qoder-agent-records.js          # Qoder agent record archive/restore (main.sqlite)
│   ├── workflow_check.py               # Mechanical gate checker (+ --self-check)
│   ├── openspec_engine.py              # OpenSpec change/spec engine
│   ├── llm_client.py                   # LLM call helper
│   └── embedding_client.py             # Embedding client
├── config/
│   ├── experts.json                    # 331 expert records
│   ├── categories.json                 # 32 category definitions
│   └── workflow.json                   # Single source of truth: stages/gates/states/trim
├── commands/
│   └── wf/*.md                         # 12 slash commands (/wf:triage, /wf:check, …)
├── references/
│   ├── stage-S0..S8*.md                # 9 stage specs
│   ├── roles/*.md                      # 4 role contracts (orchestrator/implementer/reviewer/investigator)
│   └── workflow-tree.md                # Workflow tree & recovery
├── templates/
│   ├── plan-sections.md                # Plan doc template (12 required sections)
│   ├── progress.md                     # SDD ledger template (7-state)
│   └── *.md                            # task-report / review-report / bug-report / minimal-contract
├── docs/
│   └── workflow-fusion-design.md       # Design baseline (why this architecture)
├── context/
│   └── context-manager.py              # Context manager (data in ~/.zcode/expert-system/context/)
├── tests/                              # Regression tests (pytest, 861 passed / 1 skipped)
├── hooks/
│   ├── hooks.json                      # Hook config (ZCode: UserPromptSubmit + PreToolUse guard)
│   ├── claude-hooks.json               # Hook config (Claude Code: UserPromptSubmit + PreToolUse guard)
│   ├── qoder-hooks.json                # Hook config (Qoder: PreToolUse guard, exit-2 fail-closed)
│   ├── prepend-global-rules-reminder.mjs  # Injects trigger rules before each prompt
│   └── guard-dispatch.mjs              # PreToolUse dispatch guard (shadow/enforce/off)
└── agents/
    ├── manager-*.md                    # 32 domain manager definitions
    └── expert-*.md                     # 331 expert persona prompts
```

## 🛠️ Development

### Local development

```bash
git clone https://github.com/wutian122/zcode-expert-system.git
cd zcode-expert-system

# Run routing only (no dispatch)
python zcode_expert_system.py "Design a high-concurrency backend API"

# Check classification
python -c "from zcode_expert_system import zcode_expert_system; print(zcode_expert_system('run a penetration test')['category'])"
```

### Contributing

1. Fork this repository
2. Create a feature branch: `git checkout -b feat/your-feature`
3. Commit your changes: `git commit -m 'feat: add your feature'`
4. Push the branch: `git push origin feat/your-feature`
5. Open a Pull Request

Before opening the PR, make sure the full regression suite is green:

```bash
python -m pytest tests/ -q   # must end with "passed", 0 failed
```

Expected baseline: **861 passed, 1 skipped** — 817 (v3.2.6 runtime baseline:
Claude registration + S1/P3 + routing batches 1-4 + dispatch gate + 9 deployment
integrity guards + 7 install/uninstall safety guards), plus 44 tests for the
dispatch-enforcement rounds: W1 (dispatch-artifact coverage, analyst/investigator
expert check `S5.DISPATCH_SUBAGENT_TYPE`, `--emit-evidence`, M7/M9), W2
(`PreToolUse` guard `hooks/guard-dispatch.mjs`, incl. fail-closed hardening for
mode parsing, Workflow resume, and general-purpose degradation anchors; Qoder
install/uninstall), and qoder-cn (`.qoder-cn`) deployment adaptation.

> The 861 count is from the full development tree. The GitHub runtime release
> intentionally ships the runtime file set only and does not add or update
> `tests/` or `docs/`; a clone that excludes the development tests will not
> reproduce this exact count. The runtime release is still verified locally with
> the full suite before publishing.

> Note on `src/auth/`: the JWT auth module (`jwt-auth-system` OpenSpec change) is under
> construction and covered by `tests/test_auth_login.py`. Its implementation choices are
> deliberate: password hashing is **PBKDF2-HMAC-SHA256, 100 000 iterations**, 16-byte
> random salt, stored base64(`salt||dk`) (bcrypt is a documented fallback, not a
> dependency); refresh tokens are **`secrets.token_urlsafe(32)`** (256-bit entropy) and
> only their **sha256 hash** is persisted; `expires_at` is stored and parsed as an
> **ISO 8601 string** via `datetime.fromisoformat`; JWT verification parses the header
> and whitelists **`alg=HS256` and `typ=JWT`** before checking the signature.

## 📄 License

Released under the [MIT License](LICENSE).

## 🔗 引用来源与开源依赖

本项目在以下开源项目与能力体系的基础上进行了 ZCode / Claude Code / Qoder 平台适配与工程化改造：

| 来源 | 用途 | 项目地址 |
|---|---|---|
| **dsh-agency-agents** | 331 位专家完整人格提示词（专家库来源） | https://github.com/MichengAI/dsh-agency-agents |
| **Superpowers** | 工程能力体系（brainstorming、writing-plans、sdd、tdd、verification、code-review、finishing 等能力） | https://github.com/obra/superpowers |
| **OpenSpec** | 规格驱动开发体系（change 提案、规格同步、归档工作流） | https://github.com/Fission-AI/OpenSpec |

本项目在此基础上增加了三平台适配与工程化改造：三层路由架构（分类 → 总经理 → 专家）、两轴正交路由（规模轴 + 域轴）、九阶段受控工作流、机械门禁核对、七态状态机、证据分级与冲突裁决。

## 🙏 Acknowledgements

Expert persona prompts come from the [dsh-agency-agents](https://github.com/MichengAI/dsh-agency-agents)
open-source project. This plugin adds ZCode / Claude Code / Qoder adaptation and engineering
work: three-layer routing, domain manager task decomposition, and dynamic expert dispatch.

## 📞 Contact

Questions or suggestions? Open a GitHub Issue.

---

**ZCode Expert System v3.3.0** — smarter collaboration between AI experts 🚀
