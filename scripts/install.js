#!/usr/bin/env node
/**
 * ZCode Expert System - NPM 一键部署脚本（仅 ZCode 宿主）
 *
 * 固化手工验证过的完整部署流程（6 步）：
 *   1. 插件缓存目录：~/.zcode/cli/plugins/cache/zcode-plugins-official/<name>/<version>/
 *        .zcode-plugin/plugin.json        插件清单（显式声明 skills / commands / hooks）
 *        skills/<name>/...                技能本体（SKILL.md 规范化 + config + scripts + references + templates）
 *        hooks/hooks.json + *.mjs         插件级 hooks（必须放在插件根 hooks/，ZCode 只从那里加载）
 *        commands/wf/*.md                 插件级命令（manifest 声明了 commands 字段才会加载）
 *   2. 技能独立目录：~/.zcode/skills/<name>/（兼容仅扫描该目录的 ZCode 版本）
 *   2b. 命令兜底目录：~/.zcode/commands/wf/（user scope 优先于 plugin root，双保险）
 *   3. 子智能体：~/.zcode/agents/
 *        manager-<slug>.md                领域总经理（数量 = categories.json 键数）
 *        expert-<...>.md                  领域专家（数量 = experts.json 实际计数）
 *        frontmatter 只保留 name/description/color/injectAgentsMd
 *        （专家与总经理均注册为可派发子代理，总数运行时按配置实际计数，不硬编码）
 *        注意：ZCode 运行时从 <installPath>/agents/ 加载插件前缀子代理
 *              （collectPluginAgentRoots 硬编码探测），另从 ~/.zcode/agents/
 *              加载用户级裸名子代理；本脚本两侧都写（步骤 1g 与步骤 3）。
 *   4. 插件注册：~/.zcode/cli/plugins/installed_plugins.json（不注册则界面不显示）
 *   5. 运行时数据：统一落在 ~/.zcode/expert-system/context/（不写安装目录）
 *
 * ## 安全契约（P5 修复，务必保持）
 *
 * 1. **先校验、后动手**：所有前置校验（源树完整性）必须在任何 `rmSync` 之前。
 *    旧实现先删插件缓存与用户技能目录，最后才校验 agents/ 是否存在——
 *    缺 agents/ 时用户得到「旧的已删、新的没装」且无回滚。
 * 2. **删前备份、失败保留**：覆盖 `~/.zcode/skills/<name>/`（用户目录，不是缓存）
 *    前先 rename 成 `.bak-<ts>`；部署成功且自检通过后才删备份，中途失败则**保留**
 *    备份并打印路径（不自动回滚，由用户手工 rename 恢复）。
 * 3. **集合幂等**：重装时删除「旧清单有、本次源没有」的陈旧 agent。
 *    旧实现只写不删，源里删掉的专家会变成永久幽灵（清单也不记录，卸载删不掉）。
 * 4. **`--dry-run` 先看再删**：只打印将要删除的绝对路径与数量，零写入。
 * 5. **卸载清单缺失时宁可留残留**：不按 `manager-*`/`expert-*` 前缀扫，
 *    以免误删其他插件投放的同名前缀文件。
 *
 * 用法：
 *   node scripts/install.js              安装 / 升级
 *   node scripts/install.js --dry-run    只打印计划，零写入
 *   node scripts/install.js --uninstall  卸载（默认保留 guard.key / mode.default 与审计日志）
 *   node scripts/install.js --uninstall --dry-run  只打印卸载计划
 *   node scripts/install.js --uninstall --zcode|--all [--purge]
 *        --purge 连密钥、模式默认值、审计日志、context 运行时数据一并清除
 */

const fs = require('fs');
const path = require('path');
const os = require('os');
const crypto = require('crypto');
const { spawnSync } = require('child_process');
// 守卫用户级落位（mode.default / guard.key）——与 hooks/guard-dispatch.mjs
// 同口径的唯一写入口（plan v2 §4.3、§7.4）。
const guardMode = require('./guard-mode');
// 已安装领域注册表（T-1.2）：读 <hostHome>/expert-system/installed-domains.json。
// 领域菜单（selectDomains）据此预勾选「重复安装」时已装领域。
const installedDomains = require('./installed-domains');

const PLUGIN_NAME = 'zcode-expert-system';
const SKILL_NAME = 'zcode-expert-system';
const MARKETPLACE = 'zcode-plugins-official';

// ---- 图标修复（C2 注入，2026-11-23）----
//
// ZCode 桌面端插件图标的唯一来源是「插件所属 marketplace 清单条目的顶层
// icon 字段」（CLI 端 s8e 提取 → UI listing.icon），且渲染端只渲染
// `https://` 开头的完整 URL（app.asar 的 FD 校验，相对路径/file:// 一律
// 回落占位符）。官方远端清单 zcode-plugins-official（76 个插件）不含本
// 插件 → listing.icon 永远缺失 → 图标空白。
//
// 修复：本地注入一个 directory 型 marketplace（wutian122-expert-system，
// 清单条目携带 https icon），并把 installed_plugins.json 记录挂到该
// marketplace 命名空间下。插件缓存路径（installPath）不变，组件加载不受影响。
const ICON_MARKETPLACE_ID = 'wutian122-expert-system';
const ICON_MARKETPLACE_DESC =
  'Local marketplace providing the zcode-expert-system plugin listing with its icon (C2 icon fix).';
// enabledPlugins 的旧键（marketplace 切换前），部署时迁移、卸载时清理
const LEGACY_PLUGIN_ID = `${PLUGIN_NAME}@${MARKETPLACE}`;

// --dry-run：只打印计划，不动磁盘。所有写/删操作都经 guard() 收口。
const DRY_RUN = process.argv.includes('--dry-run');

// --purge：卸载时连用户运行时数据一起清理——context/、备份目录、以及守卫的
// guard.key / mode.default / 审计日志，实现「卸载后不留任何本插件数据」。
// 不加此标志时保留上述守卫与运行时数据（重装不换密钥、存量锚点不失效）。
const PURGE = process.argv.includes('--purge');

// 子代理部署在插件缓存 agents/（步骤 1g）与用户级 agents/（步骤 3），技能镜像
// 不嵌 agents/ 副本。

/** 执行一个破坏性动作；dry-run 时只打印不执行。 */
function act(label, fn) {
  if (DRY_RUN) {
    log(`  [dry-run] 将${label}`);
    return undefined;
  }
  return fn();
}

/**
 * 状态日志：陈述「某动作已完成」时必须走这里（P1，2026-11-23）。
 *
 * 病灶：旧实现把 `log('✅ 插件清单已写入…')` 写在 `if (!DRY_RUN)` 守卫**外面**——
 * 写入动作被守卫住了，但日志无条件打印。`--dry-run` 下输出与真实执行一字不差，
 * 老板/CI 无法凭日志判断是否真的落了盘；卸载侧更糟：`✅ 已按清单删除 12 个命令文件`
 * 里那个 12 其实只是「磁盘上还剩 12 个」（removeFile 在 dry-run 下不删）。
 *
 * 约定：`real` 是真实执行时会打印的那句（含 ✅）；dry-run 下自动改写成
 * 同一事实的将来时，并标注未被改动。**只用于状态陈述，不用于计划陈述**——
 * 计划陈述（`将复制 N 个…`）继续直接 log，因为它本来就不声称已完成。
 */
function done(real) {
  if (!DRY_RUN) {
    log(real);
    return;
  }
  // 真实执行时会打印的那句含 ✅；dry-run 下必须去掉 ✅ 再陈述——
  // 保留 ✅ 会让输出仍读作「已完成」。去掉后即「已按清单删除 N 个」→
  // 「【未执行】按清单删除 N 个（磁盘未改动）」，语义为将来时。
  log(`  [dry-run] 【未执行】${String(real).replace(/^✅\s*/, '')}（磁盘未改动）`);
}

/** 递归统计文件数（用于 dry-run 输出与备份校验）。 */
function countFiles(p) {
  if (!fs.existsSync(p)) return 0;
  const st = fs.statSync(p);
  if (st.isFile()) return 1;
  let n = 0;
  for (const e of fs.readdirSync(p, { withFileTypes: true })) {
    const child = path.join(p, e.name);
    n += e.isDirectory() ? countFiles(child) : 1;
  }
  return n;
}

/**
 * 删除单个文件。dry-run 时只打印，真实执行时才 rmSync。
 * 分离出来是为了让卸载路径的每一处删除都经 dry-run 收口。
 */
function removeFile(target, label) {
  if (!fs.existsSync(target)) return;
  act(`${label || '删除文件'}：${target}`, () => fs.rmSync(target, { force: true }));
}


// 项目根目录（scripts 的上一级），用 dirname 避免 ".." 字面量
const PROJECT_ROOT = path.dirname(__dirname);

// 32 领域定义（config/categories.json）：领域菜单与 --domains 校验的唯一数据源。
// 键序即菜单顺序（Object.keys 保持插入序），6 工作流域不置顶。
const CATEGORIES = (() => {
  try {
    return JSON.parse(
      fs.readFileSync(path.join(PROJECT_ROOT, 'config', 'categories.json'), 'utf8'));
  } catch (err) {
    log(`⚠️  读取 config/categories.json 失败: ${err.message}`);
    return {};
  }
})();

// 静态读取 package.json（不做动态 require）
const PKG = JSON.parse(fs.readFileSync(path.join(PROJECT_ROOT, 'package.json'), 'utf8'));

// 部署时跳过的无关目录/文件
const SKIP_NAMES = new Set([
  'node_modules', '.git', '__pycache__', '.mimosa', '.sync-tmp',
  'bs_doc.txt', '工作流.txt', 'package-lock.json',
  // 开发期产物，不随插件分发：
  // .pytest_cache 是跑测试留下的缓存，tests/ 是源码仓库的回归防线，
  // 插件运行时用不到，拷进去只会污染安装目录。
  '.pytest_cache', 'tests',
  // Python 虚拟环境（2026-12-09）：CI 与本地都可能建 `.venv`。它内部含
  // 符号链接（如 lib64 -> lib），copyDir 的 copyFileSync 会抛
  // `EISDIR: illegal operation on a directory`，导致**整次安装失败**。
  // 实测于 Jenkins 构建：40 条安装器测试因此变红。
  '.venv', 'venv', '.env',
  // SDD 开发账本：实施过程的 ledger/brief/report，属开发期证据，不随插件分发
  '.superpowers',
  // vendor/skills/zes-* 由步骤 1c' 单独部署为兄弟目录，
  // 不得被 copyDir(PROJECT_ROOT, skillDest) 整树嵌进技能目录。
  'vendor',
  // 审计/本地调查产物（修复轮 16）：`-X/` 是审计工作目录，根 `dispatch.json`
  // 是守卫的派发审计样本。两者都不是插件运行时资产，整树复制进插件缓存
  // 等于把用户审计日志搬进分发包。
  '-X', 'dispatch.json',
]);

// 运行时产物目录：相对于项目根的 POSIX 风格路径，部署时整体跳过
const SKIP_REL_PATHS = new Set([
  'context/store',
]);

// 32 个总经理的颜色映射（键与 manager-<slug>.md 的 slug 一一对应）
const MANAGER_COLORS = {
  'frontend-client': 'cyan',
  'backend-architecture': 'blue',
  'data-database': 'blue',
  'devops-operations': 'green',
  'ai-llm': 'purple',
  'embedded-iot': 'orange',
  'network-engineering': 'blue',
  'engineering-quality': 'green',
  'security-compliance': 'red',
  'data-testing': 'yellow',
  'design-creative': 'magenta',
  'marketing-growth': 'yellow',
  'paid-media': 'yellow',
  'sales-customer': 'green',
  'business-strategy': 'blue',
  'healthcare': 'red',
  'supply-chain': 'orange',
  'legal-compliance': 'red',
  'hr': 'green',
  'finance-tax': 'green',
  'academic-research': 'cyan',
  'government-public': 'blue',
  'business-support': 'yellow',
  'data-knowledge': 'cyan',
  'game-dev': 'magenta',
  'spatial-computing': 'purple',
  'gis': 'green',
  'project-management': 'blue',
  'product-management': 'cyan',
  'customer-support': 'yellow',
  'language-translation': 'cyan',
  'agent-governance': 'purple',
};

function log(msg) { console.log(msg); }

// 32 个分类 -> 颜色（专家子代理按所属分类着色，与总经理同色系）
const CATEGORY_COLORS = MANAGER_COLORS;

// 专家 id -> 分类（从 experts.json 读取，用于给专家子代理着色）
const EXPERT_CATEGORY = (() => {
  const map = {};
  try {
    const cfgPath = path.join(PROJECT_ROOT, 'config', 'experts.json');
    const data = JSON.parse(fs.readFileSync(cfgPath, 'utf8'));
    for (const e of data.experts || []) {
      if (e.id && e.category) map[e.id] = e.category;
    }
  } catch (err) {
    log(`⚠️  读取 experts.json 失败，专家子代理将使用默认颜色: ${err.message}`);
  }
  return map;
})();

/**
 * 由 agent 文件名推断其所属领域 slug（T-2.7 D-2 domain 字段）。
 *   manager-<slug>.md → slug；expert-<id>.md → EXPERT_CATEGORY[id]。
 * 无法判定（未知专家）→ null（调用方据此保守保留，不误删）。
 */
function agentFileDomain(file) {
  if (typeof file !== 'string' || !file.endsWith('.md')) return null;
  if (file.startsWith('manager-')) {
    return file.slice('manager-'.length, -'.md'.length);
  }
  if (file.startsWith('expert-')) {
    const eid = file.slice(0, -'.md'.length);
    return EXPERT_CATEGORY[eid] || null;
  }
  return null;
}

/**
 * 计算应删除的陈旧子代理（P0-2：只删上次安装清单记录过、本次不再部署的文件）。
 *
 * 旧实现遍历目标目录**全部** `.md`，`agentFileDomain() === null` 即判陈旧——
 * 会把用户自建的 `my-helper.md` 与其他插件投放的 `.md` 一起删掉（无备份）。
 * 现在：
 *   · 目录里存在但 `previousAgents` 未记录的文件一律保留；
 *   · 无法判定领域的文件保守保留（与 `agentFileDomain` 的 null 契约一致）；
 *   · 只有「清单记录过 + 本次不再部署 + 领域不在保留集」才删除。
 *
 * P0-2 返工（缺陷 A）：再加 **HEAD 语义**——源树里已删除、但清单记录过的
 * agent 必须清理，且优先于 preserveDomains。否则全量安装时
 * `preserveDomains = 注册表 32 域 ∪ 本次 32 域` 会把「源已删」的专家永久
 * 判为保留（`install.js` 步骤 3 的注释承诺落空）。
 *
 * @param {object} p
 * @param {string[]} p.existingDestFiles 目标目录现有 .md 文件名
 * @param {string[]} p.selectedFiles     本次部署的 agent 文件名
 * @param {string[]} p.previousAgents    上次 deployed-agents.json 记录的 agent
 * @param {string[]} p.preserveDomains   保留领域（注册表已装 ∪ 本次选中）
 * @param {string[]|Set<string>|null} [p.sourceSet] 本次源树 `agents/*.md` 文件名；
 *   传入时启用「源已删 → 陈旧」判定；不传（旧调用/单测）保持历史行为。
 * @returns {string[]} 应删除的文件名
 */
function computeStaleAgents({ existingDestFiles = [], selectedFiles = [],
  previousAgents = [], preserveDomains = [], sourceSet = null } = {}) {
  const selected = new Set(selectedFiles);
  const previous = new Set(previousAgents);
  const preserve = new Set(preserveDomains);
  const source = sourceSet instanceof Set ? sourceSet
    : (Array.isArray(sourceSet) ? new Set(sourceSet) : null);
  return existingDestFiles.filter((name) => {
    if (selected.has(name)) return false;   // 本次部署 → 保留
    // 源里已删 + 清单记录过 → 陈旧（HEAD 语义；优先于 preserveDomains）。
    if (source !== null && !source.has(name) && previous.has(name)) return true;
    if (!previous.has(name)) return false;  // 清单未记录 → 保留（用户/其他插件）
    const dom = agentFileDomain(name);
    if (dom === null) return false;         // 无法判定归属 → 保守保留
    return !preserve.has(dom);              // 记录过且领域不再保留 → 陈旧
  });
}

/**
 * 计算清单幽灵（P0-2 返工 · 缺陷 B）：上次清单记录过、源里已删且磁盘也
 * 不存在。这类名字不会被 computeStaleAgents 看到（它只遍历磁盘），必须在
 * 写回清单前剔除；否则 `thisPluginAgents = previous ∪ deployed − stale`
 * 会把它永久写回 deployed-agents.json。
 *
 * @param {object} p
 * @param {string[]} p.previousAgents    上次清单记录的 agent
 * @param {string[]|Set<string>|null} [p.sourceSet] 本次源树 agents/*.md
 * @param {string[]} p.existingDestFiles 目标目录现有 .md
 * @returns {string[]} 应从清单移除的幽灵条目
 */
function computeGhostAgents({ previousAgents = [], sourceSet = null,
  existingDestFiles = [] } = {}) {
  const source = sourceSet instanceof Set ? sourceSet
    : (Array.isArray(sourceSet) ? new Set(sourceSet) : null);
  if (source === null) return [];
  const existing = new Set(existingDestFiles);
  return previousAgents.filter(
    (name) => !source.has(name) && !existing.has(name));
}

/**
 * 计算「本次安装应管理的 agent 文件名」全集（P0-2-C 返工）。
 *
 * 数量校验不能只算源树侧期望（expectedSet）再与磁盘并排打印——那只是两个
 * 数字，集合差异被吞掉。预期管理集 = 旧清单 ∪ 本次部署，且领域仍在保留集：
 *   · 领域已不保留的旧条目交给 computeStaleAgents 清理，不纳入；
 *   · `agentFileDomain() === null`（用户改名/未知归属）不纳入——不得因
 *     用户改名把原文件判缺失再自愈出一个重复 agent。
 *
 * @param {object} p
 * @param {string[]} p.previousAgents  上次清单记录的 agent
 * @param {string[]} p.selectedFiles   本次部署的 agent
 * @param {string[]} p.preserveDomains 保留领域（注册表已装 ∪ 本次选中）
 * @returns {string[]} 应存在于用户级 agents/ 的受管文件
 */
function computeExpectedManagedAgents({ previousAgents = [],
  selectedFiles = [], preserveDomains = [] } = {}) {
  const preserve = new Set(preserveDomains);
  const expected = [];
  for (const name of new Set([...previousAgents, ...selectedFiles])) {
    const dom = agentFileDomain(name);
    if (dom === null) continue;        // 未知归属/用户改名 → 不纳入数量校验
    if (!preserve.has(dom)) continue;  // 领域不再保留 → stale 会清理
    expected.push(name);
  }
  return expected;
}

/**
 * 将预期管理集与磁盘/源树对账（P0-2-C 返工，纯函数便于单测）。
 *
 * 分类：
 *   · 磁盘已有 → 通过；
 *   · 磁盘缺 + 源树仍有 → heal（自愈补拷，补拷后仍需复核）；
 *   · 磁盘缺 + 源树也没有 + 本次选中 → fatal（部署残缺，硬失败）；
 *   · 磁盘缺 + 源树也没有 + 非本次选中 → drop（正式移除专家等合法路径，
 *     从清单剔除 + WARN，不阻断）。
 *
 * @param {object} p
 * @param {string[]} p.expectedManaged 预期受管文件
 * @param {string[]|Set<string>|null} [p.sourceSet] 源树 agents/*.md
 * @param {string[]} p.diskSet 用户级 agents/ 现有 .md
 * @param {string[]} p.selectedFiles 本次部署文件
 * @returns {{heal: string[], drop: string[], fatal: string[]}}
 */
