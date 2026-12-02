#!/usr/bin/env node
/**
 * ZCode Expert System - Qoder Desktop adapter
 *
 * Qoder Desktop shares the same user-level extension conventions as Qoder CLI:
 *   ~/.qoder/skills/<name>/          Skills
 *   ~/.qoder/commands/<dir>/*.md     Commands (subdirs map to /dir:command)
 *   ~/.qoder/agents/*.md             User-level subagents
 *   ~/.qoder/settings.json           User-level Hooks
 *
 * This installer is deliberately additive. It never reads or writes
 * ~/.zcode, ~/.claude, .zcode-plugin, or .claude-plugin, so the existing
 * ZCode and Claude Code deployment chains remain untouched.
 *
 * Design choice: deploy user-level components instead of a Plugin ZIP.
 * Qoder may prefix plugin-provided command names with the plugin id. Keeping
 * commands in ~/.qoder/commands/wf/ preserves the existing `/wf:triage`
 * invocation names exactly.
 *
 * Usage:
 *   node scripts/install-qoder.js                 install / upgrade
 *   node scripts/install-qoder.js --dry-run       preview, no writes
 *   node scripts/install-qoder.js --status        inspect installation
 *   node scripts/install-qoder.js --uninstall     remove only our files
 *   node scripts/install-qoder.js --uninstall --purge
 *        also remove expert-system/guard (guard.key / mode.default / audit) and backups
 */

const fs = require('fs');
const path = require('path');
// 守卫用户级落位（M5 · plan v2 §4.3/§7.4）：与 guard-dispatch.mjs 同口径
const guardMode = require('./guard-mode');
const agentRecords = require('./qoder-agent-records');
const os = require('os');
const crypto = require('crypto');

const PROJECT_ROOT = path.dirname(__dirname);
const PLUGIN_NAME = 'zcode-expert-system';
const HOOK_NAME = `${PLUGIN_NAME}-routing`;
const GUARD_NAME = `${PLUGIN_NAME}-dispatch-guard`;
const DRY_RUN = process.argv.includes('--dry-run');
const UNINSTALL = process.argv.includes('--uninstall');
const PURGE = process.argv.includes('--purge');
const STATUS = process.argv.includes('--status');
const JSON_OUT = process.argv.includes('--json');
const SKIP_AGENT_RECORDS = process.argv.includes('--skip-agent-records');
// P4 逃生开关（T-2.6）：默认技能目录不嵌 agents/ 副本（Qoder CN 0.6.1
// 实测安全）。仅 --keep-skill-agents 显式启用时恢复嵌入。
const KEEP_SKILL_AGENTS = process.argv.includes('--keep-skill-agents');

/** T-2.6：解析 --domains（本次要装的领域；null=全量兼容）。 */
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
  let cats = {};
  try {
    cats = JSON.parse(
      fs.readFileSync(path.join(PROJECT_ROOT, 'config', 'categories.json'), 'utf8'));
  } catch { cats = {}; }
  const valid = new Set(Object.keys(cats));
  const list = raw.split(',').map((s) => s.trim()).filter(Boolean);
  const bad = list.filter((s) => !valid.has(s));
  if (bad.length) {
    throw new Error(`未知领域：${bad.join(', ')}（有效 slug：${[...valid].join(', ')}）`);
  }
  if (list.length === 0) {
    throw new Error('--domains 不能为空（用逗号分隔领域 slug）');
  }
  return list;
}

/** T-2.6：本次要部署的领域 slug 列表（null=全量）。 */
const DOMAINS = (() => {
  try { return parseDomainsArg(); } catch (err) {
    console.error(`❌ ${err.message}`);
    process.exit(1);
  }
})();

function isInside(child, parent) {
  const c = path.resolve(child);
  const p = path.resolve(parent);
  const rel = path.relative(p, c);
  return rel === '' || (!rel.startsWith('..') && !path.isAbsolute(rel));
}

function resolveQoderDir(homeDir) {
  let dir;
  if (process.env.QODER_HOME) {
    dir = path.resolve(process.env.QODER_HOME);
  } else {
    const standard = path.join(homeDir, '.qoder');
    const cn = path.join(homeDir, '.qoder-cn');
    dir = fs.existsSync(standard) ? standard : (fs.existsSync(cn) ? cn : standard);
  }

  // QODER_HOME 是宿主注入值，但安装器不能无条件信任它：一旦误指向
  // ~/.zcode 或 ~/.claude，就会把 Qoder 形状的 Hook/agents 写进另一套宿主。
  const forbidden = [
    path.join(homeDir, '.zcode'),
    path.join(homeDir, '.claude'),
  ];
  for (const bad of forbidden) {
    if (isInside(dir, bad) || isInside(bad, dir)) {
      throw new Error(
        `QODER_HOME 指向了受保护的宿主目录：${dir}（禁止落在 ${bad} 内）。` +
        ' 请修正 QODER_HOME 或改用 ~/.qoder / ~/.qoder-cn。'
      );
    }
  }
  const base = path.basename(dir).toLowerCase();
  if (base !== '.qoder' && base !== '.qoder-cn') {
    throw new Error(
      `QODER_HOME 的目录名必须是 .qoder 或 .qoder-cn，实际为：${dir}。` +
      ' 为防止误写其他宿主，安装器已中止。'
    );
  }
  return dir;
}

const HOME_DIR = os.homedir();
let QODER_DIR;
try {
  QODER_DIR = resolveQoderDir(HOME_DIR);
} catch (err) {
  console.error(`❌ Qoder 适配中止：${err.message}`);
  process.exit(1);
}

/**
 * 两版并存提示：无 QODER_HOME 且 ~/.qoder 与 ~/.qoder-cn 同时存在时，
 * 识别优先国际版 ~/.qoder。返回提示串（无需提示时为空串），供 banner 打印。
 */
function qoderDirNote() {
  if (process.env.QODER_HOME) return '';
  const std = path.join(HOME_DIR, '.qoder');
  const cn = path.join(HOME_DIR, '.qoder-cn');
  if (!(fs.existsSync(std) && fs.existsSync(cn))) return '';
  if (path.resolve(QODER_DIR) !== path.resolve(std)) return '';
  return '提示：检测到 ~/.qoder（国际版）与 ~/.qoder-cn（国内版）并存，'
    + '默认优先国际版 ~/.qoder；如需操作国内版，请设置 QODER_HOME=~/.qoder-cn 后重跑。';
}
const SKILL_DIR = path.join(QODER_DIR, 'skills', PLUGIN_NAME);
const COMMANDS_DIR = path.join(QODER_DIR, 'commands', 'wf');
const AGENTS_DIR = path.join(QODER_DIR, 'agents');
const SETTINGS_FILE = path.join(QODER_DIR, 'settings.json');
const MANIFEST_DIR = path.join(QODER_DIR, 'expert-system');
const MANIFEST_FILE = path.join(MANIFEST_DIR, 'qoder-deployed.json');
const RECORD_STATE_FILE = path.join(MANIFEST_DIR, 'qoder-agent-records.json');
const BACKUP_DIR = path.join(MANIFEST_DIR, 'backups');
const BUILD_MARKER = '.zcode-qoder-build.json';
const ADAPTER_MARKER = '<!-- zcode-expert-system:qoder-adapter -->';

const SKIP_NAMES = new Set([
  'node_modules', '.git', '.github', '.claude', '.claude-plugin',
  '.zcode', '.zcode-plugin', '.qoder', '.qoder-plugin',
  '.mimosa', '.superpowers', '.pytest_cache', '__pycache__',
  'tests', 'dist', 'vendor', 'package-lock.json',
  // 审计/本地调查产物（修复轮 16 卫生项）：不是插件运行时资产，
  // 随整树复制等于把用户审计日志搬进 ~/.qoder/skills。
  '-X', 'dispatch.json',
]);

const SKIP_REL_PATHS = new Set(['context/store']);
const VALID_COLORS = new Set([
  'red', 'blue', 'green', 'yellow', 'purple', 'orange', 'pink', 'cyan',
]);

function log(msg) {
  console.log(msg);
}

function act(label, fn) {
  if (DRY_RUN) {
    log(`  [dry-run] ${label}`);
    return;
  }
  log(`  ${label}`);
  fn();
}

function ensureDir(dir) {
  if (!DRY_RUN) fs.mkdirSync(dir, { recursive: true });
}

function removePath(target, label) {
  act(label || `删除 ${target}`, () => {
    fs.rmSync(target, { recursive: true, force: true });
  });
}

function copyDir(src, dest, opts = {}) {
  const skip = new Set([...(opts.skip || []), ...SKIP_NAMES]);
  ensureDir(dest);
  for (const entry of fs.readdirSync(src, { withFileTypes: true })) {
    if (skip.has(entry.name)) continue;
    const srcPath = path.join(src, entry.name);
    const destPath = path.join(dest, entry.name);
    const rel = path.relative(PROJECT_ROOT, srcPath).split(path.sep).join('/');
    if (SKIP_REL_PATHS.has(rel)) continue;
    if (entry.isDirectory()) {
      copyDir(srcPath, destPath, opts);
    } else {
      fs.copyFileSync(srcPath, destPath);
    }
  }
}

/** T-2.6：categories.json 缓存（preflight 动态数量校验 + 领域过滤共用）。 */
const CATS_CACHE = (() => {
  try {
    return JSON.parse(
      fs.readFileSync(path.join(PROJECT_ROOT, 'config', 'categories.json'), 'utf8'));
  } catch { return {}; }
})();

