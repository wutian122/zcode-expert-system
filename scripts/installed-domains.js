#!/usr/bin/env node
/**
 * installed-domains.js — 已安装领域注册表读写 + 宿主解析（T-1.2）。
 *
 * CommonJS 纯函数模块，被 scripts/install.js 与 hooks/guard-dispatch.mjs 共用。
 *
 * 注册表格式（~/.zcode/expert-system/installed-domains.json）：
 *   { version, host, domains: [...], updatedAt }
 *
 * 设计要点：
 * - 向后兼容：注册表缺失 / 损坏 → loadInstalledDomains 返回 null（调用方按全量兼容）。
 * - 仅 ZCode 宿主（v3.4.0 起）：Claude Code / Qoder 适配已移除，host 恒为 'zcode'。
 * - detectHost() 与 hooks/guard-dispatch.mjs 的 explicitHost/detectHost 同源：
 *   ZES_GUARD_HOST 最高，其次 ZCODE_* 宿主信号，再退目录推断（~/.zcode 存在），
 *   都无 → 'unknown'。两处同源副本由 T-1.4 一致性单测锁定。
 *   ZCode 会话会同时注入 CLAUDE_PROJECT_DIR 等 CLAUDE_* 变量，它们**不是**宿主信号。
 */

'use strict';

const fs = require('fs');
const os = require('os');
const path = require('path');

/** 宿主 id（与安装器 --targets、guard HOST_IDS 同词表）。 */
const HOST_IDS = ['zcode', 'claude-code'];

/** 宿主自有 env 信号（与 hooks/guard-dispatch.mjs 的 HOST_ENV_SIGNALS 逐字一致）。
 *
 *  2026-12-10：加 claude-code 信号。ZCode 注入的是 CLAUDE_PROJECT_DIR 等
 *  兼容变量（**不在**名单内）；AI_AGENT / CLAUDE_CODE_SESSION_ID 是 Claude Code
 *  运行时会话特有。zcode 信号排在前面，两宿主同时出现时仍判 zcode（主宿主）。 */
const HOST_ENV_SIGNALS = [
  ['zcode', ['ZCODE_PLUGIN_ROOT', 'ZCODE_HOME', 'ZCODE_SESSION_ID',
             'ZCODE_RUNTIME_ENV', 'ZCODE_APP_VERSION']],
  ['claude-code', ['AI_AGENT', 'CLAUDE_CODE_SESSION_ID']],
];

/** 无显式信号时的目录推断顺序（与 hooks/guard-dispatch.mjs 一致）。 */
const HOST_INFER_ORDER = ['zcode'];

/** 宿主用户级目录（仅 ZCode）。 */
function hostHomes() {
  return [path.join(os.homedir(), '.zcode')];
}

/** 注册表绝对路径 ~/.zcode/expert-system/installed-domains.json。 */
function installedRegistryPath(host) {
  if (host !== 'zcode') {
    throw new Error(`unknown host: ${host}（应为 ${HOST_IDS.join('/')}）`);
  }
  return path.join(hostHomes()[0], 'expert-system', 'installed-domains.json');
}

/**
 * 合法领域 slug 集合（config/categories.json 的顶层键），与 Python 侧
 * `installed_domains.CATEGORIES` 同源。
 *
 * 2026-12-08：修前 `loadInstalledDomains` 只过滤非字符串、不校验是否为合法
 * 领域——同一份含 "bogus" 的注册表，Python 侧读出 {frontend-client}，
 * Node 侧读出 ["frontend-client", "bogus"]，两侧口径不同。守卫白名单与
 * 安装器 stale 清理都依赖这份集合，口径不一致会让「未装领域」的判定在
 * 两条链路上给出不同答案。
 *
 * 读不到 categories.json 时返回 null：此时**不做键校验**（只过滤非字符串），
 * 保持向后兼容；不把「配置缺失」升级成「一个域都没装」。
 */
function _validDomainSet() {
  try {
    const file = path.join(__dirname, '..', 'config', 'categories.json');
    const data = JSON.parse(fs.readFileSync(file, 'utf8'));
    if (data && typeof data === 'object' && !Array.isArray(data)) {
      return new Set(Object.keys(data));
    }
  } catch {
    /* 配置缺失/损坏 → null，调用方按不校验处理 */
  }
  return null;
}

/** 读注册表；缺失 / 损坏 / 结构异常 → null（调用方按全量兼容）。 */
function loadInstalledDomains(host) {
  const file = installedRegistryPath(host);
  try {
    const raw = fs.readFileSync(file, 'utf8');
    const data = JSON.parse(raw);
    if (data && Array.isArray(data.domains)) {
      const valid = _validDomainSet();
      const seen = new Set();
      const out = [];
      for (const d of data.domains) {
        if (typeof d !== 'string') continue;
        // 与 Python 侧同口径：只保留合法键，去重保序
        if (valid && !valid.has(d)) continue;
        if (seen.has(d)) continue;
        seen.add(d);
        out.push(d);
      }
      return out;
    }
    return null;
  } catch {
    return null;
  }
}

/**
 * 原子写注册表 ~/.zcode/expert-system/installed-domains.json（tmp + rename）。
 *
 * 格式与 installed_domains.py / install.js 同源：
 *   { version, host, domains, updatedAt }
 *
 * @param {string[]} domains 领域 slug 列表（去重保序）。
 * @param {string} host    宿主 id（仅 'zcode'）。
 * @param {string} [version='3.5.2'] 注册表版本号。默认值须随 package.json 版本同步：
 *   当前唯一调用方 `install.js` 显式传入，但默认值过时会让将来的调用方写入旧版本号。
 * @returns {boolean} 写入成功返回 true；host 非法 / 写入失败返回 false（不抛）。
 */
