#!/usr/bin/env node
/**
 * PreToolUse 派发守卫（W2 · audit §4.2）
 *
 * 职责单一：判断本次 Agent/Task/Workflow 工具调用是否构成「非注册专家派发」。
 * 方向①（老板拍板）：白名单为主门；dispatch.json 读盘仅作审计增强（basis/
 * artifact_path），**不改变 ALLOW/DENY 判定**，避免「读最新锚点」的绑定竞态。
 *
 * 三态由 ZES_GUARD_MODE 控制：shadow（默认，只记账不拦）/ enforce / off。
 * 有效模式 = strictest(env, 安装器写入的 `~/.zcode/expert-system/guard/mode.default`)
 * ——process 型钩子 schema 无 env 字段，`hooks.json` 注入不了 ZES_GUARD_MODE，
 * 所以「装完默认什么模式」只能落用户级文件；**只允许收紧**（off<shadow<enforce），
 * `ZES_GUARD_MODE=off` 不能把安装器写的 enforce 降下来。每行审计记
 * `mode` + `mode_source`（host_env/installer_default/builtin_shadow）。
 * 插件目录内**不新增** guard-config.json：受控方可写处不得看起来像信任根。
 *
 * `--doctor` 只读诊断（M5 · §7.3）：**首行** MOUNTED，另给一行 MOUNTED[zcode]（只读
 * ZCode 自己的证据），HOST/HOST_SOURCE/TARGET_HOST、
 * PLUGIN_ROOT / HOOK_FILE / MODE / MODE_SOURCE / MODE_DEFAULT_PATH（安装器写入的
 * `mode.default`）、AUDIT_DIR / KEY / PROBE（以 `guard-probe.jsonl` 的
 * `guard_version` 为准，声明 ≠ 实证）+ PROBE_SUPPORTED；`--host=` 可显式指定
 * 宿主（argv 白名单，不吃 payload）。不读 stdin、不写审计、rc 恒 0。
 * `--probe` 由 SessionStart 拉起，写 `guard-probe.jsonl`（§7.5），任何异常都
 * 不得阻断会话。
 *
 * 失败契约（audit §4.6）：拦截型 hook 必须 fail-closed。对派发工具，白名单
 * 读不出、stdin 形状不全、内部异常都判 DENY（shadow 下只记 would_deny）。
 * 对非派发工具（形状健全但 tool_name 不在三工具内）立即 exit 0，零读盘零审计。
 * tool_name 先 `trim()` 再精确比较（收口轮 8 · P1-2）：带首尾空白的 " Agent" 同样
 * 进入派发判定，不能再零审计放行；大小写仍敏感。
 *
 * stdin 形状判定（C3 · plan v2 §3）：空包/纯空白、不可解析、非对象
 * （null/数组/标量）、缺 tool_name 四种形状**不再归一成 {}**，enforce 一律
 * deny(unparsable_stdin)，shadow 记 shadow_would_deny，off 直接 return。
 * 审计只记 input_shape 与 stdin_len，**绝不记 stdin 正文**。
 *
 * 审计可用性（P1-2 · plan v2 §5 + 收口轮 7）：主审计写 1 次、失败重试 1 次（共
 * 2 次尝试）→ 失败则失败计数 +1 并写失败状态（主目录，退
 * os.tmpdir()/zes-guard-sidecar/）→ **只写一行**审计：主审计成功写主审计，失败
 * 写侧车 audit-sidecar-<YYYYMMDD>.jsonl（同目录，退 tmp 侧车目录）→ stderr 至多
 * 1 行。enforce 下「连续失败 ≥3（N=3）」**或**「失败状态无法持久化」（两侧落点
 * 皆不可写，计数永不增长）→ deny(audit_unavailable)，不提供任何软放行开关；
 * shadow 只告警放行。
 *
 * 绝不读 tool_input.prompt（audit:436）：该字段含用户原始输入与凭据风险。
 *
 * general-purpose 降级放行的**闸门**（M3 · plan v2 §4.4 + 收口轮 9，两处共用
 * degradeGate，禁止各写一套）：① 账本 progress.md 首 60 行有
 * `<!-- plan_id: <12hex> -->`；② 锚点 HMAC-SHA256 验签通过（canonical v2）；
 * ③ `anchor.plan_id === ledger.plan_id`；④ `anchor.project_hash ===
 * sha256(归一后的 findProjectRoot(cwd))`；⑤ 锚点与账本落在同一
 * `.superpowers/sdd` 根——**⑤ 由同根枚举结构性保证恒真，不构成独立防护**，
 * 保留它只是断言「搜索链与判定用的是同一个根」。C5（跨计划/跨项目拼接）的
 * 真实闭合是 `project_hash + plan_id + 同根枚举` 三件套。
 * 另加 TTL（`issued_at` 距今 ≤24h，未来 >5min 视为无效）。签名失败、
 * 无 `signature`/`sig_version` 或 `sig_version` 非 v2 的存量锚点（D2 一刀切）
 * 一律按「无锚点」处理，判定绝不放松。签名**提高伪造门槛，不是信任边界**——
 * 同一 OS 账户可读密钥（`ZES_GUARD_KEY_FILE` → `~/.zcode/expert-system/guard/guard.key`），
 * 真实边界仍是白名单主门。
 *
 * 三条搜索链（账本 / 降级锚点 / 审计增强）统一 `findProjectRoot(cwd)`：
 * 遇 `.git` 停；遇 `.superpowers` 停；到盘符根无边界则按 cwd（空）处理。
 * 只在根下枚举 `.superpowers/sdd/*`，禁止再向上越根（M3 · plan v2 §4.6，
 * 替代原 `depth<8`；C6 现场即 `%TEMP%` 残留锚点被子目录借用）。注意边界语义：
 * **锚点对其项目根的后代可见**（同根不同 cwd 属同一项目）；`%TEMP%` 这类共享
 * 目录一旦被当作项目根（其下残留 `.superpowers`），后代就能借用，属设计内
 * 行为——须避免在共享位置生成锚点。
 *
 * 计数的读/写落点（收口轮 8 · P1-1）：guard-audit-failures.json 可能同时存在于审计
 * 目录与 tmp 侧车目录。读对**所有落点取 max(consecutive)**，写成功后清理另一落点的
 * 陈旧文件 —— 否则陈旧只读落点会让断路器永久失效（永远算 0+1 < 3，fail-open）或
 * 反向永久误触（修好也一直读到 ≥3）。
 *
 * Manual smoke:
 *   printf '%s' '{"hook_event_name":"PreToolUse","tool_name":"Task",
 *     "tool_input":{"subagent_type":"幽灵专家"},"cwd":"."}' \
 *     | ZES_GUARD_MODE=enforce node guard-dispatch.mjs; echo "rc=$?"
 *   node guard-dispatch.mjs --doctor        # 只读诊断（**首行** MOUNTED=…）
 *   node guard-dispatch.mjs --doctor --host=zcode   # 显式指定宿主
 */

import { readdirSync, readFileSync, writeFileSync, statSync, existsSync,
  appendFileSync, mkdirSync, unlinkSync, accessSync, constants as fsConstants,
  openSync, readSync, closeSync }
  from 'node:fs';
import { join, dirname, resolve } from 'node:path';
import { homedir, tmpdir } from 'node:os';
import { createHash, createHmac, timingSafeEqual } from 'node:crypto';
import { fileURLToPath } from 'node:url';
import { StringDecoder } from 'node:string_decoder';
import { createRequire } from 'node:module';

const require = createRequire(import.meta.url);

const HOOK_DIR = dirname(fileURLToPath(import.meta.url));
const GUARD_VERSION = '3.6.0';
const AUDIT_FILE = 'guard-audit.jsonl';
// 审计可用性（plan v2 §5.2）：连续失败 N=3 才断路器 —— N=2 易被单次瞬时
// 错误（杀软锁文件/并发 rm）误 deny；N=5 又允许一次批量派发丢掉不可追责记录。
const BREAKER_THRESHOLD = 3;
const FAIL_STATE_FILE = 'guard-audit-failures.json';
const SIDECAR_DIR = 'zes-guard-sidecar';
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

/** 宿主 id（与安装器 `--targets` 同词表）。v3.4.0 起仅适配 ZCode。 */
const HOST_IDS = ['zcode', 'claude-code'];
/** 宿主用户级目录（仅 ZCode）。 */
const HOST_HOME_DIRS = ['.zcode'];
/** 宿主自有 env 信号：有其一即视为「显式声明了宿主」。
 *  P0-1（2026-12-01）：ZCode 会话会同时注入 `CLAUDE_PROJECT_DIR` / `CLAUDE_SESSION_ID` /
 *  `CLAUDE_CODE_SESSION_ID`（Claude Code 兼容约定），而 `ZCODE_PLUGIN_ROOT/ZCODE_HOME`
 *  未必设置。CLAUDE_* **不是**宿主信号：插件仅适配 ZCode，不得因这些变量把会话判成
 *  别的宿主（审计落错目录、默认 doctor 报 MOUNTED=false）。zcode 信号含 ZCode 实注入的
 *  SESSION_ID/RUNTIME_ENV/APP_VERSION。 */
const HOST_ENV_SIGNALS = [
  ['zcode', ['ZCODE_PLUGIN_ROOT', 'ZCODE_HOME', 'ZCODE_SESSION_ID',
             'ZCODE_RUNTIME_ENV', 'ZCODE_APP_VERSION']],
  // 2026-12-10（验收 X-宿主）：Claude Code 会话此前被判 unknown → 审计记
  // host=zcode/legacy，策略与审计误归属。AI_AGENT/CLAUDE_CODE_SESSION_ID 是
  // Claude Code 运行时特有；ZCode 注入的 CLAUDE_PROJECT_DIR 等兼容变量不在名单。
  // zcode 信号排前：两宿主变量同时出现时仍判 zcode（主宿主）。
  ['claude-code', ['AI_AGENT', 'CLAUDE_CODE_SESSION_ID']],
];
/** 无任何显式信号时的目录推断顺序（仅 zcode）。 */
const HOST_INFER_ORDER = ['zcode'];

/** 宿主用户级目录（仅 ZCode）。 */
function hostHomes() {
  return [join(homedir(), '.zcode')];
}

function dirExists(p) {
  try {
    return statSync(p).isDirectory();
  } catch {
    return false;
  }
}

/** 显式宿主信号：`ZES_GUARD_HOST` > 宿主自有 env；无信号返回 null。 */
function explicitHost() {
  const forced = String(process.env.ZES_GUARD_HOST || '').trim().toLowerCase();
  if (HOST_IDS.includes(forced)) return forced;
  for (const [host, vars] of HOST_ENV_SIGNALS) {
    if (vars.some((v) => process.env[v])) return host;
  }
  return null;
}