/** T-2.6（§2.4.1/§2.4.4）：按 domains 计算要部署的 agent 文件名集合。
 *  domains=null（注册表缺失/未指定）→ 全量（返回 null 表示不过滤）。 */
function selectedAgentFiles(domains) {
  if (domains === null) return null;
  const files = new Set();
  for (const slug of domains) {
    const def = CATS_CACHE[slug];
    if (!def) continue;
    files.add(`${def.manager}.md`);
    for (const eid of def.expert_ids || []) files.add(`${eid}.md`);
  }
  return files;
}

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

function qoderColor(value) {
  return VALID_COLORS.has(value) ? value : 'blue';
}

/**
 * Convert our manager/expert Markdown into Qoder Subagent frontmatter.
 * Keep only documented fields; manager metadata/input/output are intentionally
 * dropped (Qoder ignores unknown fields, but a clean file is easier to audit).
 */
function buildQoderAgent(slugOrId, rawContent) {
  const { frontmatter, body } = parseMarkdown(rawContent);
  const heading = body.match(/^#\s+(.+)$/m);
  const name = frontmatter.name || (heading ? heading[1].trim() : slugOrId);
  const description = (frontmatter.description || name)
    .replace(/\r?\n/g, ' ').trim().replace(/"/g, "'");
  return {
    name,
    content: [
      '---',
      `name: "${name.replace(/"/g, "'")}"`,
      `description: "${description}"`,
      `color: ${qoderColor(frontmatter.color)}`,
      '---',
      '',
      ADAPTER_MARKER,
      '',
      body.trim(),
      '',
    ].join('\n'),
  };
}

function ensureTrailingSlashFree(p) {
  return p.replace(/\\/g, '/').replace(/\/+$/, '');
}

/**
 * Commands and SKILL.md are shared with ZCode/Claude. Rewrite host placeholders
 * only in the deployed Qoder copy; the source files stay host-neutral.
 */
function rewriteHostPaths(text, skillDir) {
  const sd = ensureTrailingSlashFree(skillDir);
  const replacements = [
    '${CLAUDE_PLUGIN_ROOT:-${ZCODE_PLUGIN_ROOT:-$QODER_PLUGIN_ROOT}}/skills/zcode-expert-system',
    '${CLAUDE_PLUGIN_ROOT:-$ZCODE_PLUGIN_ROOT}/skills/zcode-expert-system',
    '${QODER_PLUGIN_ROOT}/skills/zcode-expert-system',
    '${ZCODE_PLUGIN_ROOT}/skills/zcode-expert-system',
    '$ZCODE_PLUGIN_ROOT/skills/zcode-expert-system',
    '$CLAUDE_PLUGIN_ROOT/skills/zcode-expert-system',
    '${CLAUDE_PLUGIN_ROOT:-${ZCODE_PLUGIN_ROOT:-$QODER_PLUGIN_ROOT}}',
    '${CLAUDE_PLUGIN_ROOT:-$ZCODE_PLUGIN_ROOT}',
    '${QODER_PLUGIN_ROOT}',
    '${ZCODE_PLUGIN_ROOT}',
    '${CLAUDE_PLUGIN_ROOT}',
    '$ZCODE_PLUGIN_ROOT',
    '$CLAUDE_PLUGIN_ROOT',
  ];
  let out = text;
  for (const needle of replacements) {
    out = out.split(needle).join(sd);
  }
  return out;
}

/**
 * Add an ownership marker after frontmatter. It is an HTML comment, so Qoder
 * ignores it visually, but uninstall can recover our files if the manifest is lost.
 */
function markQoderMarkdown(content) {
  if (content.includes(ADAPTER_MARKER)) return content;
  const m = content.match(/^---\r?\n[\s\S]*?\r?\n---\r?\n/);
  if (m) {
    return m[0] + '\n' + ADAPTER_MARKER + '\n' + content.slice(m[0].length);
  }
  return ADAPTER_MARKER + '\n' + content;
}

function rewriteMarkdownTree(root, skillDir) {
  if (DRY_RUN || !fs.existsSync(root)) return 0;
  let changed = 0;
  const walk = (dir) => {
    for (const entry of fs.readdirSync(dir, { withFileTypes: true })) {
      const p = path.join(dir, entry.name);
      if (entry.isDirectory()) {
        walk(p);
      } else if (entry.isFile() && entry.name.endsWith('.md')) {
        const raw = fs.readFileSync(p, 'utf8');
        const next = rewriteHostPaths(raw, skillDir);
        if (next !== raw) {
          fs.writeFileSync(p, next, 'utf8');
          changed += 1;
        }
      }
    }
  };
  walk(root);
  return changed;
}

// ---------- 用户数据判定 + 归档区（修复轮 16 · P2-1 / P2-3）----------
//
// 技能目录的判定基准 = **该技能对应的安装源复现树**：
//   · 主技能 → 本仓库按 Qoder 变换复现（copyDir 的跳过规则 + .md 宿主路径重写）
//   · vendor 技能 → `vendor/skills/<名>` 原样（安装侧不做重写）
// 安装器自己写的 `.zcode-qoder-build.json` 不算用户数据（两侧都剔掉）。
// 逐文件比 size + sha256：多余文件 / 内容不同 = 老板改过。
const INSTALL_ARTIFACTS = new Set([BUILD_MARKER]);
const ARCHIVE_STAMP = new Date().toISOString().replace(/[:.]/g, '-');

function sha256(buf) {
  return crypto.createHash('sha256').update(buf).digest('hex');
}

/**
 * 复现安装源在某技能目录里的**期望字节**。
 * @param {string} srcRoot  源根（主技能 = PROJECT_ROOT；vendor = 该技能目录）
 * @param {object} opts
 * @param {string} opts.baseRoot  相对路径基准（期望树的键 = 相对部署根的路径）
 * @param {boolean} [opts.rewrite] 是否做 .md 宿主路径重写（仅主技能为 true）
 */
function expectedTree(srcRoot, { baseRoot, rewrite = false }) {
  const map = new Map();
  let readable = true;
  const walk = (dir) => {
    let entries;
    try {
      entries = fs.readdirSync(dir, { withFileTypes: true });
    } catch {
      readable = false;
      return;
    }
    for (const entry of entries) {
      if (SKIP_NAMES.has(entry.name) || INSTALL_ARTIFACTS.has(entry.name)) continue;
      const abs = path.join(dir, entry.name);
      const projectRel = path.relative(PROJECT_ROOT, abs).split(path.sep).join('/');
      if (SKIP_REL_PATHS.has(projectRel)) continue;
      if (entry.isDirectory()) {
        walk(abs);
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
      if (rewrite && abs.endsWith('.md')) {
        buf = Buffer.from(rewriteHostPaths(buf.toString('utf8'), SKILL_DIR), 'utf8');
      }
      const rel = path.relative(baseRoot, abs).split(path.sep).join('/');
      map.set(rel, { size: buf.length, digest: sha256(buf) });
    }
  };
  walk(srcRoot);
  return { map, readable: readable && map.size > 0 };
}

/** 内容级判定：返回 { hasUserFiles, unverified, reasons }。 */
function inspectSkillUserFiles(dir, expected) {
  if (!expected.readable) {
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
      if (INSTALL_ARTIFACTS.has(entry.name)) continue;   // 安装器自己的 marker
      const rel = relPrefix ? `${relPrefix}/${entry.name}` : entry.name;
      const child = path.join(abs, entry.name);
      if (entry.isDirectory()) {
        walk(child, rel);
        continue;
      }
      if (!entry.isFile()) {
        reasons.push(`多余文件（非常规）：${rel}`);
        continue;
      }
      if (!expected.map.has(rel)) {
        reasons.push(`多余文件：${rel}`);
        continue;
      }
      const expect = expected.map.get(rel);
      let stat;
      try {
        stat = fs.statSync(child);
      } catch {
        unverified = true;
        reasons.push(`无法读取：${rel}`);
        continue;
      }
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
      if (sha256(buf) !== expect.digest) reasons.push(`内容不同：${rel}`);
    }
  };
  walk(dir, '');
  return { hasUserFiles: reasons.length > 0, unverified, reasons };
}

function userDataHint(reasons) {
  const shown = (reasons || []).slice(0, 3).join('；');
  const more = (reasons || []).length > 3 ? `；等 ${reasons.length} 处` : '';
  return shown + more;
}

/**
 * 覆盖/删除前的内容比对 + 归档（与 ZCode 侧同一口径）：
 * 内容与期望不同 → 移入 `expert-system/backups/qoder-<kind>-<ts>/<相对路径>`
 * 保留并打印；内容相同 → 返回 null（调用方可直接覆盖/删除，不留垃圾）。
 */
function archiveIfChanged(dest, expectedText, kind, rel) {
  if (!fs.existsSync(dest)) return null;
  let current;
  try {
    current = fs.readFileSync(dest, 'utf8');
  } catch (err) {
    throw new Error(
      `无法读取待删除的 Qoder ${kind} 文件（拒绝无备份删除）：${dest}：${err.message}`);
  }
  if (current === expectedText) return null;
  const target = path.join(BACKUP_DIR, `qoder-${kind}-${ARCHIVE_STAMP}`, rel);
  if (DRY_RUN) {
    log(`  [dry-run] 将归档被改动的 ${kind} 文件 ${rel} → ${target}`);
    return target;
  }
  fs.mkdirSync(path.dirname(target), { recursive: true });
  fs.renameSync(dest, target);
  log(`  备份被改动的 ${kind} 文件（内容与安装源不同）：${target}`);
  return target;
}

function hashSourceTree(root) {
  const h = crypto.createHash('sha256');
  const walk = (dir) => {
    for (const entry of fs.readdirSync(dir, { withFileTypes: true }).sort(
      (a, b) => a.name.localeCompare(b.name))) {
      if (SKIP_NAMES.has(entry.name)) continue;
      const p = path.join(dir, entry.name);
      const rel = path.relative(root, p).split(path.sep).join('/');
      if (SKIP_REL_PATHS.has(rel)) continue;
      if (entry.isDirectory()) {
        h.update('D:' + rel + '\n');
        walk(p);
      } else {
        h.update('F:' + rel + '\n');
        h.update(fs.readFileSync(p));
      }
    }
  };
  walk(root);
  return h.digest('hex');
}

function readJson(file, fallback = null) {
  try {
    if (!fs.existsSync(file)) return fallback;
    return JSON.parse(fs.readFileSync(file, 'utf8'));
  } catch {
    return fallback;
  }
}

function writeJson(file, data) {
  if (DRY_RUN) return;
  const text = JSON.stringify(data, null, 2) + '\n';
  fs.mkdirSync(path.dirname(file), { recursive: true });
  const tmp = `${file}.tmp-${process.pid}-${Date.now()}`;
  fs.writeFileSync(tmp, text, 'utf8');
  fs.renameSync(tmp, file);
}

function backupFile(file, backupRoot) {
  if (DRY_RUN || !fs.existsSync(file)) return null;
  fs.mkdirSync(backupRoot, { recursive: true });
  const stamp = new Date().toISOString().replace(/[:.]/g, '-');
  const dest = path.join(backupRoot, `${path.basename(file)}.bak-${stamp}`);
  fs.copyFileSync(file, dest);
  return dest;
}

/** 技能目录必须存在的运行时组件（相对技能根）。
 *
 * v3.2.5：`scripts/workflow_check.py` 是 `/wf:*` 命令的机械核对入口
 * （含 dispatch 派发证据门禁），`config/categories.json` 的 32 类
 * description 是域路由画像，`templates` / `references` 是账本模板与
 * 阶段说明。缺一项，装出来的就是残件。
 */
const RUNTIME_COMPONENTS = [
  'scripts/workflow_check.py',
  'config/categories.json',
  'config/experts.json',
  'config/workflow.json',
  'templates',
  'references',
  'agents',
  'commands',
  'hooks',
  'SKILL.md',
  'zcode_dev_workflow.py',
  'zcode_expert_system.py',
  'skill_entry.py',
];

/** 不得出现在技能目录里的开发期内容（源树回归防线不属于运行时）。 */
const FORBIDDEN_IN_SKILL = ['tests', 'vendor', '.pytest_cache', '.superpowers'];

/** 校验 `<root>/config/categories.json`：32 类且每类 description 可读。 */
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
      `config/categories.json 有 ${noDesc.length} 个分类缺 description：`
      + noDesc.slice(0, 6).join(', '));
  }
  return problems;
}

