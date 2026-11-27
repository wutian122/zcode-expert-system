#!/usr/bin/env node
/**
 * PreToolUse 派发守卫（W2 · audit §4.2）
 *
 * 职责单一：判断本次 Agent/Task/Workflow 工具调用是否构成「非注册专家派发」。
 * 方向①（老板拍板）：白名单为主门；dispatch.json 读盘仅作审计增强（basis/
 * artifact_path），**不改变 ALLOW/DENY 判定**，避免「读最新锚点」的绑定竞态。
 *
 * 三态由环境变量 ZES_GUARD_MODE 控制：shadow（默认，只记账不拦）/ enforce /
 * off。默认 shadow —— 先观察再按宿主灰度。
 *
 * 失败契约（audit §4.6）：拦截型 hook 必须 fail-closed。对派发工具，白名单
 * 读不出、stdin 不可解析、内部异常都判 DENY（shadow 下只记 would_deny）。
 * 对非派发工具立即 exit 0，零读盘零解析。
 *
 * 绝不读 tool_input.prompt（audit:436）：该字段含用户原始输入与凭据风险。
 *
 * Manual smoke:
 *   printf '%s' '{"hook_event_name":"PreToolUse","tool_name":"Task",
 *     "tool_input":{"subagent_type":"幽灵专家"},"cwd":"."}' \
 *     | ZES_GUARD_MODE=enforce node guard-dispatch.mjs; echo "rc=$?"
 */

import { readdirSync, readFileSync, statSync, existsSync, appendFileSync, mkdirSync } from 'node:fs';
import { join, dirname, resolve } from 'node:path';
import { homedir } from 'node:os';
import { fileURLToPath } from 'node:url';

const HOOK_DIR = dirname(fileURLToPath(import.meta.url));
const GUARD_VERSION = '3.2.7';
const PREFIX = 'zcode-expert-system:';
const DISPATCH_TOOLS = new Set(['Agent', 'Task', 'Workflow']);
const GENERAL_PURPOSE = new Set(['general-purpose', 'general_purpose']);
const ORCHESTRATOR = new Set(['orchestrator', '主控', 'main', 'self', 'controller']);
const SCALE_LABEL = {
  '只读': 'readonly', '轻量': 'light', '中任务': 'medium',
  '大任务': 'large', 'bug': 'bug',
};
// 账本缺失时 general-purpose 的放行规模（audit:414 允许 readonly/light 降级）
const DEGRADE_OK_SCALES = new Set(['readonly', 'light']);

function qoderHome() {
  if (process.env.QODER_HOME) return process.env.QODER_HOME;
  // Qoder 国内版常驻 ~/.qoder-cn；宿主未注入 QODER_HOME 时按安装同款份额兜底
  const cn = join(homedir(), '.qoder-cn');
  return existsSync(cn) ? cn : null;
}

function hostName() {
  if (qoderHome()) return 'qoder';
  if (process.env.CLAUDE_PLUGIN_ROOT) return 'claude-code';
  return 'zcode';
}

function mode() {
  // 严格白名单：只接受 shadow/enforce/off。未设置 → shadow（灰度默认）；
  // 设置了但拼错（1/true/"enforce " 等）→ 按 enforce 处理（fail-closed），
  // 绝不静默降级成「只记不拦」——否则一次配置笔误就等于关掉拦截。
  const raw = process.env.ZES_GUARD_MODE;
  if (raw == null || raw === '') return 'shadow';
  const m = String(raw).trim().toLowerCase();
  if (m === 'shadow' || m === 'enforce' || m === 'off') return m;
  return 'enforce';
}

function configDirs() {
  // 源码仓库 <root>/config；插件缓存 <root>/skills/zcode-expert-system/config
  return [
    join(HOOK_DIR, '..', 'config'),
    join(HOOK_DIR, '..', 'skills', 'zcode-expert-system', 'config'),
  ];
}

function readJson(name) {
  for (const dir of configDirs()) {
    try {
      return JSON.parse(readFileSync(join(dir, name), 'utf8'));
    } catch {
      // 换下一个候选
    }
  }
  return null;
}