function hostEvidence() {
  for (const h of hostHomes()) {
    if (dirExists(join(h, 'expert-system', 'guard'))) return 2;
    if (dirExists(h)) return 1;
  }
  return 0;
}

/**
 * 宿主判定（终审轮 11 · P0-1「宿主判定串宿主」）。
 *
 * 只认显式信号（`ZES_GUARD_HOST` / 宿主自有 env），再退到**宿主目录证据**，
 * 都没有才 `unknown`（hostIdentity 回落审计标签 zcode）。目录证据只认
 * `~/.zcode`，且空目录只算 1、`expert-system/guard` 存在才算 2——旧实现
 * 「某宿主家目录存在即判该宿主」曾让安装器承诺的模式被静默忽略、doctor
 * 借别家配置谎报 `MOUNTED=true`。
 * 返回 `{host, source}`，source ∈ explicit | legacy。
 */
function detectHost() {
  const forced = explicitHost();
  if (forced) return { host: forced, source: 'explicit' };
  let best = 'unknown';
  let score = 0;
  for (const host of HOST_INFER_ORDER) {
    const s = hostEvidence();
    if (s > score) {
      best = host;
      score = s;
    }
  }
  return { host: best, source: 'legacy' };
}

/** 审计/诊断用宿主身份：判定为 unknown 时审计标签仍记 zcode（`host_source=legacy` 标明来源）。 */
function hostIdentity() {
  const detected = detectHost();
  if (detected.host !== 'unknown') return detected;
  return { host: 'zcode', source: 'legacy' };
}

const MODE_RANK = { off: 0, shadow: 1, enforce: 2 };

/** 用户级守卫目录（**不**随 ZES_GUARD_LOG_DIR 漂移）：模式默认值与密钥。 */
function guardDirOfHost() {
  return join(homedir(), '.zcode', 'expert-system', 'guard');
}

/**
 * 安装器写入的用户级默认模式（plan v2 §7.4）。
 *
 * `ZES_GUARD_MODE` 无法经 `hooks.json` 注入（process 型钩子 schema 无 env
 * 字段），所以「装完默认什么模式」必须落在用户级文件里。插件内**不新增**
 * `guard-config.json` —— 那等于给受控方造一个看起来是信任根的东西。
 *
 * 候选带 path，供审计 `mode_default_path` 回答「这条默认值是谁写的」。
 *
 * 内容非法（非 off/shadow/enforce）→ 按 enforce：与非法 env 同契约，
 * 一次笔误不得把拦截静默降级成「只记不拦」。
 */
function installerDefaultCandidates() {
  const out = [];
  for (const dir of HOST_HOME_DIRS) {
    const p = join(homedir(), dir, 'expert-system', 'guard', 'mode.default');
    let raw;
    try {
      raw = readFileSync(p, 'utf8');
    } catch {
      continue;
    }
    const m = String(raw || '').trim().toLowerCase();
    if (!m) continue;
    // P2-1：`MODE_RANK[m]` 会沿原型链命中 constructor/toString 等，须用 hasOwn。
    out.push({ mode: !Object.hasOwn(MODE_RANK, m) ? 'enforce' : m,
      source: 'installer_default', path: p });
  }
  return out;
}

/**
 * 有效模式 = strictest(host env, 安装器默认值)（plan v2 §7.4）：
 * 严格度 `off < shadow < enforce`，取最大 —— **只允许收紧，绝不放松**，
 * 因此 `ZES_GUARD_MODE=off` 也不能把任一宿主写入的 `enforce` 降下来。
 *
 * mode_source ∈ host_env | installer_default | builtin_shadow（每行审计都记，
 * 回答「这条拦截是谁批的」）；mode_default_path 记下**胜出**的默认值文件。
 * 两源同严格度时取 host_env（显式、就地生效）。
 */
function modeInfo() {
  const cands = [];
  const raw = process.env.ZES_GUARD_MODE;
  if (raw != null && raw !== '') {
    const m = String(raw).trim().toLowerCase();
    // 严格白名单：未设置 → shadow；拼错（1/true/"enforce " 之外）→ enforce。
    // P2-1：用 hasOwn 而非 `MODE_RANK[m]===undefined`，堵原型链穿透（constructor 等）。
    cands.push({ mode: !Object.hasOwn(MODE_RANK, m) ? 'enforce' : m, source: 'host_env' });
  }
  cands.push(...installerDefaultCandidates());
  if (!cands.length) {
    return { mode: 'shadow', source: 'builtin_shadow', defaultPath: null };
  }
  cands.sort((a, b) => MODE_RANK[b.mode] - MODE_RANK[a.mode]);   // 稳定排序：平手保 host_env
  const win = cands[0];
  return { mode: win.mode, source: win.source, defaultPath: win.path || null };
}

function mode() {
  return modeInfo().mode;
}