/**
 * 部署后校验（v3.2.5）：技能目录缺运行时组件、或夹带 tests/vendor 即失败。
 * 校验失败抛错 → main 捕获 → rc=1，不写部署清单（不留「已安装」假象）。
 */
function verifyDeployment() {
  if (DRY_RUN) return;
  // T-2.6（P4）：默认技能目录不嵌 agents/ 副本，故不校验 agents 组件；
  // 仅 --keep-skill-agents 启用嵌入时才校验。
  const components = KEEP_SKILL_AGENTS
    ? RUNTIME_COMPONENTS
    : RUNTIME_COMPONENTS.filter(rel => rel !== 'agents');
  const problems = components
    .filter(rel => !fs.existsSync(path.join(SKILL_DIR, rel)))
    .map(rel => `缺 ${rel}`);
  problems.push(...checkCategoriesProfile(SKILL_DIR));
  for (const name of FORBIDDEN_IN_SKILL) {
    if (fs.existsSync(path.join(SKILL_DIR, name))) {
      problems.push(`技能目录混入开发期内容：${name}/`);
    }
  }
  if (problems.length) {
    throw new Error(
      '部署校验失败（技能目录不完整）：' + problems.join('；') +
      '；请检查源树后重装（未写入部署清单）');
  }
  log(`  ✅ 部署校验通过：workflow_check / categories(32 类) / templates / references 均在位`);
}

function preflight() {
  const required = [
    'SKILL.md', 'config', 'agents', 'commands', 'hooks',
    'scripts', 'references', 'templates',
    'scripts/workflow_check.py', 'config/categories.json',
    'zcode_dev_workflow.py', 'zcode_expert_system.py',
    'hooks/prepend-global-rules-reminder.mjs',
  ];
  const missing = required.filter(rel => !fs.existsSync(path.join(PROJECT_ROOT, rel)));
  if (missing.length) {
    throw new Error(`[preflight] 源树缺少 Qoder 部署必需组件：${missing.join(', ')}`);
  }

  const profileProblems = checkCategoriesProfile(PROJECT_ROOT);
  if (profileProblems.length) {
    throw new Error(`[preflight] 源树类目画像不完整：${profileProblems.join('；')}`);
  }

  const agents = fs.readdirSync(path.join(PROJECT_ROOT, 'agents'))
    .filter(f => f.endsWith('.md'));
  const managers = agents.filter(f => f.startsWith('manager-'));
  const experts = agents.filter(f => f.startsWith('expert-'));
  // 源树完整性校验：源树始终是全量 32/331（--domains 只影响部署写哪些，
  // 不裁剪源树）。子集安装时额外校验选中领域文件齐全（T-2.6）。
  if (managers.length !== 32 || experts.length !== 331) {
    throw new Error(
      `[preflight] agents 数量异常：manager=${managers.length}（应为 32），` +
      `expert=${experts.length}（应为 331）`
    );
  }
  if (DOMAINS) {
    const filter = selectedAgentFiles(DOMAINS);
    const missing = [...filter].filter(f => !agents.includes(f));
    if (missing.length) {
      throw new Error(
        `[preflight] 源树缺少选中领域的 agent：${missing.slice(0, 6).join(', ')}` +
        (missing.length > 6 ? ` 等 ${missing.length} 个` : ''));
    }
  }

  if (fs.existsSync(SETTINGS_FILE)) {
    let parsed;
    try {
      parsed = JSON.parse(fs.readFileSync(SETTINGS_FILE, 'utf8'));
    } catch (err) {
      throw new Error(`[preflight] ~/.qoder/settings.json 不是合法 JSON，拒绝合并 Hook：${err.message}`);
    }
    if (!parsed || typeof parsed !== 'object' || Array.isArray(parsed)) {
      throw new Error('[preflight] ~/.qoder/settings.json 顶层必须是对象，拒绝合并 Hook');
    }
    if (parsed.hooks !== undefined && (
      !parsed.hooks || typeof parsed.hooks !== 'object' || Array.isArray(parsed.hooks)
    )) {
      throw new Error('[preflight] settings.json 的 hooks 字段不是对象，拒绝覆盖');
    }
    for (const evt of ['UserPromptSubmit', 'PreToolUse']) {
      if (parsed.hooks && parsed.hooks[evt] !== undefined
          && !Array.isArray(parsed.hooks[evt])) {
        throw new Error(
          `[preflight] settings.json 的 hooks.${evt} 必须是数组，` +
          '当前形状无法安全合并，已中止（未修改任何文件）'
        );
      }
    }
  }

  return { managers: managers.length, experts: experts.length };
}

function loadSourceHash() {
  return hashSourceTree(PROJECT_ROOT);
}

function installSkill(sourceHash) {
  const existingMarker = readJson(path.join(SKILL_DIR, BUILD_MARKER), null);
  if (existingMarker && existingMarker.sourceHash === sourceHash
      && fs.existsSync(path.join(SKILL_DIR, 'SKILL.md'))) {
    log(`  = Qoder 技能已是当前版本，跳过复制：${SKILL_DIR}`);
    return null;
  }

  let backup = null;
  if (fs.existsSync(SKILL_DIR)) {
    if (!isQoderOwnedDir(SKILL_DIR)) {
      throw new Error(
        `拒绝覆盖非本插件创建的技能目录：${SKILL_DIR}` +
        '（未找到 .zcode-qoder-build.json；请先移走该目录）');
    }
    const stamp = new Date().toISOString().replace(/[:.]/g, '-');
    backup = path.join(BACKUP_DIR, `${PLUGIN_NAME}-skill-${stamp}`);
    act(`备份旧 Qoder 技能 → ${backup}`, () => {
      fs.mkdirSync(BACKUP_DIR, { recursive: true });
      fs.cpSync(SKILL_DIR, backup, { recursive: true });
      fs.rmSync(SKILL_DIR, { recursive: true, force: true });
    });
  }

  try {
    act(`复制技能到 ${SKILL_DIR}`, () => {
      fs.mkdirSync(SKILL_DIR, { recursive: true });
      // T-2.6（P4）：默认不嵌 skills/<name>/agents 子树副本；仅
      // --keep-skill-agents 显式启用时恢复嵌入。
      copyDir(PROJECT_ROOT, SKILL_DIR, {
        skip: KEEP_SKILL_AGENTS ? undefined : ['agents'],
      });
    });
    if (!DRY_RUN) {
      const rewritten = rewriteMarkdownTree(SKILL_DIR, SKILL_DIR);
      writeJson(path.join(SKILL_DIR, BUILD_MARKER), {
        host: 'qoder',
        adapterMarker: ADAPTER_MARKER,
        version: readJson(path.join(PROJECT_ROOT, 'package.json'), {}).version,
        sourceHash,
        rewrittenMarkdownFiles: rewritten,
      });
    }
  } catch (err) {
    if (!DRY_RUN && backup && fs.existsSync(backup)) {
      try {
        fs.rmSync(SKILL_DIR, { recursive: true, force: true });
        fs.cpSync(backup, SKILL_DIR, { recursive: true });
        log(`⚠️  技能复制失败，已从备份恢复：${backup}`);
      } catch (restoreErr) {
        log(`⚠️  技能回滚失败，请手工恢复：${backup}（${restoreErr.message}）`);
      }
    }
    throw err;
  }
  return backup;
}