function loadWhitelist() {
  const experts = readJson('experts.json');
  const categories = readJson('categories.json');
  if (!experts || !categories) return { ok: false, names: new Set() };
  const names = new Set();
  const list = Array.isArray(experts)
    ? experts : (experts.experts || []);
  for (const e of list) {
    if (e && typeof e.name === 'string' && e.name.trim()) names.add(e.name.trim());
  }
  for (const v of Object.values(categories)) {
    const mgr = v && typeof v === 'object' ? v.manager : '';
    if (typeof mgr === 'string' && mgr.trim()) names.add(mgr.trim());
  }
  return { ok: true, names };
}

function normalizeAgent(value) {
  let s = String(value == null ? '' : value).trim();
  if (s.startsWith(PREFIX)) s = s.slice(PREFIX.length);
  return s;
}

// --- 账本 Scale 读取（仅 general-purpose 放行需要，fail-closed） -------------

function latestLedger(cwd) {
  let dir = cwd || process.cwd();
  for (let depth = 0; depth < 8; depth += 1) {
    const sdd = join(dir, '.superpowers', 'sdd');
    const archive = join(dir, 'openspec', 'changes', 'archive');
    let entries;
    try {
      entries = readdirSync(sdd);
    } catch {
      entries = null;
    }
    if (entries) {
      let best = null;
      let bestMtime = 0;
      for (const name of entries) {
        if (existsSync(join(archive, name))) continue;
        const ledger = join(sdd, name, 'progress.md');
        try {
          const st = statSync(ledger);
          if (st.isFile() && st.mtimeMs > bestMtime) {
            bestMtime = st.mtimeMs;
            best = ledger;
          }
        } catch {
          // 无 progress.md 的目录跳过
        }
      }
      if (best) return best;
    }
    const parent = join(dir, '..');
    if (parent === dir) break;
    dir = parent;
  }
  return null;
}

