#!/usr/bin/env node
/**
 * Claude Code 专家子代理部署脚本（项目级 `.claude/agents/`，只产 Claude Code 格式）
 *
 * 与 ZCode 安装器（scripts/install.js）刻意分离：
 *   - 本脚本**只写** `<out>/<expert-id>.md` 与 `<out>/.zes-registry.json`，
 *     不触碰 ~/.zcode，不写 ~/.claude。
 *   - 输出格式只保留 Claude Code 认的字段：name / description（+ 正文）。
 *     ZCode 专有字段（emoji / color / injectAgentsMd）一律丢弃。
 *
 * 命名契约（防双名漂移）：
 *   - Claude Code 子代理 `name` = 专家 `id`（config/experts.json 的 id，
 *     形如 expert-engineering-backend-architect，全 ASCII 小写连字符）——
 *     Claude Code 要求 lowercase-hyphenated，中文 name 不可用。
 *   - 中文显示名进入 description 前缀 `【专家：<中文名>】`，并在 Workflow
 *     脚本的 label 里显示；两套名字同源于 config/experts.json 一份数据。
 *
 * 用法：
 *   node scripts/claude-agents.js install [--domains slug1,slug2|all]
 *                                         [--experts all|id1,id2]
 *                                         [--out <dir>] [--dry-run]
 *   node scripts/claude-agents.js uninstall [--domains slug1,slug2|all]
 *                                           [--experts all|id1,id2]
 *                                           [--out <dir>] [--dry-run]
 *   node scripts/claude-agents.js list [--out <dir>]
 *
 * 交互（发包默认）：
 *   - TTY：先对 32 个领域多选，再对每个选中领域确认「全部专家？」，
 *     选择「否」则进入该领域的专家多选。
 *   - 非 TTY：全领域 + 全专家（与 install.js 的非交互回退同哲学）。
 *
 * 安全契约（对齐 install.js）：
 *   1. 先校验后动手：所有 id / 领域 / 源文件所在域的校验先于任何写入。
 *   2. 只删注册表清单内的文件，且删除前校验路径在 --out 之内（防空目录穿越）。
 *   3. --dry-run 零写入。
 *   4. 幂等：重复安装同一专家覆盖同一文件；注册表按 id 合并。
 *
 * 测试钩子：设置 ZCLAUDE_AGENTS_TEST_MODE 时 require 本模块不执行 main，
 * 以便单测纯函数与 install/uninstall（用临时 --out）。
 */

const fs = require('fs');
const path = require('path');

const PROJECT_ROOT = path.join(__dirname, '..');
const CONFIG_DIR = path.join(PROJECT_ROOT, 'config');
const AGENTS_SRC = path.join(PROJECT_ROOT, 'agents');
const REGISTRY_NAME = '.zes-registry.json';
const REGISTRY_VERSION = 1;
const AGENT_ID_RE = /^[a-z0-9][a-z0-9-]*$/;

function log(msg) {
  console.log(msg);
}

function readJson(file) {
  try {
    return JSON.parse(fs.readFileSync(file, 'utf8'));
  } catch {
    return null;
  }
}

const CATEGORIES = readJson(path.join(CONFIG_DIR, 'categories.json')) || {};
const EXPERTS_JSON = readJson(path.join(CONFIG_DIR, 'experts.json')) || {};
const EXPERTS = Array.isArray(EXPERTS_JSON)
  ? EXPERTS_JSON : (EXPERTS_JSON.experts || []);

/** 极简 frontmatter 解析：只取首个 `---` 块里的 key: value（专家 md 全是单行值）。 */
function parseFrontmatter(raw) {
  const text = String(raw || '').replace(/^﻿/, '');
  const m = text.match(/^---\r?\n([\s\S]*?)\r?\n---\r?\n?/);
  if (!m) return { frontmatter: {}, body: text };
  const frontmatter = {};
  for (const line of m[1].split(/\r?\n/)) {
    const kv = line.match(/^([A-Za-z_][\w-]*)\s*:\s*(.*)$/);
    if (!kv) continue;
    let value = kv[2].trim();
    if ((value.startsWith('"') && value.endsWith('"'))
      || (value.startsWith("'") && value.endsWith("'"))) {
      value = value.slice(1, -1);
    }
    frontmatter[kv[1]] = value;
  }
  return { frontmatter, body: text.slice(m[0].length) };
}