function installVendorSkills(sourceHash) {
  const srcRoot = path.join(PROJECT_ROOT, 'vendor', 'skills');
  // null 表示源缺失：调用方必须保留上版清单，不能静默删除已部署技能。
  if (!fs.existsSync(srcRoot)) return null;
  const names = [];
  const conflicts = [];
  for (const entry of fs.readdirSync(srcRoot, { withFileTypes: true })) {
    if (!entry.isDirectory()) continue;
    const name = entry.name;
    const src = path.join(srcRoot, name);
    const dest = path.join(QODER_DIR, 'skills', name);
    if (fs.existsSync(dest) && !isQoderOwnedDir(dest)) {
      log(`  ⚠️  技能 ${name} 已存在且不属于本插件，保留用户版本并跳过`);
      conflicts.push(`skills/${name}`);
      continue;
    }
    const marker = readJson(path.join(dest, BUILD_MARKER), null);
    if (marker && marker.sourceHash === hashSourceTree(src)) {
      log(`  = Qoder 技能 ${name} 已是最新，跳过`);
      names.push(name);
      continue;
    }
    if (fs.existsSync(dest)) {
      const stamp = new Date().toISOString().replace(/[:.]/g, '-');
      act(`备份旧技能 ${name}`, () => {
        const backup = path.join(BACKUP_DIR, `${name}-${stamp}`);
        fs.mkdirSync(BACKUP_DIR, { recursive: true });
        fs.cpSync(dest, backup, { recursive: true });
        fs.rmSync(dest, { recursive: true, force: true });
      });
    }
    act(`部署 Qoder 技能 ${name}`, () => {
      fs.mkdirSync(dest, { recursive: true });
      copyDir(src, dest);
    });
    if (!DRY_RUN) {
      writeJson(path.join(dest, BUILD_MARKER), {
        host: 'qoder',
        adapterMarker: ADAPTER_MARKER,
        version: readJson(path.join(PROJECT_ROOT, 'package.json'), {}).version,
        sourceHash: hashSourceTree(src),
      });
    }
    names.push(name);
  }
  return { names, conflicts };
}

function isOwnedCommand(text) {
  if (text.includes(ADAPTER_MARKER)) return true;
  return text.includes(ensureTrailingSlashFree(SKILL_DIR));
}

function installCommands() {
  const srcDir = path.join(PROJECT_ROOT, 'commands', 'wf');
  const deployed = [];
  const conflicts = [];
  if (!fs.existsSync(srcDir)) return { commands: deployed, conflicts };

  if (!DRY_RUN) fs.mkdirSync(COMMANDS_DIR, { recursive: true });
  for (const file of fs.readdirSync(srcDir)) {
    if (!file.endsWith('.md')) continue;
    const src = path.join(srcDir, file);
    const dest = path.join(COMMANDS_DIR, file);
    const content = markQoderMarkdown(
      rewriteHostPaths(fs.readFileSync(src, 'utf8'), SKILL_DIR));
    if (fs.existsSync(dest)) {
      const old = fs.readFileSync(dest, 'utf8');
      if (!isOwnedCommand(old)) {
        log(`  ⚠️  命令 wf:${file.replace(/\.md$/, '')} 已存在且不属于本插件，保留用户版本`);
        conflicts.push(`wf/${file}`);
        continue;
      }
      if (old === content) {
        deployed.push(`wf/${file}`);
        continue;
      }
      // 修复轮 16 · P2-3：老板改过的命令先归档，再覆盖。
      archiveIfChanged(dest, content, 'commands', `wf/${file}`);
    }
    act(`部署 Qoder 命令 wf:${file.replace(/\.md$/, '')}`, () => {
      fs.writeFileSync(dest, content, 'utf8');
    });
    deployed.push(`wf/${file}`);
  }
  return { commands: deployed, conflicts };
}

function installAgents() {
  const srcDir = path.join(PROJECT_ROOT, 'agents');
  const deployed = [];
  const conflicts = [];
  if (!DRY_RUN) fs.mkdirSync(AGENTS_DIR, { recursive: true });

  // T-2.6：只部署 DOMAINS 选中的 agent（null=全量）。
  const filter = selectedAgentFiles(DOMAINS);

  let updated = 0;
  let skipped = 0;
  for (const file of fs.readdirSync(srcDir)) {
    if (!file.endsWith('.md')) continue;
    if (!file.startsWith('manager-') && !file.startsWith('expert-')) continue;
    if (filter && !filter.has(file)) continue;
    const src = path.join(srcDir, file);
    const dest = path.join(AGENTS_DIR, file);
    const built = buildQoderAgent(file.replace(/\.md$/, ''), fs.readFileSync(src, 'utf8'));
    if (fs.existsSync(dest)) {
      const old = fs.readFileSync(dest, 'utf8');
      if (!old.includes(ADAPTER_MARKER)) {
        log(`  ⚠️  子代理 ${file} 已存在且不属于本插件，保留用户版本`);
        conflicts.push(file);
        continue;
      }
      if (old === built.content) {
        deployed.push(file);
        skipped += 1;
        continue;
      }
      // 修复轮 16 · P2-3：老板改过的子代理先归档，再覆盖。
      archiveIfChanged(dest, built.content, 'agents', file);
    }
    if (!DRY_RUN) fs.writeFileSync(dest, built.content, 'utf8');
    deployed.push(file);
    updated += 1;
  }
  log(`  子代理：${deployed.length} 个（更新 ${updated} / 已最新 ${skipped} / 冲突 ${conflicts.length}）`);
  return { agents: deployed, conflicts };
}

/**
 * 记录层同步：Qoder 智能体列表读 main.sqlite.agent_profiles，只删正文文件
 * 会留下界面幽灵。卸载=归档、重装=恢复；DB 缺失时跳过，锁冲突/schema 不符
 * 时中止（--skip-agent-records 可显式放行）。
 */
function agentNameFor(file, nameMap) {
  if (nameMap && nameMap[file]) return nameMap[file];
  // 源文件可能在新版已删除（stale 清理）；此时从已部署副本取显示名。
  const candidates = [
    path.join(PROJECT_ROOT, 'agents', file),
    path.join(AGENTS_DIR, file),
  ];
  for (const src of candidates) {
    if (!fs.existsSync(src)) continue;
    try {
      return buildQoderAgent(file.replace(/\.md$/, ''),
        fs.readFileSync(src, 'utf8')).name;
    } catch {
      // try next
    }
  }
  return null;
}

function ensureQoderClosedForRecords() {
  if (DRY_RUN) return;   // 预演只读，不需要进程独占
  const dbPath = agentRecords.resolveQoderDbPath(QODER_DIR);
  if (!fs.existsSync(dbPath) || !agentRecords.qoderProcessRunning()) return;
  if (SKIP_AGENT_RECORDS) {
    log('  ⚠️  检测到 Qoder 正在运行；--skip-agent-records：跳过记录层，界面可能残留');
    return;
  }
  throw new Error(
    '检测到 Qoder 正在运行。运行中的 Qoder 可能回写数据库，使归档/恢复失效；'
    + `请退出 Qoder 后重试（数据库：${dbPath}）。`
    + '确需在运行中继续请加 --skip-agent-records。');
}

function readRecordState() {
  return readJson(RECORD_STATE_FILE, {});
}

function mergeRecordState(ids, names) {
  if (!ids || !ids.length) return;
  const prev = readRecordState();
  const rowIds = [...new Set([...(Array.isArray(prev.rowIds) ? prev.rowIds : []),
    ...ids])];
  const next = {
    host: 'qoder',
    archivedAt: new Date().toISOString(),
    rowIds,
    names: { ...(prev.names || {}), ...(names || {}) },
  };
  if (DRY_RUN) {
    log(`  [dry-run] 将记录 ${rowIds.length} 个待恢复行 ID → ${RECORD_STATE_FILE}`);
    return;
  }
  fs.mkdirSync(MANIFEST_DIR, { recursive: true });
  writeJson(RECORD_STATE_FILE, next);
}

function clearRecordState() {
  if (!fs.existsSync(RECORD_STATE_FILE)) return;
  if (DRY_RUN) {
    log(`  [dry-run] 将清除记录恢复状态 ${RECORD_STATE_FILE}`);
    return;
  }
  fs.rmSync(RECORD_STATE_FILE, { force: true });
}