function reconcileManagedAgents({ expectedManaged = [], sourceSet = null,
  diskSet = [], selectedFiles = [] } = {}) {
  const source = sourceSet instanceof Set ? sourceSet
    : new Set(sourceSet || []);
  const disk = new Set(diskSet || []);
  const selected = new Set(selectedFiles || []);
  const heal = [];
  const drop = [];
  const fatal = [];
  for (const name of new Set(expectedManaged)) {
    if (disk.has(name)) continue;
    if (source.has(name)) {
      heal.push(name);                 // 源树仍在 → 自愈
    } else if (selected.has(name)) {
      fatal.push(name);                // 本次部署的源都没有 → 部署残缺
    } else {
      drop.push(name);                 // 源已删的旧条目 → 清单剔除
    }
  }
  return { heal, drop, fatal };
}

/**
 * 提取 agent md 的 frontmatter name（剥掉包裹引号），用于「疑似改名」识别。
 * `buildAgentFile` 输出 `name: "<中文名>"`，故部署件与源件的 name 相同。
 */
function frontmatterNameOf(rawContent) {
  try {
    const { frontmatter } = parseMarkdown(rawContent);
    return String(frontmatter.name || '').replace(/^["']+|["']+$/g, '').trim();
  } catch (err) {
    return '';
  }
}

/**
 * heal 补拷前的「疑似改名」识别：原名文件在磁盘缺失，但磁盘上有一个
 * **非本插件管理**的文件与源件 frontmatter name 完全相同 → 判为用户改名。
 *
 * 命中则调用方**不补拷**（否则原名复活、与改名件重复），并把原名从清单
 * 剔除，用户改名件原样保留。只有 name 精确相同才判改名：用户自建文件
 * （name 不同）不会阻止其他文件的 heal。
 *
 * @param {object} p
 * @param {string} p.file            原名（源树文件名）
 * @param {string} p.sourceRaw       原名源文件全文
 * @param {string[]} p.unmanagedFiles 非本插件管理的磁盘文件名
 * @param {(name: string) => string} p.readFile  读取磁盘文件全文
 * @returns {string|null} 疑似改名件文件名；无命中返回 null
 */
function detectRenamedAgent({ file, sourceRaw, unmanagedFiles = [],
  readFile } = {}) {
  const srcName = frontmatterNameOf(sourceRaw);
  if (!srcName || typeof readFile !== 'function') return null;
  for (const candidate of unmanagedFiles) {
    if (candidate === file) continue;
    let candidateRaw;
    try {
      candidateRaw = readFile(candidate);
    } catch (err) {
      // 读不到（并发删除 / EISDIR / 被占用）的文件不可能是改名件：跳过，
      // 落回正常补拷。绝不让单次读取失败把整个安装器炸掉。
      continue;
    }
    if (frontmatterNameOf(candidateRaw) === srcName) return candidate;
  }
  return null;
}

/**
 * 写已安装领域注册表 ~/.zcode/expert-system/installed-domains.json（T-2.7 双清单）。
 * 原子写（tmp + rename）；格式与 installed-domains.js / installed_domains.py 同源：
 *   { version, host, domains, updatedAt }
 * dry-run 下只打印不写。
 */
function writeInstalledDomainsRegistry(host, domains, version) {
  let target;
  try {
    target = installedDomains.installedRegistryPath(host);
  } catch (err) {
    log(`⚠️  已安装领域注册表跳过（host=${host} 无法解析路径）: ${err.message}`);
    return;
  }
  if (DRY_RUN) {
    log(`  [dry-run] 将写入已安装领域注册表：${target}（${domains.length} 域）`);
    return;
  }
  try {
    fs.mkdirSync(path.dirname(target), { recursive: true });
    const payload = JSON.stringify({
      version,
      host,
      domains,
      updatedAt: new Date().toISOString(),
    }, null, 2);
    const tmp = `${target}.tmp-${process.pid}-${Date.now()}`;
    fs.writeFileSync(tmp, payload, 'utf8');
    fs.renameSync(tmp, target);
    done(`✅ 已安装领域注册表已写入: ${domains.length} 域 -> ${target}`);
  } catch (err) {
    // 双清单第二步失败：记 sync_warning，不阻断安装（verifyDeployment 会兜底报 FAIL）。
    log(`⚠️  已安装领域注册表写入失败（sync_warning，卸载/守卫将按全量兼容）: ${err.message}`);
  }
}

/**
 * 按领域计算本次要部署的 agent 文件集（T-2.4 规格 §2.4.1 过滤基准集合）。
 *
 * @param {string[]|null} domains 本次要装的领域 slug 列表。
 *   - null：注册表缺失 / 未指定 → 全量 32 域（向后兼容）。
 *   - 数组：只取这些领域的 manager + expert。
 * @returns {{files: string[], domainOf: Object<string,string>, selectedSet: Set<string>}}
 *   files     本次要部署的 agent 文件名（.md）。
 *   domainOf  agent 文件名 → 所属领域 slug（manager 的 domain=slug，
 *             expert 的 domain 由 EXPERT_CATEGORY 查得）。
 *   selectedSet 领域 slug 集合。
 */
function computeSelectedAgentFiles(domains) {
  const agentsDir = path.join(PROJECT_ROOT, 'agents');
  const allFiles = fs.existsSync(agentsDir)
    ? fs.readdirSync(agentsDir).filter((f) => f.endsWith('.md'))
    : [];
  const allSet = new Set(allFiles);
  const domainOf = {};

  const domainOfManager = (file) => file.slice('manager-'.length, -'.md'.length);
  // P2-3：兜底统一为 null（与 agentFileDomain 同口径）——未知专家不臆断归属，
  // 由调用方保守保留，不误删。
  const domainOfExpert = (file) => {
    const eid = file.slice(0, -'.md'.length);
    return EXPERT_CATEGORY[eid] || null;
  };

  // 全量兼容：注册表缺失 / 未指定领域 → 全部 agent。
  if (domains === null) {
    for (const f of allFiles) {
      if (f.startsWith('manager-')) domainOf[f] = domainOfManager(f);
      else if (f.startsWith('expert-')) domainOf[f] = domainOfExpert(f);
    }
    return {
      files: allFiles,
      domainOf,
      selectedSet: new Set(Object.keys(CATEGORIES)),
    };
  }

  const selectedSet = new Set(domains);
  const files = [];
  for (const slug of domains) {
    const def = CATEGORIES[slug];
    if (!def) continue; // 非法 slug 由 parseDomainsArg 前置拦截，这里防御性跳过
    const managerFile = `${def.manager}.md`; // def.manager 形如 "manager-<slug>"
    if (allSet.has(managerFile)) {
      files.push(managerFile);
      domainOf[managerFile] = slug;
    }
    for (const eid of def.expert_ids || []) {
      const ef = `${eid}.md`;
      if (allSet.has(ef)) {
        files.push(ef);
        domainOf[ef] = slug;
      }
    }
  }
  return { files, domainOf, selectedSet };
}

/** 递归复制目录，跳过无关文件与运行时产物 */
/**
 * 递归复制目录。
 *
 * @param {string} src   源目录
 * @param {string} dest  目标目录
 * @param {object} [opts]
 * @param {string[]} [opts.skip] 只按「文件名」排除的条目（作用于每一层）。
 *   用于 skills 镜像复制时排除 skills/ 自身，防止无限递归。
 */
function copyDir(src, dest, opts = {}) {
  const skip = new Set([...SKIP_NAMES, ...(opts.skip || [])]);
  fs.mkdirSync(dest, { recursive: true });
  for (const entry of fs.readdirSync(src, { withFileTypes: true })) {
    if (skip.has(entry.name)) continue;
    const srcPath = path.join(src, entry.name);
    const destPath = path.join(dest, entry.name);
    // 按相对路径排除运行时产物（如 context/store 下的结果 JSON）
    const rel = path.relative(PROJECT_ROOT, srcPath).split(path.sep).join('/');
    if (SKIP_REL_PATHS.has(rel)) continue;
    if (entry.isDirectory()) {
      copyDir(srcPath, destPath, opts);
    } else {
      fs.copyFileSync(srcPath, destPath);
    }
  }
}

/** 解析 markdown 的 frontmatter 与正文 */
function parseMarkdown(content) {
  const m = content.match(/^---\r?\n([\s\S]*?)\r?\n---\r?\n/);
  if (!m) return { frontmatter: {}, body: content };
  const frontmatter = {};
  for (const line of m[1].split(/\r?\n/)) {
    if (!line.includes(':')) continue;
    if (/^\s/.test(line) || line.startsWith('-')) continue;
    const idx = line.indexOf(':');
    const key = line.slice(0, idx).trim();
    const value = line.slice(idx + 1).trim().replace(/^["']|["']$/g, '');
    frontmatter[key] = value;
  }
  return { frontmatter, body: content.slice(m[0].length) };
}

/** 从正文提取第一个一级标题作为中文名 */
function extractChineseName(body, fallback) {
  const m = body.match(/^#\s+(.+)$/m);
  return m ? m[1].trim() : fallback;
}

/**
 * 把 manager-<slug>.md / expert-<id>.md 转换为 ZCode 子智能体格式。
 * ZCode 只认 name / description / color / injectAgentsMd / tools，
 * 多余的 metadata/input/output 字段会导致解析失败。
 *
 * @param {string} slugOrId   经理 slug 或专家 id（仅作兜底名称）
 * @param {string} rawContent 源 md 全文
 * @param {object} colorMap   名称/分类 -> 颜色的映射
 * @param {string} [category] 专家所属分类（决定颜色）
 */
function buildAgentFile(slugOrId, rawContent, colorMap, category) {
  const { frontmatter, body } = parseMarkdown(rawContent);
  const cnName = frontmatter.name || extractChineseName(body, slugOrId);
  const desc = (frontmatter.description || cnName).replace(/\r?\n/g, ' ').trim();
  const color =
    (category && CATEGORY_COLORS[category]) || colorMap[slugOrId] || 'blue';

  const front = [
    '---',
    `name: "${cnName}"`,
    `description: "${desc.replace(/"/g, "'")}"`,
    `color: ${color}`,
    'injectAgentsMd: true',
    '---',
    '',
  ].join('\n');

  return front + body.trim() + '\n';
}

/** 创建插件清单 */
function buildPluginManifest(version) {
  // 运行时按 categories.json + experts.json 实际计数，禁止硬编码专家/领域数量。
  const managerCount = Object.keys(CATEGORIES).length;
  const expertCount = Object.keys(EXPERT_CATEGORY).length;
  // 2026-12-09：description 优先取 package.json（唯一真值），模板仅作兜底。
  // 修前这里硬编码了「v3 - N experts in M categories」的旧文案，导致安装到
  // ZCode 缓存里的 plugin.json 与 npm 包/仓库里的描述不一致——`zcode plugins
  // list --json` 实测仍显示 3.4 时代的描述。
  let pkg = {};
  try {
    pkg = JSON.parse(fs.readFileSync(path.join(PROJECT_ROOT, 'package.json'), 'utf8'));
  } catch { /* 兜底走模板 */ }
  const templateEn =
    `ZCode Expert System v3 - ${expertCount} experts in ${managerCount} top-level categories with two-axis routing (scale -> nine-stage workflow, domain -> expert). Fuses OpenSpec + Superpowers + multi-agent + TDD.`;
  const enDesc =
    (typeof pkg.description === 'string' && pkg.description.trim()) || templateEn;
  const zhDesc =
    (pkg.description_i18n && typeof pkg.description_i18n['zh-CN'] === 'string'
      && pkg.description_i18n['zh-CN'].trim())
    || `ZCode 专家体系 v3 - ${expertCount} 位专家 / ${managerCount} 个一级大类，两轴正交路由（规模→九阶段工作流，领域→专家）。融合 OpenSpec 规格、Superpowers 纪律、多 Agent 协作与 TDD。`;
  return {
    name: PLUGIN_NAME,
    description: enDesc,
    description_i18n: {
      en: enDesc,
      'zh-CN': zhDesc,
    },
    version,
    author: { name: 'wutian122' },
    // 显式声明可执行组件：commands 没有约定发现，必须声明；
    // 子代理同样声明 agents，否则 ZCode 运行时探测不到插件内子代理。
    skills: 'skills',
    commands: 'commands',
    agents: 'agents',
    // 不要在清单里声明 hooks：ZCode 会自动发现 <pluginRoot>/hooks/hooks.json，
    // 清单再显式声明一次等于同一文件登记两遍，插件页报
    // "Duplicate plugin hooks file ignored: hooks/hooks.json"（两遍）。
    // hooks.json 只放插件根 hooks/ 即可被自动加载。
    keywords: ['expert-system', 'routing', 'agents', 'workflow', 'openspec', 'superpowers', 'tdd', 'zcode'],
  };
}

/** 简化技能 SKILL.md 的 frontmatter（ZCode 只可靠识别 name / description / version） */
function normalizeSkillMd(content) {
  const { frontmatter, body } = parseMarkdown(content);
  const name = frontmatter.name || SKILL_NAME;
  const desc = frontmatter.description || '';
  const version = frontmatter.version || '3.0.0';
  const front = [
    '---',
    `name: ${name}`,
    `description: ${desc}`,
    `version: "${version}"`,
    '---',
    '',
  ].join('\n');
  return front + body.trim() + '\n';
}

function readInstalledPlugins(file) {
  if (!fs.existsSync(file)) return { version: 1, plugins: [] };
  try {
    return JSON.parse(fs.readFileSync(file, 'utf8'));
  } catch (e) {
    // 复核修正：解析失败必须返回 null 并让调用方中止，绝不能返回空表——
    // 空表会被调用方 upsert 后写回，清空宿主里其他插件的注册条目（数据丢失）。
    log(`❌ 宿主插件注册表解析失败（${file}）：${e.message}`);
    log('   文件未被改动。请先修复或移走该文件后重试；损坏前内容可能在同目录 .bak-* 中。');
    return null;
  }
}

function writeInstalledPlugins(file, data) {
  if (fs.existsSync(file)) {
    fs.copyFileSync(file, `${file}.bak-${Date.now()}`);
  }
  // P1-15：原子写——先写临时文件再 rename，避免写一半崩溃损坏注册表。
  const tmp = `${file}.tmp-${Date.now()}`;
  try {
    fs.writeFileSync(tmp, JSON.stringify(data, null, 2), 'utf8');
    fs.renameSync(tmp, file);
  } catch (e) {
    // rename/写失败时清理 tmp，避免残留垃圾文件（对齐 installed-domains.js 兜底）。
    try { if (fs.existsSync(tmp)) fs.rmSync(tmp); } catch { /* 忽略 */ }
    throw e;
  }
}

// ---- 图标修复：本地 marketplace 注入 / 清理（C2，2026-11-23）----

/** 带时间戳备份后写 JSON（与 writeInstalledPlugins 同风格）。 */
function writeJsonWithBackup(file, data) {
  if (fs.existsSync(file)) {
    fs.copyFileSync(file, `${file}.bak-${Date.now()}`);
  }
  fs.writeFileSync(file, JSON.stringify(data, null, 2), 'utf8');
}

/**
 * 注入本地 icon marketplace（幂等）：
 *   1. 实体清单：<zcode>/cli/plugins/marketplaces/<id>/.claude-plugin/marketplace.json
 *      （directory 源刷新时 ZCode 从这里发现源清单并重写缓存）
 *   2. 根级缓存清单：<zcode>/cli/plugins/marketplaces/<id>/marketplace.json
 *      （ZCode pk 直读此文件构建 UI listing——重启即生效，无需等刷新）
 *   3. known_marketplaces.json upsert（对齐 addMarketplace 产物格式，
 *      按 id merge、保留首次 addedAt，重复部署不产生重复条目）
 *
 * 任何一步失败都只告警不中断：installed_plugins.json 注册（功能层）
 * 独立于 marketplace 注入（图标层），后者失败只损失图标。
 */
function injectIconMarketplace(zcodeDir) {
  const manifestSrc = path.join(PROJECT_ROOT, '.claude-plugin', 'marketplace.json');
  if (!fs.existsSync(manifestSrc)) {
    // 注意：这里**故意**保持告警+return——图标注入是装饰层（损失只是图标
    // 不显示），不影响 installed_plugins.json 注册与组件加载，不中断安装。
    log(`⚠️  缺 ${manifestSrc}，跳过图标 marketplace 注入（图标将不显示）`);
    return;
  }
  let manifestRaw;
  try {
    manifestRaw = fs.readFileSync(manifestSrc, 'utf8');
    const parsed = JSON.parse(manifestRaw);
    if (parsed.name !== ICON_MARKETPLACE_ID) {
      log(`⚠️  marketplace.json name=${parsed.name} 与 ICON_MARKETPLACE_ID 不符，跳过注入`);
      return;
    }
  } catch (err) {
    log(`⚠️  marketplace.json 不可解析（${err.message}），跳过注入`);
    return;
  }

  // 1+2. 实体清单 + 根级缓存清单（同内容，覆盖写 = 幂等）
  const mktDir = path.join(zcodeDir, 'cli', 'plugins', 'marketplaces', ICON_MARKETPLACE_ID);
  act(`创建本地 marketplace 目录 ${mktDir}`,
    () => fs.mkdirSync(path.join(mktDir, '.claude-plugin'), { recursive: true }));
  for (const rel of [['.claude-plugin', 'marketplace.json'], ['marketplace.json']]) {
    const dest = path.join(mktDir, ...rel);
    act(`写入 marketplace 清单 ${dest}`, () => fs.writeFileSync(dest, manifestRaw, 'utf8'));
  }

  // 3. known_marketplaces.json upsert
  const knownFile = path.join(zcodeDir, 'cli', 'plugins', 'known_marketplaces.json');
  let known = { version: 1, marketplaces: [] };
  try {
    if (fs.existsSync(knownFile)) {
      known = JSON.parse(fs.readFileSync(knownFile, 'utf8'));
    }
  } catch (err) {
    log(`⚠️  known_marketplaces.json 不可解析（${err.message}），跳过注册（图标将不显示）`);
    return;
  }
  if (!Array.isArray(known.marketplaces)) known.marketplaces = [];
  const now = new Date().toISOString();
  const entry = {
    id: ICON_MARKETPLACE_ID,
    source: { source: 'directory', path: mktDir },
    name: ICON_MARKETPLACE_ID,
    description: ICON_MARKETPLACE_DESC,
    addedAt: now,
    lastUpdated: now,
    pluginCount: 1,
  };
  const idx = known.marketplaces.findIndex((m) => m && m.id === ICON_MARKETPLACE_ID);
  if (idx >= 0) {
    const old = known.marketplaces[idx];
    known.marketplaces[idx] = { ...old, ...entry, addedAt: old.addedAt || now };
  } else {
    known.marketplaces.push(entry);
  }
  act(`更新 known_marketplaces.json（upsert ${ICON_MARKETPLACE_ID}）`,
    () => writeJsonWithBackup(knownFile, known));

  // 4. enabledPlugins 键迁移：旧官方命名空间键 → 新 marketplace 键。
  //    config.json 是 ZCode 主配置：不存在或损坏时只告警，绝不重建/覆盖。
  const configFile = path.join(zcodeDir, 'cli', 'config.json');
  try {
    if (fs.existsSync(configFile)) {
      const config = JSON.parse(fs.readFileSync(configFile, 'utf8'));
      const ep = config.plugins && config.plugins.enabledPlugins;
      if (ep && typeof ep === 'object') {
        const hadLegacy = LEGACY_PLUGIN_ID in ep;
        const hadNew = `${PLUGIN_NAME}@${ICON_MARKETPLACE_ID}` in ep;
        if (hadLegacy || hadNew) {
          // P2-2（2026-12-06）：双键并存时 new 优先，保留用户新键。
          // 旧实现 `hadLegacy ? ep[legacy] : (ep[new] ?? true)` 在双键并存
          // （legacy=false, new=true）时 hadLegacy 优先，把用户显式启用的
          // 新键翻回 false。改为 hadNew 为 true 用新键值，否则用 legacy 值。
          const newKey = `${PLUGIN_NAME}@${ICON_MARKETPLACE_ID}`;
          const value = hadNew ? ep[newKey] : ep[LEGACY_PLUGIN_ID];
          delete ep[LEGACY_PLUGIN_ID];
          ep[newKey] = value === false ? false : true;
          act(`迁移 enabledPlugins 键到 ${PLUGIN_NAME}@${ICON_MARKETPLACE_ID}`,
            () => writeJsonWithBackup(configFile, config));
        }
      }
    }
  } catch (err) {
    log(`⚠️  config.json 键迁移失败（${err.message}）；插件可能显示为禁用，`
      + `请在 ZCode 设置里手动启用`);
  }
  done(`✅ 图标 marketplace 已注入: ${ICON_MARKETPLACE_ID}（listing.icon → https CDN）`);
}

/** 卸载侧对称清理：known 条目、marketplace 目录、enabledPlugins 键。 */
function removeIconMarketplace(zcodeDir) {
  // known_marketplaces.json：按 id 移除
  const knownFile = path.join(zcodeDir, 'cli', 'plugins', 'known_marketplaces.json');
  try {
    if (fs.existsSync(knownFile)) {
      const known = JSON.parse(fs.readFileSync(knownFile, 'utf8'));
      if (Array.isArray(known.marketplaces)) {
        const before = known.marketplaces.length;
        known.marketplaces = known.marketplaces.filter((m) => !m || m.id !== ICON_MARKETPLACE_ID);
        if (known.marketplaces.length !== before) {
          act(`从 known_marketplaces.json 移除 ${ICON_MARKETPLACE_ID}`,
            () => writeJsonWithBackup(knownFile, known));
        }
      }
    }
  } catch (err) {
    log(`⚠️  known_marketplaces.json 清理失败（${err.message}），保留现场`);
  }

  // marketplace 目录整体删除（本脚本写入的专用目录，整删安全）
  const mktDir = path.join(zcodeDir, 'cli', 'plugins', 'marketplaces', ICON_MARKETPLACE_ID);
  removePath(mktDir, `删除本地 marketplace 目录 ${mktDir}`);

  // enabledPlugins：精确删除本插件两个命名空间键，不碰其他插件
  const configFile = path.join(zcodeDir, 'cli', 'config.json');
  try {
    if (fs.existsSync(configFile)) {
      const config = JSON.parse(fs.readFileSync(configFile, 'utf8'));
      const ep = config.plugins && config.plugins.enabledPlugins;
      if (ep && typeof ep === 'object') {
        const keys = [`${PLUGIN_NAME}@${ICON_MARKETPLACE_ID}`, LEGACY_PLUGIN_ID];
        const present = keys.filter((k) => k in ep);
        if (present.length > 0) {
          for (const k of present) delete ep[k];
          act(`从 enabledPlugins 移除 ${present.join(', ')}`,
            () => writeJsonWithBackup(configFile, config));
        }
      }
    }
  } catch (err) {
    log(`⚠️  config.json 清理失败（${err.message}），保留现场`);
  }
}

// 已移除宿主（Claude Code / Qoder）的废弃 hooks 文件名。源树里已物理删除
// （2026-12-07），但**旧安装器曾把它们复制进插件缓存**——重装时仍要按此
// 清单清理缓存里的历史残留，否则 ZCode 会持续报 "Duplicate plugin hooks
// file ignored" 告警。只用于清理，不再用于过滤源目录。
const DEPRECATED_HOOK_FILES = ['claude-hooks.json', 'qoder-hooks.json'];

// 插件级 hooks 运行时三件套：hooks.json 引用两个 .mjs，缺一即守卫失效。
const HOOK_RUNTIME_FILES = [
  'hooks/hooks.json',
  'hooks/guard-dispatch.mjs',
  'hooks/prepend-global-rules-reminder.mjs',
];

/**
 * 计算 `<pluginRoot>/hooks/` 应复制的文件名（P0-1：旧实现只复制
 * hooks.json，hooks.json 引用的两个 .mjs 不落地 → 守卫静默失效）。
 * 纯函数，供安装器与回归测试共用；目录项是否常规文件由调用方 stat 判定。
 *
 * 2026-12-07：废弃 hooks 文件已从源树物理删除，本函数不再需要黑名单过滤
 * （缓存侧的历史残留由 install() 用 DEPRECATED_HOOK_FILES 单独清理）。
 */
function selectHookFiles(files) {
  return (Array.isArray(files) ? files : [])
    .filter((file) => typeof file === 'string');
}

/**
 * 校验插件级 hooks 运行时三件套是否齐全，返回缺失的相对路径（空数组即通过）。
 * 只对插件缓存那一份调用：技能镜像有意 skip hooks（见 1b），不含该目录。
 */
function checkHookRuntime(root) {
  return HOOK_RUNTIME_FILES.filter(
    (rel) => !fs.existsSync(path.join(root, rel)));
}

/**
 * 校验源树 agents 与 config/experts.json 的一致性（防 config 漂移静默）。
 *
 * `EXPERT_CATEGORY` 由 experts.json 运行时生成；若某专家 id 从 experts.json
 * 丢失，`agentFileDomain()` 返回 null → 下游 computeExpectedManagedAgents
 * 静默排除 → 该 agent 文件缺失永不报错。这里在任何 rmSync 之前把漂移变成
 * 预检失败。id 自带 `expert-` 前缀：文件名去 `.md` 即 id，**不去前缀**。
 * 用 hasOwnProperty 而非 `in`，避免原型链键（constructor 等）被当成已注册。
 */
function checkAgentExpertConsistency(root) {
  const problems = [];
  let files = [];
  try {
    files = fs.readdirSync(path.join(root, 'agents'));
  } catch (err) {
    return problems;
  }
  const has = Object.prototype.hasOwnProperty;
  for (const f of files) {
    if (!f.startsWith('expert-') || !f.endsWith('.md')) continue;
    const id = f.slice(0, -'.md'.length);
    if (!has.call(EXPERT_CATEGORY, id)) {
      problems.push(`agents/${f} 的专家 id 不在 config/experts.json`);
    }
  }
  for (const slug of Object.keys(CATEGORIES)) {
    for (const id of (CATEGORIES[slug].expert_ids || [])) {
      if (!has.call(EXPERT_CATEGORY, id)) {
        problems.push(`${slug}.expert_ids 的 ${id} 不在 config/experts.json`);
      }
    }
  }
  // 名单为空/不可读时，逐条报出会有 331 条噪音且没有一条直指根因——
  // 折叠成一条。只在确有不一致时折叠：零专家的合法形态仍返回空数组。
  if (problems.length && !Object.keys(EXPERT_CATEGORY).length) {
    return ['config/experts.json 的 experts 名单为空或不可读，无法与 agents/ 对账'];
  }
  return problems;
}

/**
 * 部署副本必须存在的运行时组件（相对技能根）。
 *
 * 这些不是「锦上添花」：`scripts/workflow_check.py` 是 `/wf:*` 命令的机械
 * 核对入口（含 dispatch 派发证据门禁），`config/categories.json` 的 32 类
 * description 是域路由的语义画像，`templates/` 是账本/派发单/报告模板，
 * `references/` 是九阶段与角色说明。缺任何一项，部署出来的都是残件。
 *
 * 不列 `bin`/`context`：ZCode 技能目录在步骤 1c 主动剔除 `bin`，
 * `context/` 是运行时数据目录（按宿主隔离，随使用生成）。
 *
 * `hooks` 只在插件缓存那一份校验（verifyDeployment 的 hooksRoot 参数）：
 * 技能镜像与用户技能目录有意不嵌 hooks/，不能按同一清单要求它们。
 */
const RUNTIME_COMPONENTS = [
  'scripts/workflow_check.py',
  'config/categories.json',
  'config/experts.json',
  'config/workflow.json',
  'templates',
  'references',
  'agents',
  'hooks',
  'commands',
  'SKILL.md',
  'zcode_dev_workflow.py',
  'zcode_expert_system.py',
  'skill_entry.py',
];

/**
 * 校验 `<root>/config/categories.json`：必须 32 类且每类 description 可读。
 * 返回问题列表（空数组即通过），供预检与部署后校验共用。
 */
function checkCategoriesProfile(root) {
  const file = path.join(root, 'config', 'categories.json');
  if (!fs.existsSync(file)) return [`缺 config/categories.json：${file}`];
  let data;
  try {
    data = JSON.parse(fs.readFileSync(file, 'utf8'));
  } catch (err) {
    return [`config/categories.json 不是合法 JSON：${err.message}`];
  }
  if (!data || typeof data !== 'object' || Array.isArray(data)) {
    return ['config/categories.json 顶层必须是对象（分类名 → 分类定义）'];
  }
  const problems = [];
  const keys = Object.keys(data);
  if (keys.length !== 32) {
    problems.push(`config/categories.json 分类数 ${keys.length}（应为 32）`);
  }
  const noDesc = keys.filter(
    (k) => !data[k] || !String(data[k].description || '').trim());
  if (noDesc.length) {
    problems.push(
      `config/categories.json 有 ${noDesc.length} 个分类缺 description`
      + `（域路由画像会失效）：${noDesc.slice(0, 6).join(', ')}`);
  }
  return problems;
}

/**
 * 部署后校验：缺运行时组件即报错退出，**不得只告警**。
 *
 * 只警告的旧形态让「装上了但 /wf:* 跑不起来」成为静默失败——用户看到的是
 * 「部署完成」。这里 rc=1，让失败可见、可回滚。
 */
function verifyDeployment(root, label, domains = null, opts = {}) {
  if (DRY_RUN) return;
  // 技能镜像不嵌 agents/ 副本，故不校验技能镜像内的 agents 组件。
  // hooks 只部署在插件根（1b 的技能镜像 skip hooks），由调用方用 hooksRoot
  // 指向插件根；未传时不校验（用户技能目录本来就没有 hooks/）。
  const hooksRoot = opts.hooksRoot || null;
  const components = RUNTIME_COMPONENTS.filter((rel) => {
    if (rel === 'agents') return false;
    if (rel === 'hooks') return hooksRoot !== null;
    return true;
  });
  const problems = [];
  for (const rel of components) {
    const base = rel === 'hooks' ? hooksRoot : root;
    if (!fs.existsSync(path.join(base, rel))) problems.push(`缺 ${rel}`);
  }
  if (hooksRoot !== null) {
    // 只查 hooks 目录存在抓不到「只复制了 hooks.json」的回归——必须显式
    // 断言 hooks.json 与它引用的两个 .mjs 同时落地。
    problems.push(...checkHookRuntime(hooksRoot).map((rel) => `缺 ${rel}`));
  }
  problems.push(...checkCategoriesProfile(root));

  // T-2.9：按 domains 动态校验部署侧 agents 数 == 选中领域 (1+expert_count) 之和；
  // 未选领域（domains=null 全量）不校验（避免与 363 硬编码混淆）。
  if (domains !== null) {
    const agentsDir = path.join(root, 'agents');
    if (fs.existsSync(agentsDir)) {
      const expected = computeSelectedAgentFiles(domains).files.length;
      const actual = fs.readdirSync(agentsDir)
        .filter((f) => f.endsWith('.md')).length;
      if (actual !== expected) {
        problems.push(`部署侧 agents 数量 ${actual} 与选中领域预期 ${expected} 不符`);
      }
    }
  }

  if (problems.length) {
    log(`❌ ${label}部署校验失败：${root}`);
    for (const p of problems) log(`   · ${p}`);
    log('   部署不完整：/wf:* 命令、类目画像、模板或参考文档会落空。请修复源树后重装。');
    // P1-17 最小修复：失败时提示备份位置，便于手工恢复（自动回滚待老板定）。
    // 文案按场景区分：技能目录/用户数据有 .bak 备份；插件缓存目录无备份（removePath 直删）。
    log('   如有 .bak-<时间戳> 备份（技能目录/用户数据），可手工 rename 回滚；无备份则修复源树后重装。');
    process.exit(1);
  }
  done(`✅ ${label}部署校验通过：workflow_check / categories(32 类) / templates / references 均在位`);
}

/**
 * 预检：在**任何** rmSync 之前确认源树完整。
 *
 * 缺陷 #17 的根因就是这一步缺失——旧实现先删再说，缺文件时才抛错，
 * 用户得到「旧的已删、新的没装」且无回滚。这里把所有前置条件集中检查，
 * 任一不满足即抛错，此时磁盘零改动。
 *
 * v3.2.5 扩展：运行时组件（`scripts/workflow_check.py`、`config/categories.json`、
 * `templates/`、`references/`）也在预检内核对。此前只查 agents 数量，
 * 这些文件缺失时安装器仍打印「部署完成」——用户拿到的是 `/wf:*` 命令
 * 与类目画像都跑不起来的插件。
 */
function preflight(domains = null) {
  const problems = [];

  const pkgPath = path.join(PROJECT_ROOT, 'package.json');
  let pkg = null;
  try {
    pkg = JSON.parse(fs.readFileSync(pkgPath, 'utf8'));
  } catch (err) {
    problems.push(`package.json 不可读或不是合法 JSON：${err.message}`);
  }

  for (const rel of ['SKILL.md', 'config', 'agents', 'commands']) {
    const p = path.join(PROJECT_ROOT, rel);
    if (!fs.existsSync(p)) problems.push(`缺 ${rel}：${p}`);
  }

  // v3.2.5：部署后必须存在的运行时组件，源树缺一个就不得开始删除。
  for (const rel of [
    'templates', 'references', 'hooks',
    'scripts/workflow_check.py',
    'zcode_dev_workflow.py', 'zcode_expert_system.py', 'skill_entry.py',
  ]) {
    const p = path.join(PROJECT_ROOT, rel);
    if (!fs.existsSync(p)) problems.push(`缺 ${rel}：${p}`);
  }
  // P0-1 加固：`hooks` 目录存在不代表三件套齐全。旧实现只查目录，源树缺
  // `.mjs` 时先 `removePath(pluginRoot)` 删掉旧缓存，直到 verifyDeployment
  // 才 exit(1)——留下「旧的已删、新的残件」半装状态。预检必须覆盖
  // hooks.json 引用的两个 .mjs，失败发生在任何 rmSync 之前。
  problems.push(...checkHookRuntime(PROJECT_ROOT).map(
    (rel) => `缺 ${rel}：${path.join(PROJECT_ROOT, rel)}`));
  problems.push(...checkCategoriesProfile(PROJECT_ROOT));

  for (const rel of [
    'scripts/sdd/sdd-workspace',
    'scripts/sdd/task-brief',
    'scripts/sdd/review-package',
  ]) {
    const p = path.join(PROJECT_ROOT, rel);
    if (!fs.existsSync(p)) problems.push(`缺 ${rel}：${p}`);
  }

  // vendored 技能资产：仅当源树含 vendor/ 时才强制校验其中的具体文件。
  // 1c' 步骤本身也是 if (fs.existsSync(vendoredSkillsRoot)) 保护的——
  // 没 vendored 就不部署，也不应强制要求这些文件（避免误杀不含 vendored 的源树）。
  const vendoredSkillsRoot = path.join(PROJECT_ROOT, 'vendor', 'skills');
  if (fs.existsSync(vendoredSkillsRoot)) {
    for (const rel of [
      'vendor/skills/LICENSE',
      'vendor/skills/PROVENANCE.md',
      'vendor/skills/zes-brainstorming/SKILL.md',
      'vendor/skills/zes-writing-plans/SKILL.md',
      'vendor/skills/zes-sdd/SKILL.md',
      'vendor/skills/zes-tdd/SKILL.md',
      'vendor/skills/zes-verification/SKILL.md',
      'vendor/skills/zes-code-review/SKILL.md',
      'vendor/skills/zes-receiving-review/SKILL.md',
      'vendor/skills/zes-finishing/SKILL.md',
      'vendor/skills/zes-systematic-debugging/SKILL.md',
    ]) {
      const p = path.join(PROJECT_ROOT, rel);
      if (!fs.existsSync(p)) problems.push(`缺 ${rel}：${p}`);
    }
  }

  const agentsDir = path.join(PROJECT_ROOT, 'agents');
  if (fs.existsSync(agentsDir)) {
    const mds = fs.readdirSync(agentsDir).filter((f) => f.endsWith('.md'));
    if (mds.length === 0) problems.push(`agents/ 下没有任何 .md 文件：${agentsDir}`);
    // T-2.9：源树全量 + 选中领域文件齐全（双重校验，先于任何 rmSync）。
    // 源树始终是全量 32/331（--domains 只影响部署写哪些，不裁剪源树）；
    // 子集安装时额外校验选中领域的 manager + expert 文件在源树中齐全。
    // 注意：直接按 CATEGORIES 定义核对（computeSelectedAgentFiles 只收已存在
    // 文件，无法发现缺失），否则缺文件会静默少装。
    if (domains !== null) {
      const sourceSet = new Set(mds);
      const missing = [];
      for (const slug of domains) {
        const def = CATEGORIES[slug];
        if (!def) continue; // 非法 slug 由 parseDomainsArg 前置拦截
        const mgr = `${def.manager}.md`;
        if (!sourceSet.has(mgr)) missing.push(mgr);
        for (const eid of def.expert_ids || []) {
          const ef = `${eid}.md`;
          if (!sourceSet.has(ef)) missing.push(ef);
        }
      }
      if (missing.length) {
        problems.push(
          `源树缺少选中领域的 agent（preflight）：${missing.slice(0, 6).join(', ')}`
          + (missing.length > 6 ? ` 等 ${missing.length} 个` : ''));
      }
    }
  }

  const expertsPath = path.join(PROJECT_ROOT, 'config', 'experts.json');
  if (fs.existsSync(expertsPath)) {
    try {
      JSON.parse(fs.readFileSync(expertsPath, 'utf8'));
    } catch (err) {
        problems.push(`config/experts.json 不是合法 JSON：${err.message}`);
      }
    }
  // agents ↔ experts.json 一致性：漂移必须早于任何 rmSync 失败。
  problems.push(...checkAgentExpertConsistency(PROJECT_ROOT));

  if (problems.length) {
    const err = new Error('预检失败，未改动任何文件：\n  - ' + problems.join('\n  - '));
    err.isPreflight = true;
    throw err;
  }
  return pkg;
}

/** 删除一个目录/文件；dry-run 时只报告规模。 */
function removePath(target, label) {
  if (!fs.existsSync(target)) return;
  act(`${label}：${target}（${countFiles(target)} 个文件）`,
    () => fs.rmSync(target, { recursive: true, force: true }));
}

/**
 * 安全加固 A（2026-12-07，安全审计建议）：校验版本号格式。
 *
 * `version` 取自 `package.json`，随后被拼进 `pluginRoot` 并交给
 * `removePath`（recursive 删除）。当前无格式断言——若版本号误填为
 * `3.4.0/../..`，删除目标会越出插件缓存目录。篡改者需先能改
 * `package.json`（同包同源，无提权收益），故属纵深防御而非漏洞。
 *
 * @returns {string|null} 合法时返回规范化后的版本号，非法返回 null
 */
function normalizeVersion(raw) {
  const text = String(raw == null ? '' : raw).trim();
  if (!/^\d+\.\d+\.\d+(?:-[0-9A-Za-z.-]+)?$/.test(text)) return null;
  return text;
}

/**
 * 安全加固 A 配套：确认 child 落在 parent 之内（防 `..` 逃逸）。
 * 两边都先 resolve 再比较，Windows 下大小写不敏感。
 */
function isWithinDir(parent, child) {
  const base = path.resolve(parent);
  const target = path.resolve(child);
  const norm = (p) => (process.platform === 'win32' ? p.toLowerCase() : p);
  const b = norm(base);
  const t = norm(target);
  if (t === b) return true;
  return t.startsWith(b.endsWith(path.sep) ? b : b + path.sep);
}

/**
 * 安全加固 B（2026-12-07，安全审计建议）：安装清单里的 agent 文件名
 * 必须是单纯文件名。
 *
 * `deployed-agents.json` 的 `file` 字段被直接 `path.join(agentsDest, name)`
 * 用于删除/归档。清单若被手工改坏或损坏（含 `..` 或路径分隔符），
 * 卸载可能触及 agents 目录之外。文件名本就只能是 basename，加此断言
 * 不改变合法行为。
 */
function isSafeAgentFileName(name) {
  if (typeof name !== 'string' || !name) return false;
  if (name === '.' || name === '..') return false;
  if (name.includes('/') || name.includes('\\')) return false;
  return path.basename(name) === name;
}

/**
 * P1-18：清理插件缓存父目录下除当前 version 外的所有旧版本子目录。
 *
 * 旧实现只 removePath(pluginRoot)（pluginRoot 含 version），旧版本目录残留，
 * guard pluginGuardFiles 枚举所有版本子目录 → 旧版 .mjs 让 doctor 仍报
 * MOUNTED=true。这里统一清掉所有非当前 version 的版本子目录；DRY_RUN 下
 * 只打印不删。非目录条目与不可读目录不阻断。
 */
function cleanOldVersionDirs(pluginBase, version) {
  if (DRY_RUN) {
    log(`  [dry-run] 将清理 ${pluginBase} 下除 ${version} 外的旧版本目录`);
    return;
  }
  if (!fs.existsSync(pluginBase)) return;
  for (const name of fs.readdirSync(pluginBase)) {
    if (name === version) continue;
    const oldRoot = path.join(pluginBase, name);
    try {
      if (fs.statSync(oldRoot).isDirectory()) {
        removePath(oldRoot, `清理旧版本缓存 ${name}`);
      }
    } catch { /* 旧版本目录不可读不阻断 */ }
  }
}

/**
 * 覆盖/删除目录前的「用户数据」判定——**内容级**（轮 15 · P2-B）。
 *
 * 旧实现 `hasUserFiles` 只比顶层文件名：用户对插件文件（如
 * `references/stage-S1-design.md`）的**原地修改**在重装生成备份后被判
 * 「无用户文件」而自动 rmSync——用户改的那一行连同备份一起消失。
 *
 * 新口径：以**当前安装源**为基准逐文件比对（size 先筛、相等再比 sha256）。
 * 判定基准 = 安装器真实写进技能目录的那棵树，即把 `PROJECT_ROOT` 按
 * 步骤 1b/1c/1d 的同一套变换复现一遍：
 *   · 每层跳过 `SKIP_NAMES`，深层再跳过 `SKIP_REL_PATHS`（如 context/store）；
 *   · 顶层剔除 `SKILL_OUTPUT_REMOVED`（package.json / .zcode-plugin / bin /
 *     observability.py）；
 *   · `scripts/install.js`、`scripts/_deploy_run_tmp.js` 不随部署；
 *   · 顶层 `SKILL.md` 按 `normalizeSkillMd` 规范化后再比（否则每个纯副本
 *     都会被判「内容不同」，空备份永久清不掉）。
 * 变换规则与安装代码同源，复制规则改了这里自然跟上（轮 14 · P1-2 的教训）。
 *
 * 判定结果：备份里存在「多余文件」（源树没有）或「内容不同」（源树有但内容
 * 变了）即视为用户修改；源树读不到 / 文件读不到 → 保守判「有用户数据」。
 */
const SKILL_OUTPUT_REMOVED = new Set(['package.json', '.zcode-plugin', 'bin',
  'observability.py']);

const INSTALL_SOURCE_SKIP_REL = new Set(['scripts/install.js',
  'scripts/_deploy_run_tmp.js']);

function sha256(buf) {
  return crypto.createHash('sha256').update(buf).digest('hex');
}

// 安装源参考树：rel(posix) → sha256，整个进程只建一次。
let REFERENCE_TREE = null;

function referenceTree() {
  if (REFERENCE_TREE) return REFERENCE_TREE;
  const map = new Map();
  let readable = true;
  const walk = (dir, relPrefix) => {
    let entries;
    try {
      entries = fs.readdirSync(dir, { withFileTypes: true });
    } catch {
      readable = false;
      return;
    }
    for (const entry of entries) {
      if (SKIP_NAMES.has(entry.name)) continue;
      const rel = relPrefix ? `${relPrefix}/${entry.name}` : entry.name;
      if (SKIP_REL_PATHS.has(rel) || INSTALL_SOURCE_SKIP_REL.has(rel)) continue;
      if (!relPrefix && SKILL_OUTPUT_REMOVED.has(entry.name)) continue;
      const abs = path.join(dir, entry.name);
      if (entry.isDirectory()) {
        walk(abs, rel);
        continue;
      }
      if (!entry.isFile()) continue;
      let buf;
      try {
        buf = fs.readFileSync(abs);
      } catch {
        readable = false;
        continue;
      }
      if (rel === 'SKILL.md') {
        buf = Buffer.from(normalizeSkillMd(buf.toString('utf8')), 'utf8');
      }
      map.set(rel, { size: buf.length, digest: sha256(buf) });
    }
  };
  walk(PROJECT_ROOT, '');
  REFERENCE_TREE = { map, readable: readable && map.size > 0 };
  return REFERENCE_TREE;
}

/**
 * 检查目录里是否有「用户数据」：返回 { hasUserFiles, reasons, unverified }。
 *
 * 安装侧（backupDir）、卸载侧（步骤 3 在用目录 / 步骤 5a 备份清理）共用
 * 同一判定——三处口径必须一字不差，否则会出现「一处判定有用户文件而保留、
 * 另一处却按另一套规则当垃圾删掉」的数据销毁路径。
 * 参考树不可用 / 目录读不到 → hasUserFiles=true（宁可不删）。
 */
function inspectUserFiles(dir) {
  const ref = referenceTree();
  if (!ref.readable) {
    return { hasUserFiles: true, unverified: true,
      reasons: ['安装源不可读，无法比对（保守保留）'] };
  }
  const reasons = [];
  let unverified = false;
  const walk = (abs, relPrefix) => {
    let entries;
    try {
      entries = fs.readdirSync(abs, { withFileTypes: true });
    } catch {
      unverified = true;
      reasons.push(`无法读取：${relPrefix || '.'}`);
      return;
    }
    for (const entry of entries) {
      const rel = relPrefix ? `${relPrefix}/${entry.name}` : entry.name;
      const child = path.join(abs, entry.name);
      if (entry.isDirectory()) {
        walk(child, rel);
        continue;
      }
      if (!entry.isFile()) {          // 符号链接等非常规条目：一律按用户数据
        reasons.push(`多余文件（非常规）：${rel}`);
        continue;
      }
      if (!ref.map.has(rel)) {
        reasons.push(`多余文件：${rel}`);
        continue;
      }
      const expect = ref.map.get(rel);
      let stat;
      try {
        stat = fs.statSync(child);
      } catch {
        unverified = true;
        reasons.push(`无法读取：${rel}`);
        continue;
      }
      // size 先筛：不等即判「内容不同」，省掉一次读盘+哈希。
      // 修复轮 16 · P2-2：SKILL.md 也恢复 size 预筛——期望字节是**源侧规范化
      // 后**的长度，live 侧比的是原始字节长度（不再先 normalize live）。
      if (stat.size !== expect.size) {
        reasons.push(`内容不同：${rel}`);
        continue;
      }
      let buf;
      try {
        buf = fs.readFileSync(child);
      } catch {
        unverified = true;
        reasons.push(`无法读取：${rel}`);
        continue;
      }
      // 修复轮 16 · P2-2：live 侧**只读原始字节**。旧实现对 live SKILL.md 也
      // 跑 normalizeSkillMd，老板新加进 frontmatter 的字段被抹平 → 误判
      // 「无改动」并连备份一起清掉。期望值已在 referenceTree 侧规范化，
      // 这里必须逐字节比（源 = 规范化后字节，live = 磁盘原文）。
      if (sha256(buf) !== expect.digest) reasons.push(`内容不同：${rel}`);
    }
  };
  walk(dir, '');
  return { hasUserFiles: reasons.length > 0, unverified, reasons };
}

/** 兼容包装：只看布尔。 */
function hasUserFiles(dir) {
  return inspectUserFiles(dir).hasUserFiles;
}

function backupDir(target) {
  if (!fs.existsSync(target)) return null;
  const bak = `${target}.bak-${Date.now()}`;
  act(`备份 ${target} → ${bak}`, () => fs.renameSync(target, bak));
  if (DRY_RUN) return { path: null, hasUserFiles: false, reasons: [] };

  const verdict = inspectUserFiles(bak);
  return { path: bak, hasUserFiles: verdict.hasUserFiles, reasons: verdict.reasons };
}

/** 用户数据证据的一句话摘要（日志用，避免刷屏）。 */
function userDataHint(reasons) {
  const shown = (reasons || []).slice(0, 3).join('；');
  const more = (reasons || []).length > 3 ? `；等 ${reasons.length} 处` : '';
  return shown + more;
}

// ---------- commands / agents 的归档备份区（修复轮 16 · P2-3）----------
//
// 统一口径（覆盖与按清单删除共用）：先与「源期望内容」逐字节比，内容不同
// = 老板改过 → 移入 `<hostHome>/expert-system/backups/<host>-<kind>-<ts>/<相对
// 路径>` 保留并打印路径；内容相同 → 直接覆盖/删除，不产生备份垃圾。
// `--purge` 才连备份区一起删（ZCode 侧即整个 expert-system/ 目录）。
// 时间戳按进程固定：同一次安装/卸载的所有归档落进同一个 `<kind>` 目录。
const ARCHIVE_STAMP = new Date().toISOString().replace(/[:.]/g, '-');

function archiveRoot(zcodeDir, kind) {
  return path.join(zcodeDir, 'expert-system', 'backups',
    `zcode-${kind}-${ARCHIVE_STAMP}`);
}

/**
 * 内容与期望不同 → 把 dest 移入归档区（保留相对路径）。
 *
 * @returns {string|null} 归档后的绝对路径；文件不存在或内容相同 → null
 * @throws 读不到现有文件时抛出（**不得无备份覆盖**，宁可直接失败）
 */
function archiveIfChanged(dest, expectedBuf, { zcodeDir, kind, rel }) {
  if (!fs.existsSync(dest)) return null;
  let current;
  try {
    current = fs.readFileSync(dest);
  } catch (err) {
    throw new Error(
      `无法读取待覆盖的 ${kind} 文件（拒绝无备份覆盖）：${dest}：${err.message}`);
  }
  if (current.equals(expectedBuf)) return null;
  const target = path.join(archiveRoot(zcodeDir, kind), rel);
  act(`备份被改动的 ${kind} 文件 ${rel} → ${target}`, () => {
    fs.mkdirSync(path.dirname(target), { recursive: true });
    fs.renameSync(dest, target);
  });
  if (!DRY_RUN) {
    log(`  备份被改动的 ${kind} 文件（内容与安装源不同）：${target}`);
  }
  return target;
}

/** 源树里某个 agents/*.md 对应的期望部署内容（渲染后）；源里没有 → null。 */
const EXPECTED_AGENT_CACHE = new Map();

function expectedAgentContent(fileName) {
  if (EXPECTED_AGENT_CACHE.has(fileName)) return EXPECTED_AGENT_CACHE.get(fileName);
  const srcFile = path.join(PROJECT_ROOT, 'agents', fileName);
  let rendered = null;
  if (fs.existsSync(srcFile)) {
    try {
      const raw = fs.readFileSync(srcFile, 'utf8');
      if (fileName.startsWith('manager-')) {
        rendered = buildAgentFile(
          fileName.slice('manager-'.length, -'.md'.length), raw, MANAGER_COLORS);
      } else if (fileName.startsWith('expert-')) {
        const eid = fileName.slice(0, -'.md'.length);
        rendered = buildAgentFile(
          eid, raw, CATEGORY_COLORS, EXPERT_CATEGORY[eid] || 'business-support');
      }
    } catch {
      rendered = null;
    }
  }
  EXPECTED_AGENT_CACHE.set(fileName, rendered);
  return rendered;
}

/**
 * 清理历史 `.bak-*` 侧车备份（P3-2 旧实现无条件删）——**内容级**：
 * 只有与当前安装源渲染结果逐字节一致的「纯插件副本」才自动清理；
 * 含用户改动、或无法与源比对的一律保留并打印（修复轮 16 · P2-3 ③）。
 */
function cleanupAgentSidecars(agentsDir, baseName) {
  let names;
  try {
    names = fs.readdirSync(agentsDir).filter(n => n.startsWith(`${baseName}.bak-`));
  } catch {
    return;
  }
  if (!names.length) return;
  const expected = expectedAgentContent(baseName);
  for (const old of names) {
    const p = path.join(agentsDir, old);
    if (expected === null) {
      log(`  保留旧备份 ${old}（无法与安装源比对，按用户数据保留）`);
      continue;
    }
    let content;
    try {
      content = fs.readFileSync(p, 'utf8');
    } catch {
      continue;
    }
    if (content !== expected) {
      log(`  保留旧备份 ${old}（含用户改动）`);
      continue;
    }
    act(`清理纯插件副本备份 ${old}`, () => fs.rmSync(p, { force: true }));
    if (!DRY_RUN) log(`  已清理纯插件副本备份 ${old}`);
  }
}

function writeAgentFile(dest, rendered, opts = {}) {
  // agents/ 覆盖前备份（P8 批次三 Task 8）：此前直接 writeFileSync 覆盖，
  // 用户自建/其他插件投放的同名 manager-*/expert-* 文件会静默丢失——
  // 技能目录有 backupDir，这里对齐「覆盖前备份」契约，并更进一步：
  // 内容未变化时整段跳过（幂等重装不产生 .bak 垃圾）。
  // 修复轮 16 · P2-3：改为「内容比对 + 归档到 backups/zcode-agents-<ts>/」，
  // 与卸载侧同一口径；历史 .bak-* 侧车按内容级判定清理。
  const base = path.basename(dest);
  if (opts.agentsDir) cleanupAgentSidecars(opts.agentsDir, base);
  if (fs.existsSync(dest)) {
    const current = fs.readFileSync(dest, 'utf8');
    if (current === rendered) return;            // 幂等：内容一致不写不备
    if (opts.zcodeDir) {
      archiveIfChanged(dest, Buffer.from(rendered, 'utf8'),
        { zcodeDir: opts.zcodeDir, kind: 'agents', rel: base });
      fs.writeFileSync(dest, rendered, 'utf8');
      return;
    }
    const bak = `${dest}.bak-${Date.now()}`;
    fs.renameSync(dest, bak);                    // 备份失败即抛：不得无备份覆盖
    log(`  备份被改动的子代理 ${base} → ${path.basename(bak)}`);
  }
  fs.writeFileSync(dest, rendered, 'utf8');
}

/**
 * 目标探测：返回本机各平台的安装情况，用于菜单里标注。
 *
 * 只返回「是否检测到该平台目录」，不做任何写入。
 */
function detectTargets(homeDir) {
  return [
    {
      id: 'zcode',
      label: 'ZCode',
      hint: '~/.zcode',
      detected: fs.existsSync(path.join(homeDir, '.zcode')),
    },
  ];
}

/**
 * 交互式多选菜单（零依赖，手写 readline 按键处理）。
 *
 * 操作：↑/↓ 移动，Space 切换，Enter 确认，Ctrl+C 取消。
 * 非 TTY 环境（CI、管道、重定向）返回 opts 指定默认值，绝不卡住。
 */
function selectTargets(options, opts = {}) {
  const action = opts.action || '安装到';
  const noun = opts.noun || '安装目标';
  const nonInteractiveDefault = opts.nonInteractiveDefault
    || options.filter((o) => o.defaultChecked !== false).map((o) => o.id);
  const nonInteractiveText = opts.nonInteractiveText || 'ZCode';

  if (!process.stdin.isTTY || !process.stdout.isTTY) {
    log(`（非交互终端，默认选择 ${nonInteractiveText}）`);
    return Promise.resolve(nonInteractiveDefault);
  }

  return new Promise((resolve) => {
    // 检测到的目标默认勾选（安装与卸载同口径）。
    const checked = options.map((o) => o.detected);
    let cursor = 0;
    let rendered = false;

    const render = (first) => {
      if (!first) {
        // 擦掉上一次渲染：光标上移 N 行，逐行清屏
        process.stdout.write(`\x1b[${options.length + 3}A`);
        for (let i = 0; i < options.length + 3; i += 1) {
          process.stdout.write('\x1b[2K\x1b[1B');
        }
        process.stdout.write(`\x1b[${options.length + 3}A`);
      }
      const selectedCount = checked.filter(Boolean).length;
      process.stdout.write(
        `? 选择要${action}哪些工具（共 ${options.length} 个，已选 ${selectedCount}）\n`
      );
      options.forEach((o, i) => {
        const box = checked[i] ? '\x1b[36m◉\x1b[0m' : '\x1b[90m◯\x1b[0m';
        const arrow = i === cursor ? '\x1b[36m❯\x1b[0m' : ' ';
        const tag = o.detected ? ' \x1b[32m(detected)\x1b[0m' : '';
        process.stdout.write(`${arrow} ${box} ${o.label}${tag}  \x1b[90m${o.hint}\x1b[0m\n`);
      });
      process.stdout.write(
        '\x1b[90m↑↓ 移动 · Space 切换 · Enter 确认 · Ctrl+C 取消\x1b[0m\n'
      );
      rendered = true;
    };

    render(true);

    const cleanup = () => {
      process.stdin.setRawMode(false);
      process.stdin.pause();
      process.stdin.removeListener('data', onData);
      process.stdout.removeListener('resize', onResize);
    };

    const onResize = () => render(false);

    const onData = (chunk) => {
      const key = chunk.toString();

      if (key === '\u0003') { // Ctrl+C
        cleanup();
        process.stdout.write('\n');
        log('已取消。');
        process.exit(0);
      } else if (key === '\r' || key === '\n') { // Enter
        cleanup();
        const chosen = options.filter((_, i) => checked[i]).map((o) => o.id);
        if (chosen.length === 0) {
          log(`❌ 至少需要选择一个${noun}。`);
          process.exit(1);
        }
        render(false);
        return resolve(chosen);
      } else if (key === ' ') { // Space
        checked[cursor] = !checked[cursor];
        render(false);
      } else if (key === '\u001b[A' || key === 'k') { // ↑
        cursor = (cursor - 1 + options.length) % options.length;
        render(false);
      } else if (key === '\u001b[B' || key === 'j') { // ↓
        cursor = (cursor + 1) % options.length;
        render(false);
      }
    };

    process.stdin.setRawMode(true);
    process.stdin.resume();
    process.stdin.setEncoding('utf8');
    process.stdin.on('data', onData);
    process.stdout.on('resize', onResize);
  });
}

/**
 * 计算领域菜单的初始勾选状态（渲染与逻辑分离，便于纯函数测试）。
 *
 * 规则（T-2.2 / P2=A）：
 * - 选项显式带 defaultChecked 时尊重之；
 * - 否则按已装领域集合（注册表）判定：注册表含该 slug → 勾选；
 * - 注册表缺失（installedDomains 为 null）→ 首次安装，全不勾。
 *
 * @param {Array<{id:string}>} options        领域选项（id 为 slug）。
 * @param {string[]|null} installedDomains    已装领域 slug 列表；null=无注册表。
 * @returns {boolean[]}  与 options 等长的勾选状态数组。
 */
function computeDomainInitialChecked(options, installedDomains) {
  const installedSet = new Set(installedDomains || []);
  return options.map((o) => {
    if (o.defaultChecked !== undefined) return o.defaultChecked;
    return installedSet.has(o.id);
  });
}

/**
 * 第二层领域菜单（raw-mode 多选，T-2.2 / T1）。
 *
 * 操作：↑/↓（k/j）移动、Space 勾选、`a` 全选/反选、Enter 确认、Ctrl+C 取消。
 * 已选 0 项时 Enter → 提示「至少选择一个领域」并 exit(1)。
 * 非 TTY（CI/管道/重定向）→ 打印提示并返回全部 32 领域（T-2.3）。
 *
 * @param {Array<{id:string,label:string,hint?:string,defaultChecked?:boolean}>} options
 *        领域选项，来自 config/categories.json（label=name 中文名，
 *        hint=manager slug + expert_count）。
 * @param {object} [opts]
 * @param {string} [opts.host]   宿主 id，用于读注册表定默认勾选。
 * @returns {Promise<string[]>}  选中的领域 slug 列表。
 */
function selectDomains(options, opts = {}) {
  // 默认勾选：显式 defaultChecked 优先；否则读注册表（缺失=首次=全不选）。
  let installed = null;
  if (opts.host) {
    try {
      installed = installedDomains.loadInstalledDomains(opts.host);
    } catch {
      installed = null;
    }
  }
  const checked = computeDomainInitialChecked(options, installed);

  // 非 TTY 回退：全选 32 领域（T-2.3）。
  if (!process.stdin.isTTY || !process.stdout.isTTY) {
    log('（非交互终端，默认全选 32 领域）');
    return Promise.resolve(options.map((o) => o.id));
  }

  return new Promise((resolve) => {
    let cursor = 0;

    const render = (first) => {
      if (!first) {
        // 擦掉上一次渲染：光标上移 N 行，逐行清屏
        process.stdout.write(`\x1b[${options.length + 3}A`);
        for (let i = 0; i < options.length + 3; i += 1) {
          process.stdout.write('\x1b[2K\x1b[1B');
        }
        process.stdout.write(`\x1b[${options.length + 3}A`);
      }
      const selectedCount = checked.filter(Boolean).length;
      process.stdout.write(
        `? 选择要安装哪些领域（共 ${options.length} 个，已选 ${selectedCount}）\n`
      );
      options.forEach((o, i) => {
        const box = checked[i] ? '\x1b[36m◉\x1b[0m' : '\x1b[90m◯\x1b[0m';
        const arrow = i === cursor ? '\x1b[36m❯\x1b[0m' : ' ';
        const hint = o.hint ? `  \x1b[90m${o.hint}\x1b[0m` : '';
        process.stdout.write(`${arrow} ${box} ${o.label}${hint}\n`);
      });
      process.stdout.write(
        '\x1b[90m↑↓ 移动 · Space 切换 · a 全选/反选 · Enter 确认 · Ctrl+C 取消\x1b[0m\n'
      );
    };

    render(true);

    const cleanup = () => {
      process.stdin.setRawMode(false);
      process.stdin.pause();
      process.stdin.removeListener('data', onData);
      process.stdout.removeListener('resize', onResize);
    };

    const onResize = () => render(false);

    const onData = (chunk) => {
      const key = chunk.toString();

      if (key === '\u0003') { // Ctrl+C
        cleanup();
        process.stdout.write('\n');
        log('已取消。');
        process.exit(0);
      } else if (key === '\r' || key === '\n') { // Enter
        cleanup();
        const chosen = options.filter((_, i) => checked[i]).map((o) => o.id);
        if (chosen.length === 0) {
          // 卸载场景（opts.allowEmpty）：0 项 = 取消，返回空数组由调用方处理；
          // 安装场景：至少选一个，否则 exit(1)。
          if (opts.allowEmpty) {
            render(false);
            return resolve([]);
          }
          log('❌ 至少需要选择一个领域。');
          process.exit(1);
        }
        render(false);
        return resolve(chosen);
      } else if (key === ' ') { // Space
        checked[cursor] = !checked[cursor];
        render(false);
      } else if (key === 'a' || key === 'A') { // 全选/反选
        const allSelected = checked.every(Boolean);
        for (let i = 0; i < checked.length; i += 1) checked[i] = !allSelected;
        render(false);
      } else if (key === '\u001b[A' || key === 'k') { // ↑
        cursor = (cursor - 1 + options.length) % options.length;
        render(false);
      } else if (key === '\u001b[B' || key === 'j') { // ↓
        cursor = (cursor + 1) % options.length;
        render(false);
      }
    };

    process.stdin.setRawMode(true);
    process.stdin.resume();
    process.stdin.setEncoding('utf8');
    process.stdin.on('data', onData);
    process.stdout.on('resize', onResize);
  });
}

/**
 * 卸载第二层领域菜单（T-2.8）：仅列出该宿主注册表中的已安装领域，
 * 默认全部勾选，勾选后删除所选。Ctrl+C/0 项（allowEmpty）= 取消，返回 []。
 * 注册表缺失 → 视为全量 32 域（历史默认）。
 *
 * @returns {Promise<string[]>} 要卸载的领域 slug 列表；[] 表示取消。
 */
async function selectUninstallDomains() {
  const host = installedDomains.detectHost();
  let installed = null;
  try { installed = installedDomains.loadInstalledDomains(host); } catch { installed = null; }
  const domainSlugs = installed === null ? Object.keys(CATEGORIES) : installed;
  const options = domainSlugs
    .filter((slug) => CATEGORIES[slug])
    .map((slug) => ({
      id: slug,
      label: CATEGORIES[slug].name,
      hint: `${CATEGORIES[slug].manager} · ${CATEGORIES[slug].expert_count} 专家`,
      defaultChecked: true,
    }));
  const chosen = await selectDomains(options, { host, allowEmpty: true });
  return chosen;
}

/**
 * ZCode 手动挂载指引（D6=(a)，plan v2 §7.2）：插件侧**不写**用户级 settings
 * ——「ZCode 读用户级 hooks 配置」是未验证假设，把未验证假设塞进安装器就是
 * 又造一个「看起来装了其实没装」。所以把可验证的三步交给老板，并给出
 * 一条只读自检命令。**首行**必须是 MOUNTED 提示（`--host=zcode` 显式指定宿主）：
 * 这是唯一能区分真防护与错觉的判据。
 */
function printZcodeMountGuide(pluginRoot) {
  log('');
  log('⚠️  派发守卫还需要 3 步人工确认（ZCode 插件 hooks 默认关闭，插件侧无法代开）：');
  log('  1. 设置 → 插件 → zcode-expert-system：开启 hooks（hooks.enabled=true）');
  log(`  2. 对插件根授予信任（trust grant）：${pluginRoot}`);
  log('  3. 重启 ZCode 会话（hooks 仅在会话启动时加载，热更新不生效）');
  log(`  核对：node "${path.join(pluginRoot, 'hooks', 'guard-dispatch.mjs')}" --doctor --host=zcode`);
  log('  → 该命令首行应为 MOUNTED=true；');
  log('    若 MOUNTED=false，ZCode 侧守卫当前零防护');
}

/**
 * 部署插件。
 *
 * @param {string[]} targets 要部署的目标，取值 'zcode'。
 *                           为空数组时表示「只跑预检与提示，不部署」。
 * @param {string[]|null} domains 要部署的领域 slug 列表（T-2.3）。
 *                           非 null 时直接使用（--domains 显式指定）；
 *                           null 时由调用方走领域菜单 / 非 TTY 全选回退。
 *                           本波（T-2.1/T-2.2/T-2.3）仅接收并透传，
 *                           按领域过滤 agent 由 T-2.4/T-2.5/T-2.6 落地。
 */
function install(targets = ['zcode'], domains = null) {
  const wantZcode = targets.includes('zcode');
  const homeDir = os.homedir();
  const zcodeDir = path.join(homeDir, '.zcode');

  // T-2.4 按领域过滤基准（§2.4.1）。domains=null（注册表缺失/未指定）→ 全量兼容。
  const selection = computeSelectedAgentFiles(domains);
  const selectedSet = selection.selectedSet;
  const selectedFiles = new Set(selection.files);
  const domainOf = selection.domainOf;

  if (domains !== null) {
    log(`本次安装领域（${domains.length}）：${domains.join(', ')}`);
    log(`本次部署子代理：${selectedFiles.size} 个`);
  }

  // ---------- 0. 预检（必须在任何删除之前） ----------
  const pkg = preflight(domains);
  // 安全加固 A：版本号必须形如 x.y.z（见 normalizeVersion 注释）。
  // 非法版本会让拼出的 pluginRoot 越出缓存目录，交给 removePath 后
  // 可能误删。此处 fail-closed 中止，不进入任何删除分支。
  const rawVersion = pkg.version || '3.0.0';
  const version = normalizeVersion(rawVersion);
  if (!version) {
    log(`❌ 版本号格式非法：${JSON.stringify(rawVersion)}`
      + '（必须是 x.y.z 或 x.y.z-prerelease）——已中止，未改动磁盘');
    process.exit(1);
  }

  log(`开始部署 ${PLUGIN_NAME} v${version} ...`);
  log(`源目录: ${PROJECT_ROOT}`);
  log(`目标 HOME: ${homeDir}${DRY_RUN ? '   [dry-run：不改动磁盘]' : ''}`);
  log(`部署目标: ${targets.join(' + ') || '（无）'}`);

  if (!wantZcode) {
    log('');
    log('🎉 部署完成！');
    log('');
    log('验证方式：');
    return;
  }

  // ---------- 1. 插件缓存目录 ----------
  const pluginRoot = path.join(
    zcodeDir, 'cli', 'plugins', 'cache', MARKETPLACE, PLUGIN_NAME, version
  );
  // agents/ 源目录：步骤 1g（插件缓存副本）与步骤 3（用户级）共用
  const agentsSrc = path.join(PROJECT_ROOT, 'agents');
  // 先清当前版本目录（避免重装时旧 agent 残留、集合比较失真）。
  removePath(pluginRoot, '清理旧版本缓存');
  if (!DRY_RUN) {
    fs.mkdirSync(path.join(pluginRoot, '.zcode-plugin'), { recursive: true });
  }

  // 1a. 插件清单
  if (!DRY_RUN) {
    fs.writeFileSync(
      path.join(pluginRoot, '.zcode-plugin', 'plugin.json'),
      JSON.stringify(buildPluginManifest(version), null, 2),
      'utf8'
    );
  }
  done('✅ 插件清单已写入: .zcode-plugin/plugin.json');

  // 1b. 技能本体 -> <pluginRoot>/skills/<skill>/
  const skillDest = path.join(pluginRoot, 'skills', SKILL_NAME);
  if (!DRY_RUN) copyDir(PROJECT_ROOT, skillDest, {
    // 子代理部署在 <pluginRoot>/agents/（步骤 1g）与用户级 agents/（步骤 3），
    // 技能镜像不嵌 agents/ 副本；hooks 只放插件根 hooks/（步骤 1e），技能镜像
    // 内再放一份会被 ZCode 判成重复 hooks 文件。
    skip: ['agents', 'hooks'],
  });

  // 1g. 子代理 -> <pluginRoot>/agents/
  //
  // ZCode 运行时 collectPluginAgentRoots **硬编码探测 <installPath>/agents/**，
  // 插件前缀子代理（zcode-expert-system:XXX）只从这里加载。
  // 另从 ~/.zcode/agents/ 加载用户级裸名子代理（见步骤 3）——两侧都写。
  //
  // **数量校验**：copyFileSync 在磁盘满/权限
  // 不足时静默失败，会产出空或半量缓存且无人知晓。这里复制后回读计数，
  // 与源文件数不符即 exit(1)，拒绝留下半毁产物。
  {
    const pluginAgentsDest = path.join(pluginRoot, 'agents');
    if (fs.existsSync(agentsSrc)) {
      if (!DRY_RUN) {
        fs.mkdirSync(pluginAgentsDest, { recursive: true });
        // T-2.4（M11）：只复制本次选中领域的 agent（selectedFiles）。
        const mdFiles = fs.readdirSync(agentsSrc)
          .filter((f) => f.endsWith('.md'))
          .filter((f) => selectedFiles.has(f));
        for (const file of mdFiles) {
          fs.copyFileSync(path.join(agentsSrc, file),
                          path.join(pluginAgentsDest, file));
        }
        // 回读校验：目标目录实际 .md 数必须与过滤后源数一致
        const written = fs.readdirSync(pluginAgentsDest)
          .filter((f) => f.endsWith('.md')).length;
        if (written !== mdFiles.length) {
          log(`❌ ZCode 部署失败：插件缓存 agents/ 只有 ${written} 个，`
            + `源有 ${mdFiles.length} 个（复制不完整，可能磁盘满或权限不足）`);
          process.exit(1);
        }
        log(`✅ 已部署 ${written} 个子代理到插件缓存目录`);
      } else {
        const n = fs.readdirSync(agentsSrc)
          .filter((f) => f.endsWith('.md'))
          .filter((f) => selectedFiles.has(f)).length;
        log(`  [dry-run] 将复制 ${n} 个子代理到 ${pluginAgentsDest}`);
      }
    }
  }

  // 1c'. 技能本体之外：将 vendored 技能各自复制为兄弟目录
  const vendoredSkillsRoot = path.join(PROJECT_ROOT, 'vendor', 'skills');
  if (fs.existsSync(vendoredSkillsRoot)) {
    const deployedSkills = [];
    for (const entry of fs.readdirSync(vendoredSkillsRoot, { withFileTypes: true })) {
      if (!entry.isDirectory()) continue;
      const srcSkillDir = path.join(vendoredSkillsRoot, entry.name);
      const dstSkillDir = path.join(pluginRoot, 'skills', entry.name);
      if (!DRY_RUN) {
        act(`部署技能 ${entry.name} 到 ${dstSkillDir}`, () => {
          fs.rmSync(dstSkillDir, { recursive: true, force: true }); // 幂等重装
          copyDir(srcSkillDir, dstSkillDir);
        });
      }
      deployedSkills.push(entry.name);
    }
    // 写部署清单（卸载时据此精确删除，绝不按前缀扫）
    if (!DRY_RUN) {
      const manifestDir = path.join(zcodeDir, 'expert-system');
      act(`创建专家系统目录 ${manifestDir}`, () => {
        fs.mkdirSync(manifestDir, { recursive: true });
      });
      act(`写入技能部署清单 deployed-skills.json`, () => {
        fs.writeFileSync(
          path.join(manifestDir, 'deployed-skills.json'),
          JSON.stringify({ version, skills: deployedSkills }, null, 2),
          'utf8'
        );
      });
    }
    done(`✅ vendored 技能已部署: ${deployedSkills.length} 个`);
  }

  // 1c. 清除技能目录里属于插件级的文件（避免干扰技能识别）
  //
  // 缺陷 #21 的真实病灶是 `scripts/install.js` 副本：同一份拷贝里
  // `package.json` 已被删除，这个副本一运行就在 readFileSync(package.json)
  // 处抛错。P9 部署验证实测：整目录剔除 `scripts` 是**过度剔除**——
  // `/wf:*` 命令按 `${ZCODE_PLUGIN_ROOT}/skills/<skill>/scripts/*.py` 引用
  // workflow_check.py 等运行时脚本，整目录删让部署布局下命令引用落空。
  // 改为：目录级只剔 package.json / .zcode-plugin / bin，scripts 里逐文件
  // 只剔坏副本 install.js 与开发期残留。
  if (!DRY_RUN) {
    // 剔除清单与备份判定同源（SKILL_OUTPUT_REMOVED / INSTALL_SOURCE_SKIP_REL）：
    // 安装删了什么，参考树就不把什么算进去，两处不允许各写一份。
    for (const rel of SKILL_OUTPUT_REMOVED) {
      const target = path.join(skillDest, rel);
      if (fs.existsSync(target)) fs.rmSync(target, { recursive: true, force: true });
    }
    for (const junk of ['install.js', '_deploy_run_tmp.js']) {
      const target = path.join(skillDest, 'scripts', junk);
      if (fs.existsSync(target)) fs.rmSync(target, { force: true });
    }
  }

  // 1d. 规范化 SKILL.md frontmatter
  const skillMdPath = path.join(skillDest, 'SKILL.md');
  if (!DRY_RUN && fs.existsSync(skillMdPath)) {
    fs.writeFileSync(
      skillMdPath,
      normalizeSkillMd(fs.readFileSync(skillMdPath, 'utf8')),
      'utf8'
    );
    log('✅ 技能 SKILL.md 已规范化');
  }

  // 1e. 插件级 hooks -> <pluginRoot>/hooks/
  //
  // 复制 hooks/ 下**全部常规文件**（hooks.json + 守卫 .mjs）。2026-12-07 起
  // 废弃的 claude-hooks.json / qoder-hooks.json 已从仓库物理删除，不再需要
  // 黑名单过滤（原黑名单用于避免 ZCode 报 "Duplicate plugin hooks file
  // ignored" 告警）。
  const hooksSrc = path.join(PROJECT_ROOT, 'hooks');
  if (!DRY_RUN && fs.existsSync(hooksSrc)) {
    const hooksDest = path.join(pluginRoot, 'hooks');
    fs.mkdirSync(hooksDest, { recursive: true });
    for (const file of selectHookFiles(fs.readdirSync(hooksSrc))) {
      const src = path.join(hooksSrc, file);
      if (fs.statSync(src).isFile()) {
        fs.copyFileSync(src, path.join(hooksDest, file));
      }
    }
    // 清理历史残留：旧安装器把废弃文件也复制进了缓存 hooks/，重装不清理会持续告警。
    for (const stale of DEPRECATED_HOOK_FILES) {
      const target = path.join(hooksDest, stale);
      if (fs.existsSync(target)) fs.rmSync(target, { force: true });
    }
  }
  done('✅ 插件级 hooks 已写入: hooks/');

  // 1i. 守卫用户级落位（P0-1 · plan v2 §4.3/§7.4）
  //
  // 两个文件都不在插件目录里：`ZES_GUARD_MODE` 无法经 hooks.json 注入（process
  // 型钩子 schema 无 env 字段），而密钥放插件目录等于放在受控方可写处。
  // **已存在一律不覆盖**：重装换密钥 = 存量锚点全灭；覆盖模式 = 抹掉老板的选择。
  const modeRes = guardMode.writeModeDefault(zcodeDir, guardMode.DEFAULT_MODE,
    { dryRun: DRY_RUN, logger: log });
  const keyRes = guardMode.ensureGuardKey(zcodeDir,
    { dryRun: DRY_RUN, logger: log });
  done(`✅ 守卫用户级配置: mode.default=${modeRes.mode || 'unreadable'}`
    + ` (${modeRes.path}), guard.key key_id=${keyRes.keyId || '-'}`);


  // 1f. 插件级 commands -> <pluginRoot>/commands/
  const commandsSrc = path.join(PROJECT_ROOT, 'commands');
  if (!DRY_RUN && fs.existsSync(commandsSrc)) {
    copyDir(commandsSrc, path.join(pluginRoot, 'commands'));
  }
  done('✅ 插件级 commands 已写入: commands/');

  // 1h. 部署后校验（v3.2.5）：缺运行时组件即 exit(1)，不得只告警。
  //     放在注册与用户级同步之前——残件不注册、不扩散到 ~/.zcode 其他目录。
  //     hooks 三件套在插件根 <pluginRoot>/hooks/（技能镜像 skip），用
  //     hooksRoot 单独校验，确保 hooks.json 引用的 .mjs 真的落地。
  verifyDeployment(skillDest, 'ZCode 技能', domains, { hooksRoot: pluginRoot });

  // 复核修正：旧版本目录必须等本次部署+校验通过后再清——提前删会让失败时
  // 连可回退的旧版本都没有（与 P1-17「失败留 .bak」的回退口径一致）。
  // P1-18：清理父目录下所有旧版本目录，避免旧版 .mjs 残留致 guard MOUNTED 判定失真。
  cleanOldVersionDirs(path.dirname(pluginRoot), version);

  // ---------- 2. 技能独立目录（兼容仅扫描 ~/.zcode/skills 的版本） ----------
  //
  // **删前备份**（缺陷 #17b）：这个目录是**用户目录**，不是缓存。
  // 用户可能在里面改过 SKILL.md 或加了自己的 references。旧实现直接
  // `rmSync` 无备份清空——而同一脚本对 installed_plugins.json 是有
  // `.bak-<ts>` 的，策略不一致。现在改为 rename 备份，部署成功后才清。
  const legacySkillDir = path.join(zcodeDir, 'skills', SKILL_NAME);
  const skillBackup = backupDir(legacySkillDir);
  if (!DRY_RUN) copyDir(skillDest, legacySkillDir);
  done(`✅ 技能已同步: ${legacySkillDir}`
    + (skillBackup && skillBackup.path
      ? `（旧版已备份至 ${path.basename(skillBackup.path)}）` : ''));
  // 用户级技能目录同样校验：/wf:* 命令按此路径引用运行时脚本。
  verifyDeployment(legacySkillDir, 'ZCode 用户技能', domains);

  // ---------- 2b. 命令兜底目录 -> ~/.zcode/commands/ ----------
  //     ZCode 的命令发现顺序里 user scope 优先于 plugin root；
  //     把命令同时放到用户目录，保证「插件 commands 未被发现」时仍可调用。
  //
  //     注意：命令按目录层级映射为命令名（commands/wf/triage.md -> /wf:triage），
  //     所以必须**递归**同步。此前只扫一层直接子文件，而实际命令都在 wf/ 子目录里，
  //     导致 ~/.zcode/commands/wf/ 建成空目录、命令全部丢失（实测踩到）。
  if (!DRY_RUN && fs.existsSync(commandsSrc)) {
    const userCmdRoot = path.join(zcodeDir, 'commands');
    const deployedCommands = [];
    const walkCommands = (fromDir, toDir, relPrefix) => {
      fs.mkdirSync(toDir, { recursive: true });
      for (const entry of fs.readdirSync(fromDir, { withFileTypes: true })) {
        const srcPath = path.join(fromDir, entry.name);
        const dstPath = path.join(toDir, entry.name);
        const rel = relPrefix ? `${relPrefix}/${entry.name}` : entry.name;
        if (entry.isDirectory()) {
          walkCommands(srcPath, dstPath, rel);
        } else if (entry.isFile() && entry.name.endsWith('.md')) {
          // 修复轮 16 · P2-3：覆盖前先与源期望内容比字节——老板改过 →
          // 归档到 expert-system/backups/zcode-commands-<ts>/<rel>；未改 → 直覆盖。
          const expected = fs.readFileSync(srcPath);
          const existed = fs.existsSync(dstPath);
          const unchanged = existed && fs.readFileSync(dstPath).equals(expected);
          if (!unchanged) {
            if (existed) {
              archiveIfChanged(dstPath, expected,
                { zcodeDir, kind: 'commands', rel });
            }
            fs.copyFileSync(srcPath, dstPath);
          }
          deployedCommands.push(rel);       // 幂等：内容一致不写不备
        }
      }
    };
    walkCommands(commandsSrc, userCmdRoot, '');
    done(`✅ 命令已同步: ${userCmdRoot}（${deployedCommands.length} 个）`);

    // 写命令清单：卸载时据此精确删除，避免误删其他插件的同名命令
    try {
      const manifestDir = path.join(zcodeDir, 'expert-system');
      fs.mkdirSync(manifestDir, { recursive: true });
      fs.writeFileSync(
        path.join(manifestDir, 'deployed-commands.json'),
        JSON.stringify({ version, commands: deployedCommands }, null, 2),
        'utf8'
      );
    } catch (err) {
      log(`⚠️  命令清单写入失败（卸载将跳过命令清理）: ${err.message}`);
    }
  }

  // ---------- 3. 32 个总经理子智能体 ----------
  const agentsDest = path.join(zcodeDir, 'agents');
  if (!DRY_RUN) fs.mkdirSync(agentsDest, { recursive: true });

  // 读旧清单，用于「集合幂等」：本次源里没有、但上次装过的 agent 必须删掉。
  // 缺陷 #18：旧实现只写不删，随后用新清单整体覆盖 → 源里删掉的专家
  // 变成永久幽灵（仍在可派发列表里，而卸载按新清单永远删不掉）。
  const manifestDir = path.join(zcodeDir, 'expert-system');
  const manifestFile = path.join(manifestDir, 'deployed-agents.json');
  let previousAgents = [];
  try {
    if (fs.existsSync(manifestFile)) {
      const prev = JSON.parse(fs.readFileSync(manifestFile, 'utf8'));
      // 兼容旧格式（字符串数组）与新格式（{file, domain} 对象数组）。
      if (Array.isArray(prev.agents)) {
        previousAgents = prev.agents
          .map((a) => (typeof a === 'string' ? a : (a && a.file) || null))
          .filter(Boolean);
      }
    }
  } catch (err) {
    log(`⚠️  旧安装清单读取失败（跳过陈旧清理）: ${err.message}`);
  }

  let managerCount = 0;
  let expertCount = 0;
  const deployedAgentNames = [];
  for (const file of fs.readdirSync(agentsSrc)) {
    if (!file.endsWith('.md')) continue;
    // T-2.4（M11）：未选领域的 agent 不写入用户级目录（仅不写入，不删除）。
    if (!selectedFiles.has(file)) continue;

    if (file.startsWith('manager-')) {
      // 总经理：manager-<slug>.md -> agents/manager-<slug>.md
      const slug = file.slice('manager-'.length, -'.md'.length);
      const outName = `manager-${slug}.md`;
      if (!DRY_RUN) {
        const raw = fs.readFileSync(path.join(agentsSrc, file), 'utf8');
        writeAgentFile(path.join(agentsDest, outName),
          buildAgentFile(slug, raw, MANAGER_COLORS),
          { zcodeDir, agentsDir: agentsDest });
      }
      deployedAgentNames.push(outName);
      managerCount += 1;
    } else if (file.startsWith('expert-')) {
      // 331 位专家：expert-<...>.md -> agents/expert-<...>.md（同样注册为子代理）
      const eid = file.slice(0, -'.md'.length);
      if (!DRY_RUN) {
        const raw = fs.readFileSync(path.join(agentsSrc, file), 'utf8');
        const cat = EXPERT_CATEGORY[eid] || 'business-support';
        writeAgentFile(path.join(agentsDest, file),
          buildAgentFile(eid, raw, CATEGORY_COLORS, cat),
          { zcodeDir, agentsDir: agentsDest });
      }
      deployedAgentNames.push(file);
      expertCount += 1;
    }
  }

  // 清理陈旧代理（T-2.7 T5 / T-2.10 M9）：保留集 = 注册表已装领域 ∪ 本次选择领域。
  // 删除条件（任一成立即陈旧）：
  //   A. 上次 deployed-agents.json 记录过（previousAgents）+ 源树已删
  //      （不在 sourceSet）——HEAD 语义，优先于保留集。全量安装时保留集含
  //      全部 32 域，没有这条就永远清不掉已从源里移除的专家；
  //   B. previousAgents 记录过 + 本次不再部署 + 该 agent 的 domain 不在保留集。
  // 目录里存在但清单未记录的文件（用户自建 / 其他插件投放）一律保留——
  // 旧实现把 `agentFileDomain() === null` 直接判陈旧，install 会静默删除
  // 这些文件且无备份（P0-2）。源里没有 + 清单记录过的条目按 A 清理；
  // 源里没有 + 清单未记录的仍按「未记录」保留。
  //
  // **先删陈旧、后写新清单**：顺序反了会在中途失败时留下「清单已更新
  // 但陈旧文件还在」的更坏状态（清单说没装，磁盘上有 → 卸载永远漏删）。
  // P1-14：注册表读不出时的保留策略。
  //   - 文件损坏（存在但解析失败/结构异常）或宿主未知（unknown）→
  //     fail-closed：保留全部已装域（Object.keys(CATEGORIES)），避免
  //     `install --domains X` 静默删掉其他 31 域。
  //   - 文件缺失（老版本升级 / 首次安装）→ 空集：保留集 = 本次选择，
  //     旧全量中未选领域的 agent 按 stale 清理（§6.2.3 升级语义）。
  // 两者 loadInstalledDomains 都返回 null，必须靠「文件是否存在」区分。
  let registryDomains = null;
  let registryExisted = false;
  let hostUnknown = false;
  try {
    const host = installedDomains.detectHost();
    if (host === 'unknown') {
      hostUnknown = true;
    } else {
      const regFile = installedDomains.installedRegistryPath(host);
      registryExisted = fs.existsSync(regFile);
      registryDomains = installedDomains.loadInstalledDomains(host);
    }
  } catch { registryDomains = null; }
  const failClosed = hostUnknown || registryExisted;
  const preserveDomains = new Set([
    ...(registryDomains === null && failClosed
        ? Object.keys(CATEGORIES)
        : (registryDomains || [])),
    ...selectedSet,
  ]);
  const sourceSet = new Set(
    fs.readdirSync(agentsSrc).filter((f) => f.endsWith('.md')));
  const existingDestFiles = fs.existsSync(agentsDest)
    ? fs.readdirSync(agentsDest).filter((f) => f.endsWith('.md'))
    : [];
  const stale = computeStaleAgents({
    existingDestFiles,
    selectedFiles: [...selectedFiles],
    previousAgents,
    preserveDomains: [...preserveDomains],
    sourceSet,
  });
  // 清单幽灵：源里已删且目录也不存在。computeStaleAgents 只遍历磁盘，
  // 看不到这些条目；必须单独剔除，否则写回清单时会被 previous ∪ deployed
  // 再次带入（缺陷 B：修前这里只有注释的空循环，幽灵永久化）。
  const ghosts = computeGhostAgents({
    previousAgents,
    sourceSet,
    existingDestFiles,
  });
  for (const name of stale) {
    removePath(path.join(agentsDest, name), `删除陈旧子代理 ${name}`);
  }
  if (stale.length) {
    done(`✅ 已清理 ${stale.length} 个陈旧子代理（注册表未装且本次未选）`);
  }
  if (ghosts.length) {
    done(`✅ 已从清单清理 ${ghosts.length} 个幽灵条目（源已删且磁盘不存在）`);
  }

  // 部署侧 agents 数动态校验（T-2.9）：
  //   - domains=null（全量）：不校验（363 由 verifyDeployment/测试兜底）。
  //   - 子集：agentsDest 应恰好等于「注册表已装 ∪ 本次选择」领域的 agent 集合，
  //     即保留集（增量安装时已装未选领域的 agent 会保留，不视为幽灵）。
  let manifestDrops = new Set();
  if (!DRY_RUN && domains !== null && fs.existsSync(agentsDest)) {
    const expectedSet = new Set(
      computeSelectedAgentFiles([...preserveDomains]).files);
    // 只统计本插件管理的文件：清单未记录且本次未部署的（用户自建 /
    // 其他插件投放）按 P0-2 保留，但不得计入本插件的数量校验，否则
    // 「保留用户文件」会反过来让子集安装校验失败。
    const previousAgentSet = new Set(previousAgents);
    const diskAgentSet = new Set(fs.readdirSync(agentsDest)
      .filter((f) => f.endsWith('.md')));
    const managedOnDisk = [...diskAgentSet]
      .filter((f) => selectedFiles.has(f) || previousAgentSet.has(f));
    // P0-2 返工（缺陷 C）：数量校验从「必须相等」放宽为「不得多出 + 本次
    // 部署必须落地」。原相等断言在两个合法场景必然 exit(1)：
    //   · 新版本正式移除专家：expected 按源树算少 1、actual 按清单算多 1，
    //     且清单在失败前不重写 → 重试永远失败；
    //   · 用户改名/手工删除已装 agent：actual 少 1，同样失败。
    // 多出的文件不是数据风险（可能是清单/配置漂移），只告警不阻断；
    // 真正要硬拦的是「本次 selectedFiles 没落地」——那是部署残缺。
    //
    // P0-2-C 返工（第三轮）：此前只并排打印 managedOnDisk.length 与
    // expectedSet.size，**从不做集合比较**——保留域里少一个 agent
    // （27 对 28）仍 rc=0，清单与注册表继续宣称该域完整。现在逐文件对账：
    //   · 预期管理集（旧清单 ∪ 本次部署，领域仍在保留集）缺文件时，源树
    //     仍在 → 自愈补拷；补拷后复核仍缺 → exit(1)；
    //   · 源树也没有（正式移除专家）→ 从清单剔除 + WARN，不阻断；
    //   · 本次 selectedFiles 缺失 → 部署残缺，保留原硬断言 exit(1)。
    const expectedManaged = computeExpectedManagedAgents({
      previousAgents,
      selectedFiles: [...selectedFiles],
      preserveDomains: [...preserveDomains],
    });
    const recon = reconcileManagedAgents({
      expectedManaged,
      sourceSet,
      diskSet: [...diskAgentSet],
      selectedFiles: [...selectedFiles],
    });
    manifestDrops = new Set(recon.drop);
    // 「非本插件管理」的磁盘文件 = 既不在本次 selectedFiles、也不在旧清单。
    const unmanagedOnDisk = existingDestFiles.filter(
      (f) => !selectedFiles.has(f) && !previousAgentSet.has(f));
    for (const file of recon.heal) {
      const raw = fs.readFileSync(path.join(agentsSrc, file), 'utf8');
      // P2：改名识别——用户把已装 agent 改了文件名后，原名在磁盘缺失但源树
      // 仍在；若照旧补拷，原名复活、与改名件重复。命中则不补拷，原名交
      // manifestDrops 从清单剔除，用户改名件原样保留。
      const renamedTo = detectRenamedAgent({
        file,
        sourceRaw: raw,
        unmanagedFiles: unmanagedOnDisk,
        readFile: (name) => fs.readFileSync(path.join(agentsDest, name), 'utf8'),
      });
      if (renamedTo) {
        log(`⚠️  疑似改名：${file} → ${renamedTo}，保留用户文件，不补拷`);
        manifestDrops.add(file);
        continue;
      }
      if (file.startsWith('manager-')) {
        const slug = file.slice('manager-'.length, -'.md'.length);
        writeAgentFile(path.join(agentsDest, `manager-${slug}.md`),
          buildAgentFile(slug, raw, MANAGER_COLORS),
          { zcodeDir, agentsDir: agentsDest });
      } else {
        const eid = file.slice(0, -'.md'.length);
        writeAgentFile(path.join(agentsDest, file),
          buildAgentFile(eid, raw, CATEGORY_COLORS,
            EXPERT_CATEGORY[eid] || 'business-support'),
          { zcodeDir, agentsDir: agentsDest });
      }
      if (!fs.existsSync(path.join(agentsDest, file))) {
        log(`❌ 部署校验失败：自愈补拷 ${file} 后仍不存在`);
        process.exit(1);
      }
      done(`✅ 自愈补拷缺失子代理 ${file}（源树仍在）`);
    }
    if (recon.fatal.length) {
      log(`❌ 部署校验失败：${recon.fatal.length} 个应管理 agent`
        + ` 磁盘与源树都不存在（本次部署残缺）：`
        + `${recon.fatal.slice(0, 6).join(', ')}`);
      process.exit(1);
    }
    if (recon.drop.length) {
      log(`⚠️  保留域清单有 ${recon.drop.length} 个条目源树已删`
        + `（从清单剔除，不阻断）：${recon.drop.slice(0, 6).join(', ')}`
        + (recon.drop.length > 6 ? ` 等 ${recon.drop.length} 个` : ''));
    }
    const extra = managedOnDisk.filter((f) => !expectedSet.has(f));
    if (extra.length) {
      log(`⚠️  用户级 agents 有 ${extra.length} 个清单/配置外的文件`
        + `（保留不删，仅提示）：${extra.slice(0, 6).join(', ')}`
        + (extra.length > 6 ? ` 等 ${extra.length} 个` : ''));
    }
    const missingSelected = [...selectedFiles].filter(
      (f) => !fs.existsSync(path.join(agentsDest, f)));
    if (missingSelected.length) {
      log(`❌ 部署校验失败：本次应部署的 ${missingSelected.length} 个 agent`
        + ` 未落地：${missingSelected.slice(0, 6).join(', ')}`);
      process.exit(1);
    }
    const finalManaged = fs.readdirSync(agentsDest)
      .filter((f) => f.endsWith('.md'))
      .filter((f) => selectedFiles.has(f) || previousAgentSet.has(f));
    done(`✅ 用户级 agents 数量校验通过：${finalManaged.length} 个`
      + `（预期 ${expectedSet.size}）`
      + (recon.heal.length ? `，自愈 ${recon.heal.length} 个` : '')
      + (recon.drop.length ? `，剔除源已删 ${recon.drop.length} 个` : ''));
  }

  // 写安装清单（T-2.7 D-2）：每条 agent 升级为 {file, domain}，卸载据此按 domain 过滤。
  // 清单 = 本插件已部署的子代理 = (旧清单 ∪ 本次部署) − 陈旧；不含其他插件投放的
  // 同前缀文件（避免卸载误删），也不含未写入的未选领域（除非注册表已装而保留）。
  const thisPluginAgents = new Set([...previousAgents, ...deployedAgentNames]);
  for (const name of stale) thisPluginAgents.delete(name);
  for (const name of ghosts) thisPluginAgents.delete(name);
  // P0-2-C：保留域里「源树已删且磁盘也没有」的旧条目已在数量对账时判定
  // drop（与 ghost 同语义），此处统一从清单剔除，避免上一轮留下的漂移
  // 条目被 previous ∪ deployed 再次写回。
  for (const name of manifestDrops) thisPluginAgents.delete(name);
  const deployedAgentEntries = [...thisPluginAgents].map((file) => ({
    file,
    domain: agentFileDomain(file) || 'business-support',
  }));
  const deployedDomainSet = [...new Set(
    deployedAgentEntries.map((e) => e.domain))];
  if (!DRY_RUN) {
    try {
      fs.mkdirSync(manifestDir, { recursive: true });
      fs.writeFileSync(
        manifestFile,
        JSON.stringify({ version, agents: deployedAgentEntries }, null, 2),
        'utf8'
      );
      log(`✅ 安装清单已写入: ${deployedAgentEntries.length} 个子代理`);
    } catch (err) {
      log(`⚠️  安装清单写入失败（卸载将跳过，不按前缀扫）: ${err.message}`);
    }
    // 双清单同步（D-2）：先 agents 后 domains；domains 写失败记 sync_warning（上方已兜底）。
    writeInstalledDomainsRegistry(
      installedDomains.detectHost(), deployedDomainSet, version);
  } else {
    log(`  [dry-run] 将写入安装清单：${deployedAgentEntries.length} 个子代理`
      + `（${deployedDomainSet.length} 域）`);
  }

  done(`✅ 已部署 ${managerCount} 个总经理子智能体 -> ${agentsDest}`);
  done(`✅ 已部署 ${expertCount} 位专家子智能体 -> ${agentsDest}`);

  // ---------- 4. 注册插件（幂等 upsert，C2 对齐 wutian122 命名空间） ----------
  //
  // C2（2026-11-23）：目标命名空间改为 ICON_MARKETPLACE_ID
  // （wutian122-expert-system），与 C2 现场的 installed_plugins.json 对齐。
  // 旧实现 `filter(p => p.name !== PLUGIN_NAME)` 按名全删会把现场的
  // wutian122 记录也删掉再写入 zcode-plugins-official 记录——命名空间
  // 回退，图标再次消失。改为按目标 id 过滤：只删「本次要写的那个 id」，
  // 其他命名空间的同名插件记录（历史遗留或用户自装）原样保留。
  //
  // dry-run 时必须整段跳过：`writeInstalledPlugins` 内部会先 `copyFileSync`
  // 生成 `.bak-<ts>` 备份——那是写操作。初版漏了这一处保护，
  // 实测 dry-run 会在 `installed_plugins.json.bak-*` 留下一个文件（81 → 82）。
  const installedFile = path.join(zcodeDir, 'cli', 'plugins', 'installed_plugins.json');
  const targetPluginId = `${PLUGIN_NAME}@${ICON_MARKETPLACE_ID}`;
  if (DRY_RUN) {
    log(`  [dry-run] 将在 ${installedFile} 注册插件 ${targetPluginId}`);
    log(`  [dry-run] 将注入图标 marketplace ${ICON_MARKETPLACE_ID}`);
  } else {
    const installed = readInstalledPlugins(installedFile);
    if (installed === null) {
      log('❌ 注册表损坏：已中止安装（未写入任何注册变更，其他插件记录安全）');
      process.exit(1);
    }
    // 先取旧记录（upsert 语义：保留首装 installedAt 与 cacheTransactionId），
    // 再按目标 id 过滤后写回——只删「本次要写的那个 id」，
    // 其他命名空间的同名插件记录（历史遗留或用户自装）原样保留。
    const existing = (installed.plugins || [])
      .find((p) => p && p.id === targetPluginId);
    installed.plugins = (installed.plugins || []).filter((p) => !p || p.id !== targetPluginId);

    const now = new Date().toISOString();
    installed.plugins.push({
      id: targetPluginId,
      name: PLUGIN_NAME,
      marketplace: ICON_MARKETPLACE_ID,
      version,
      installPath: pluginRoot,
      installedAt: existing ? existing.installedAt : now,
      updatedAt: now,
      scope: 'user',
      source: { source: 'local', type: 'directory', path: PLUGIN_NAME },
      cacheTransactionId: existing ? existing.cacheTransactionId : crypto.randomUUID(),
    });
    writeInstalledPlugins(installedFile, installed);
    log(`✅ 已注册插件: ${targetPluginId}（共 ${installed.plugins.length} 个）`);

    // ---------- 4b. 图标 marketplace 注入（C1：接线，此前函数零调用） ----------
    //
    // 图标层独立于功能层：注入失败只损失图标（函数内部已 try-catch 告警
    // 不中断），installed_plugins 注册（功能层）不受影响。
    injectIconMarketplace(zcodeDir);
  }

  // ---------- 5. 部署成功 → 视情况清理旧版备份 ----------
  //
  // **只有确认备份与安装源逐文件一致时才删**（轮 15 · P2-B 内容级判定）。
  // 用户在该目录里加过文件、或原地改过插件文件（如 references/stage-S1-design.md），
  // 自动清理等于换个方式销毁用户数据——保留并明确告知路径与证据，
  // 让用户自己决定什么时候删。
  if (skillBackup && skillBackup.path && !DRY_RUN) {
    if (skillBackup.hasUserFiles) {
      log(`⚠️  旧版备份含用户数据（内容级判定：${userDataHint(skillBackup.reasons)}），已保留：`
        + skillBackup.path);
      log('   安装流程不会自动清理含用户数据的备份；确认无需后请手工删除该目录。');
    } else {
      try {
        fs.rmSync(skillBackup.path, { recursive: true, force: true });
        log('✅ 旧版备份无用户改动，已在部署成功后清理');
      } catch (err) {
        log(`⚠️  旧版备份清理失败（可手工删除）: ${skillBackup.path} — ${err.message}`);
      }
    }
  }

  // ---------- 6. 完成提示 ----------
  log('');
  if (DRY_RUN) {
    log('ℹ️  dry-run 结束：以上为计划执行的动作，磁盘未改动。');
    log('   去掉 --dry-run 即真正执行。');
    printZcodeMountGuide(pluginRoot);
    return;
  }
  log('🎉 部署完成！请重启 ZCode 使配置生效。');
  log('');
  log('验证方式：');
  log(`  1. 设置 → 插件：应出现 ${PLUGIN_NAME} v${version}`);
  log(`  2. 设置 → 子智能体：应出现 ${managerCount} 个新增总经理`);
  log('  3. 会话中直接下达专业任务（/wf:triage、/wf:plan、/wf:check 为显式入口）');
  printZcodeMountGuide(pluginRoot);
}

function uninstall(domains = null) {
  const homeDir = os.homedir();
  const zcodeDir = path.join(homeDir, '.zcode');
  // P1（2026-12-08）：部分卸载 vs 全量卸载的分水岭。
  //
  // 修前的破坏（dry-run 实测）：`--uninstall --domains frontend-client` 只把
  // agents 按域过滤，插件缓存 / 独立技能目录 / /wf:* 命令 仍被**无条件整删**——
  // 结果是「保留域的 agents 还在，但路由技能与命令全没了」，半残状态。
  //
  // 新语义：部分卸载 = 只改 agents 与注册表，**路由能力整体保留**（剩余域仍需
  // 要 SKILL/commands/scripts）；插件缓存与技能目录只在全量卸载或 --purge 时删。
  //
  // P1 复核：显式传入全部 32 域时退化为全量卸载——否则会出现「agents 全删、
  // 但插件缓存/注册/命令全留」的第四种畸形状态。
  const allDomainCount = Object.keys(CATEGORIES || {}).length || 32;
  const partial = Array.isArray(domains) && domains.length > 0
    && domains.length < allDomainCount;

  log(`开始卸载 ${PLUGIN_NAME} ...`);
  log(`目标 HOME: ${homeDir}${DRY_RUN ? '   [dry-run：不改动磁盘]' : ''}`);

  // 1. 移除插件注册（按 id 精确匹配，兼容 legacy 与 wutian122 两个命名空间）
  //
  // C2 现场对齐：安装侧已改为 upsert 到 `${PLUGIN_NAME}@${ICON_MARKETPLACE_ID}`
  // （wutian122-expert-system），历史版本装的
  // `${PLUGIN_NAME}@${MARKETPLACE}`（zcode-plugins-official）记录也要一并清掉，
  // 否则卸载后 installed_plugins.json 里残留官方命名空间条目。其他插件
  // 的同名记录不动（id 不同即不是本插件）。
  const installedFile = path.join(zcodeDir, 'cli', 'plugins', 'installed_plugins.json');
  const pluginIds = [LEGACY_PLUGIN_ID, `${PLUGIN_NAME}@${ICON_MARKETPLACE_ID}`];
  if (partial) {
    // P1：部分卸载必须保留插件注册——注销后宿主不再加载剩余的 SKILL/commands，
    // 保留的 agents 也就无从被派发。
    log('ℹ️  部分卸载：保留插件注册');
  } else if (!DRY_RUN && fs.existsSync(installedFile)) {
    const installed = readInstalledPlugins(installedFile);
    if (installed === null) {
      // 卸载不应因注册表损坏而中止（离线文件清理才是主目的），但绝不能写回。
      log('⚠️  注册表损坏：跳过注册清理（文件未改动）。可手工编辑该文件移除本插件条目。');
    } else {
      const before = (installed.plugins || []).length;
      installed.plugins = (installed.plugins || [])
        .filter((p) => !p || !pluginIds.includes(p.id));
      if (installed.plugins.length !== before) {
        writeInstalledPlugins(installedFile, installed);
        log(`✅ 已移除插件注册（剩余 ${installed.plugins.length} 个）`);
      } else {
        log('ℹ️  插件注册不存在，跳过');
      }
    }
  } else if (DRY_RUN && fs.existsSync(installedFile)) {
    log(`  [dry-run] 将从 ${installedFile} 移除插件注册`);
  }

  // 1b. 卸载图标 marketplace（C3：卸载对称，此前安装注入但从不清理）
  //
  // 清理三处：known_marketplaces.json 的 wutian122 条目、
  // marketplaces/wutian122-expert-system/ 目录、config.json 的
  // enabledPlugins 两个命名空间键。函数内部对不存在项自动跳过，
  // dry-run 由 act() 收口（只打印不写）。
  if (partial) {
    // P1：部分卸载保留图标 marketplace——保留域在宿主列表里仍要有图标。
    log('ℹ️  部分卸载：保留图标 marketplace');
  } else {
    // P1 复核：dry-run 提示必须放在 else 分支内——修前它在 partial 判定之前
    // 无条件打印「将清理图标 marketplace」，紧接着又打印「保留」，自相矛盾。
    if (DRY_RUN) {
      log(`  [dry-run] 将清理图标 marketplace ${ICON_MARKETPLACE_ID}`);
    }
    removeIconMarketplace(zcodeDir);
  }

  // 2. 移除独立技能目录（**先于任何破坏性删除** · 修复轮 16 卫生项）
  //
  // **不得整删含用户数据的在用目录**（轮 15 · P2-A）。这个目录是用户目录：
  // 老板可能在里头写笔记、放临时脚本，或原地改过插件文件（如
  // references/stage-S1-design.md）。旧实现无条件 removePath，等于「卸载顺手
  // 销毁用户数据」，而且经 act() 执行、连一行日志都没有。
  // 现在的口径与备份清理**共用同一个内容级判定**（inspectUserFiles）：
  //   · 纯插件副本 → 照删
  //   · 含用户数据 → 不删，重命名为 .bak-<ts> 按备份口径保留并打印路径
  //   · --purge → 才连同用户数据一起删除
  //
  // 顺序（修复轮 16）：rename 保留必须排在删插件缓存之前，且 rename 失败
  // 立即抛错中止——否则「缓存已删、rename 又失败」就没有回滚点了。
  const legacySkillDir = path.join(zcodeDir, 'skills', SKILL_NAME);
  const liveVerdict = fs.existsSync(legacySkillDir)
    ? inspectUserFiles(legacySkillDir) : null;
  const preservedBackups = new Set();   // 本流程已明确报告过的保留目录（5a 不重复扫）
  if (partial) {
    // P1：部分卸载**保留技能目录**（不删、也不改名）——剩余领域仍需要
    // SKILL.md 与 scripts/。改名同样等于让技能失效。
    log('ℹ️  部分卸载：保留独立技能目录（不删除、不改名）');
  } else if (liveVerdict && liveVerdict.hasUserFiles) {
    const hint = userDataHint(liveVerdict.reasons);
    if (PURGE) {
      removePath(legacySkillDir, `删除技能目录（--purge：含用户数据 ${hint}）`);
    } else {
      const bak = `${legacySkillDir}.bak-${Date.now()}`;
      if (DRY_RUN) {
        log(`  [dry-run] 将重命名技能目录（含用户数据：${hint}）→ `
          + `${path.basename(bak)} 保留`);
      } else {
        try {
          fs.renameSync(legacySkillDir, bak);
        } catch (err) {
          throw new Error(
            '重命名技能目录失败，已中止卸载（未删除插件缓存，用户数据仍在原路径）：'
            + `${legacySkillDir} → ${bak}：${err.message}`);
        }
        preservedBackups.add(path.basename(bak));
        log(`ℹ️  技能目录含用户数据（${hint}），已重命名为备份保留：${bak}`);
        log('   确认无需后可手工删除，或加 --purge 连同用户数据一起清除。');
      }
    }
  } else if (partial) {
    // P1：部分卸载保留技能目录——剩余领域的 /wf:* 命令与 SKILL 仍需要它。
    log('ℹ️  部分卸载：保留独立技能目录（剩余领域仍需要 SKILL/scripts）');
  } else {
    removePath(legacySkillDir, '删除技能目录');
  }

  // 2b. 移除插件缓存目录（破坏性步骤，排在用户数据的 rename 保留之后）
  const pluginRoot = path.join(
    zcodeDir, 'cli', 'plugins', 'cache', MARKETPLACE, PLUGIN_NAME
  );
  if (partial) {
    // P1：部分卸载保留插件缓存与注册——否则剩余域虽保留 agents，
    // 但插件在宿主里已注销，路由技能与命令全部失效（半残状态）。
    log('ℹ️  部分卸载：保留插件缓存与插件注册（剩余领域仍需运行）');
  } else {
    removePath(pluginRoot, '删除插件缓存');
  }

  // 3c. 移除 vendored 技能（按部署清单精确删除，绝不按前缀扫）
  const skillsManifestFile = path.join(zcodeDir, 'expert-system', 'deployed-skills.json');
  let skillsRemoved = 0;
  if (partial) {
    // P1（2026-12-08）：vendored 技能装在插件缓存内（pluginRoot/skills/*），
    // 而部分卸载保留了插件缓存——若在这里按清单删技能，会留下**残缺的缓存**
    // （SKILL/scripts 在、zes-* 技能没了）。随缓存一起保留。
    log('ℹ️  部分卸载：保留 vendored 技能（随插件缓存一起保留）');
  } else if (fs.existsSync(skillsManifestFile)) {
    try {
      const skillsManifest = JSON.parse(fs.readFileSync(skillsManifestFile, 'utf8'));
      const skillNames = Array.isArray(skillsManifest.skills) ? skillsManifest.skills : [];
      for (const name of skillNames) {
        // P2-3（2026-11-19，方案 B 单写对齐）：vendored 技能只部署到插件缓存
        // （见步骤 1c' :475），卸载侧也只删插件缓存这一处——原 :798 预留的
        // `zcodeDir/skills/<name>` 删除路径是安装侧从未写入的死分支，删除使
        // 安装/卸载两侧对齐，不再单边缺口。
        const targets = [
          path.join(pluginRoot, 'skills', name),   // 插件缓存（唯一部署位置）
        ];
        for (const target of targets) {
          if (fs.existsSync(target)) {
            removeFile(target, `删除技能 ${target}`);
            skillsRemoved += 1;
          }
        }
      }
      act(`删除技能清单 ${skillsManifestFile}`, () => fs.rmSync(skillsManifestFile, { force: true }));
      // P1：卸载计数在 dry-run 下是「现存还剩多少个」，不是「已删除多少个」。
      // 旧措辞 `✅ 已按清单删除 N 个` 在 dry-run 下与事实相反（removeFile 未删）。
      done(`✅ 已按清单删除 ${skillsRemoved} 个 vendored 技能`);
    } catch (err) {
      log(`⚠️  技能清单读取失败，保留技能目录不删: ${err.message}`);
    }
  } else {
    log('ℹ️  未找到技能清单，跳过 vendored 技能清理');
  }

  // 3b. 移除命令兜底目录（按清单精确删除本插件投放的命令文件）
  //
  // 修复轮 16 · P2-3：删除前先与源期望内容比字节。老板改过的命令**不直接删**，
  // 归档到 `expert-system/backups/zcode-commands-<ts>/<rel>` 保留并打印；
  // 未改 → 照删（不留垃圾）。`--purge` 由 5d 连备份区一起清。
  const cmdManifestFile = path.join(zcodeDir, 'expert-system', 'deployed-commands.json');
  let cmdRemoved = 0;
  let cmdArchived = 0;
  if (partial) {
    // P1：部分卸载保留 /wf:* 命令——剩余领域的门禁与阶段命令仍需要它们。
    log('ℹ️  部分卸载：保留 /wf:* 命令与命令清单');
  } else if (fs.existsSync(cmdManifestFile)) {
    try {
      const cmdManifest = JSON.parse(fs.readFileSync(cmdManifestFile, 'utf8'));
      const rels = Array.isArray(cmdManifest.commands) ? cmdManifest.commands : [];
      for (const rel of rels) {
        const target = path.join(zcodeDir, 'commands', rel);
        if (!fs.existsSync(target)) continue;
        const srcPath = path.join(PROJECT_ROOT, 'commands', rel);
        let expected = null;
        try {
          expected = fs.readFileSync(srcPath);
        } catch {
          expected = null;   // 源里已没有该命令：无法比对 → 按清单删（不假装归档）
        }
        if (expected && archiveIfChanged(target, expected,
          { zcodeDir, kind: 'commands', rel })) {
          cmdArchived += 1;
          continue;
        }
        removeFile(target, `删除命令 ${target}`);
        cmdRemoved += 1;
      }
      act(`删除命令清单 ${cmdManifestFile}`, () => fs.rmSync(cmdManifestFile, { force: true }));
      // 清理命令子目录（仅在已空时；非空说明有别处文件，保留）
      const wfDir = path.join(zcodeDir, 'commands', 'wf');
      if (!partial && fs.existsSync(wfDir) && fs.readdirSync(wfDir).length === 0) {
        act(`删除已空的命令目录 ${wfDir}`,
          () => fs.rmSync(wfDir, { recursive: true, force: true }));
      }
      // P1：同技能清单——dry-run 下 cmdRemoved 只是「清单里现存的文件数」，
      // 不是已删除数。措辞改由 done() 在 dry-run 下陈述真实事实。
      done(`✅ 已按清单删除 ${cmdRemoved} 个命令文件（未触碰其他插件）`);
      if (cmdArchived) {
        log(`ℹ️  ${cmdArchived} 个命令含用户改动，已归档到 `
          + `${archiveRoot(zcodeDir, 'commands')}（--purge 才删除）`);
      }
    } catch (err) {
      log(`⚠️  命令清单读取失败，保留目录不删: ${err.message}`);
    }
  } else {
    log('ℹ️  未找到命令清单，跳过命令清理（避免误删其他插件的 wf 命名空间）');
  }

  // 4. 移除子智能体（按安装清单精确删除，绝不按前缀扫）
  //
  // 缺陷 #24 族：旧实现在「清单缺失」时**回退到前缀扫描**，会误删其他插件
  // 投放的 `manager-*` / `expert-*` 文件。现在的取舍是明确的：
  // **宁可留残留，不可误删**。清单缺失时只报告，不动手。
  const agentsDest = path.join(zcodeDir, 'agents');
  const manifestFile = path.join(zcodeDir, 'expert-system', 'deployed-agents.json');
  let removedMgr = 0;
  let removedExp = 0;

  let deployed = null;
  try {
    if (fs.existsSync(manifestFile)) {
      deployed = JSON.parse(fs.readFileSync(manifestFile, 'utf8'));
    }
  } catch (err) {
    log(`⚠️  安装清单读取失败，跳过子代理删除以免误删其他插件: ${err.message}`);
  }

  if (deployed && Array.isArray(deployed.agents)) {
    let agentsArchived = 0;
    const keptEntries = [];        // 部分卸载时保留的 agent（重建清单用）
    const removedDomains = new Set();
    const targetDomainSet = domains === null ? null : new Set(domains);
    for (const raw of deployed.agents) {
      const name = typeof raw === 'string' ? raw : (raw && raw.file) || null;
      if (!name) continue;
      // 安全加固 B：清单里的文件名必须是无路径成分的 basename，
      // 且拼出的目标必须仍在 agentsDest 之内——损坏/被改的清单不得
      // 让卸载触及 agents 目录之外。
      if (!isSafeAgentFileName(name)) {
        log(`⚠️  安装清单含可疑 agent 文件名，已跳过以免误删：${JSON.stringify(name)}`);
        continue;
      }
      if (!isWithinDir(agentsDest, path.join(agentsDest, name))) {
        log(`⚠️  安装清单条目的目标路径越出 agents 目录，已跳过：${JSON.stringify(name)}`);
        continue;
      }
      const dom = (raw && typeof raw === 'object' && raw.domain)
        ? raw.domain : agentFileDomain(name);
      // T-2.8：部分卸载只删所选领域；未选领域（含未知归属）保留。
      if (targetDomainSet !== null && (dom === null || !targetDomainSet.has(dom))) {
        keptEntries.push({ file: name, domain: dom || 'business-support' });
        continue;
      }
      const target = path.join(agentsDest, name);
      if (!fs.existsSync(target)) {
        // 文件已不在磁盘：仍从清单移除（部分卸载不保留幽灵条目）。
        if (dom) removedDomains.add(dom);
        continue;
      }
      // 修复轮 16 · P2-3：与源渲染内容比字节——老板改过的子代理归档保留，
      // 未改的照删。源里已没有该 agent（无法比对）→ 按清单删。
      const expected = expectedAgentContent(name);
      if (expected !== null && archiveIfChanged(
        target, Buffer.from(expected, 'utf8'),
        { zcodeDir, kind: 'agents', rel: name })) {
        agentsArchived += 1;
        if (targetDomainSet !== null) keptEntries.push({ file: name, domain: dom || 'business-support' });
        continue;
      }
      removeFile(target, `删除子代理 ${target}`);
      if (name.startsWith('manager-')) removedMgr += 1;
      else if (name.startsWith('expert-')) removedExp += 1;
      if (dom) removedDomains.add(dom);
    }
    if (targetDomainSet === null) {
      // 全量卸载：删除两份清单。
      act(`删除安装清单 ${manifestFile}`, () => fs.rmSync(manifestFile, { force: true }));
      const regFile = installedDomains.installedRegistryPath('zcode');
      act(`删除已安装领域注册表 ${regFile}`, () => fs.rmSync(regFile, { force: true }));
      log('ℹ️  已按安装清单精确删除（未触碰其他插件的子代理）');
    } else {
      // 部分卸载：双清单重建为保留项（T-2.8）。
      const keptDomains = [...new Set(keptEntries.map((e) => e.domain))];
      if (!DRY_RUN) {
        try {
          fs.mkdirSync(path.dirname(manifestFile), { recursive: true });
          fs.writeFileSync(manifestFile,
            JSON.stringify({ version: deployed.version, agents: keptEntries }, null, 2),
            'utf8');
          done(`✅ 安装清单已重建：保留 ${keptEntries.length} 个子代理`);
        } catch (err) {
          log(`⚠️  安装清单重建失败: ${err.message}`);
        }
        writeInstalledDomainsRegistry('zcode', keptDomains, deployed.version);
      } else {
        log(`  [dry-run] 将重建安装清单：保留 ${keptEntries.length} 个子代理（${keptDomains.length} 域）`);
      }
      log(`ℹ️  已按领域精确删除 ${removedDomains.size} 个领域的子代理（未触碰未选领域）`);
    }
    if (agentsArchived) {
      log(`ℹ️  ${agentsArchived} 个子代理含用户改动，已归档到 `
        + `${archiveRoot(zcodeDir, 'agents')}（--purge 才删除）`);
    }
  } else if (fs.existsSync(agentsDest)) {
    log('⚠️  未找到安装清单：跳过子代理删除。');
    log('   若确需清理残留，请手工检查后逐个删除——脚本不按前缀扫，');
    log('   以免误删其他插件投放的 manager-* / expert-* 文件。');
  }
  done(`✅ 已移除 ${removedMgr} 个总经理子智能体、${removedExp} 个专家子智能体`);

  // 5. 清理部署残留
  //
  // 卸载主流程按清单精确删除，但会留下三类「无清单可循的残留」，
  // 这里统一兜底清理，避免用户反复重装后堆积：
  //   - 备份目录 skills/*.bak-*（本插件 install.js 每次覆盖技能目录前自动生成）
  //   - 已空的命令目录 commands/wf/（文件删完后若空则删目录）
  //   - 已空的 expert-system/ 目录（清单删完后若空则删目录）
  //
  // --purge 时额外清理用户运行时数据 expert-system/context/ 与含用户数据的
  // 备份目录，实现彻底删除（默认都保留，属用户数据）。

  // 5a. 备份目录（只删 .bak-<ts> 形式，不误删用户自建的其他目录）
  //
  // C1（2026-11-26）：卸载**默认只删纯插件副本的备份**。备份是安装时 rename
  // 出来的旧技能目录，里面可能有用户自己写的文件（笔记、自定义 references 等）
  // 或对插件文件的原地修改；旧实现在无 --purge 时无条件 rmSync，等于
  // 「卸载顺手销毁用户数据」，且真实模式经 act() 静默执行、连一行日志都没有。
  // 现在的口径与安装侧完全一致（同一个 inspectUserFiles 内容级判定）：
  // 含用户数据的备份保留并打印路径与证据，只有显式 --purge 才删除。
  const skillsBase = path.join(zcodeDir, 'skills');
  if (fs.existsSync(skillsBase)) {
    for (const entry of fs.readdirSync(skillsBase, { withFileTypes: true })) {
      if (!entry.isDirectory() || !entry.name.startsWith(`${SKILL_NAME}.bak-`)) continue;
      if (preservedBackups.has(entry.name)) continue;   // 步骤 3 已报告，不重复
      const bakPath = path.join(skillsBase, entry.name);
      const verdict = inspectUserFiles(bakPath);
      if (verdict.hasUserFiles && !PURGE) {
        log(`ℹ️  备份含用户数据（内容级判定：${userDataHint(verdict.reasons)}），保留：`
          + bakPath);
        log('   确认无需后可手工删除，或加 --purge 连同用户数据一起清除。');
        continue;
      }
      const bakFiles = countFiles(bakPath);
      const reason = verdict.hasUserFiles ? '（--purge：含用户数据）' : '（空备份）';
      act(`删除备份目录 ${bakPath}${reason}`,
        () => fs.rmSync(bakPath, { recursive: true, force: true }));
      done(`✅ 已删除备份目录${reason}：${bakPath}（${bakFiles} 个文件）`);
    }
  }

  // 5b. 已空的命令目录
  const wfDir = path.join(zcodeDir, 'commands', 'wf');
  if (!partial && fs.existsSync(wfDir) && fs.readdirSync(wfDir).length === 0) {
    act(`删除已空的命令目录 ${wfDir}`,
      () => fs.rmSync(wfDir, { recursive: true, force: true }));
  }

  // 5c. 守卫用户级数据（v3.2.8 口径明确化）
  //
  // 默认卸载**保留** `expert-system/guard/` 下的密钥、模式默认值与审计日志，
  // 只清理本插件自己的临时运行时文件：
  //   · guard.key / mode.default：重装沿用 → 不换密钥、存量锚点不失效
  //   · guard-audit.jsonl / audit-sidecar-*.jsonl：审计证据，属可追溯记录
  //   · guard-probe.jsonl / guard-audit-failures.json：本项目的临时状态，
  //     留着会让卸载后的 --doctor 继续报 PROBE=ok（假象），默认清掉
  // --purge 时整个 expert-system/ 一并删除（含上述保留项）。
  const esDir = path.join(zcodeDir, 'expert-system');
  const guardDir = path.join(esDir, 'guard');
  const GUARD_EPHEMERAL = ['guard-probe.jsonl', 'guard-audit-failures.json'];
  const guardKept = [];
  if (!PURGE && fs.existsSync(guardDir)) {
    for (const name of fs.readdirSync(guardDir)) {
      if (GUARD_EPHEMERAL.includes(name)) {
        removeFile(path.join(guardDir, name), `删除守卫临时文件 ${name}`);
      } else {
        guardKept.push(name);
      }
    }
  }
  if (fs.existsSync(esDir) && fs.readdirSync(esDir).length === 0) {
    act(`删除已空的 expert-system 目录 ${esDir}`,
      () => fs.rmSync(esDir, { recursive: true, force: true }));
  } else if (!PURGE && guardKept.length) {
    log('ℹ️  守卫数据已按口径保留（重装不换密钥、存量锚点不失效）：');
    log(`   · ${guardDir}：${guardKept.join('、')}`);
    log('   · 审计日志（guard-audit.jsonl / audit-sidecar-*.jsonl）保留，属可追溯记录');
    log('   临时探针与失败计数（guard-probe.jsonl / guard-audit-failures.json）已清理。');
    log('   彻底删除请加 --purge（连密钥、模式、审计与运行时数据一并清除）。');
  } else if (!PURGE && fs.existsSync(esDir)) {
    log(`ℹ️  ${esDir} 仍有用户数据，保留（加 --purge 可连同运行时数据一起清除）`);
  }

  // 5d. --purge：连用户运行时数据一起清除
  //
  // P2-3（2026-12-06）：--domains 指定时（部分卸载）只清选中域，不删整份
  // expert-system/ 目录——否则 installed-domains.json 注册表里其他域记录被
  // 静默清除，守卫/重装按全量兼容误判。全量卸载（domains=null）仍彻底清除。
  if (PURGE) {
    const ctxDir = path.join(esDir, 'context');
    // P1 复核：context/ 不按域分区，部分卸载删它会连保留域的运行时历史一起清掉。
    if (partial) {
      log('ℹ️  部分卸载：保留运行时数据 context/（不按域分区，无法只清选中域）');
    } else if (fs.existsSync(ctxDir)) {
      removePath(ctxDir, '删除运行时数据 context/');
    }
    if (domains !== null && domains.length > 0) {
      // 部分卸载 + --purge：保留注册表（已由 5b/清单重建为保留域），只清运行时数据。
      done('✅ 已彻底清除选中域（--purge + --domains）：仅清选中域，保留其他域注册表');
    } else if (fs.existsSync(esDir)) {
      act(`删除 expert-system 目录 ${esDir}（含 guard.key / mode.default / 审计日志）`,
        () => fs.rmSync(esDir, { recursive: true, force: true }));
      done('✅ 已彻底清除（--purge）：密钥、模式默认值、审计日志与运行时数据全部删除');
    } else {
      done('✅ 已彻底清除（--purge）：密钥、模式默认值、审计日志与运行时数据全部删除');
    }
  }

  log('');
  if (DRY_RUN) {
    log('ℹ️  dry-run 结束：以上为卸载计划，磁盘未改动。去掉 --dry-run 即真正执行。');
    return;
  }
  log('🎉 卸载完成，请重启 ZCode。');
  log('');
  log('验证卸载：');
  log(`  node "${path.join(PROJECT_ROOT, 'hooks', 'guard-dispatch.mjs')}" --doctor --host=zcode`);
  log('  → 首行应为 MOUNTED=false；理由见 MOUNTED_BASIS：');
  log('    hooks_enabled_missing（宿主未开 hooks）或');
  log('    hooks_enabled_true_plugin_missing:<path>（hooks.enabled 仍为 true，');
  log('    但插件已卸载 —— 请在 设置 → 插件 关闭 hooks，或重装后重新开启）。');
}

const arg = process.argv[2];

/** 解析 --targets 参数（仅认 zcode），如 --targets=zcode 或 --targets zcode */
function parseTargetsArg() {
  const argv = process.argv;
  let raw = null;
  for (let i = 2; i < argv.length; i += 1) {
    if (argv[i].startsWith('--targets=')) {
      raw = argv[i].slice('--targets='.length);
    } else if (argv[i] === '--targets' && i + 1 < argv.length) {
      raw = argv[i + 1];
      i += 1;
    }
  }
  if (raw === null) return null;
  const valid = new Set(['zcode']);
  const list = raw.split(',').map((s) => s.trim()).filter(Boolean);
  const bad = list.filter((s) => !valid.has(s));
  if (bad.length) {
    log(`❌ 未知目标：${bad.join(', ')}（可选：zcode）`);
    process.exit(1);
  }
  if (list.length === 0) {
    log('❌ --targets 不能为空（可选：zcode）');
    process.exit(1);
  }
  return list;
}

/**
 * 解析 --domains 参数（内部参数，不进公开 HELP，与 --targets 同待遇）。
 *
 * 支持 `--domains=slug1,slug2` 与 `--domains slug1,slug2` 两种写法。
 * 每个 slug 必须 ∈ config/categories.json 键集，否则报错 exit(1) 并列出有效 slug。
 * 未指定返回 null（由领域菜单 / 非 TTY 全选回退决定）。
 *
 * @returns {string[]|null}
 */
function parseDomainsArg() {
  const argv = process.argv;
  let raw = null;
  for (let i = 2; i < argv.length; i += 1) {
    if (argv[i].startsWith('--domains=')) {
      raw = argv[i].slice('--domains='.length);
    } else if (argv[i] === '--domains' && i + 1 < argv.length) {
      raw = argv[i + 1];
      i += 1;
    }
  }
  if (raw === null) return null;
  const valid = new Set(Object.keys(CATEGORIES));
  const list = raw.split(',').map((s) => s.trim()).filter(Boolean);
  const bad = list.filter((s) => !valid.has(s));
  if (bad.length) {
    log(`❌ 未知领域：${bad.join(', ')}（有效 slug：${[...valid].join(', ')}）`);
    process.exit(1);
  }
  if (list.length === 0) {
    log('❌ --domains 不能为空（用逗号分隔领域 slug）');
    process.exit(1);
  }
  return list;
}

/**
 * 解析卸载目标标志 --zcode / --all。
 * 未指定任何标志时返回 null，由交互菜单选择；非 TTY 回退历史默认。
 */
function parseUninstallTarget() {
  const argv = process.argv;
  let hasZcode = false;
  let hasAll = false;
  for (const a of argv) {
    if (a === '--zcode') hasZcode = true;
    else if (a === '--all') {
      hasZcode = true;
      hasAll = true;
    }
  }
  if (!hasZcode && !hasAll) {
    return null;
  }
  return ['zcode'];
}

async function main() {
  if (arg === '--uninstall' || arg === '-u') {
    let targets = parseUninstallTarget();
    if (targets === null) {
      targets = await selectTargets(detectTargets(os.homedir()), {
        action: '从哪些工具卸载',
        noun: '卸载目标',
        nonInteractiveDefault: ['zcode'],
        nonInteractiveText: 'ZCode（默认）',
      });
      log('');
    }

    // T-2.8 第二层领域菜单（仅 zcode 宿主）：--domains 显式优先；否则交互 TTY
    // 弹「已安装领域」多选；非 TTY 无 --domains → null（卸载该宿主全部已安装领域）。
    let zcodeDomains = parseDomainsArg();
    if (targets.includes('zcode') && zcodeDomains === null
        && process.stdin.isTTY && process.stdout.isTTY) {
      zcodeDomains = await selectUninstallDomains();
      log('');
      if (zcodeDomains.length === 0) {
        log('已取消 ZCode 领域卸载。');
        zcodeDomains = null;
        // 取消：从 targets 移除 zcode，避免误走全量卸载。
        targets = targets.filter((t) => t !== 'zcode');
      }
    }

    // 统一卸载入口：按 --zcode 标志或菜单选择分发
    for (const target of targets) {
      if (target === 'zcode') {
        uninstall(zcodeDomains);
      }
      if (target !== targets[targets.length - 1]) log('');
    }
    return;
  }

  if (arg === '--help' || arg === '-h') {
    log('用法：');
    log('  node bin/cli.js install            交互式选择 ZCode 安装');
    log('  node bin/cli.js uninstall          交互式选择 ZCode 卸载');
    log('');
    log('  （npm 安装后等价命令：zcode-expert-system install / uninstall）');
    log('');
    log('  node bin/cli.js install --dry-run  预演，不改动磁盘');
    log('');
    log('卸载口径（--purge 为唯一例外）：');
    log('  默认：删插件文件/注册/Hook，保留 <hostHome>/expert-system/guard/ 下的');
    log('        guard.key、mode.default 与审计日志（guard-audit.jsonl /');
    log('        audit-sidecar-*.jsonl）——重装不换密钥、存量锚点不失效；');
    log('        本插件的临时探针（guard-probe.jsonl）与失败计数');
    log('        （guard-audit-failures.json）默认清理。');
    log('  --purge：连 guard.key / mode.default / 审计日志 / context 运行时数据');
    log('        与安装备份一起删除，卸载后不留任何本插件数据。');
    log('  用户数据（内容级判定：多余文件或内容被改即算）：');
    log('        · 在用技能目录 skills/zcode-expert-system 含用户数据 → 不删，');
    log('          重命名为 .bak-<ts> 保留并打印路径；--purge 才删除');
    log('        · skills/*.bak-* 含用户数据 → 默认/重装都不自动删，--purge 才删');
    log('  非交互终端 --uninstall 无标志时回退 ZCode（历史默认）');
    return;
  }

  // 显式 --targets 优先（脚本化/CI 场景，不弹菜单）
  const explicit = parseTargetsArg();
  const targets = explicit || await selectTargets(detectTargets(os.homedir()));

  // 领域选择（T-2.3）：显式 --domains 优先；否则走第二层领域菜单
  // （非 TTY 回退全选 32 领域）。本波 install 仅接收并透传 domains，
  // 按领域过滤 agent 由 T-2.4/T-2.5/T-2.6 落地。
  let domains = parseDomainsArg();
  if (domains === null) {
    const host = installedDomains.detectHost();
    const options = Object.entries(CATEGORIES).map(([slug, def]) => ({
      id: slug,
      label: def.name,
      hint: `${def.manager} · ${def.expert_count} 专家`,
    }));
    domains = await selectDomains(options, { host });
  }

  install(targets, domains);
}

module.exports = {
  main,
  install,
  selectDomains,
  computeDomainInitialChecked,
  parseDomainsArg,
  detectTargets,
  selectTargets,
  computeSelectedAgentFiles,
  selectHookFiles,
  checkHookRuntime,
  verifyDeployment,
  cleanOldVersionDirs,
  checkAgentExpertConsistency,
  frontmatterNameOf,
  detectRenamedAgent,
  computeStaleAgents,
  computeGhostAgents,
  computeExpectedManagedAgents,
  reconcileManagedAgents,
  CATEGORIES,
  log,
  readInstalledPlugins,
  writeInstalledPlugins,
  normalizeVersion,
  isWithinDir,
  isSafeAgentFileName,
};

// 测试钩子（T-6.2）：设置 ZCODE_INSTALL_TEST_MODE 时 require 本模块不自动执行
// main，以便单独测试 selectDomains / parseDomainsArg 等纯函数；生产（直接运行或
// bin/cli.js require）不设该变量，main 照常执行。
if (!process.env.ZCODE_INSTALL_TEST_MODE) {
  main().catch((err) => {
    console.error('❌ 执行失败:', err.message);
    process.exit(1);
  });
}