/** 读取源专家 md，返回 { id, name, description, body, category, file }。 */
function loadExpertSource(expert) {
  const file = expert.file || '';
  if (!file || !file.endsWith('.md')) {
    throw new Error(`专家 ${expert.id} 的 file 字段非法：${file}`);
  }
  const abs = path.join(AGENTS_SRC, file);
  if (!fs.existsSync(abs)) {
    throw new Error(`专家 ${expert.id} 的源文件不存在：${abs}`);
  }
  const { frontmatter, body } = parseFrontmatter(fs.readFileSync(abs, 'utf8'));
  return {
    id: expert.id,
    name: frontmatter.name || expert.name || expert.id,
    description: frontmatter.description || expert.description || '',
    category: expert.category,
    file,
    body,
  };
}

/** 生成 Claude Code 子代理 md（只保留 name / description）。 */
function buildClaudeAgentMarkdown(src) {
  const desc = `【专家：${src.name}】${src.description}`
    .replace(/\r?\n/g, ' ')
    .replace(/\\/g, '\\\\')
    .replace(/"/g, '\\"');
  const front = [
    '---',
    `name: ${src.id}`,
    `description: "${desc}"`,
    '---',
    '',
  ].join('\n');
  return front + String(src.body || '').trim() + '\n';
}

function registryPath(outDir) {
  return path.join(outDir, REGISTRY_NAME);
}

function readRegistry(outDir) {
  const data = readJson(registryPath(outDir));
  if (!data || !Array.isArray(data.agents)) {
    return { version: REGISTRY_VERSION, generated_at: null, agents: [] };
  }
  return data;
}

function writeJsonAtomic(file, obj) {
  const tmp = `${file}.tmp-${process.pid}`;
  fs.writeFileSync(tmp, JSON.stringify(obj, null, 2) + '\n', 'utf8');
  fs.renameSync(tmp, file);
}

function writeRegistry(outDir, agents) {
  const payload = {
    version: REGISTRY_VERSION,
    generated_at: new Date().toISOString(),
    generator: 'scripts/claude-agents.js',
    out_dir: path.resolve(outDir),
    agents,
  };
  writeJsonAtomic(registryPath(outDir), payload);
  return payload;
}

/** 校验 id 合规且存在于 experts.json；返回 expert 记录。 */
function requireExpert(id) {
  if (!AGENT_ID_RE.test(id || '')) {
    throw new Error(`非法专家 id：${JSON.stringify(id)}（仅允许 [a-z0-9-]）`);
  }
  const expert = EXPERTS.find((e) => e && e.id === id);
  if (!expert) {
    throw new Error(`专家 id 不在 config/experts.json：${id}`);
  }
  return expert;
}

/** 解析领域参数。返回 null = 未指定（交给交互/默认）。 */
function parseDomainsArg(argv) {
  let raw = null;
  for (let i = 0; i < argv.length; i += 1) {
    if (argv[i].startsWith('--domains=')) raw = argv[i].slice('--domains='.length);
    else if (argv[i] === '--domains' && i + 1 < argv.length) { raw = argv[i + 1]; i += 1; }
  }
  if (raw === null) return null;
  if (raw.trim() === 'all') return Object.keys(CATEGORIES);
  const list = raw.split(',').map((s) => s.trim()).filter(Boolean);
  const valid = new Set(Object.keys(CATEGORIES));
  const bad = list.filter((s) => !valid.has(s));
  if (bad.length) {
    throw new Error(`未知领域：${bad.join(', ')}（有效 slug：${[...valid].join(', ')}）`);
  }
  if (!list.length) throw new Error('--domains 不能为空（用逗号分隔领域 slug，或 all）');
  return list;
}

/** 解析专家参数。返回 null = 未指定。 */
function parseExpertsArg(argv) {
  let raw = null;
  for (let i = 0; i < argv.length; i += 1) {
    if (argv[i].startsWith('--experts=')) raw = argv[i].slice('--experts='.length);
    else if (argv[i] === '--experts' && i + 1 < argv.length) { raw = argv[i + 1]; i += 1; }
  }
  if (raw === null) return null;
  if (raw.trim() === 'all') return 'all';
  const list = raw.split(',').map((s) => s.trim()).filter(Boolean);
  if (!list.length) throw new Error('--experts 不能为空（用逗号分隔专家 id，或 all）');
  for (const id of list) requireExpert(id);
  return list;
}

function parseOutArg(argv) {
  for (let i = 0; i < argv.length; i += 1) {
    if (argv[i].startsWith('--out=')) return argv[i].slice('--out='.length);
    if (argv[i] === '--out' && i + 1 < argv.length) return argv[i + 1];
  }
  return path.join(process.cwd(), '.claude', 'agents');
}

function hasFlag(argv, flag) {
  return argv.includes(flag);
}

/** 域内专家（按 experts.json 声明序）。 */
function expertsOfDomain(domains) {
  const set = new Set(domains);
  return EXPERTS.filter((e) => e && set.has(e.category));
}

/**
 * 计算安装/卸载目标集合。
 * @returns {{ domains: string[], experts: object[] }}
 */
function resolveSelection(domainsArg, expertsArg) {
  const domains = domainsArg || Object.keys(CATEGORIES);
  let pool = expertsOfDomain(domains);
  if (Array.isArray(expertsArg)) {
    const wanted = new Set(expertsArg);
    const outside = expertsArg.filter((id) => {
      const e = EXPERTS.find((x) => x.id === id);
      return !e || !domains.includes(e.category);
    });
    if (outside.length) {
      throw new Error(`专家不在所选领域内：${outside.join(', ')}`);
    }
    pool = pool.filter((e) => wanted.has(e.id));
    if (!pool.length) {
      throw new Error('所选领域内没有匹配 --experts 的专家');
    }
  }
  return { domains, experts: pool };
}

// --- 交互 ---------------------------------------------------------------

function isTTY() {
  return Boolean(process.stdin.isTTY && process.stdout.isTTY);
}

/** readline 式 Y/n 提问（不进入 raw mode）。 */
function confirm(question, defaultYes = true) {
  const readline = require('readline');
  return new Promise((resolve) => {
    const rl = readline.createInterface({ input: process.stdin, output: process.stdout });
    rl.question(`${question} ${defaultYes ? '[Y/n]' : '[y/N]'} `, (answer) => {
      rl.close();
      const a = String(answer || '').trim().toLowerCase();
      if (!a) return resolve(defaultYes);
      resolve(a === 'y' || a === 'yes' || a === '是');
    });
  });
}

/** raw-mode 多选菜单（零依赖，与 install.js 的 selectTargets 同交互语言）。 */
function multiSelect(options, { title, checked: initial = [] } = {}) {
  if (!isTTY()) {
    return Promise.resolve(options.map((o) => o.id));
  }
  return new Promise((resolve) => {
    const checked = options.map((o) => initial.includes(o.id));
    let cursor = 0;
    let rendered = false;

    const render = (first) => {
      if (!first && rendered) {
        process.stdout.write(`\x1b[${options.length + 3}A`);
        for (let i = 0; i < options.length + 3; i += 1) {
          process.stdout.write('\x1b[2K\x1b[1B');
        }
        process.stdout.write(`\x1b[${options.length + 3}A`);
      }
      const selectedCount = checked.filter(Boolean).length;
      process.stdout.write(`? ${title}（共 ${options.length} 项，已选 ${selectedCount}）\n`);
      options.forEach((o, i) => {
        const box = checked[i] ? '\x1b[36m◉\x1b[0m' : '\x1b[90m◯\x1b[0m';
        const arrow = i === cursor ? '\x1b[36m❯\x1b[0m' : ' ';
        const hint = o.hint ? `  \x1b[90m${o.hint}\x1b[0m` : '';
        process.stdout.write(`${arrow} ${box} ${o.label}${hint}\n`);
      });
      process.stdout.write('\x1b[90m↑↓ 移动 · Space 切换 · a 全选/反选 · Enter 确认 · Ctrl+C 取消\x1b[0m\n');
      rendered = true;
    };

    const cleanup = () => {
      process.stdin.setRawMode(false);
      process.stdin.pause();
      process.stdin.removeListener('data', onData);
      process.stdout.removeListener('resize', onResize);
    };

    const onResize = () => render(false);

    const onData = (chunk) => {
      const key = chunk.toString();
      if (key === '\u0003') {
        cleanup();
        process.stdout.write('\n');
        log('已取消。');
        process.exit(0);
      } else if (key === '\r' || key === '\n') {
        cleanup();
        render(false);
        resolve(options.filter((_, i) => checked[i]).map((o) => o.id));
      } else if (key === ' ') {
        checked[cursor] = !checked[cursor];
        render(false);
      } else if (key === 'a') {
        const allOn = checked.every(Boolean);
        checked.forEach((_, i) => { checked[i] = !allOn; });
        render(false);
      } else if (key === '\u001b[A' || key === 'k') {
        cursor = (cursor - 1 + options.length) % options.length;
        render(false);
      } else if (key === '\u001b[B' || key === 'j') {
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

/** 交互式选择领域 + 专家（2026-12-10 优化版）。
 *
 *  与旧流程的差异：
 *  - 去掉了每域「全部专家？[Y/n]」的中间提问——选中领域后**直接**进入
 *    专家菜单，已装专家默认勾选、新领域默认全选，按 `a` 可一键全选/反选。
 *  - 领域菜单显示各域已装数量，一眼看出增量状态。
 *  - 最后有汇总确认，可反悔。
 */
async function interactiveSelection(outDir) {
  const reg = readRegistry(outDir);
  const installedIds = new Set(reg.agents.map((a) => a.id));
  const installedByDomain = new Map();
  for (const a of reg.agents) {
    installedByDomain.set(a.category, (installedByDomain.get(a.category) || 0) + 1);
  }
  const domainIds = Object.keys(CATEGORIES);
  const picked = await multiSelect(
    domainIds.map((slug) => ({
      id: slug,
      label: `${CATEGORIES[slug].name || slug}（${CATEGORIES[slug].expert_count || 0} 位专家）`,
      hint: `已装 ${installedByDomain.get(slug) || 0} 位 · ${slug}`,
    })),
    { title: '选择要安装/更新的领域' }
  );
  if (!picked.length) {
    log('未选择任何领域，已取消。');
    process.exit(0);
  }
  const experts = [];
  for (const slug of picked) {
    const pool = EXPERTS.filter((e) => e && e.category === slug);
    if (!pool.length) continue;
    const installedInPool = pool.filter((e) => installedIds.has(e.id)).map((e) => e.id);
    const defaultChecked = installedInPool.length
      ? installedInPool : pool.map((e) => e.id);
    const chosen = await multiSelect(
      pool.map((e) => ({
        id: e.id,
        label: e.name || e.id,
        hint: `${installedIds.has(e.id) ? '已装 · ' : ''}${e.id}`,
      })),
      {
        title: `选择「${CATEGORIES[slug].name || slug}」要安装的专家`
          + `（默认已勾选${installedInPool.length ? '已装专家' : '全部'}）`,
        checked: defaultChecked,
      }
    );
    experts.push(...pool.filter((e) => chosen.includes(e.id)));
  }
  if (!experts.length) {
    log('未选择任何专家，已取消。');
    process.exit(0);
  }
  const ok = await confirm(
    `即将部署 ${experts.length} 位专家到 ${path.resolve(outDir)}，继续？`, true);
  if (!ok) {
    log('已取消。');
    process.exit(0);
  }
  return { domains: picked, experts };
}

/** 交互式卸载：从注册表读已装域 → 选域 → 每域选专家（默认全选）→ 确认。 */
async function interactiveUninstall(outDir) {
  const reg = readRegistry(outDir);
  if (!reg.agents.length) {
    log(`没有已部署的专家（${registryPath(outDir)}）。`);
    return null;
  }
  const byCat = new Map();
  for (const a of reg.agents) {
    if (!byCat.has(a.category)) byCat.set(a.category, []);
    byCat.get(a.category).push(a);
  }
  const slugs = [...byCat.keys()];
  const picked = await multiSelect(
    slugs.map((slug) => ({
      id: slug,
      label: `${CATEGORIES[slug] ? CATEGORIES[slug].name : slug}（已装 ${byCat.get(slug).length} 位）`,
      hint: slug,
    })),
    { title: '选择要卸载的领域' }
  );
  if (!picked.length) return { domains: [], experts: [] };

  const expertIds = [];
  for (const slug of picked) {
    const pool = byCat.get(slug) || [];
    const chosen = await multiSelect(
      pool.map((a) => ({ id: a.id, label: a.name || a.id, hint: a.id })),
      {
        title: `选择「${CATEGORIES[slug] ? CATEGORIES[slug].name : slug}」要卸载的专家`,
        checked: pool.map((a) => a.id),
      }
    );
    expertIds.push(...chosen);
  }
  if (!expertIds.length) return { domains: picked, experts: [] };
  const ok = await confirm(`即将卸载 ${expertIds.length} 位专家，继续？`, false);
  if (!ok) return null;
  return { domains: picked, experts: expertIds };
}

// --- 安装 / 卸载 / 列表 ---------------------------------------------------

function ensureOutDir(outDir, dryRun) {
  if (!fs.existsSync(outDir)) {
    if (dryRun) {
      log(`（dry-run）将创建目录：${outDir}`);
    } else {
      fs.mkdirSync(outDir, { recursive: true });
    }
  }
}

function install({ outDir, selection, dryRun, force = false }) {
  const { domains, experts } = selection;
  if (!experts.length) throw new Error('没有可部署的专家');

  // 先全量校验（先校验后动手）
  const sources = experts.map((e) => loadExpertSource(e));

  ensureOutDir(outDir, dryRun);
  const registry = readRegistry(outDir);
  const byId = new Map((registry.agents || []).map((a) => [a.id, a]));
  let written = 0;
  let skippedForeign = 0;

  for (const src of sources) {
    const md = buildClaudeAgentMarkdown(src);
    const target = path.join(outDir, `${src.id}.md`);
    // 安全契约（2026-12-10）：目标文件存在但不在注册表 → 可能是用户手写
    // 或外部生成的同名文件，默认跳过；确要覆盖须显式 --force。
    if (!byId.has(src.id) && fs.existsSync(target) && !force) {
      log(`⚠️ 跳过 ${src.id}：「${target}」已存在且不在部署注册表`
        + '（可能是手写文件）。确要覆盖请加 --force。');
      skippedForeign += 1;
      continue;
    }
    if (dryRun) {
      log(`（dry-run）将写入：${target}（${src.name} / ${src.category}）`);
    } else {
      const tmp = `${target}.tmp-${process.pid}`;
      fs.writeFileSync(tmp, md, 'utf8');
      fs.renameSync(tmp, target);
    }
    byId.set(src.id, {
      id: src.id,
      name: src.name,
      category: src.category,
      file: `${src.id}.md`,
    });
    written += 1;
  }

  if (!dryRun && written > 0) {
    const merged = sortAgents([...byId.values()]);
    writeRegistry(outDir, merged);
  }

  log('');
  log(`${dryRun ? '（dry-run）' : ''}已部署 ${written} 位专家到 ${path.resolve(outDir)}`
    + (skippedForeign ? `（跳过 ${skippedForeign} 位已存在的非注册表文件）` : ''));
  if (written > 0) log(`领域：${summarizeDomains(experts.filter((e) => byId.has(e.id)))}`);
  if (written > 80) {
    log('⚠️ 专家数量较多：Claude Code 对全部子代理描述有 15,000 token 告警线，');
    log('   如启动时告警，可卸载部分领域或改用更小的领域组合。');
  }
  if (!dryRun && written > 0) {
    log('提示：Claude Code 会在会话开始/目录监听时加载子代理；新开会话生效最稳妥。');
  }
  return { written, skippedForeign };
}

function sortAgents(list) {
  const order = new Map(Object.keys(CATEGORIES).map((slug, i) => [slug, i]));
  return [...list].sort((a, b) => {
    const ca = order.has(a.category) ? order.get(a.category) : 999;
    const cb = order.has(b.category) ? order.get(b.category) : 999;
    if (ca !== cb) return ca - cb;
    return String(a.id).localeCompare(String(b.id));
  });
}

function summarizeDomains(experts) {
  const counts = new Map();
  for (const e of experts) counts.set(e.category, (counts.get(e.category) || 0) + 1);
  return [...counts.entries()]
    .map(([slug, n]) => `${CATEGORIES[slug] ? CATEGORIES[slug].name : slug}×${n}`)
    .join('、');
}

function isWithinDir(parent, child) {
  const rel = path.relative(path.resolve(parent), path.resolve(child));
  return rel && !rel.startsWith('..') && !path.isAbsolute(rel);
}

function uninstall({ outDir, domainsArg, expertsArg, dryRun }) {
  const registry = readRegistry(outDir);
  if (!registry.agents.length) {
    log(`没有找到部署注册表：${registryPath(outDir)}`);
    return { removed: 0 };
  }
  let targets = registry.agents;
  if (domainsArg) {
    const set = new Set(domainsArg);
    targets = targets.filter((a) => set.has(a.category));
  }
  if (Array.isArray(expertsArg)) {
    const set = new Set(expertsArg);
    targets = targets.filter((a) => set.has(a.id));
  }
  if (!targets.length) {
    log('没有匹配的已部署专家。');
    return { removed: 0 };
  }

  const removedIds = new Set();
  for (const a of targets) {
    const target = path.join(outDir, a.file || `${a.id}.md`);
    if (!isWithinDir(outDir, target)) {
      log(`⚠️ 跳过越界路径：${target}`);
      continue;
    }
    if (dryRun) {
      log(`（dry-run）将删除：${target}（${a.name} / ${a.category}）`);
    } else if (fs.existsSync(target)) {
      fs.unlinkSync(target);
    }
    removedIds.add(a.id);
  }

  const left = registry.agents.filter((a) => !removedIds.has(a.id));
  if (!dryRun) {
    if (left.length) writeRegistry(outDir, left);
    else fs.rmSync(registryPath(outDir), { force: true });
  }
  log('');
  log(`${dryRun ? '（dry-run）' : ''}已移除 ${removedIds.size} 位专家（剩余 ${left.length} 位）`);
  return { removed: removedIds.size };
}

function list({ outDir }) {
  const registry = readRegistry(outDir);
  log(`部署目录：${path.resolve(outDir)}`);
  if (!registry.agents.length) {
    log('（尚未部署任何专家）');
    return;
  }
  const byCat = new Map();
  for (const a of registry.agents) {
    if (!byCat.has(a.category)) byCat.set(a.category, []);
    byCat.get(a.category).push(a);
  }
  for (const [slug, items] of byCat) {
    log('');
    log(`[${slug}] ${CATEGORIES[slug] ? CATEGORIES[slug].name : ''}（${items.length} 位）`);
    for (const a of items) {
      const file = path.join(outDir, a.file || `${a.id}.md`);
      const missing = fs.existsSync(file) ? '' : '  ⚠️ 文件缺失';
      log(`  - ${a.id}   ${a.name}${missing}`);
    }
  }
  log('');
  log(`合计：${registry.agents.length} 位专家`);
}

/** `show`：列出全部可装领域与专家（带已装标记），用于安装前查 id。
 *
 *  与 `list` 的分工：list = 已装清单；show = 全量目录 + 已装状态。
 */
function show({ outDir, domainsArg }) {
  const registry = readRegistry(outDir);
  const installed = new Set(registry.agents.map((a) => a.id));
  const domains = domainsArg || Object.keys(CATEGORIES);
  let total = 0;
  let installedCount = 0;
  for (const slug of domains) {
    const pool = EXPERTS.filter((e) => e && e.category === slug);
    if (!pool.length) continue;
    const n = pool.filter((e) => installed.has(e.id)).length;
    total += pool.length;
    installedCount += n;
    log(`[${slug}] ${CATEGORIES[slug] ? CATEGORIES[slug].name : ''}`
      + `（${pool.length} 位专家，已装 ${n}）`);
    for (const e of pool) {
      log(`  ${installed.has(e.id) ? '✓' : ' '} ${e.id}   ${e.name}`);
    }
    log('');
  }
  log(`合计：可装 ${total} 位，已装 ${installedCount} 位（${path.resolve(outDir)}）`);
  if (installedCount < total) {
    log('安装命令示例：node scripts/claude-agents.js install --domains <slug> --experts <id1,id2>');
  }
}

// --- 主入口 --------------------------------------------------------------

function usageText() {
  return [
    '用法：',
    '  node scripts/claude-agents.js install   [--domains slug1,slug2|all]',
    '                                          [--experts all|id1,id2]',
    '                                          [--out <dir>] [--dry-run] [--force]',
    '  node scripts/claude-agents.js uninstall [--domains ...|all] [--experts ...|all] [--all]',
    '                                          [--out <dir>] [--dry-run]',
    '  node scripts/claude-agents.js list      [--out <dir>]   # 已装清单',
    '  node scripts/claude-agents.js show      [--domains ...|all] [--out <dir>]  # 全量目录 + 已装标记',
    '',
    '交互（TTY）：',
    '  install   不带 --domains/--experts → 领域多选 → 每域专家多选（已装默认勾选）→ 汇总确认',
    '  uninstall 不带参数 → 从已装清单选择领域与专家 → 确认后卸载',
    '  非 TTY 且 install 无参数 → 回退全领域全专家（与 ZCode 安装器同哲学）',
    '',
    '说明：',
    '  - 只写 <out>/<expert-id>.md 与 <out>/.zes-registry.json，不触碰 ~/.zcode。',
    '  - 默认 <out> = <当前目录>/.claude/agents（项目级）。',
    '  - --force：覆盖「存在但不在注册表」的同名文件（默认跳过并警告）。',
    '  - uninstall --all：显式卸载全部已装专家（非交互环境唯一全卸方式）。',
  ].join('\n');
}

async function main(argv = process.argv.slice(2)) {
  const arg = argv[0];
  if (!arg || arg === '--help' || arg === '-h') {
    log(usageText());
    return arg ? 0 : 2;
  }

  const outDir = parseOutArg(argv);
  const dryRun = hasFlag(argv, '--dry-run');
  const force = hasFlag(argv, '--force');

  if (arg === 'install') {
    const domainsArg = parseDomainsArg(argv);
    const expertsArg = parseExpertsArg(argv);
    let selection;
    if (!domainsArg && expertsArg === null && isTTY()) {
      selection = await interactiveSelection(outDir);
    } else {
      selection = resolveSelection(domainsArg, expertsArg === 'all' ? null : expertsArg);
    }
    install({ outDir, selection, dryRun, force });
    return 0;
  }

  if (arg === 'uninstall') {
    const domainsArg = parseDomainsArg(argv);
    const expertsArg = parseExpertsArg(argv);
    const all = hasFlag(argv, '--all');
    if (all) {
      uninstall({ outDir, domainsArg: null, expertsArg: null, dryRun });
      return 0;
    }
    if (!domainsArg && expertsArg === null) {
      if (!isTTY()) {
        log('非交互环境不默认全卸：请用 --domains / --experts 指定范围，或 --all 显式全卸。');
        return 1;
      }
      const sel = await interactiveUninstall(outDir);
      if (!sel) {
        log('已取消。');
        return 0;
      }
      if (!sel.experts.length) {
        log('没有选择要卸载的专家。');
        return 0;
      }
      uninstall({ outDir, domainsArg: sel.domains, expertsArg: sel.experts, dryRun });
      return 0;
    }
    uninstall({
      outDir,
      domainsArg,
      expertsArg: expertsArg === 'all' ? null : expertsArg,
      dryRun,
    });
    return 0;
  }

  if (arg === 'list') {
    list({ outDir });
    return 0;
  }

  if (arg === 'show') {
    show({ outDir, domainsArg: parseDomainsArg(argv) });
    return 0;
  }

  log(`未知命令：${arg}`);
  log('');
  log(usageText());
  return 2;
}

module.exports = {
  parseFrontmatter,
  buildClaudeAgentMarkdown,
  loadExpertSource,
  resolveSelection,
  parseDomainsArg,
  parseExpertsArg,
  parseOutArg,
  install,
  uninstall,
  list,
  show,
  readRegistry,
  isWithinDir,
  CATEGORIES,
  EXPERTS,
};

if (!process.env.ZCLAUDE_AGENTS_TEST_MODE) {
  main().then((rc) => process.exit(rc)).catch((err) => {
    console.error(`❌ ${err.message}`);
    process.exit(1);
  });
}