function syncAgentRecords({ files, restore, remove, nameMap, label, checkOnly = false,
  rowIds = null, requireRecords = false }) {
  const names = new Map();
  for (const file of files || []) {
    const name = agentNameFor(file, nameMap);
    if (name) names.set(file, name);
  }
  const recordFiles = [...names.keys()];
  try {
    const res = agentRecords.setAgentProfilesArchived({
      qoderDir: QODER_DIR, agentFiles: recordFiles,
      agentNames: Object.fromEntries(names), rowIds,
      restore, remove, dryRun: DRY_RUN || checkOnly, logger: log,
    });
    if (res.status === 'no-db') {
      log(`  未检测到 Qoder 数据库（${agentRecords.resolveQoderDbPath(QODER_DIR)}），`
        + `跳过智能体记录${label}`);
    } else if (recordFiles.length < (files || []).length) {
      log(`  ⚠️  ${(files || []).length - recordFiles.length} 个子代理无法解析显示名，`
        + `未同步其记录`);
    }
    if (requireRecords && res.status === 'ok' && recordFiles.length > 0
        && res.matched === 0 && !res.alreadyArchived) {
      const msg = `智能体记录${label}匹配到 0 行（owner/名称可能已变化），`
        + 'Qoder 界面可能残留；请核对数据库后重试，'
        + '或加 --skip-agent-records 显式跳过。';
      if (DRY_RUN) log(`  ⚠️  ${msg}`);
      else throw new Error(msg);
    }
    return { ...res, names };
  } catch (err) {
    if (SKIP_AGENT_RECORDS) {
      log(`  ⚠️  智能体记录${label}失败（--skip-agent-records：继续）：${err.message}`);
      return { status: 'skipped', error: err.message, names };
    }
    throw new Error(
      `智能体记录${label}失败，已中止（部署清单未更新，请修复后重跑）：`
      + `${err.message}（确需跳过请加 --skip-agent-records，`
      + '重启 Qoder 后界面可能仍显示记录）');
  }
}

function sourceAgentFiles() {
  const out = [];
  const srcDir = path.join(PROJECT_ROOT, 'agents');
  if (!fs.existsSync(srcDir)) return out;
  // T-2.6：按 DOMAINS 过滤（null=全量）。
  const filter = selectedAgentFiles(DOMAINS);
  for (const file of fs.readdirSync(srcDir)) {
    if (!file.endsWith('.md')) continue;
    if (!file.startsWith('manager-') && !file.startsWith('expert-')) continue;
    if (filter && !filter.has(file)) continue;
    out.push(file);
  }
  return out;
}

function ownedStaleAgents(previous, current) {
  const keep = new Set(current);
  const out = [];
  for (const name of previous) {
    if (keep.has(name)) continue;
    const p = path.join(AGENTS_DIR, name);
    if (!fs.existsSync(p)) continue;
    try {
      if (fs.readFileSync(p, 'utf8').includes(ADAPTER_MARKER)) out.push(name);
    } catch {
      // unreadable -> removeStaleAgents 也会跳过
    }
  }
  return out;
}

function removeStaleVendorSkills(previous, current) {
  const keep = new Set(current);
  let removed = 0;
  for (const name of previous) {
    if (keep.has(name)) continue;
    const target = path.join(QODER_DIR, 'skills', name);
    if (!fs.existsSync(target)) continue;
    if (!isQoderOwnedDir(target)) {
      log(`  ⚠️  陈旧技能 ${name} 已不属于本插件，保留用户版本`);
      continue;
    }
    const stamp = new Date().toISOString().replace(/[:.]/g, '-');
    act(`备份并移除陈旧技能 ${name}`, () => {
      const backup = path.join(BACKUP_DIR, `stale-${name}-${stamp}`);
      fs.mkdirSync(BACKUP_DIR, { recursive: true });
      fs.cpSync(target, backup, { recursive: true });
      fs.rmSync(target, { recursive: true, force: true });
    });
    removed += 1;
  }
  return removed;
}

function removeStaleAgents(previous, current) {
  const keep = new Set(current);
  let removed = 0;
  for (const name of previous) {
    if (keep.has(name)) continue;
    const p = path.join(AGENTS_DIR, name);
    if (!fs.existsSync(p)) continue;
    try {
      if (!fs.readFileSync(p, 'utf8').includes(ADAPTER_MARKER)) {
        log(`  ⚠️  陈旧子代理 ${name} 已不属于本插件，保留用户版本`);
        continue;
      }
    } catch {
      continue;
    }
    removePath(p, `移除陈旧 Qoder 子代理 ${name}`);
    removed += 1;
  }
  return removed;
}

function removeStaleCommands(previous, current) {
  const keep = new Set(current);
  let removed = 0;
  for (const rel of previous) {
    if (keep.has(rel)) continue;
    const p = path.join(QODER_DIR, 'commands', rel);
    if (!fs.existsSync(p)) continue;
    try {
      if (!isOwnedCommand(fs.readFileSync(p, 'utf8'))) {
        log(`  ⚠️  陈旧命令 ${rel} 已不属于本插件，保留用户版本`);
        continue;
      }
    } catch {
      continue;
    }
    removePath(p, `移除陈旧 Qoder 命令 ${rel}`);
    removed += 1;
  }
  return removed;
}

function hookEntry() {
  const hookFile = path.join(SKILL_DIR, 'hooks', 'prepend-global-rules-reminder.mjs');
  return {
    type: 'command',
    command: `node "${ensureTrailingSlashFree(hookFile)}"`,
    name: HOOK_NAME,
    timeout: 3,
    statusMessage: 'zcode-expert-system: 注入专家体系触发规则…',
  };
}

function guardEntry() {
  const guardFile = path.join(SKILL_DIR, 'hooks', 'guard-dispatch.mjs');
  return {
    type: 'command',
    command: `node "${ensureTrailingSlashFree(guardFile)}"`,
    name: GUARD_NAME,
    timeout: 5,
    statusMessage: 'zcode-expert-system: 校验专家派发…',
  };
}

function isOwnHook(hook) {
  if (!hook || typeof hook !== 'object') return false;
  if (hook.name === HOOK_NAME) return true;
  if (typeof hook.command !== 'string') return false;
  const ownPath = ensureTrailingSlashFree(path.join(
    SKILL_DIR, 'hooks', 'prepend-global-rules-reminder.mjs'));
  return hook.command.includes(ownPath);
}

function isOwnGuard(hook) {
  if (!hook || typeof hook !== 'object') return false;
  if (hook.name === GUARD_NAME) return true;
  if (typeof hook.command !== 'string') return false;
  const ownPath = ensureTrailingSlashFree(path.join(
    SKILL_DIR, 'hooks', 'guard-dispatch.mjs'));
  return hook.command.includes(ownPath);
}

/** 合并某个事件：清理本插件旧条目后追加新条目；matcher 组仅用于 PreToolUse。 */
function mergeEvent(groups, isOwn, entry, matcher) {
  const list = Array.isArray(groups) ? groups : [];
  const cleaned = list
    .map(group => {
      if (!group || typeof group !== 'object' || !Array.isArray(group.hooks)) return group;
      return { ...group, hooks: group.hooks.filter(h => !isOwn(h)) };
    })
    .filter(group => !group || typeof group !== 'object'
      || !Array.isArray(group.hooks) || group.hooks.length > 0);
  const wrapper = matcher ? { matcher, hooks: [entry] } : { hooks: [entry] };
  return [...cleaned, wrapper];
}

function mergeHook() {
  const settings = fs.existsSync(SETTINGS_FILE)
    ? JSON.parse(fs.readFileSync(SETTINGS_FILE, 'utf8'))
    : {};
  const hooks = (settings.hooks && typeof settings.hooks === 'object') ? settings.hooks : {};

  const nextHooks = {
    ...hooks,
    UserPromptSubmit: mergeEvent(hooks.UserPromptSubmit, isOwnHook, hookEntry()),
    PreToolUse: mergeEvent(hooks.PreToolUse, isOwnGuard, guardEntry(),
      'Agent|Task|Workflow'),
  };
  const next = { ...settings, hooks: nextHooks };
  const before = fs.existsSync(SETTINGS_FILE) ? fs.readFileSync(SETTINGS_FILE, 'utf8') : '';
  const after = JSON.stringify(next, null, 2) + '\n';
  if (before === after) {
    log('  = Qoder Hook 已存在且内容一致');
    return { changed: false, settings: next };
  }

  if (fs.existsSync(SETTINGS_FILE)) {
    const backup = backupFile(SETTINGS_FILE, path.join(MANIFEST_DIR, 'backups', 'settings'));
    if (backup) log(`  备份 Qoder settings → ${backup}`);
  }
  act(`合并 UserPromptSubmit + PreToolUse Hook → ${SETTINGS_FILE}`, () => {
    // 与 writeJson 一致：tmp + rename，避免中断/磁盘满截断用户全局配置。
    writeJson(SETTINGS_FILE, next);
  });
  return { changed: true, settings: next };
}

function writeManifest(data) {
  if (DRY_RUN) {
    log(`  [dry-run] 写入部署清单 ${MANIFEST_FILE}`);
    return;
  }
  fs.mkdirSync(MANIFEST_DIR, { recursive: true });
  writeJson(MANIFEST_FILE, data);
}