/** 审计行的溯源字段：宿主（explicit|legacy）+ 模式来源与胜出的默认值文件。 */
function provenanceFields() {
  const id = hostIdentity();
  const mi = modeInfo();
  return {
    host: id.host,
    host_source: id.source,
    mode_source: mi.source,
    mode_default_path: mi.defaultPath,
  };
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

/** categories.json → { slug: 中文名 }（T-3.3/T-3.6 动态取名，禁止硬编码）。 */
function catNameMap(categories) {
  const m = new Map();
  for (const [slug, v] of Object.entries(categories || {})) {
    if (v && typeof v === 'object' && typeof v.name === 'string') m.set(slug, v.name);
  }
  return m;
}

/** 同源 `scripts/installed-domains.js` 的 CommonJS 模块（若存在）。不可 require 时返回 null。 */
let _installedDomainsMod = null;
function installedDomainsModule() {
  if (_installedDomainsMod !== null && _installedDomainsMod !== undefined) {
    return _installedDomainsMod;
  }
  const candidates = [
    join(HOOK_DIR, '..', 'scripts', 'installed-domains.js'),
    join(HOOK_DIR, '..', 'skills', 'zcode-expert-system', 'scripts', 'installed-domains.js'),
  ];
  for (const p of candidates) {
    try {
      _installedDomainsMod = require(p);
      return _installedDomainsMod;
    } catch {
      // 换下一个候选路径
    }
  }
  _installedDomainsMod = null;
  return null;
}

/** 聚合三宿主已装领域（并集）。
 * 任一宿主注册表缺失（loadInstalledDomains===null）→ 全量兼容 → 返回 null（不减）。
 * P2-5：installed-domains.js 不可 require → 返回 false（fail-closed，区别于 null=宿主缺失）。
 * 返回 Set<slug> 表示已装领域；false 表示不可 require（调用方须 deny）。
 */
function loadAllInstalledDomains(cwd) {
  const mod = installedDomainsModule();
  if (!mod || typeof mod.loadAllInstalledDomains !== 'function') {
    try {
      process.stderr.write('[guard] sync_warning: installed-domains.js 不可 require，loadWhitelist fail-closed（deny）\n');
    } catch { /* ignore */ }
    return false;
  }
  try {
    return mod.loadAllInstalledDomains(cwd);
  } catch {
    // P2-5：require 成功但调用异常同样 fail-closed。
    return false;
  }
}

function loadWhitelist(cwd) {
  const experts = readJson('experts.json');
  const categories = readJson('categories.json');
  if (!experts || !categories) {
    return { ok: false, names: new Set(), reasonCode: 'whitelist_unreadable' };
  }
  const names = new Set();
  const domainOf = new Map();   // agent 名 → 领域 slug（T-3.6 反查）
  const list = Array.isArray(experts)
    ? experts : (experts.experts || []);
  // 2026-12-09（Claude Code 适配层）：同一注册表有两套派发标识——
  //   ZCode：专家中文 name（如「后端架构师」）；
  //   Claude Code：专家 ASCII id（如 expert-engineering-backend-architect，
  //                Workflow 的 agentType 用它以规避非 ASCII 命名限制）。
  // 两者都必须通过白名单主门；id 同样进 domainOf 供未装领域收窄。
  const addName = (value, slug) => {
    if (typeof value !== 'string' || !value.trim()) return;
    const key = value.trim();
    names.add(key);
    if (typeof slug === 'string' && slug) domainOf.set(key, slug);
  };
  for (const e of list) {
    if (!e || typeof e !== 'object') continue;
    addName(e.name, e.category);
    addName(e.id, e.category);
  }
  for (const [slug, v] of Object.entries(categories)) {
    const mgr = v && typeof v === 'object' ? v.manager : '';
    if (typeof mgr === 'string' && mgr.trim()) {
      names.add(mgr.trim());
      domainOf.set(mgr.trim(), slug);
    }
  }

  // T-3.6（§3.6.1）：全集减去「未装领域的 manager + expert_ids」。
  // loadAllInstalledDomains() 返回 null = 注册表缺失 → 全量兼容（不减）；
  // 返回 false = 不可 require → fail-closed（deny）。
  // 2026-12-10（验收 X2）：cwd 传入后优先读 Claude Code 项目级部署注册表
  // `<cwd>/.claude/agents/.zes-registry.json`（存在即以其为准）——与路由侧
  // zcode_expert_system._claude_installed_domains() 同源，消除双实现漂移。
  const installed = loadAllInstalledDomains(cwd);
  // P2-5 / P1（2026-12-08）：false = 不可 require（fail-closed）。
  //
  // 修前的破坏：这里 `return null`，而 main() 直接读 `whitelist.ok` —— 对 null
  // 取属性抛 TypeError，落到顶层 `.catch()`：enforce 下虽 deny，但**不写审计行**
  // 且 reason 退化成通用异常；shadow 下更糟——静默放行且零审计，违背
  // 「白名单读不出必 deny(whitelist_unreadable)」与「shadow 记 would_deny」两条契约。
  // 现在返回结构化对象并携带 reasonCode，与其它 fail-closed 分支同形。
  if (installed === false) {
    return { ok: false, names: new Set(),
      reasonCode: 'whitelist_installed_domains_unavailable' };
  }
  const uninstalled = new Set();   // 未装领域的 agent 名（供 decide 判 reasonCode）
  if (installed !== null) {
    for (const [agent, slug] of domainOf) {
      if (!installed.has(slug)) {
        uninstalled.add(agent);
        names.delete(agent);       // 收窄：未装领域 agent 移出白名单
      }
    }
  }
  return { ok: true, names, uninstalled, domainOf,
    catName: catNameMap(categories) };
}

function normalizeAgent(value) {
  let s = String(value == null ? '' : value).trim();
  if (s.startsWith(PREFIX)) s = s.slice(PREFIX.length);
  return s;
}

// --- 锚点签名验签（M3 · plan v2 §4.2/§4.3） --------------------------------

const SIG_VERSION = 'v2';
// P1-2（BP-18）：v3 在 canonical 尾部追加 degrade_scope。只有 v3 且
// degrade_scope=general-purpose 的锚点才能为 general-purpose 降级背书；
// v2 锚点仍可验签（专家派发不经 degradeGate），但不再可用于降级。
const SIG_VERSION_V3 = 'v3';
const DEGRADE_SCOPE_GP = 'general-purpose';
const KEY_FILE_NAME = 'guard.key';
// 密钥候选顺序：ZES_GUARD_KEY_FILE 之后只看 ZCode 用户目录（与 Python 侧 GUARD_KEY_HOSTS 同源）
const KEY_HOSTS = ['.zcode'];
const ANCHOR_MAX_AGE_MS = 24 * 60 * 60 * 1000;    // TTL 24h
const ANCHOR_FUTURE_SKEW_MS = 5 * 60 * 1000;      // 未来 >5min 视为无效

function keyCandidates() {
  const out = [];
  if (process.env.ZES_GUARD_KEY_FILE) out.push(process.env.ZES_GUARD_KEY_FILE);
  for (const host of KEY_HOSTS) {
    out.push(join(homedir(), host, 'expert-system', 'guard', KEY_FILE_NAME));
  }
  return out;
}

/** 64 hex → 32 字节；其余按原始字节（去首尾空白）。与 Python 侧同规则。 */
function parseKey(raw) {
  const text = String(raw || '').trim();
  if (/^[0-9a-fA-F]{64}$/.test(text)) return Buffer.from(text, 'hex');
  const buf = Buffer.from(String(raw || '').trim(), 'utf8');
  return buf.length ? buf : null;
}

let keyCache = null;

/** 读第一把可用密钥；多候选时全部保留（按 key_id 优先、失败再全试）。 */
function guardKeys() {
  if (keyCache) return keyCache;
  keyCache = [];
  for (const p of keyCandidates()) {
    let raw;
    try {
      raw = readFileSync(p, 'utf8');
    } catch {
      continue;
    }
    const key = parseKey(raw);
    if (!key) continue;
    keyCache.push({ path: p, key, id: createHash('sha256').update(key).digest('hex').slice(0, 8) });
  }
  return keyCache;
}

function anchorTaskHash(task) {
  return createHash('sha256').update(String(task || ''), 'utf8').digest('hex').slice(0, 32);
}

/** canonical 顺序固定：
 *  v2|plan_id|dispatch_id|scale|role|task_hash|issued_at|nonce|project_hash|agent
 *  v3 在尾部追加 degrade_scope（缺失按空串）。前缀字段顺序不动——与 Python
 *  侧逐字节互通；version 段取锚点自声明的 sig_version（verifyAnchor 已限定 v2/v3）。
 * `agent` 用锚点里的原值（不在此处归一）：规范化由写入方完成，验签只认字节。
 */
function anchorCanonical(a) {
  const version = String(a.sig_version || SIG_VERSION);
  const parts = [version, a.plan_id, a.dispatch_id, a.scale, a.role,
    anchorTaskHash(a.task), a.issued_at, a.nonce, a.project_hash,
    a.agent];
  if (version === SIG_VERSION_V3) parts.push(String(a.degrade_scope || ''));
  // P2-3：字段含 `|` 会破坏 canonical 分隔，拒绝（当前 331 专家名不含 `|`）。
  if (parts.some((p) => String(p == null ? '' : p).includes('|'))) return null;
  return parts.join('|');
}

/** 项目根归一：resolve → 正斜杠 → win32 小写 → 去尾部分隔符。
 *  与 Python `normalize_project_root` 同规则；否则同一目录在 Windows 上会
 *  算出两个哈希，「跨项目重放」防线就会误伤合法锚点。 */
function normalizeRootPath(p) {
  let s = resolve(p).replace(/\\/g, '/');
  if (process.platform === 'win32') s = s.toLowerCase();
  if (s.length > 1 && s.endsWith('/') && !/^[a-z]:\/$/.test(s)) {
    s = s.replace(/\/+$/, '');
  }
  return s;
}

/** `project_hash = sha256(归一后的 findProjectRoot 绝对路径)`。 */
function projectHashOf(cwd) {
  return createHash('sha256')
    .update(normalizeRootPath(findProjectRoot(cwd)), 'utf8').digest('hex');
}

/**
 * 验签 + 项目根绑定 + TTL。失败即「无锚点」（不新增 deny 噪声：无锚点本身已是
 * deny 路径）。reason ∈ unsigned|malformed|no_key|bad_signature|project_mismatch|
 * expired|future。
 *
 * D2（老板拍板：一刀切）：无 `signature`/`sig_version` 或 `sig_version !== 'v2'`
 * 的存量锚点一律无效——签名上线后无法区分「旧版 CLI 产出」与「手写伪造」，
 * 宽限期等于留一个已知可利用窗口。锚点是 .gitignore 的运行时产物，重跑 plan
 * 即可再生。
 *
 * projectHash 由调用方按 `findProjectRoot(cwd)` 算出；签名有效但项目根不符 =
 * 跨项目重放（把别的项目里「合法签名 + 合法账本」整包搬来），必须单独归类，
 * 否则只会显示成笼统的验签失败。
 */
function verifyAnchor(data, projectHash) {
  if (!data || typeof data !== 'object') return { ok: false, reason: 'malformed' };
  const sigVer = String(data.sig_version || '');
  // v3 起支持 degrade_scope；v2 保持原语义。其余版本（含无签名旧锚点）一律无效。
  if ((sigVer !== SIG_VERSION && sigVer !== SIG_VERSION_V3)
    || typeof data.signature !== 'string' || !data.signature) {
    return { ok: false, reason: 'unsigned' };
  }
  if (sigVer === SIG_VERSION_V3 && typeof data.degrade_scope !== 'string') {
    return { ok: false, reason: 'malformed' };
  }
  for (const f of ['plan_id', 'dispatch_id', 'scale', 'role', 'task',
    'issued_at', 'nonce']) {
    if (typeof data[f] !== 'string' || !data[f]) {
      return { ok: false, reason: 'malformed' };
    }
  }
  // v2 新增字段：agent 允许空串（仅证明「某次派发」，findArtifact 另行要求
  // 与请求 agent 相等）；project_hash 必须是 64 hex，否则连比对都没意义。
  if (typeof data.agent !== 'string'
    || typeof data.project_hash !== 'string'
    || !/^[0-9a-f]{64}$/.test(data.project_hash)) {
    return { ok: false, reason: 'malformed' };
  }
  const keys = guardKeys();
  if (!keys.length) return { ok: false, reason: 'no_key' };
  let sigBuf;
  try {
    sigBuf = Buffer.from(data.signature, 'hex');
  } catch {
    sigBuf = null;
  }
  if (!sigBuf || sigBuf.length !== 32) return { ok: false, reason: 'bad_signature' };
  const canonical = anchorCanonical(data);
  // P2-3：canonical 含 `|` 等非法分隔 → null → 按验签失败处理（fail-closed）。
  if (!canonical) return { ok: false, reason: 'bad_signature' };
  // key_id 只是「先试哪一把」的提示，不是信任依据：命中失败再全试，
  // 这样密钥轮换（旧 key_id 的锚点仍由旧密钥验签）不会误伤。
  const prefer = keys.filter((k) => k.id === data.key_id);
  const rest = keys.filter((k) => k.id !== data.key_id);
  let matched = null;
  for (const k of [...prefer, ...rest]) {
    const mac = createHmac('sha256', k.key).update(canonical, 'utf8').digest();
    if (mac.length === sigBuf.length && timingSafeEqual(mac, sigBuf)) {
      matched = k;
      break;
    }
  }
  if (!matched) return { ok: false, reason: 'bad_signature' };
  if (projectHash && data.project_hash !== projectHash) {
    return { ok: false, reason: 'project_mismatch' };
  }
  // 收口轮 10（agent 归一强制）：验签通过后仍要求 agent 是**已归一形态**。
  // 防持钥者签出 " general-purpose " / "zcode-expert-system:general-purpose"
  // 等变体——findArtifact 两边都归一，不在此卡死则变体锚点仍能当证据。
  if (data.agent !== normalizeAgent(data.agent)) {
    return { ok: false, reason: 'agent_unaligned' };
  }
  const issued = Date.parse(data.issued_at);
  if (!Number.isFinite(issued)) return { ok: false, reason: 'malformed' };
  const now = Date.now();
  if (issued - now > ANCHOR_FUTURE_SKEW_MS) return { ok: false, reason: 'future' };
  if (now - issued > ANCHOR_MAX_AGE_MS) return { ok: false, reason: 'expired' };
  return { ok: true, keyId: matched.id };
}

// --- 项目根边界（M3 · plan v2 §4.6，替代 depth<8） -------------------------

/**
 * 从 cwd 向上找项目根：遇 `.git` → 停并返回；遇 `.superpowers`（且无 `.git`
 * 的那一层）→ 返回；到盘符根仍无边界 → 返回 cwd（无边界，按空处理）。
 * 三条搜索链（账本 / 降级锚点 / 审计增强）都只在这个根下枚举
 * `.superpowers/sdd/*`，禁止再向上越根。
 *
 * 修的是 C6 现场：`%TEMP%/.superpowers/sdd` 的残留锚点曾被 `%TEMP%` 下的
 * 子目录（pytest tmp_path）借用，把两条既有用例反转为 allow。
 */
function findProjectRoot(cwd) {
  const start = resolve(cwd || process.cwd());
  let dir = start;
  for (;;) {
    try {
      if (existsSync(join(dir, '.git'))) return dir;
      if (existsSync(join(dir, '.superpowers'))) return dir;
    } catch {
      return start;
    }
    const parent = join(dir, '..');
    if (parent === dir) return start;    // 盘符根：无边界
    dir = parent;
  }
}

function sddRootOf(cwd) {
  return join(findProjectRoot(cwd), '.superpowers', 'sdd');
}

// --- 账本读取（Scale + plan_id 双链锚） -------------------------------------

function ledgerHead(path) {
  // P2-4：只读前 4096 字节（约 60 行），避免大账本整文件读入逼近超时。
  let fd;
  try {
    fd = openSync(path, 'r');
    const buf = Buffer.alloc(4096);
    const n = readSync(fd, buf, 0, 4096, 0);
    // 复核修正：StringDecoder 会缓存被 4096 字节边界切开的多字节 UTF-8 序列，
    // 避免 toString('utf8') 在边界处产出 U+FFFD。
    const head = new StringDecoder('utf8').write(buf.slice(0, n));
    return head.split(/\r?\n/).slice(0, 60).join('\n');
  } catch {
    return null;
  } finally {
    if (fd !== undefined) { try { closeSync(fd); } catch { /* ignore */ } }
  }
}

/** 账本标记：`<!-- plan_id: <12hex> [task: <32hex>] [agent: <name>] -->`。
 *
 * 基础形态只有 plan_id（与 `## Scale` 同批写入）；task/agent 是 P1（2026-12-08）
 * 新增的**绑定字段**，用于把降级授权从「本项目有过一次 light 派发」收紧到
 * 「本项目为**这个任务**派发过**这位 agent**」。
 * 为什么必需：修前 degradeGate 只比对 plan_id，而锚点的 `task` 字段只进 HMAC
 * 从不参与比较，账本又是无签名的自声明文件——于是项目里只要存在任意未过期的
 * v3 light/readonly 锚点，抄下它的 plan_id 写一份 progress.md 就能为**任意**
 * general-purpose 派发放行（已实测复现）。
 *
 * 兼容：不含 task/agent 的旧标记仍解析成功（task/agent 为 null），但
 * degradeGate 会因「绑定字段缺失」拒绝降级——方向是更严，重跑 plan 即恢复。
 */
function ledgerMarkerFields(head) {
  if (!head) return null;
  const m = head.match(/<!--\s*plan_id:\s*([0-9a-f]{12})([^>]*?)-->/);
  if (!m) return null;
  const out = { plan_id: m[1], task_hash: null, agent: null };
  const rest = m[2] || '';
  const t = rest.match(/\btask:\s*([0-9a-f]{32})\b/);
  if (t) out.task_hash = t[1];
  const a = rest.match(/\bagent:\s*([^|>\n]+?)\s*(?:\||-->|$)/);
  if (a) out.agent = a[1].trim();
  return out;
}

/** 账本 `<!-- plan_id: <12hex> -->`（与 `## Scale` 同批写入）。 */
function ledgerPlanId(head) {
  const f = ledgerMarkerFields(head);
  return f ? f.plan_id : null;
}

function parseScaleHead(head) {
  if (!head) return null;
  const m = head.match(/^#+\s*Scale\s*\n+\s*(\S+)/m);
  if (!m) return null;
  const raw = m[1].trim().replace(/^[<（(]+|[>）)]+$/g, '');
  const low = raw.toLowerCase();
  if (SCALE_LABEL[raw]) return SCALE_LABEL[raw];
  if (['readonly', 'light', 'medium', 'large', 'bug'].includes(low)) return low;
  return null;
}

// P1-12：终态账本（DONE/PARKED/COMPLETE）不再授权 general-purpose 降级。
// 与 prepend-global-rules-reminder.mjs 的 TERMINAL 判定同口径。
const TERMINAL_STATUSES = new Set(['DONE', 'PARKED', 'COMPLETE']);
function isTerminalLedger(ledgerPath) {
  // P2 复审 #4：复用 ledgerHead（已只读前 4096 字节），不整文件读。
  // 边界：Overall Status 若落在前 4096 字节之外，会判为非终态（fail-open）；
  // 模板布局下状态行在前 24 行，实际不触发。
  const head = ledgerHead(ledgerPath);
  if (!head) return false;   // 读失败按未终态处理（fail-open，与既有行为一致）
  const m = head.match(/^#+\s*Overall Status\s*\n+\s*(\S+)/m);
  return !!(m && TERMINAL_STATUSES.has(m[1].trim()));
}

/** 最新活跃账本（跳过已归档与无 progress.md 的目录），只在项目根下枚举。 */
function findLedger(cwd) {
  const sdd = sddRootOf(cwd);
  const archive = join(findProjectRoot(cwd), 'openspec', 'changes', 'archive');
  let entries;
  try {
    entries = readdirSync(sdd);
  } catch {
    return null;
  }
  let best = null;
  let bestMtime = 0;
  for (const name of entries) {
    try {
      if (existsSync(join(archive, name))) continue;
    } catch {
      // 归档探测失败按未归档处理（与既有行为一致）
    }
    const ledger = join(sdd, name, 'progress.md');
    // P1-12：跳过终态账本，已完成计划不再被选为降级依据。
    if (isTerminalLedger(ledger)) continue;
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
  return best ? { path: best, sddRoot: sdd } : null;
}

function readScale(cwd) {
  const ledger = findLedger(cwd);
  return ledger ? parseScaleHead(ledgerHead(ledger.path)) : null;
}
// readScale 仅供排障/审计读「账本自己声明的 scale」；放行判定一律走
// degradeGate（账本 scale 单独成立不算条件）。

// --- 锚点搜索（验签后才算锚点） ---------------------------------------------

/**
 * 在项目根下枚举 dispatch-* 锚点，**逐个验签 + 校验 project_hash**，只有两者
 * 都通过且 TTL 有效的才算锚点。planId 给定时优先取 plan_id 与之相等的那一个
 * （双链绑定的第③条）；一个都不匹配 → note='anchor_ledger_mismatch'。
 *
 * 返回 {anchor: {path, sddRoot, data}|null, note}；note 仅用于审计标注。
 */
function findAnchor(cwd, planId) {
  const sdd = sddRootOf(cwd);
  const projectHash = projectHashOf(cwd);
  let entries;
  try {
    entries = readdirSync(sdd);
  } catch {
    return { anchor: null, note: 'no_anchor' };
  }
  const verified = [];
  const failed = [];
  for (const name of entries) {
    if (!name.startsWith('dispatch-')) continue;
    const p = join(sdd, name, 'dispatch.json');
    let data;
    try {
      data = JSON.parse(readFileSync(p, 'utf8'));
    } catch {
      continue;    // 不可解析/缺失：跳过（无锚点）
    }
    const v = verifyAnchor(data, projectHash);
    if (!v.ok) {
      failed.push(v.reason);
      continue;
    }
    let mtime = 0;
    try {
      mtime = statSync(p).mtimeMs;
    } catch {
      // 拿不到 mtime 也要保留（排序垫底）
    }
    verified.push({ path: p, sddRoot: sdd, data, mtime });
  }
  if (verified.length) {
    verified.sort((a, b) => b.mtime - a.mtime);
    if (!planId) return { anchor: verified[0] };
    const hit = verified.find((v) => v.data.plan_id === planId);
    if (hit) return { anchor: hit };
    return { anchor: null, note: 'anchor_ledger_mismatch' };
  }
  if (failed.includes('project_mismatch')) {
    return { anchor: null, note: 'anchor_project_mismatch' };
  }
  if (failed.includes('expired') || failed.includes('future')) {
    return { anchor: null, note: 'anchor_expired' };
  }
  if (failed.includes('unsigned')) return { anchor: null, note: 'anchor_unsigned' };
  if (failed.length) return { anchor: null, note: 'anchor_invalid' };
  return { anchor: null, note: 'no_anchor' };
}

/**
 * general-purpose 降级放行的闸门（plan v2 §4.4 + 收口轮 9）：
 *   ① 账本首 60 行有 `<!-- plan_id: <12hex> -->`；
 *   ② 锚点验签通过（canonical v2）；
 *   ③ anchor.plan_id === ledger.plan_id；
 *   ④ anchor.project_hash === sha256(findProjectRoot(cwd))（跨项目重放挡板）；
 *   ⑤ 锚点与账本同一 `.superpowers/sdd` 根（同根枚举已保证恒真，仅作断言）。
 * 另加 TTL（§4.5）与 scale ∈ readonly/light。
 *
 * 返回 {ok, scale, reasonCode, reason, anchorPath}；ok=false 时 reasonCode 直接
 * 进审计。签名失效一律按「无锚点」处理，判定不放松。
 */
function degradeGate(cwd) {
  const ledger = findLedger(cwd);
  if (!ledger) {
    return { ok: false, scale: null, reasonCode: 'no_ledger_scale',
      reason: '读不到账本 progress.md（项目根下无 .superpowers/sdd/*/progress.md）' };
  }
  const head = ledgerHead(ledger.path);
  const scale = parseScaleHead(head);
  if (!scale) {
    return { ok: false, scale: null, reasonCode: 'no_ledger_scale',
      reason: '账本缺可解析的 ## Scale 段' };
  }
  const planId = ledgerPlanId(head);
  if (!planId) {
    return { ok: false, scale, reasonCode: 'anchor_ledger_mismatch',
      reason: '账本首 60 行缺 `<!-- plan_id: <12hex> -->` 标记（须与 `## Scale` '
        + '同批写入；模板占位符不算标记，缺标记即 fail-closed deny）' };
  }
  // P1（2026-12-08）向后兼容的绑定校验（在拿到锚点后执行，见下方）。
  const marker = ledgerMarkerFields(head);
  const { anchor, note } = findAnchor(cwd, planId);
  if (!anchor) {
    return { ok: false, scale,
      reasonCode: note === 'anchor_ledger_mismatch'
        ? 'anchor_ledger_mismatch' : (note || 'general_purpose_not_degraded'),
      reason: note === 'anchor_unsigned'
        ? '锚点无签名/签名版本不是 v2（v3.2.8 起旧锚点不再放行，重跑 plan 即恢复）'
        : note === 'anchor_project_mismatch'
          ? '锚点签名有效但 project_hash 与当前项目根不符（跨项目重放不放行）'
          : note === 'anchor_expired'
            ? '锚点已过 TTL（>24h 或时间在未来）——重跑 plan 重新签发'
            : note === 'anchor_invalid'
              ? '锚点验签失败（签名/密钥/字段不符）——按无锚点处理'
              : note === 'anchor_ledger_mismatch'
                ? '根下没有 plan_id 与账本一致的签名锚点（跨计划拼接不放行）'
                : '无签名锚点（dispatch.json），手写账本不足以自证降级' };
  }
  // ⑤ 恒真断言：findAnchor 的 sddRoot 与 findLedger 的 sddRoot 都来自
  // findProjectRoot(cwd)，同根枚举让这一条不可能为假。保留它是为了让「换成
  // 别的搜索链」时立刻红，而不是把它当独立防护（C5 由 ①③④ 闭合）。
  if (anchor.sddRoot !== ledger.sddRoot) {
    return { ok: false, scale, reasonCode: 'anchor_ledger_mismatch',
      anchorPath: anchor.path,
      reason: '锚点与账本不在同一 .superpowers/sdd 根（同根枚举失效，属实现缺陷）' };
  }
  if (anchor.data.plan_id !== planId) {
    return { ok: false, scale, reasonCode: 'anchor_ledger_mismatch',
      anchorPath: anchor.path, reason: '锚点 plan_id 与账本 plan_id 不一致' };
  }
  // P1（2026-12-08）全链路绑定：账本声明「为哪个任务、哪位 agent 降级」，
  // 必须与签名锚点里的 task_hash / agent 逐项相等。锚点的 task 字段在 HMAC
  // 内、不可篡改；账本无签名，但改它会与锚点对不上——两者合起来才构成
  // 「本次派发」的凭据，而不是「本项目曾有过一次 light 派发」。
  //
  // 向后兼容：旧格式标记（只有 plan_id、无 task）继续放行，避免存量账本
  // 升级即失效。代价是「整体照抄另一任务的标记」仍可通过——账本本身无签名，
  // 这一层挡不住整体复用，只能挡「改了字段但对不上」。绑定语义写进标记格式
  // 是为将来的签名账本留接口。
  if (marker && marker.task_hash
      && marker.task_hash !== anchorTaskHash(anchor.data.task)) {
    return { ok: false, scale, reasonCode: 'anchor_task_mismatch',
      anchorPath: anchor.path,
      reason: '账本标记的 task 与签名锚点的 task 不匹配——锚点不是为这个任务的'
        + '降级签发的（跨任务复用不放行）' };
  }
  // agent 仅在双方都非空时比对：空 agent 的锚点（readonly 且域路由未产出
  // 专家）只能证明「某次派发」，不能证明「为哪位 agent 签发」——此时 task
  // 绑定仍生效，且空串绝不会等于某个具体 agent 名。
  const anchorAgent = normalizeAgent(anchor.data.agent);
  if (marker.agent && anchorAgent
      && normalizeAgent(marker.agent) !== anchorAgent) {
    return { ok: false, scale, reasonCode: 'anchor_agent_mismatch',
      anchorPath: anchor.path,
      reason: '账本标记的 agent 与签名锚点的 agent 不匹配——锚点不是为这位 agent'
        + '签发的（跨 agent 复用不放行）' };
  }
  if (!DEGRADE_OK_SCALES.has(scale)
    || !DEGRADE_OK_SCALES.has(String(anchor.data.scale))) {
    return { ok: false, scale, reasonCode: 'general_purpose_not_degraded',
      anchorPath: anchor.path,
      reason: `scale=${scale}/锚点=${anchor.data.scale} 不在 light/readonly` };
  }
  // P1-2（BP-18）：降级授权必须来自 v3 锚点的签名内 degrade_scope。
  // 旧 v2 锚点（含存量）只能证明「某次 light/readonly 派发」，
  // 不能证明「本次 general-purpose 被授权」——按无授权拒绝。
  if (String(anchor.data.sig_version || '') !== SIG_VERSION_V3
    || String(anchor.data.degrade_scope || '') !== DEGRADE_SCOPE_GP) {
    return { ok: false, scale, reasonCode: 'degrade_scope_missing',
      anchorPath: anchor.path,
      reason: '锚点未携带 general-purpose 降级授权（sig v3 + degrade_scope）——'
        + '旧 v2 锚点不再可用于 general-purpose 降级，重跑 plan 即恢复' };
  }
  return { ok: true, scale, reasonCode: 'general_purpose_degrade',
    anchorPath: anchor.path,
    reason: `general-purpose 在 scale=${scale}（签名锚点 ${anchor.data.plan_id}）下允许受控降级` };
}

/** 兼容包装：只有 degradeGate 全成立时返回锚点 scale，否则 null。 */
function degradedAnchorScale(cwd) {
  const gate = degradeGate(cwd);
  return gate.ok ? gate.scale : null;
}

// --- dispatch.json 读盘（仅审计增强，不参与判定） ---------------------------

function findArtifact(cwd, agentName) {
  if (!agentName) return null;
  const sdd = sddRootOf(cwd);
  const projectHash = projectHashOf(cwd);
  let entries;
  try {
    entries = readdirSync(sdd);
  } catch {
    return null;
  }
  let best = null;
  let bestMtime = 0;
  for (const name of entries) {
    if (!name.startsWith('dispatch-')) continue;
    const p = join(sdd, name, 'dispatch.json');
    // 审计增强同样先验签 + 校验项目根：未签名或来自别的项目的锚点不能当
    // 「有 artifact」的证据。
    let data;
    try {
      data = JSON.parse(readFileSync(p, 'utf8'));
    } catch {
      continue;
    }
    if (!verifyAnchor(data, projectHash).ok) continue;
    // 锚点是「某位 agent 的派发凭据」：agent 与本次请求不符就不算证据；
    // 空串一律不放行任何具体 agent（只证明「发生过某次派发」）。
    if (normalizeAgent(data.agent) !== agentName) continue;
    let mtime = 0;
    try {
      const st = statSync(p);
      if (!st.isFile()) continue;
      mtime = st.mtimeMs;
    } catch {
      continue;
    }
    if (mtime > bestMtime) {
      bestMtime = mtime;
      best = p;
    }
  }
  return best;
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

  // P2-2：审计读 `subagent_type || agentType`，判定须同口径（否则 agentType 派发被误 deny）。
  const raw = input && (input.subagent_type || input.agentType);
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
    // 降级放行 = degradeGate 闸门全成立（账本 plan_id 行 + v2 验签 + plan_id
    // 相等 + project_hash 同项目 + 同 sdd 根断言），且 scale 与锚点 scale 都在
    // readonly/light。只凭手写账本、只凭可手写的三字段 JSON、跨计划拼接或
    // 跨项目复制都不再成立。
    const gate = degradeGate(cwd);
    if (gate.ok) {
      return { decision: 'allow', basis: 'ledger_scale',
        reasonCode: gate.reasonCode, reason: `${gate.reason}。`,
        scale: gate.scale, anchorPath: gate.anchorPath };
    }
    return { decision: 'deny', basis: 'ledger_scale',
      reasonCode: gate.reasonCode,
      reason: `general-purpose 仅 light/readonly 且需签名锚点+账本 plan_id 双链方可降级：${gate.reason}。`,
      scale: gate.scale, anchorPath: gate.anchorPath };
  }
  if (whitelist.names.has(agent)) {
    const artifact = findArtifact(cwd, agent);
    return { decision: 'allow', basis: artifact ? 'artifact' : 'whitelist',
      reasonCode: artifact ? 'whitelist_artifact' : 'whitelist', artifact };
  }
  // T-3.6（§3.6.2 / M5）：agent 属于未装领域 → reasonCode=domain_not_installed
  //（区别于 unregistered_subagent）。审计 reason_code 自动透传（recordDecision）。
  if (whitelist.uninstalled && whitelist.uninstalled.has(agent)) {
    const slug = whitelist.domainOf ? whitelist.domainOf.get(agent) : '';
    const cn = (whitelist.catName && whitelist.catName.get(slug)) || slug;
    return { decision: 'deny', basis: 'whitelist', reasonCode: 'domain_not_installed',
      reason: `领域「${cn}」未安装，拒绝派发 ${agent}。请先安装该领域。` };
  }
  return { decision: 'deny', basis: 'whitelist', reasonCode: 'unregistered_subagent',
    reason: denyReason(raw, whitelist.names) };
}

const MAX_WORKFLOW_SCRIPT_BYTES = 2 * 1024 * 1024;   // 2 MiB

/** 读取 scriptPath 指向的脚本正文：只读、限大小、fail-closed。
 *
 * 2026-12-09（P3 · Claude Code 适配）：修前 scriptPath 一律拒绝；现在允许，
 * 但读取文件后走与内联 script **完全相同**的静态校验——放行的是「文件里
 * 每个 agent(...) 都是注册专家的字面量 agentType」这一事实，而不是
 * 「提供了路径」。读取失败/非普通文件/超过大小上限一律 deny。 */
function loadWorkflowScriptFile(scriptPath, cwd) {
  try {
    const abs = resolve(cwd || process.cwd(), String(scriptPath));
    const st = statSync(abs);
    if (!st.isFile() || st.size > MAX_WORKFLOW_SCRIPT_BYTES) {
      return { ok: false, reasonCode: 'workflow_script_unreadable',
        reason: `Workflow scriptPath 不是普通文件或超过 ${MAX_WORKFLOW_SCRIPT_BYTES} 字节：${scriptPath}` };
    }
    return { ok: true, script: readFileSync(abs, 'utf8') };
  } catch (err) {
    return { ok: false, reasonCode: 'workflow_script_unreadable',
      reason: `Workflow scriptPath 无法读取（${(err && err.code) || 'read_error'}）：${scriptPath}` };
  }
}

function decideWorkflow(input, whitelist, cwd) {
  if (!input || typeof input !== 'object') {
    return { decision: 'deny', basis: 'workflow', reasonCode: 'empty_input',
      reason: 'Workflow 调用缺 tool_input，无法判定。' };
  }
  // 2026-12-10（验收 X6）：resume 判定提到脚本分支之前——修前
  // resumeFromRunId + 合法 script 同时提供会走脚本分支直接放行，
  // 而续跑实际沿用缓存、不重新执行被校验的脚本。
  if (input.resumeFromRunId) {
    return { decision: 'deny', basis: 'workflow', reasonCode: 'workflow_resume_unverifiable',
      reason: 'Workflow 续跑（resumeFromRunId）无法回读原 run 的 agentType 集合做校验——'
        + '按 fail-closed 拒绝（即使同时提供了 script：续跑走缓存，不重新执行脚本）。'
        + '请去掉 resumeFromRunId，改用内联 script 并显式 agentType 重跑。' };
  }
  // 预设 name 无法定位脚本文件，仍拒绝（可改用内联 script 或 scriptPath）。
  if (input.name) {
    return { decision: 'deny', basis: 'workflow', reasonCode: 'workflow_script_name_unverifiable',
      reason: 'Workflow 使用预设 name——无法定位脚本文件做静态校验，一律拒绝。'
        + '请改用内联 script 或 scriptPath（守卫会读取文件校验）。' };
  }
  // 内联 script 优先；否则读取 scriptPath 指向的文件，走同一套校验。
  let script = input.script;
  let scriptSource = 'inline';
  if (!(typeof script === 'string' && script.length) && input.scriptPath) {
    const file = loadWorkflowScriptFile(input.scriptPath, cwd);
    if (!file.ok) {
      return { decision: 'deny', basis: 'workflow', reasonCode: file.reasonCode,
        reason: file.reason };
    }
    script = file.script;
    scriptSource = 'file';
  }
  if (typeof script === 'string' && script.length) {
    let gate = null;   // 懒算：脚本里没有 general-purpose 就不读盘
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
        // Workflow 内的 general-purpose 与单次派发共用同一 degradeGate 闸门：
        // 两处各写一套判定必然漂移（旧实现就是两处各自 readScale+anchor）。
        gate = gate || degradeGate(cwd);
        if (!gate.ok) {
          return { decision: 'deny', basis: 'workflow', reasonCode: gate.reasonCode,
            reason: `Workflow script 内 general-purpose 仅 light/readonly 且需签名锚点+账本 plan_id 双链：${gate.reason}。`,
            scale: gate.scale, anchorPath: gate.anchorPath };
        }
      } else if (whitelist.uninstalled && whitelist.uninstalled.has(agent)) {
        // 2026-12-10（验收 X3）：与 decide() 的 :1016-1021 同构——未装领域
        // 必须报 domain_not_installed，而不是笼统的 unregistered_subagent。
        // 修前 Workflow 路径漏了这条回查，审计 reason_code 失真、近似建议误导。
        const slug = whitelist.domainOf ? whitelist.domainOf.get(agent) : '';
        const cn = (whitelist.catName && whitelist.catName.get(slug)) || slug;
        return { decision: 'deny', basis: 'workflow', reasonCode: 'domain_not_installed',
          reason: `Workflow script 内领域「${cn}」未安装，拒绝派发 ${agent}。请先安装该领域。` };
      } else if (!whitelist.names.has(agent)) {
        return { decision: 'deny', basis: 'workflow', reasonCode: 'unregistered_subagent',
          reason: denyReason(m[2], whitelist.names) };
      }
    }
    return { decision: 'allow', basis: 'workflow', reasonCode: 'workflow_literal_agent_type',
      reason: `Workflow 脚本（${scriptSource}）的 ${calls.length} 个 agent(...) 均为注册专家` };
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

/** 审计目录 + 来源（env|zcode），来源写进每行审计便于排障。
 *
 *  终审轮 11：目录随 `hostIdentity()` 走，不再「某目录存在就写某宿主」，
 *  否则会话的审计会落进别人家的目录，doctor 的 AUDIT_DIR/KEY 一起失真。
 *  `ZES_GUARD_LOG_DIR` 优先级不变（测试与排障用）。 */
function auditDirInfo() {
  if (process.env.ZES_GUARD_LOG_DIR) {
    return { dir: process.env.ZES_GUARD_LOG_DIR, source: 'env' };
  }
  // 2026-12-10（验收 X-宿主）：Claude Code 会话写自己的目录，不再落进
  // ~/.zcode（否则审计与 doctor 的 AUDIT_DIR 误归属到 ZCode）。
  try {
    if (hostIdentity().host === 'claude-code') {
      return { dir: join(homedir(), '.claude', 'zes-guard'), source: 'claude-code' };
    }
  } catch { /* 判定失败按 zcode 兜底 */ }
  return { dir: guardDirOfHost(), source: 'zcode' };
}

function auditDir() {
  return auditDirInfo().dir;
}

/** 侧车兜底目录：主审计目录不可写时的最后一站（随 os.tmpdir() 隔离）。 */
function sidecarFallbackDir() {
  return join(tmpdir(), SIDECAR_DIR);
}

function stampDate() {
  return new Date().toISOString().slice(0, 10).replace(/-/g, '');
}

function describeError(err) {
  const msg = err && err.message ? String(err.message) : String(err);
  return msg.replace(/\s+/g, ' ').slice(0, 300);
}

/**
 * 纯写盘：主审计（**重试 1 次**后判失败）→ 失败计数与失败状态 → 侧车 → stderr。
 *
 * 单行契约（收口轮 7 · P2-4）：每次调用**只落一行**审计。主审计成功则那一行在
 * 主审计；主审计失败则在**判定出断路器之后**才落侧车，落的就是最终行（断路器
 * 时为 deny/audit_unavailable），不再「先写 allow 行再补 deny 行」。
 *
 * stderr 也只在收尾统一输出 1 行；shadow 下同样只告警、不阻断。
 *
 * 返回 {ok, error, sidecar, consecutive, persistFailed, attempts, breaker}；
 * ok 只表示**主审计**是否写成功 —— 侧车只是止血留痕，不代表可用性恢复。
 */
function recordDecision(record, m) {
  const { dir } = auditDirInfo();
  const asLine = (rec) => JSON.stringify(rec) + '\n';
  let lastErr = null;
  let attempts = 0;
  for (let i = 0; i < 2; i += 1) {
    attempts += 1;
    try {
      mkdirSync(dir, { recursive: true });
      appendFileSync(join(dir, AUDIT_FILE), asLine(record));
      const prev = readFailureState();
      if (prev.consecutive > 0) {
        writeFailureState({ consecutive: 0, last_ts: new Date().toISOString(),
          last_error: null, last_attempts: null }, prev.path);
      }
      return { ok: true, error: null, sidecar: null, consecutive: 0,
        persistFailed: false, attempts, breaker: false };
    } catch (err) {
      lastErr = err;   // 重试 1 次：覆盖「目录刚被清理/杀软瞬时锁」等抖动
    }
  }
  const errText = describeError(lastErr);
  const prev = readFailureState();
  const consecutive = prev.consecutive + 1;
  // 失败状态写不进去（如 ZES_GUARD_LOG_DIR 是普通文件且 TMP 指向其子路径）：
  // 计数永不增长，断路器就永远不触发 —— enforce 下必须直接按 audit_unavailable
  // 拒绝，否则是最典型的 fail-open（收口轮 7 · P2-1）。
  const statePath = writeFailureState({ consecutive, last_ts: new Date().toISOString(),
    last_error: errText, last_attempts: attempts }, prev.path);
  const persistFailed = !statePath;
  const breaker = m === 'enforce'
    && (persistFailed || consecutive >= BREAKER_THRESHOLD);
  const finalRecord = breaker
    ? { ...record, decision: 'deny', basis: 'fail_closed',
      reason_code: 'audit_unavailable', consecutive_failures: consecutive,
      failure_state_persisted: !persistFailed }
    : record;
  const fileName = `audit-sidecar-${stampDate()}.jsonl`;
  let sidecar = null;
  for (const sd of [dir, sidecarFallbackDir()]) {
    const p = join(sd, fileName);
    try {
      mkdirSync(sd, { recursive: true });
      appendFileSync(p, asLine(finalRecord));
      sidecar = p;
      break;
    } catch {
      // 换下一个落点
    }
  }
  // stderr 也必须 fail-safe：stderr 已关闭（EPIPE）时不得把审计故障升级成判定异常
  try {
    process.stderr.write(`zes-guard: audit write failed: ${errText}`
      + ` (attempts ${attempts}, sidecar ${sidecar || 'failed'}`
      + `${persistFailed ? ', failure state not persistable' : ''}`
      + `${breaker ? ', enforce deny(audit_unavailable)' : ''})\n`);
  } catch {
    // 无处可写：判定继续，仅丢失告警
  }
  return { ok: false, error: errText, sidecar, consecutive, persistFailed,
    attempts, breaker };
}

function failureStateCandidates() {
  return [join(auditDirInfo().dir, FAIL_STATE_FILE),
    join(sidecarFallbackDir(), FAIL_STATE_FILE)];
}

/**
 * 读失败计数：**所有候选落点取 max(consecutive)**（收口轮 8 · P1-1）。
 *
 * 只认「第一个存在的文件」会让陈旧落点压死断路器：主审计目录里留着一个只读/被锁
 * 的 guard-audit-failures.json（consecutive=0，或反向的 2）时，新计数只能写到
 * TMP，而读永远先命中旧文件 → 永远 0+1 < 3（enforce 全程 fail-open）／永远 3
 * （修好也永久 deny）。取 max 后，两落点谁高谁生效；等值时优先主目录，
 * 让成功清零尽量写回主落点。
 */
function readFailureState() {
  const paths = failureStateCandidates();
  let best = null;
  for (const p of paths) {
    if (!existsSync(p)) continue;
    let n = 0;
    try {
      const data = JSON.parse(readFileSync(p, 'utf8'));
      const raw = Number(data && data.consecutive);
      n = Number.isFinite(raw) && raw > 0 ? Math.floor(raw) : 0;
    } catch {
      n = 0;   // 计数文件损坏：按 0 处理（随后覆盖/清理）
    }
    if (best === null || n > best.consecutive) best = { consecutive: n, path: p };
  }
  return best || { consecutive: 0, path: paths[0] };
}

/**
 * 写失败计数，成功后**清理另一落点的陈旧文件**（收口轮 8 · P1-1）。
 *
 * 写入回退到 TMP 时，旧落点若留着陈旧计数，readFailureState 取 max 仍会被它
 * 压住（清零失效 → 永久 deny；不清理 + 读单个文件 → 永久 fail-open）。故写完
 * 先试 unlink 旧落点，删不掉再试覆盖成同一状态；两者都失败（真只读/被锁）仅
 * 忽略 —— 下一轮取 max 不会因为这次失败而更糟。
 */
function writeFailureState(state, preferredPath) {
  const candidates = [preferredPath, join(sidecarFallbackDir(), FAIL_STATE_FILE)]
    .filter((p, i, arr) => p && arr.indexOf(p) === i);
  for (const p of candidates) {
    try {
      mkdirSync(dirname(p), { recursive: true });
      writeFileSync(p, JSON.stringify(state));
    } catch {
      continue;   // 换下一个落点
    }
    for (const stale of failureStateCandidates()) {
      if (stale === p) continue;
      try {
        if (!existsSync(stale)) continue;
      } catch {
        continue;
      }
      let removed = false;
      try {
        unlinkSync(stale);
        removed = true;
      } catch {
        removed = false;
      }
      if (!removed) {
        try {
          writeFileSync(stale, JSON.stringify(state));   // 删不掉就覆盖
        } catch {
          // 旧落点真不可写：忽略
        }
      }
    }
    return p;
  }
  return null;
}

/**
 * 断路器拒绝理由。失败状态不可持久化时计数恒为 1，故不能沿用「连续 N 次」措辞，
 * 单独给出可排查的指引（收口轮 7 · P2-1）。
 */
function breakerReason(res) {
  if (res.persistFailed) {
    return `审计不可用且失败计数无法持久化（主审计与侧车/失败状态均不可写：${res.error}），`
      + '按 fail-closed 拒绝派发。请检查 ZES_GUARD_LOG_DIR 是否指向目录、'
      + 'TMP/TEMP/TMPDIR 是否为可写目录（而非普通文件的子路径），修好后重试。';
  }
  return `审计不可用：主审计日志连续 ${res.consecutive} 次写入失败`
    + `（${res.error}），按 fail-closed 拒绝派发。`
    + `请检查 ${auditDir()} 的目录权限/只读挂载/磁盘空间，`
    + '或设置 ZES_GUARD_LOG_DIR 指向可写目录后重试。';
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

/**
 * stdin 形状判定（C3 · plan v2 §3.2）：PARSE 与 SHAPE 分离，绝不把空包归一
 * 成 {} —— 归一会静默绕过「不可解析 → fail-closed」分支，等于开了后门。
 * 返回 {shape, value}，shape ∈ ok|empty|unparsable|non_object|missing_tool_name。
 */
function classifyStdin(text) {
  if (!text || !text.trim()) return { shape: 'empty', value: null };
  let parsed;
  try {
    parsed = JSON.parse(text);
  } catch {
    return { shape: 'unparsable', value: null };
  }
  if (parsed === null || typeof parsed !== 'object' || Array.isArray(parsed)) {
    return { shape: 'non_object', value: null };   // null / 数组 / 标量
  }
  if (!Object.prototype.hasOwnProperty.call(parsed, 'tool_name')
    || typeof parsed.tool_name !== 'string'   // 数字/布尔/数组/对象一律不是工具名
    || !parsed.tool_name.trim()) {            // 空串/纯空白同样是「缺省」
    return { shape: 'missing_tool_name', value: parsed };
  }
  return { shape: 'ok', value: parsed };
}

/** 畸形 stdin 的统一审计行（只记形状与长度，绝不记正文）。 */
function shapeAuditRecord(text, shape, m, started) {
  return {
    ts: new Date().toISOString(),
    ...provenanceFields(),
    guard_version: GUARD_VERSION,
    mode: m,
    tool_name: 'unknown',
    subagent_type_raw: '',
    decision: m === 'enforce' ? 'deny' : 'shadow_would_deny',
    basis: 'fail_closed',
    artifact_path: null,
    scale: null,
    reason_code: 'unparsable_stdin',
    input_shape: shape,
    stdin_len: Buffer.byteLength(text, 'utf8'),
    audit_dir_source: auditDirInfo().source,
    latency_ms: Date.now() - started,
  };
}

// --- doctor / SessionStart 探针（M5 · plan v2 §7.3、§7.5） -----------------

/** 本宿主的 hook 配置文件：插件根 `hooks/hooks.json`。 */
function hostHookFile(pluginRoot) {
  return join(pluginRoot, 'hooks', 'hooks.json');
}

function readJsonFile(path) {
  try {
    return JSON.parse(readFileSync(path, 'utf8'));
  } catch {
    return null;
  }
}

function prettoolMatcher(json) {
  const groups = json && json.hooks && Array.isArray(json.hooks.PreToolUse)
    ? json.hooks.PreToolUse : [];
  for (const g of groups) {
    if (g && typeof g.matcher === 'string' && g.matcher.trim()) return g.matcher;
  }
  return null;
}

/**
 * ZCode 用户级配置的**唯一**权威路径。
 *
 * 宿主 `hookRunner` 的构造门只读这一份 `hooks.enabled`（README_CN「MOUNTED 判定」
 * 事实基线以本文件与 tests/test_guard_anchor.py 为准。
 * 也以 `~/.zcode/cli/config.json` 指称用户级 hooks 配置）。
 *
 * 轮 12：`~/.zcode/config.json`、`~/.zcode/settings.json` 曾是「候选」，实测没有任何
 * 证据表明宿主读它们——反而是别的工具/旧脚本会往那里写。把它们当挂载证据，
 * 等于给「零防护」开一条假 true 通道，必须窄化掉。
 */
function zcodeConfigPath() {
  return join(homedir(), '.zcode', 'cli', 'config.json');
}

/** 单候选配置的挂载状态：found_true / found_false / unreadable / absent（P1-2）。 */
function hooksEnabledState(p) {
  if (!existsSync(p)) return 'absent';
  const data = readJsonFile(p);
  if (!data || typeof data !== 'object' || Array.isArray(data)) return 'unreadable';
  const hk = data.hooks;
  if (hk && typeof hk === 'object' && typeof hk.enabled === 'boolean') {
    return hk.enabled ? 'found_true' : 'found_false';
  }
  return 'absent';
}

/** 列出一层子目录名；读不到（不存在/无权限）一律 []——doctor 绝不抛错。 */
function listSubdirs(dir) {
  try {
    return readdirSync(dir, { withFileTypes: true })
      .filter((e) => e.isDirectory())
      .map((e) => e.name);
  } catch {
    return [];
  }
}

/**
 * 一个插件根下的守卫候选路径。
 *
 * 两种真实布局并存：市场目录 / 技能副本是**扁平**的
 * `<root>/hooks/guard-dispatch.mjs`；宿主插件缓存按**版本分层**
 * `<root>/<version>/hooks/guard-dispatch.mjs`（轮 14 实测：
 * `~/.zcode/cli/plugins/cache/<marketplace>/<plugin>/<version>/hooks/`）。
 * 结论由调用方按 `isFile()` 实测，不预设。
 */
function guardFilesUnder(root) {
  const rel = join('hooks', 'guard-dispatch.mjs');
  return [join(root, rel), ...listSubdirs(root).map((v) => join(root, v, rel))];
}

/**
 * 本宿主**自己的**部署副本里守卫文件是否在位。
 *
 * 卸载后（默认保留 guard.key/mode.default/审计，删插件文件）这个探测是唯一能
 * 把「配置还开着」和「守卫真的会跑」区分开的证据：ZCode 的 `hooks.enabled`
 * 是宿主级设置，卸载器不碰它，光看它会让 doctor 在插件已删除后仍报
 * MOUNTED=true —— 那正是「带着假防护上线」。宁可误报未挂载。
 *
 * **只认宿主真实加载路径**（轮 14 · P1-1）：ZCode 只从插件缓存根加载 hooks
 * （`~/.zcode/cli/plugins/cache/<marketplace>/zcode-expert-system[/<version>]/hooks/`），
 * `~/.zcode/skills/...` 是技能副本，宿主从不从那里加载——旧实现把技能副本当
 * 部署副本，于是「插件已卸载、技能残留」也报 MOUNTED=true。marketplace 名随
 * 安装来源不同（官方名 / 图标市场名 / 用户自装），用 readdir 枚举，不写死两个名字。
 *
 * 不做全盘扫描：只枚举固定根的**一层**子目录。
 */
function pluginGuardFiles() {
  const cacheRoot = join(homedir(), '.zcode', 'cli', 'plugins', 'cache');
  return listSubdirs(cacheRoot).flatMap(
    (mp) => guardFilesUnder(join(cacheRoot, mp, 'zcode-expert-system')));
}

function pluginGuardPresent() {
  return pluginGuardFiles().some((p) => {
    try {
      return statSync(p).isFile();
    } catch {
      return false;
    }
  });
}

/**
 * ZCode 的 MOUNTED 判定（**宁可误报未挂载，不谎报已防护**）。
 * 只读 ZCode **自己的**证据（P0-1b）：别的配置/审计不得替它作证。
 *
 * 宿主的 hookRunner 构造门是 `config.hooks?.enabled`（已在宿主 bundle
 *   只读核对），而该 config 只有**一份**权威落点 `~/.zcode/cli/config.json`。
 *   轮 12 起不再看非权威同名文件（`~/.zcode/config.json`、`~/.zcode/settings.json`）：
 *   别的工具往那里写 `enabled:true` 不得造出假 true。读不到该字段一律 false ——
 *   不存在「大概开着」这种中间态；把 off 说成 on 是让老板带着假防护上线。
 *   true 时 basis 带上**胜出文件路径**（`hooks_enabled_true:<path>`），排查用。
 *   **但配置开着不等于守卫会跑**：卸载器默认保留 `hooks.enabled`，插件文件却已删。
 *   所以 true 还要求 `pluginGuardPresent()`（部署副本在位）；缺失时
 *   `MOUNTED=false` + basis `hooks_enabled_true_plugin_missing:<path>`，把
 *   「卸载后配置还开着」如实报成未挂载，而不是假 true。
 */
function mountInfo() {
  const present = pluginGuardPresent();
  const p = zcodeConfigPath();
  const state = hooksEnabledState(p);
  if (state === 'found_true') {
    return present
      ? { mounted: true, basis: `hooks_enabled_true:${p}` }
      : { mounted: false, basis: `hooks_enabled_true_plugin_missing:${p}` };
  }
  if (state === 'found_false') return { mounted: false, basis: 'hooks_enabled_false' };
  if (state === 'unreadable') return { mounted: false, basis: 'hooks_enabled_unreadable' };
  return { mounted: false, basis: 'hooks_enabled_missing' };
}

/** 目录可写性（不落盘：只对**已存在的最近祖先**做 access 探测）。 */
function isWritableDir(p) {
  let cur = resolve(p);
  for (;;) {
    try {
      if (!statSync(cur).isDirectory()) return false;
      accessSync(cur, fsConstants.W_OK);
      return true;
    } catch (err) {
      if (err && err.code === 'ENOENT') {
        const parent = dirname(cur);
        if (parent === cur) return false;
        cur = parent;
        continue;
      }
      return false;
    }
  }
}

function auditStats(dir) {
  try {
    const lines = readFileSync(join(dir, AUDIT_FILE), 'utf8')
      .split(/\r?\n/).filter(Boolean);
    let ts = null;
    for (let i = lines.length - 1; i >= 0 && !ts; i -= 1) {
      try {
        ts = JSON.parse(lines[i]).ts || null;
      } catch {
        // 坏行跳过，继续找上一个可解析的 ts
      }
    }
    return { lines: lines.length, lastTs: ts };
  } catch {
    return { lines: 0, lastTs: null };
  }
}

/** 宿主 hook 配置是否**声明**了 SessionStart 探针（声明 ≠ 实证，见 probeStatus）。 */
function probeSupported(hookJson) {
  const groups = hookJson && hookJson.hooks && hookJson.hooks.SessionStart;
  if (!Array.isArray(groups)) return false;
  const blob = JSON.stringify(groups);
  return blob.includes('guard-dispatch.mjs') && blob.includes('--probe');
}

/** ZCode 用户目录的最后一条探针行。 */
function lastProbeRecords() {
  const out = [];
  for (const h of hostHomes()) {
    const p = join(h, 'expert-system', 'guard', 'guard-probe.jsonl');
    let text;
    try {
      text = readFileSync(p, 'utf8');
    } catch {
      continue;
    }
    const lines = text.split(/\r?\n/).filter(Boolean);
    for (let i = lines.length - 1; i >= 0; i -= 1) {
      try {
        const rec = JSON.parse(lines[i]);
        if (rec && typeof rec === 'object') {
          out.push(rec);
          break;
        }
      } catch {
        // 坏行跳过，继续往上看
      }
    }
  }
  return out;
}

/**
 * PROBE 状态（§7.5 + 终审轮 11 · P2-4：**声明 ≠ 实证**）。
 *
 * `ok` 仅当「本宿主声明支持 SessionStart」**且**「`guard-probe.jsonl` 最后一行
 * 的 `guard_version` 与当前守卫版本相同」—— 这才证明装的是新包、跑的是新代码。
 * 声明了但还没有行（装了没开新会话）→ `degraded`；宿主不支持 → `degraded`
 * 并 `PROBE_SUPPORTED=false`（以首个 PreToolUse 审计行自报兜底）。
 * 旧实现只看配置声明，会把「配了但从未跑过」报成 ok，语义夸大。
 */
function probeStatus(hookJson) {
  const supported = probeSupported(hookJson);
  const recs = lastProbeRecords();
  const hit = recs.find((r) => r.guard_version === GUARD_VERSION) || null;
  const last = recs.length ? recs[recs.length - 1] : null;
  const seen = last && typeof last.guard_version === 'string' ? last.guard_version : null;
  return { supported, ok: supported && !!hit, version: hit ? GUARD_VERSION : seen };
}

/** doctor 的 `--host=` 白名单（argv 固定，不接受 stdin/payload 注入）。 */
const DOCTOR_HOST_ARG = /^--host=zcode$/;

function doctorHostArg(argv) {
  for (const a of argv || []) {
    if (DOCTOR_HOST_ARG.test(String(a == null ? '' : a))) return 'zcode';
  }
  return null;
}

function printDoctor(argv = []) {
  const detected = detectHost();
  const forced = doctorHostArg(argv);
  // 判定为 unknown 时审计标签回落 zcode（source=legacy）；首行仍如实报 host=unknown。
  const identity = hostIdentity();
  const host = forced || identity.host;
  const unknown = !forced && detected.host === 'unknown';
  const pluginRoot = resolve(join(HOOK_DIR, '..'));
  const hookFile = hostHookFile(pluginRoot);
  const hookJson = hookFile ? readJsonFile(hookFile) : null;
  const zcodeMount = mountInfo();
  const mount = unknown ? { mounted: false, basis: 'host_unknown' } : zcodeMount;
  const m = modeInfo();
  // AUDIT_DIR 与审计写入同源（auditDirInfo）：ZES_GUARD_LOG_DIR 仍最高优先（测试/排障用）。
  const dirInfo = auditDirInfo();
  const stats = auditStats(dirInfo.dir);
  const keys = guardKeys();
  const keyPath = keys.length ? keys[0].path : keyCandidates()[0];
  const probe = probeStatus(hookJson);
  const out = [
    // **首行**必须是 MOUNTED：这是唯一能区分真防护与错觉的判据（安装器指引同源）
    unknown ? 'MOUNTED=false (host=unknown)' : `MOUNTED=${mount.mounted}`,
    `MOUNTED_BASIS=${mount.basis}`,
    `MOUNTED[zcode]=${zcodeMount.mounted} (basis=${zcodeMount.basis})`,
    `HOST=${host}`,
    `HOST_SOURCE=${forced ? 'arg' : identity.source}`,
    `TARGET_HOST=${unknown ? 'unknown' : host}`,
    `PLUGIN_ROOT=${pluginRoot}`,
    `HOOK_FILE=${hookFile} (exists=${hookJson ? 'true' : 'false'}, `
      + `PreToolUse=${prettoolMatcher(hookJson)})`,
    `MODE=${m.mode}`,
    `MODE_SOURCE=${m.source}`,
    `MODE_DEFAULT_PATH=${m.defaultPath || 'none'}`,
    `AUDIT_DIR=${dirInfo.dir} (writable=${isWritableDir(dirInfo.dir)}, `
      + `lines=${stats.lines}, last_line_ts=${stats.lastTs})`,
    `KEY=${keyPath} (exists=${keys.length ? 'true' : 'false'}, `
      + `key_id=${keys.length ? keys[0].id : 'null'})`,
    `PROBE=${probe.ok ? 'ok' : 'degraded'} (version=${probe.version || 'none'})`,
    `PROBE_SUPPORTED=${probe.supported}`,
  ];
  try {
    process.stdout.write(out.join('\n') + '\n');
  } catch {
    // stdout 关闭也不能让 doctor 非零退出（它是**只读诊断**）
  }
  // P3-8：`--strict` 让 doctor 可用于自动化验收（默认行为完全不变）。
  // 判据：已挂载 **且** 有效模式为 enforce **且** 宿主判定非 unknown。
  // 只打印一行结论并用退出码表达，不改首行 MOUNTED= 契约。
  if (argv.includes('--strict')) {
    const pass = !unknown && mount.mounted === true && m.mode === 'enforce';
    let line = `STRICT=${pass ? 'pass' : 'fail'}`;
    try {
      process.stdout.write(line + '\n');
    } catch {
      /* 同 stdout 关闭：不因写失败改语义 */
    }
    if (!pass) process.exitCode = 2;
  }
}

/**
 * 探针（§7.5）：由宿主 SessionStart 钩子拉起，写 `guard-probe.jsonl` 一行。
 * 目的是证明「装的是新包、跑的是新代码」——`guard_version` 与安装版本比对。
 * 探针**绝不能**阻断会话：任何异常都吞掉，rc 恒 0，且不写派发审计。
 */
function writeProbe(input) {
  const id = hostIdentity();
  const mi = modeInfo();
  const rec = {
    ts: new Date().toISOString(),
    host: id.host,
    host_source: id.source,
    session_id: input && typeof input.session_id === 'string' ? input.session_id : '',
    guard_version: GUARD_VERSION,
    mode: mi.mode,
    mode_source: mi.source,
    mode_default_path: mi.defaultPath,
    plugin_root: resolve(join(HOOK_DIR, '..')),
  };
  try {
    const dir = auditDirInfo().dir;
    mkdirSync(dir, { recursive: true });
    appendFileSync(join(dir, 'guard-probe.jsonl'), JSON.stringify(rec) + '\n');
  } catch {
    // 探针故障不影响会话（§7.5：不得因探针破坏现有 PreToolUse 契约）
  }
}

async function main() {
  const started = Date.now();
  // --doctor：只读诊断，**先于读 stdin**（否则宿主不关 stdin 时直接挂起）
  if (process.argv.includes('--doctor')) {
    printDoctor(process.argv.slice(2));
    return;
  }
  if (process.argv.includes('--probe')) {
    const raw = await readStdin();
    let parsed = null;
    try {
      parsed = JSON.parse(raw || '{}');
    } catch {
      parsed = null;
    }
    writeProbe(parsed && typeof parsed === 'object' ? parsed : null);
    return;
  }
  const text = await readStdin();
  const mi = modeInfo();
  const m = mi.mode;
  const { shape, value: input } = classifyStdin(text);

  if (shape !== 'ok') {
    // 四种形状统一走同一条 fail-closed 通道（enforce deny / shadow 记账 / off 放行）
    if (m === 'off') return;              // 老板显式关掉：语义不变
    const record = shapeAuditRecord(text, shape, m, started);
    const gate = recordDecision(record, m);
    if (m === 'enforce') {
      emitDeny(gate.breaker
        ? breakerReason(gate)
        : `守卫无法从 PreToolUse stdin 判定派发（input_shape=${shape}，`
          + `${record.stdin_len} 字节），按 fail-closed 拒绝。`);
    }
    return;
  }

  // 首尾空白归一后精确比较（收口轮 8 · P1-2）：'" Agent"'/'"Agent "' 这类手工
  // 构造此前 rc=0 零审计直接放行，等于把带空白的派发从守卫眼皮底下溜走。大小写
  // 仍敏感（宿主 matcher 只产出三种精确写法；"agent" 等变体不可能是真派发）。
  const tool = String(input.tool_name || '').trim();
  if (!DISPATCH_TOOLS.has(tool)) return;      // 形状健全的非派发工具：零读盘零审计

  if (m === 'off') return;

  const cwd = resolve(typeof input.cwd === 'string' && input.cwd
    ? input.cwd : process.cwd());
  let whitelist;
  try {
    whitelist = loadWhitelist(cwd);
  } catch {
    whitelist = { ok: false, names: new Set(), reasonCode: 'whitelist_unreadable' };
  }
  // P1（2026-12-08）：防御性兜底——loadWhitelist 的任何实现缺陷都不得让
  // 后续 `whitelist.ok` 抛异常（那会把 fail-closed 变成「零审计 + shadow 放行」）。
  if (!whitelist || typeof whitelist !== 'object') {
    whitelist = { ok: false, names: new Set(), reasonCode: 'whitelist_unreadable' };
  }

  let result;
  if (!whitelist.ok) {
    const code = whitelist.reasonCode || 'whitelist_unreadable';
    result = { decision: 'deny', basis: 'fail_closed', reasonCode: code,
      reason: (code === 'whitelist_installed_domains_unavailable'
        ? '读不到 scripts/installed-domains.js，无法确定已装领域集合'
        : '读不到 config/experts.json 或 categories.json')
        + '，无法校验专家白名单——按 fail-closed 拒绝。' };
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
  const gate = recordDecision({
    ts: new Date().toISOString(),
    ...provenanceFields(),
    guard_version: GUARD_VERSION,
    mode: m,
    tool_name: tool,
    subagent_type_raw: typeof rawAgent === 'string' ? rawAgent : '',
    decision: effective,
    basis: result.basis,
    artifact_path: result.artifact || null,
    anchor_path: result.anchorPath || null,
    scale: result.scale || null,
    reason_code: result.reasonCode,
    input_shape: 'ok',
    stdin_len: Buffer.byteLength(text, 'utf8'),
    audit_dir_source: auditDirInfo().source,
    latency_ms: Date.now() - started,
  }, m);

  if (m === 'enforce') {
    if (gate.breaker) emitDeny(breakerReason(gate));
    else if (result.decision === 'deny') emitDeny(result.reason);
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