function readScale(cwd) {
  const ledger = latestLedger(cwd);
  if (!ledger) return null;
  let head;
  try {
    head = readFileSync(ledger, 'utf8').split(/\r?\n/).slice(0, 60).join('\n');
  } catch {
    return null;
  }
  const m = head.match(/^#+\s*Scale\s*\n+\s*(\S+)/m);
  if (!m) return null;
  const raw = m[1].trim().replace(/^[<（(]+|[>）)]+$/g, '');
  const low = raw.toLowerCase();
  if (SCALE_LABEL[raw]) return SCALE_LABEL[raw];
  if (['readonly', 'light', 'medium', 'large', 'bug'].includes(low)) return low;
  return null;
}

/**
 * general-purpose 降级放行的机器锚点：工作区内存在由 CLI 写出的
 * dispatch.json（含 plan_id/dispatch_id 与 scale 字段）。仅凭手写
 * progress.md 的 `## Scale readonly` 不足以放行——账本可被主控自证，
 * 锚点由 triage/plan 脚本产出，是更强的降级证据。
 * 返回匹配的锚点 scale（readonly/light 等）或 null。
 */
function degradedAnchorScale(cwd) {
  let dir = resolve(cwd || process.cwd());
  for (let depth = 0; depth < 8; depth += 1) {
    const sdd = join(dir, '.superpowers', 'sdd');
    let entries;
    try {
      entries = readdirSync(sdd);
    } catch {
      entries = null;
    }
    if (entries) {
      let found = null;
      for (const name of entries) {
        if (!name.startsWith('dispatch-')) continue;
        const p = join(sdd, name, 'dispatch.json');
        try {
          const data = JSON.parse(readFileSync(p, 'utf8'));
          if (data && data.plan_id && data.dispatch_id && data.scale) {
            if (DEGRADE_OK_SCALES.has(String(data.scale))) return String(data.scale);
            found = found || String(data.scale);
          }
        } catch {
          // 跳过不可解析/不完整锚点
        }
      }
      if (found) return found;
    }
    const parent = join(dir, '..');
    if (parent === dir) break;
    dir = parent;
  }
  return null;
}

// --- dispatch.json 读盘（仅审计增强，不参与判定） ---------------------------

function findArtifact(cwd, agentName) {
  if (!agentName) return null;
  let dir = cwd || process.cwd();
  for (let depth = 0; depth < 8; depth += 1) {
    const sdd = join(dir, '.superpowers', 'sdd');
    let entries;
    try {
      entries = readdirSync(sdd);
    } catch {
      entries = null;
    }
    if (entries) {
      let best = null;
      let bestMtime = 0;
      for (const name of entries) {
        if (!name.startsWith('dispatch-')) continue;
        const p = join(sdd, name, 'dispatch.json');
        try {
          const st = statSync(p);
          if (st.isFile() && st.mtimeMs > bestMtime) {
            bestMtime = st.mtimeMs;
            best = p;
          }
        } catch {
          // 跳过
        }
      }
      if (best) {
        try {
          const data = JSON.parse(readFileSync(best, 'utf8'));
          if (normalizeAgent(data.subagent_type) === agentName) return best;
        } catch {
          // 读不出按无锚点
        }
      }
    }
    const parent = join(dir, '..');
    if (parent === dir) break;
    dir = parent;
  }
  return null;
}

// --- 判定 -------------------------------------------------------------------

function suggest(name, names) {
  // 轻量近似：共享 2 字 bigram 的候选，最多 3 个。不从 prompt 取信息。
  if (!name || name.length < 2) return [];
  const grams = new Set();
  for (let i = 0; i < name.length - 1; i += 1) grams.add(name.slice(i, i + 2));
  const hits = [];
  for (const n of names) {
    for (const g of grams) {
      if (n.includes(g)) { hits.push(n); break; }
    }
    if (hits.length >= 3) break;
  }
  return hits;
}

function denyReason(rawAgent, names) {
  const near = suggest(rawAgent, names);
  const hint = near.length
    ? `近似专家：${near.join(' / ')}`
    : '见 config/experts.json 的 name 字段';
  return `subagent_type「${rawAgent}」不在专家/经理白名单内（${hint}）。`
    + '请先跑 triage 两轴路由，用注册专家名派发（general-purpose 仅 light/readonly 降级可用）。';
}

/** 返回 {decision:'allow'|'deny', basis, reasonCode, reason, scale, artifact} */
function decide(tool, input, whitelist, cwd) {
  if (tool === 'Workflow') return decideWorkflow(input, whitelist, cwd);

  const raw = input && input.subagent_type;
  const agent = normalizeAgent(raw);
  if (!agent) {
    return { decision: 'deny', basis: 'fail_closed', reasonCode: 'missing_subagent_type',
      reason: '缺省 subagent_type 等于「默认子代理」——必须先 triage 路由并显式指定注册专家名。' };
  }
  if (ORCHESTRATOR.has(agent.toLowerCase())) {
    return { decision: 'deny', basis: 'fail_closed', reasonCode: 'orchestrator_self_dispatch',
      reason: `「${raw}」是主控自称，不是可派发的专家。` };
  }
  if (GENERAL_PURPOSE.has(agent.toLowerCase())) {
    // 降级放行必须同时满足：账本 Scale ∈ readonly/light **且** 存在 CLI 写出的
    // 机器锚点（dispatch.json）。只凭手写账本不足以自证降级（防「写一份
    // ## Scale readonly → 派 general-purpose」的完整伪造链路）。
    const scale = readScale(cwd);
    const anchor = degradedAnchorScale(cwd);
    if (scale && anchor && DEGRADE_OK_SCALES.has(scale) && DEGRADE_OK_SCALES.has(anchor)) {
      return { decision: 'allow', basis: 'ledger_scale', reasonCode: 'general_purpose_degrade',
        reason: `general-purpose 在 scale=${scale}（锚点 ${anchor}）下允许受控降级。`, scale };
    }
    const why = !scale ? '读不到账本 Scale'
      : !anchor ? '无 CLI 机器锚点（dispatch.json），手写账本不足以自证降级'
        : `scale=${scale}/锚点=${anchor} 不在 light/readonly`;
    return { decision: 'deny', basis: 'ledger_scale',
      reasonCode: scale ? 'general_purpose_not_degraded' : 'no_ledger_scale',
      reason: `general-purpose 仅 light/readonly 且需派发锚点方可降级：${why}。`,
      scale };
  }
  if (whitelist.names.has(agent)) {
    const artifact = findArtifact(cwd, agent);
    return { decision: 'allow', basis: artifact ? 'artifact' : 'whitelist',
      reasonCode: artifact ? 'whitelist_artifact' : 'whitelist', artifact };
  }
  return { decision: 'deny', basis: 'whitelist', reasonCode: 'unregistered_subagent',
    reason: denyReason(raw, whitelist.names) };
}

function decideWorkflow(input, whitelist, cwd) {
  if (!input || typeof input !== 'object') {
    return { decision: 'deny', basis: 'workflow', reasonCode: 'empty_input',
      reason: 'Workflow 调用缺 tool_input，无法判定。' };
  }
  if (input.scriptPath || input.name) {
    return { decision: 'deny', basis: 'workflow', reasonCode: 'workflow_script_path_or_name',
      reason: 'Workflow 使用 scriptPath/name——无法读取脚本正文做静态校验，一律拒绝。'
        + '请改用内联 script 并显式 agentType。' };
  }
  const script = input.script;
  if (typeof script === 'string' && script.length) {
    const scale = readScale(cwd);
    const anchor = degradedAnchorScale(cwd);
    const calls = script.split(/\bagent\s*\(/).slice(1);
    if (!calls.length) {
      return { decision: 'deny', basis: 'workflow', reasonCode: 'workflow_no_agent_call',
        reason: 'Workflow script 未检测到 agent(...) 派发，无法确认专家合规。' };
    }
    for (const seg of calls) {
      const m = seg.match(/agentType\s*:\s*(['"])([^'"]+)\1/);
      if (!m) {
        return { decision: 'deny', basis: 'workflow', reasonCode: 'workflow_nonliteral_agent_type',
          reason: 'Workflow script 中 agent(...) 缺字面量 agentType（变量插值/拼接无法静态求值）——拒绝。' };
      }
      const agent = normalizeAgent(m[2]);
      if (GENERAL_PURPOSE.has(agent.toLowerCase())) {
        if (!(scale && anchor && DEGRADE_OK_SCALES.has(scale)
              && DEGRADE_OK_SCALES.has(anchor))) {
          return { decision: 'deny', basis: 'workflow', reasonCode: 'general_purpose_not_degraded',
            reason: 'Workflow script 内 general-purpose 仅 light/readonly 且有机器锚点允许。', scale };
        }
      } else if (!whitelist.names.has(agent)) {
        return { decision: 'deny', basis: 'workflow', reasonCode: 'unregistered_subagent',
          reason: denyReason(m[2], whitelist.names) };
      }
    }
    return { decision: 'allow', basis: 'workflow', reasonCode: 'workflow_literal_agent_type' };
  }
  if (input.resumeFromRunId) {
    // 续跑沿用「首次已校验脚本」的前提，守卫无法验证：dispatch.json 不记录
    // 宿主 runId，无法回读原 run 的 agentType 集合。无法验证即不假装安全
    // （audit §4.6 fail-closed）——拒绝，请改用内联 script 重新校验。
    return { decision: 'deny', basis: 'workflow', reasonCode: 'workflow_resume_unverifiable',
      reason: 'Workflow 续跑（resumeFromRunId）无法回读原 run 的 agentType 集合做校验——'
        + '按 fail-closed 拒绝。请改用内联 script 并显式 agentType 重跑。' };
  }
  return { decision: 'deny', basis: 'workflow', reasonCode: 'workflow_unknown',
    reason: 'Workflow 调用既无内联 script 也非续跑，无法判定派发合规。' };
}

// --- 输出与审计 -------------------------------------------------------------

function auditDir() {
  if (process.env.ZES_GUARD_LOG_DIR) return process.env.ZES_GUARD_LOG_DIR;
  const qh = qoderHome();
  if (qh) return join(qh, 'expert-system', 'guard');
  if (process.env.CLAUDE_PLUGIN_ROOT) return join(homedir(), '.claude', 'expert-system', 'guard');
  return join(homedir(), '.zcode', 'expert-system', 'guard');
}

function writeAudit(record) {
  try {
    const dir = auditDir();
    mkdirSync(dir, { recursive: true });
    appendFileSync(join(dir, 'guard-audit.jsonl'), JSON.stringify(record) + '\n');
  } catch {
    // 审计失败不影响判定（shadow/enforce 均继续）
  }
}

function emitDeny(reason) {
  try {
    process.stdout.write(JSON.stringify({
      hookSpecificOutput: {
        hookEventName: 'PreToolUse',
        permissionDecision: 'deny',
        permissionDecisionReason: reason,
      },
    }));
  } catch {
    // stdout 关闭：仍以 exit 2 兜底
  }
  process.exitCode = 2;
}

function readStdin() {
  return new Promise((resolve) => {
    let raw = '';
    process.stdin.setEncoding('utf8');
    process.stdin.on('data', (c) => { raw += c; });
    process.stdin.on('end', () => resolve(raw));
    process.stdin.on('error', () => resolve(raw));
  });
}

async function main() {
  const started = Date.now();
  const text = await readStdin();
  let input;
  try {
    input = text.trim() ? JSON.parse(text) : {};
  } catch (err) {
    // stdin 不可解析：matcher 已把本 hook 限定在 Agent/Task/Workflow 三工具，
    // 无法判定时不假装安全（audit §524）。enforce 下 fail-closed；shadow/off 放行。
    const m = mode();
    if (m === 'enforce') {
      writeAudit({ ts: new Date().toISOString(), host: hostName(),
        guard_version: GUARD_VERSION, mode: m, tool_name: 'unknown',
        subagent_type_raw: '', decision: 'deny', basis: 'fail_closed',
        artifact_path: null, scale: null, reason_code: 'unparsable_stdin',
        latency_ms: Date.now() - started });
      emitDeny('守卫无法解析 PreToolUse 输入，按 fail-closed 拒绝派发。');
    }
    return;
  }
  const tool = String(input.tool_name || '');
  if (!DISPATCH_TOOLS.has(tool)) return;      // 零读盘零解析

  const m = mode();
  if (m === 'off') return;

  const cwd = resolve(typeof input.cwd === 'string' && input.cwd
    ? input.cwd : process.cwd());
  let whitelist;
  try {
    whitelist = loadWhitelist();
  } catch {
    whitelist = { ok: false, names: new Set() };
  }

  let result;
  if (!whitelist.ok) {
    result = { decision: 'deny', basis: 'fail_closed', reasonCode: 'whitelist_unreadable',
      reason: '读不到 config/experts.json 或 categories.json，无法校验专家白名单——按 fail-closed 拒绝。' };
  } else {
    try {
      result = decide(tool, input.tool_input || {}, whitelist, cwd);
    } catch (err) {
      result = { decision: 'deny', basis: 'fail_closed', reasonCode: 'guard_exception',
        reason: `守卫内部异常（${err && err.message}）——按 fail-closed 拒绝。` };
    }
  }

  const rawAgent = (input.tool_input && (input.tool_input.subagent_type
    || input.tool_input.agentType)) || '';
  const effective = (m === 'shadow' && result.decision === 'deny')
    ? 'shadow_would_deny' : result.decision;
  writeAudit({
    ts: new Date().toISOString(),
    host: hostName(),
    guard_version: GUARD_VERSION,
    mode: m,
    tool_name: tool,
    subagent_type_raw: typeof rawAgent === 'string' ? rawAgent : '',
    decision: effective,
    basis: result.basis,
    artifact_path: result.artifact || null,
    scale: result.scale || null,
    reason_code: result.reasonCode,
    latency_ms: Date.now() - started,
  });

  if (result.decision === 'deny' && m === 'enforce') {
    emitDeny(result.reason);
  }
}

main().catch(() => {
  // 未预料异常：对派发工具 fail-closed（exit 2），但只在 enforce 下真正拒绝。
  // 由于此时无法得知 mode，保守按 enforce 的 rc 契约处理由宿主 decide；
  // 为避免 shadow 误拦，这里仅置 exit 2 当且仅当 mode==enforce。
  try {
    if (mode() === 'enforce') {
      emitDeny('守卫未预期异常，按 fail-closed 拒绝派发。');
    }
  } catch {
    // 忽略
  }
});