function writeInstalledDomains(domains, host, version = '3.5.2') {
  let target;
  try {
    target = installedRegistryPath(host);
  } catch (err) {
    try {
      process.stderr.write(
        `[installed-domains] sync_warning: host=${host} 无法解析注册表路径，跳过写入: ${err.message}\n`);
    } catch { /* ignore */ }
    return false;
  }
  const seen = [];
  const seenSet = new Set();
  for (const d of domains || []) {
    if (typeof d === 'string' && !seenSet.has(d)) {
      seenSet.add(d);
      seen.push(d);
    }
  }
  const payload = JSON.stringify({
    version,
    host,
    domains: seen,
    updatedAt: new Date().toISOString(),
  }, null, 2);
  const tmp = `${target}.tmp-${process.pid}-${Date.now()}`;
  try {
    fs.mkdirSync(path.dirname(target), { recursive: true });
    fs.writeFileSync(tmp, payload, 'utf8');
    fs.renameSync(tmp, target);
    return true;
  } catch (err) {
    try {
      fs.rmSync(tmp, { force: true });
    } catch { /* ignore */ }
    try {
      process.stderr.write(
        `[installed-domains] sync_warning: 写入注册表失败（${host}），跳过: ${err.message}\n`);
    } catch { /* ignore */ }
    return false;
  }
}

/** Claude Code 项目级部署注册表（相对 cwd）。 */
const CLAUDE_REGISTRY_REL = path.join('.claude', 'agents', '.zes-registry.json');

/**
 * Claude Code 项目级部署注册表的已装领域（2026-12-10 · X2 修复）。
 *
 * 来源：`scripts/claude-agents.js install` 生成的
 * `<cwd>/.claude/agents/.zes-registry.json`。
 *
 * 返回语义（与 Python 侧 `zcode_expert_system._claude_installed_domains` 同构）：
 *   - 文件存在且可解析 → Set<category>（**可能为空集**：装了 0 位专家就应阻断）；
 *   - 文件不存在 / 不可读 / 损坏 → null（调用方回落到 ZCode 注册表语义）。
 *
 * 修前（验收 X2）：守卫只读 ZCode 注册表，Claude Code 会话里它要么缺失
 * （全量兼容 → 放行未部署专家）、要么为空（误拒全部派发）。路由侧已接
 * Claude 注册表而守卫侧没接，是典型的双实现漂移。
 *
 * `ZES_CLAUDE_AGENTS_REGISTRY` 可指向专用路径；**空字符串显式禁用**本分支
 * （测试用；不要用空串模拟「不存在」——Windows 子进程会丢弃空值变量）。
 */
function loadClaudeInstalledDomains(cwd) {
  const override = process.env.ZES_CLAUDE_AGENTS_REGISTRY;
  let file;
  if (override !== undefined) {
    if (!String(override).trim()) return null;
    file = override;
  } else {
    file = path.join(cwd || process.cwd(), CLAUDE_REGISTRY_REL);
  }
  let data;
  try {
    data = JSON.parse(fs.readFileSync(file, 'utf8'));
  } catch {
    return null;
  }
  if (!data || typeof data !== 'object') return null;
  const cats = new Set();
  for (const a of data.agents || []) {
    if (a && typeof a === 'object' && typeof a.category === 'string' && a.category) {
      cats.add(a.category);
    }
  }
  return cats;
}

/**
 * 已安装领域。
 *
 * 优先级（2026-12-10）：Claude Code 项目级部署注册表（存在即以其为准）
 * → ZCode 注册表（缺失 → null 全量兼容；可读 → Set<slug>）。
 *
 * 与 hooks/guard-dispatch.mjs 的同名逻辑同源（guard 侧下沉复用本函数）。
 */
function loadAllInstalledDomains(cwd) {
  const claude = loadClaudeInstalledDomains(cwd);
  if (claude !== null) return claude;
  let doms = null;
  try { doms = loadInstalledDomains('zcode'); } catch { doms = null; }
  if (doms === null) return null;   // 注册表缺失 → 全量兼容
  const union = new Set();
  for (const d of doms) {
    if (typeof d === 'string') union.add(d);
  }
  return union;
}

/** 某领域是否已安装（注册表缺失 = 全量兼容 → 视为已安装）。 */
function isDomainInstalled(category, host) {
  const domains = loadInstalledDomains(host);
  if (domains === null) return true; // 全量兼容
  return domains.includes(category);
}

/** 宿主判定，返回 'zcode' | 'unknown'。 */
function detectHost() {
  const forced = String(process.env.ZES_GUARD_HOST || '').trim().toLowerCase();
  if (HOST_IDS.includes(forced)) return forced;

  for (const [host, vars] of HOST_ENV_SIGNALS) {
    if (vars.some((v) => process.env[v])) return host;
  }

  // 目录证据：expert-system/guard 存在(2) > 家目录存在(1) > 无(0)
  let score = 0;
  for (const h of hostHomes()) {
    try {
      if (fs.statSync(path.join(h, 'expert-system', 'guard')).isDirectory()) {
        score = 2;
        break;
      }
    } catch { /* ignore */ }
    try {
      if (fs.statSync(h).isDirectory()) score = Math.max(score, 1);
    } catch { /* ignore */ }
  }
  return score > 0 ? 'zcode' : 'unknown';
}

module.exports = {
  HOST_IDS,
  HOST_ENV_SIGNALS,
  HOST_INFER_ORDER,
  installedRegistryPath,
  loadInstalledDomains,
  writeInstalledDomains,
  isDomainInstalled,
  detectHost,
  loadAllInstalledDomains,
  loadClaudeInstalledDomains,
};