function install() {
  const pkg = readJson(path.join(PROJECT_ROOT, 'package.json'), {});
  log(`开始部署 ${PLUGIN_NAME} 到 Qoder ...`);
  log(`源目录: ${PROJECT_ROOT}`);
  log(`Qoder 目录: ${QODER_DIR}${DRY_RUN ? '   [dry-run：不改动磁盘]' : ''}`);
  const dirNote = qoderDirNote();
  if (dirNote) log(dirNote);
  log('');

  const counts = preflight();
  const previous = readJson(MANIFEST_FILE, {});
  const sourceHash = loadSourceHash();

  log(`[0/5] 校验 Qoder 智能体记录库`);
  log('  记录层需要读写数据库；请先退出 Qoder（检测到运行中会中止）。');
  ensureQoderClosedForRecords();
  syncAgentRecords({
    files: sourceAgentFiles(),
    restore: true,
    nameMap: previous.agentNames,
    label: '预检',
    checkOnly: true,
  });

  log(`[1/5] 技能 → ${SKILL_DIR}`);
  const skillBackup = installSkill(sourceHash);

  log(`[2/5] vendored 技能`);
  const vendorResult = installVendorSkills(sourceHash);
  const vendorSourcePresent = vendorResult !== null;
  const vendorSkills = vendorSourcePresent
    ? vendorResult.names
    : (Array.isArray(previous.vendorSkills) ? previous.vendorSkills : []);
  if (!vendorSourcePresent) {
    log('  ⚠️  源树未包含 vendor/skills，保留上版已部署技能，跳过 stale 清理');
  }
  const removedVendorSkills = vendorSourcePresent
    ? removeStaleVendorSkills(
      Array.isArray(previous.vendorSkills) ? previous.vendorSkills : [],
      vendorSkills)
    : 0;

  log(`[3/5] 命令 → ${COMMANDS_DIR}`);
  const commandResult = installCommands();
  const commands = commandResult.commands;

  log(`[4/5] 子代理 → ${AGENTS_DIR}`);
  const agentResult = installAgents();
  const agents = agentResult.agents;
  const previousAgents = Array.isArray(previous.agents) ? previous.agents : [];
  const staleAgents = ownedStaleAgents(previousAgents, agents);
  if (staleAgents.length) {
    syncAgentRecords({
      files: staleAgents,
      restore: false,
      nameMap: previous.agentNames,
      label: '归档陈旧子代理',
    });
  }
  const removedAgents = removeStaleAgents(previousAgents, agents);
  const agentNames = {};
  for (const file of agents) {
    const name = agentNameFor(file, previous.agentNames);
    if (name) agentNames[file] = name;
  }
  const recordState = readRecordState();
  const restoreIds = Array.isArray(recordState.rowIds) ? recordState.rowIds : [];
  if (restoreIds.length) {
    // 只恢复上次卸载归档的行 ID，避免把用户手动归档的专家重新启用。
    const res = syncAgentRecords({
      files: agents, restore: true, nameMap: agentNames,
      rowIds: restoreIds, label: '恢复',
    });
    if (res.status === 'ok') clearRecordState();
    else log(`  记录恢复状态暂留（${RECORD_STATE_FILE}），数据库可用后重试安装`);
  } else {
    log('  无待恢复的智能体记录（仅恢复本插件卸载时归档的行）');
  }
  const removedCommands = removeStaleCommands(
    Array.isArray(previous.commands) ? previous.commands : [], commands);
  const conflicts = [
    ...(vendorResult ? vendorResult.conflicts : []),
    ...commandResult.conflicts,
    ...agentResult.conflicts,
  ];

  log(`[5/5] UserPromptSubmit + PreToolUse Hook → ${SETTINGS_FILE}`);
  const hook = mergeHook();

  // 守卫用户级落位（M5 · plan v2 §4.3/§7.4）：Qoder 无 process 钩子的 env 注入
  // 通道，模式只能落用户级文件；已存在一律不覆盖（重装换密钥 = 存量锚点全灭）。
  const modeRes = guardMode.writeModeDefault(QODER_DIR, guardMode.DEFAULT_MODE,
    { dryRun: DRY_RUN, logger: log });
  const keyRes = guardMode.ensureGuardKey(QODER_DIR,
    { dryRun: DRY_RUN, logger: log });

  // 部署后校验：技能目录不完整即抛错，不写部署清单（不留「已安装」假象）。
  verifyDeployment();

  writeManifest({
    host: 'qoder',
    version: pkg.version || '0.0.0',
    deployedAt: new Date().toISOString(),
    skillDir: SKILL_DIR,
    commandsDir: COMMANDS_DIR,
    agentsDir: AGENTS_DIR,
    settingsFile: SETTINGS_FILE,
    hookName: HOOK_NAME,
    commands,
    agents,
    agentNames,
    vendorSkills,
    conflicts,
    skillBackup,
  });

  if (DRY_RUN) {
    log('');
    log('ℹ️  dry-run 结束：以上为计划动作，磁盘未改动。');
    return 0;
  }

  log('');
  log(`✅ Qoder 部署完成：${counts.managers} 个总经理 + ${counts.experts} 位专家`);
  log(`   技能：${SKILL_DIR}`);
  log(`   命令：${COMMANDS_DIR}（/wf:triage、/wf:plan、/wf:check …）`);
  log(`   子代理：${AGENTS_DIR}`);
  log(`   Hook：${SETTINGS_FILE} → UserPromptSubmit + PreToolUse（派发守卫）`);
  if (removedAgents || removedCommands || removedVendorSkills) {
    log(`   清理陈旧：${removedAgents} 个子代理 / ${removedCommands} 个命令 / ` +
        `${removedVendorSkills} 个技能`);
  }
  if (conflicts.length) {
    log(`   ⚠️  保留用户同名资产 ${conflicts.length} 个（未覆盖）：`);
    for (const c of conflicts.slice(0, 8)) log(`      · ${c}`);
  }
  log('');
  log('下一步：');
  log('  1. 重启 Qoder 或新建任务（Agent/Skill 清单是启动时加载的）');
  log('  2. 输入 /wf:triage <任务> 验证命令可见');
  log('  3. 直接下达专业任务，Hook 会自动注入两轴路由规则');
  log('  ZCode / Claude Code 侧未发生任何改动。');
  log('');
  log('守卫自检（plan v2 §7.3/§7.5）：');
  log(`  node "${path.join(SKILL_DIR, 'hooks', 'guard-dispatch.mjs')}" --doctor --host=qoder`);
  log('  → 首行是 MOUNTED（= Qoder 是否真的挂上；混合宿主另有');
  log('    MOUNTED[zcode|claude|qoder] 逐宿主行，互不借证据）；');
  log(`  → 模式默认值：${modeRes.path}（mode=${modeRes.mode || 'unreadable'}；`
    + `签名密钥 key_id=${keyRes.keyId || '-'}）`);
  log('  → Qoder 无 SessionStart 钩子：PROBE_SUPPORTED=false、PROBE=degraded，');
  log('    以首个 PreToolUse 审计行自报兜底（同样能证明跑的是新代码）。');
  return 0;
}

function removeOwnHookFromSettings() {
  if (!fs.existsSync(SETTINGS_FILE)) return { changed: false };
  let settings;
  try {
    settings = JSON.parse(fs.readFileSync(SETTINGS_FILE, 'utf8'));
  } catch (err) {
    const backup = backupFile(
      SETTINGS_FILE, path.join(MANIFEST_DIR, 'backups', 'settings'));
    log(`  ⚠️  settings.json 无法解析，跳过 Hook 清理，继续卸载文件：${err.message}`);
    if (backup) log(`  损坏配置已备份：${backup}`);
    return { changed: false, error: err.message };
  }
  if (!settings.hooks || typeof settings.hooks !== 'object') {
    return { changed: false };
  }
  const cleanEvent = (groups, isOwn) => (Array.isArray(groups) ? groups : [])
    .map(group => {
      if (!group || typeof group !== 'object' || !Array.isArray(group.hooks)) return group;
      return { ...group, hooks: group.hooks.filter(h => !isOwn(h)) };
    })
    .filter(group => !group || typeof group !== 'object'
      || !Array.isArray(group.hooks) || group.hooks.length > 0);

  const nextHooks = { ...settings.hooks };
  let changed = false;
  const nextUps = cleanEvent(settings.hooks.UserPromptSubmit, isOwnHook);
  if (JSON.stringify(nextUps) !== JSON.stringify(settings.hooks.UserPromptSubmit || [])) {
    changed = true;
  }
  if (nextUps.length === 0) delete nextHooks.UserPromptSubmit;
  else nextHooks.UserPromptSubmit = nextUps;

  const nextPre = cleanEvent(settings.hooks.PreToolUse, isOwnGuard);
  if (JSON.stringify(nextPre) !== JSON.stringify(settings.hooks.PreToolUse || [])) {
    changed = true;
  }
  if (nextPre.length === 0) delete nextHooks.PreToolUse;
  else nextHooks.PreToolUse = nextPre;

  if (!changed) {
    return { changed: false, settings };
  }
  const next = { ...settings, hooks: nextHooks };
  const backup = backupFile(SETTINGS_FILE, path.join(MANIFEST_DIR, 'backups', 'settings'));
  if (backup) log(`  备份 Qoder settings → ${backup}`);
  act(`移除 Qoder UserPromptSubmit + PreToolUse Hook → ${SETTINGS_FILE}`, () => {
    writeJson(SETTINGS_FILE, next);
  });
  return { changed: true, settings: next };
}

function readBuildMarker(dir) {
  return readJson(path.join(dir, BUILD_MARKER), null);
}

function isQoderOwnedDir(dir) {
  const marker = readBuildMarker(dir);
  return Boolean(marker && (marker.host === 'qoder'
    || marker.adapterMarker === ADAPTER_MARKER || marker.sourceHash));
}

function fallbackOwnedCommands() {
  // Manifest lost: only remove command files that still carry our marker.
  const out = [];
  if (!fs.existsSync(COMMANDS_DIR)) return out;
  for (const file of fs.readdirSync(COMMANDS_DIR)) {
    if (!file.endsWith('.md')) continue;
    const p = path.join(COMMANDS_DIR, file);
    try {
      const text = fs.readFileSync(p, 'utf8');
      if (text.includes(ADAPTER_MARKER)) out.push(`wf/${file}`);
    } catch {
      // unreadable -> leave it
    }
  }
  return out;
}

function fallbackOwnedAgents() {
  const out = [];
  if (!fs.existsSync(AGENTS_DIR)) return out;
  for (const file of fs.readdirSync(AGENTS_DIR)) {
    if (!file.endsWith('.md')) continue;
    const p = path.join(AGENTS_DIR, file);
    try {
      const head = fs.readFileSync(p, 'utf8').slice(0, 4096);
      if (head.includes(ADAPTER_MARKER)) out.push(file);
    } catch {
      // unreadable -> leave it
    }
  }
  return out;
}

function fallbackOwnedSkills() {
  const out = [];
  const root = path.join(QODER_DIR, 'skills');
  if (!fs.existsSync(root)) return out;
  for (const name of fs.readdirSync(root)) {
    if (name === PLUGIN_NAME) continue;
    const dir = path.join(root, name);
    try {
      if (fs.statSync(dir).isDirectory() && isQoderOwnedDir(dir)) out.push(name);
    } catch {
      // broken symlink / permission -> leave it
    }
  }
  return out;
}

function uninstall() {
  log(`开始从 Qoder 卸载 ${PLUGIN_NAME} ...`);
  log(`Qoder 目录: ${QODER_DIR}${DRY_RUN ? '   [dry-run：不改动磁盘]' : ''}`);
  const dirNote = qoderDirNote();
  if (dirNote) log(dirNote);
  const manifest = readJson(MANIFEST_FILE, {});
  const hasManifest = Boolean(manifest && manifest.version);
  if (!hasManifest) {
    log('  ⚠️  未找到部署清单，将按本插件写入的 ownership marker 精确回退清理');
  }

  // 记录层先于任何文件删除：Qoder 界面读 main.sqlite.agent_profiles，
  // 只删 agents/*.md 会留下「外部已删」幽灵记录。**直接删除**（不是归档），
  // 这样卸载后列表里不再出现该智能体（含「已归档」标签）。删除失败即中止卸载。
  log('[0/4] 删除 Qoder 智能体记录');
  log('  建议先退出 Qoder；数据库被占用时本步会中止，关闭后重试即可。');
  const recordAgents = hasManifest && Array.isArray(manifest.agents)
    ? manifest.agents : fallbackOwnedAgents();
  try {
    if (recordAgents.length) ensureQoderClosedForRecords();
    const res = syncAgentRecords({
      files: recordAgents,
      restore: false,
      remove: true,
      nameMap: hasManifest ? manifest.agentNames : undefined,
      label: '删除',
      requireRecords: true,
    });
    mergeRecordState(Array.isArray(res.rowIds) ? res.rowIds : [],
      Object.fromEntries(res.names || {}));
  } catch (err) {
    console.error(`❌ 卸载中止：${err.message}`);
    return 1;
  }

  log('[1/4] 移除 Hook');
  const hookResult = removeOwnHookFromSettings();
  const settingsBroken = Boolean(hookResult && hookResult.error);

  // ---------- 预置：在用技能目录的「重命名保留」（先于任何删除 · 修复轮 16）----------
  //
  // P2-1：有 build marker 不等于「纯插件副本」——老板可能在技能目录里写笔记、
  // 放临时脚本，或原地改过插件文件。旧实现 [4/4] 一律 rmSync，等于卸载顺手
  // 销毁用户数据。现在判定基准 = 该技能的安装源复现树（主技能 = 本仓库按
  // Qoder 变换；vendor = vendor/skills/<名>），含用户数据 → rename 成
  // `.bak-<ts>` 保留并打印路径与证据，`--purge` 才删。
  //
  // 顺序（卫生项）：rename 必须排在删除命令/子代理/缓存之前；rename 失败
  // 直接抛错中止卸载（绝不「已删一半、rename 又失败」）。
  const mainSkill = path.join(QODER_DIR, 'skills', PLUGIN_NAME);
  const vendor = hasManifest && Array.isArray(manifest.vendorSkills)
    ? manifest.vendorSkills : fallbackOwnedSkills();
  const preservedSkills = new Set();

  const preserveInUseSkill = (dir, expected) => {
    if (!fs.existsSync(dir) || !isQoderOwnedDir(dir)) return false;
    const verdict = inspectSkillUserFiles(dir, expected);
    if (!verdict.hasUserFiles) return false;
    const hint = userDataHint(verdict.reasons);
    if (PURGE) {
      removePath(dir, `删除 Qoder 技能（--purge：含用户数据 ${hint}）`);
      preservedSkills.add(dir);
      return true;
    }
    const bak = `${dir}.bak-${Date.now()}`;
    if (DRY_RUN) {
      log(`  [dry-run] 将重命名技能目录（含用户数据：${hint}）→ `
        + `${path.basename(bak)} 保留`);
      preservedSkills.add(dir);
      return true;
    }
    try {
      fs.renameSync(dir, bak);
    } catch (err) {
      throw new Error(
        '重命名 Qoder 技能目录失败，已中止卸载（命令/子代理/技能均未删除，'
        + `用户数据仍在原路径）：${dir} → ${bak}：${err.message}`);
    }
    preservedSkills.add(dir);
    log(`ℹ️  技能目录含用户数据（${hint}），已重命名为备份保留：${bak}`);
    log('   确认无需后可手工删除，或加 --purge 连同用户数据一起清除。');
    return true;
  };

  if (fs.existsSync(mainSkill) && !settingsBroken) {
    preserveInUseSkill(mainSkill, expectedTree(PROJECT_ROOT,
      { baseRoot: PROJECT_ROOT, rewrite: true }));
  }
  for (const name of vendor) {
    const target = path.join(QODER_DIR, 'skills', name);
    const srcSkill = path.join(PROJECT_ROOT, 'vendor', 'skills', name);
    if (!fs.existsSync(srcSkill)) continue;   // 源里已没有 → 无法比对，留给下面按 marker 判
    preserveInUseSkill(target, expectedTree(srcSkill, { baseRoot: srcSkill }));
  }

  log('[2/4] 移除命令');
  const commands = hasManifest && Array.isArray(manifest.commands)
    ? manifest.commands : fallbackOwnedCommands();
  for (const rel of commands) {
    const target = path.join(QODER_DIR, 'commands', rel);
    if (!fs.existsSync(target)) continue;
    let text;
    try {
      text = fs.readFileSync(target, 'utf8');
    } catch {
      continue;
    }
    if (!isOwnedCommand(text)) {
      log(`  ⚠️  命令 ${rel} 已不属于本插件，保留用户版本`);
      continue;
    }
    // P2-3：老板改过的命令归档保留，未改的照删。
    const srcFile = path.join(PROJECT_ROOT, 'commands', rel);
    let expected = null;
    if (fs.existsSync(srcFile)) {
      expected = markQoderMarkdown(
        rewriteHostPaths(fs.readFileSync(srcFile, 'utf8'), SKILL_DIR));
    }
    if (expected !== null && archiveIfChanged(target, expected, 'commands', rel)) {
      continue;
    }
    removePath(target, `删除 Qoder 命令 ${rel}`);
  }
  if (fs.existsSync(COMMANDS_DIR)
      && fs.readdirSync(COMMANDS_DIR).length === 0) {
    removePath(COMMANDS_DIR, `删除已空命令目录 ${COMMANDS_DIR}`);
  }

  log('[3/4] 移除子代理');
  const agents = hasManifest && Array.isArray(manifest.agents)
    ? manifest.agents : fallbackOwnedAgents();
  for (const name of agents) {
    const target = path.join(AGENTS_DIR, name);
    if (!fs.existsSync(target)) continue;
    let text;
    try {
      text = fs.readFileSync(target, 'utf8');
    } catch {
      continue;
    }
    if (!text.includes(ADAPTER_MARKER)) {
      log(`  ⚠️  子代理 ${name} 已不属于本插件，保留用户版本`);
      continue;
    }
    // P2-3：老板改过的子代理归档保留，未改的照删。
    const srcFile = path.join(PROJECT_ROOT, 'agents', name);
    let expected = null;
    if (fs.existsSync(srcFile)) {
      expected = buildQoderAgent(name.replace(/\.md$/, ''),
        fs.readFileSync(srcFile, 'utf8')).content;
    }
    if (expected !== null && archiveIfChanged(target, expected, 'agents', name)) {
      continue;
    }
    removePath(target, `删除 Qoder 子代理 ${name}`);
  }

  log('[4/4] 移除技能');
  if (preservedSkills.has(mainSkill)) {
    // 预置阶段已处理（rename 保留或 --purge 删除），不重复动作
  } else if (settingsBroken && fs.existsSync(mainSkill)) {
    // Hook 仍指向该技能；settings 修好前不能删，否则每轮 Hook 都会执行不存在的文件。
    log(`  ⚠️  settings.json 损坏：保留主技能目录 ${mainSkill}，修好配置后再卸载`);
  } else if (fs.existsSync(mainSkill) && isQoderOwnedDir(mainSkill)) {
    removePath(mainSkill, `删除 Qoder 技能 ${PLUGIN_NAME}`);
  } else if (fs.existsSync(mainSkill)) {
    log(`  ⚠️  保留非本插件创建的技能目录：${mainSkill}`);
  }
  for (const name of vendor) {
    const target = path.join(QODER_DIR, 'skills', name);
    if (preservedSkills.has(target)) continue;
    if (!fs.existsSync(target)) continue;
    if (!isQoderOwnedDir(target)) {
      log(`  ⚠️  技能 ${name} 已不属于本插件，保留用户版本`);
      continue;
    }
    removePath(target, `删除 Qoder 技能 ${name}`);
  }

  if (fs.existsSync(MANIFEST_FILE)) removePath(MANIFEST_FILE, '删除 Qoder 部署清单');

  // 守卫用户级数据（v3.2.8 口径，与 ZCode / Claude 一致）：
  //   默认保留 guard.key / mode.default / 审计日志（重装不换密钥、锚点不失效，
  //   审计可追溯），只清理本插件的临时探针与审计失败计数；
  //   --purge 才删整个 guard 目录（含密钥、模式、审计）。
  const guardDir = guardMode.guardDir(QODER_DIR);
  const GUARD_EPHEMERAL = ['guard-probe.jsonl', 'guard-audit-failures.json'];
  const guardKept = [];
  if (!PURGE && fs.existsSync(guardDir)) {
    for (const name of fs.readdirSync(guardDir)) {
      if (GUARD_EPHEMERAL.includes(name)) {
        removePath(path.join(guardDir, name), `删除守卫临时文件 ${name}`);
      } else {
        guardKept.push(name);
      }
    }
  }

  if (PURGE) {
    // 运行时上下文（QODER_HOME/expert-system/context）属用户数据，
    // 默认保留；--purge 才彻底删除，与 ZCode 侧语义对齐。
    const contextDir = path.join(MANIFEST_DIR, 'context');
    if (fs.existsSync(contextDir)) {
      removePath(contextDir, '删除 Qoder 运行时 context（--purge）');
    }
    // 守卫用户级落位（M5）：mode.default 与 guard.key 也属运行时产物。
    // 只有 --purge 才删 —— 普通卸载保留密钥，否则 ~/.superpowers 下的锚点
    // 会因验签失败全部作废（更严，但会让老板「刚卸载又装回」的会话莫名 deny）。
    if (fs.existsSync(guardDir)) {
      removePath(guardDir, '删除 Qoder 守卫数据（--purge：密钥/模式/审计）');
    }
    removePath(BACKUP_DIR, '删除 Qoder 安装备份');
    if (fs.existsSync(MANIFEST_DIR) && fs.readdirSync(MANIFEST_DIR).length === 0) {
      removePath(MANIFEST_DIR, '删除已空 expert-system 目录');
    }
  }

  log('');
  if (DRY_RUN) {
    log('ℹ️  dry-run 结束：以上为卸载计划，磁盘未改动。去掉 --dry-run 即真正执行。');
    return 0;
  }
  log('✅ Qoder 侧卸载完成。ZCode / Claude Code 不受影响。');
  if (!PURGE) {
    log(`   安装备份保留在 ${BACKUP_DIR}（加 --purge 一并删除）`);
    if (guardKept.length) {
      log(`   守卫数据已按口径保留：${guardDir}`);
      log(`   · ${guardKept.join('、')}`);
      log('   （重装不换密钥、存量锚点不失效；审计日志属可追溯记录）');
      log('   临时探针与失败计数（guard-probe.jsonl / guard-audit-failures.json）已清理。');
    }
    log('   彻底删除请加 --purge（连密钥、模式、审计与安装备份一并清除）。');
  }
  log('   重启 Qoder 或新建任务使命令与智能体列表更新。');
  log('');
  log('验证卸载：');
  log(`  node "${path.join(PROJECT_ROOT, 'hooks', 'guard-dispatch.mjs')}" --doctor --host=qoder`);
  log('  → 首行应为 MOUNTED=false；理由见 MOUNTED_BASIS');
  log('    （no_mount_evidence，或 audit_stale_plugin_missing = 审计仍在但插件');
  log('    文件已删除，属正常卸载后状态）。');
  return 0;
}

function status() {
  const manifest = readJson(MANIFEST_FILE, {});
  const settings = readJson(SETTINGS_FILE, {});
  const flat = (evt) => {
    const groups = settings && settings.hooks && Array.isArray(settings.hooks[evt])
      ? settings.hooks[evt] : [];
    return groups.flatMap(g => (g && Array.isArray(g.hooks)) ? g.hooks : []);
  };
  const ownHooks = flat('UserPromptSubmit').filter(isOwnHook);
  const ownGuards = flat('PreToolUse').filter(isOwnGuard);
  const agentCount = Array.isArray(manifest.agents)
    ? manifest.agents.filter(name => fs.existsSync(path.join(AGENTS_DIR, name))).length
    : (fs.existsSync(AGENTS_DIR)
      ? fs.readdirSync(AGENTS_DIR).filter(f => f.endsWith('.md')).length : 0);
  const commandCount = Array.isArray(manifest.commands)
    ? manifest.commands.filter(rel => fs.existsSync(path.join(QODER_DIR, 'commands', rel))).length
    : (fs.existsSync(COMMANDS_DIR)
      ? fs.readdirSync(COMMANDS_DIR).filter(f => f.endsWith('.md')).length : 0);
  const skillOk = fs.existsSync(path.join(SKILL_DIR, 'SKILL.md'));

  const result = {
    host: 'qoder',
    qoderDir: QODER_DIR,
    installed: Boolean(manifest.version && skillOk && ownHooks.length > 0),
    version: manifest.version || null,
    skill: { path: SKILL_DIR, present: skillOk },
    commands: { path: COMMANDS_DIR, count: commandCount },
    agents: { path: AGENTS_DIR, count: agentCount },
    hook: { file: SETTINGS_FILE, present: ownHooks.length > 0, count: ownHooks.length },
    guard: { file: SETTINGS_FILE, present: ownGuards.length > 0, count: ownGuards.length },
    manifest: manifest.version ? MANIFEST_FILE : null,
  };

  if (JSON_OUT) {
    console.log(JSON.stringify(result, null, 2));
  } else {
    log('Qoder 专家体系状态');
    log(`  Qoder 目录：${QODER_DIR}`);
    const dirNote = qoderDirNote();
    if (dirNote) log(`  ${dirNote}`);
    log(`  已安装：${result.installed ? '是' : '否'}${result.version ? `（v${result.version}）` : ''}`);
    log(`  技能：${skillOk ? '存在' : '缺失'} — ${SKILL_DIR}`);
    log(`  命令：${commandCount} 个 — ${COMMANDS_DIR}`);
    log(`  子代理：${agentCount} 个 — ${AGENTS_DIR}`);
    log(`  路由 Hook：${ownHooks.length > 0 ? '已启用' : '未启用'} — ${SETTINGS_FILE}`);
    log(`  派发守卫：${ownGuards.length > 0 ? '已启用' : '未启用'} — ${SETTINGS_FILE}`);
  }
  return result.installed ? 0 : 1;
}

function main() {
  if (process.argv.includes('--help') || process.argv.includes('-h')) {
    log('用法：');
    log('  node scripts/install-qoder.js                 部署到 Qoder 用户目录');
    log('  node scripts/install-qoder.js --dry-run       预演，不改动磁盘');
    log('  node scripts/install-qoder.js --skip-agent-records');
    log('                              跳过记录层（Qoder 运行中应急；界面可能残留）');
    log('  node scripts/install-qoder.js --status        查看安装状态（--json 可选）');
    log('  node scripts/install-qoder.js --uninstall     移除 Hook 注册与本插件文件');
    log('  node scripts/install-qoder.js --uninstall --purge  同时删除安装备份与守卫');
    log('                              密钥/模式/审计（默认保留，重装沿用密钥）');
    log('  node scripts/install-qoder.js --uninstall --dry-run  只看卸载计划，零写盘');
    log('  node scripts/install-qoder.js --uninstall --skip-agent-records');
    log('                              数据库锁定/不可读时仍卸载文件（界面记录可能残留）');
    log('');
    log('智能体记录：Qoder 界面列表读 main.sqlite.agent_profiles；卸载会归档本插件');
    log('  部署的记录（archived_at + enabled=0），重装只恢复卸载时归档的行；');
    log('  改动前生成 VACUUM INTO 一致性快照。安装/卸载前请退出 Qoder。');
    log('');
    log('卸载口径：默认删 Hook/命令/子代理/技能 + 临时探针与失败计数，保留');
    log('  expert-system/guard/{guard.key,mode.default} 与审计日志；--purge 全清。');
    log('');
    log('  Qoder 目录识别：QODER_HOME 优先；否则自动探测 ~/.qoder（国际版）或');
    log('  ~/.qoder-cn（国内版）。两者并存且未设 QODER_HOME 时优先国际版，');
    log('  要操作国内版请设置 QODER_HOME=~/.qoder-cn（安装与卸载一致）。');
    return 0;
  }
  if (STATUS) return status();
  if (UNINSTALL) return uninstall();
  return install();
}

try {
  process.exitCode = main();
} catch (err) {
  console.error(`❌ Qoder 适配失败：${err.message}`);
  process.exitCode = 1;
}
