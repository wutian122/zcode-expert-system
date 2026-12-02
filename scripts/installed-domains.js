#!/usr/bin/env node
/**
 * installed-domains.js — 已安装领域注册表读写 + 宿主解析（T-1.2）。
 *
 * CommonJS 纯函数模块，被 scripts/install.js 与 hooks/guard-dispatch.mjs 共用。
 *
 * 注册表格式（<hostHome>/expert-system/installed-domains.json）：
 *   { version, host, domains: [...], updatedAt }
 *
 * 设计要点：
 * - 向后兼容：注册表缺失 / 损坏 → readInstalledDomains 返回 null（调用方按全量兼容）。
 * - 按宿主分开：zcode→~/.zcode、claude-code→~/.claude、qoder→QODER_HOME 或 ~/.qoder/.qoder-cn。
 * - detectHost() 与 hooks/guard-dispatch.mjs:133-216 的 explicitHost/detectHost 同源：
 *   ZES_GUARD_HOST 最高，其次 HOST_ENV_SIGNALS（zcode>qoder>claude-code），
 *   再退 HOST_INFER_ORDER 目录推断（zcode>claude-code>qoder），都无 → 'unknown'。
 *   两处同源副本由 T-1.4 一致性单测锁定（本变更不强制重构 guard）。
 */

'use strict';

const fs = require('fs');
const os = require('os');
const path = require('path');

/** 宿主 id（与安装器 --targets、guard HOST_IDS 同词表）。 */
const HOST_IDS = ['zcode', 'claude-code', 'qoder'];

/** 宿主自有 env 信号（与 hooks/guard-dispatch.mjs:133-138 逐字一致）。 */
const HOST_ENV_SIGNALS = [
  ['zcode', ['ZCODE_PLUGIN_ROOT', 'ZCODE_HOME', 'ZCODE_SESSION_ID',
             'ZCODE_RUNTIME_ENV', 'ZCODE_APP_VERSION']],
  ['qoder', ['QODER_HOME', 'QODER_PRODUCT_ID']],
  ['claude-code', ['CLAUDE_PLUGIN_ROOT', 'CLAUDE_PROJECT_DIR']],
];

/** 无显式信号时的目录推断顺序（与 hooks/guard-dispatch.mjs:140 一致）。 */
const HOST_INFER_ORDER = ['zcode', 'claude-code', 'qoder'];

/** Qoder 用户级目录：QODER_HOME > ~/.qoder（存在）> ~/.qoder-cn（存在）> null。 */
function qoderHome() {
  if (process.env.QODER_HOME) return process.env.QODER_HOME;
  const std = path.join(os.homedir(), '.qoder');
  if (fs.existsSync(std) && fs.statSync(std).isDirectory()) return std;
  const cn = path.join(os.homedir(), '.qoder-cn');
  if (fs.existsSync(cn) && fs.statSync(cn).isDirectory()) return cn;
  return null;
}

/** 宿主用户级目录候选（qoder 两版各自独立）。 */
function hostHomes(host) {
  if (host === 'qoder') {
    return [path.join(os.homedir(), '.qoder'), path.join(os.homedir(), '.qoder-cn')];
  }
  return [path.join(os.homedir(), host === 'claude-code' ? '.claude' : '.zcode')];
}

/** 注册表绝对路径 <hostHome>/expert-system/installed-domains.json。 */
function installedRegistryPath(host) {
  let base;
  if (host === 'zcode') {
    base = path.join(os.homedir(), '.zcode');
  } else if (host === 'claude-code') {
    base = path.join(os.homedir(), '.claude');
  } else if (host === 'qoder') {
    base = qoderHome() || path.join(os.homedir(), '.qoder');
  } else {
    throw new Error(`unknown host: ${host}（应为 ${HOST_IDS.join('/')}）`);
  }
  return path.join(base, 'expert-system', 'installed-domains.json');
}

/** 读注册表；缺失 / 损坏 / 结构异常 → null（调用方按全量兼容）。 */
function loadInstalledDomains(host) {
  const file = installedRegistryPath(host);
  try {
    const raw = fs.readFileSync(file, 'utf8');
    const data = JSON.parse(raw);
    if (data && Array.isArray(data.domains)) {
      return data.domains.filter((d) => typeof d === 'string');
    }
    return null;
  } catch {
    return null;
  }
}

/**
 * 原子写注册表 <hostHome>/expert-system/installed-domains.json（tmp + rename）。
 *
 * 格式与 installed_domains.py / install.js 同源：
 *   { version, host, domains, updatedAt }
 *
 * @param {string[]} domains 领域 slug 列表（去重保序）。
 * @param {string} host    宿主 id（zcode / claude-code / qoder）。
 * @param {string} [version='3.4.0'] 注册表版本号。
 * @returns {boolean} 写入成功返回 true；host 非法 / 写入失败返回 false（不抛）。
 */
function writeInstalledDomains(domains, host, version = '3.4.0') {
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

/**
 * 聚合三宿主已安装领域（并集）。
 *
 * 任一宿主注册表缺失（loadInstalledDomains===null）→ 全量兼容 → 返回 null（不减）。
 * 全部宿主注册表可读 → 返回 Set<slug>（并集）。
 *
 * 与 hooks/guard-dispatch.mjs 的同名逻辑同源（guard 侧下沉复用本函数）。
 */
function loadAllInstalledDomains() {
  const union = new Set();
  for (const host of HOST_IDS) {
    let doms = null;
    try { doms = loadInstalledDomains(host); } catch { doms = null; }
    if (doms === null) return null;   // 该宿主缺失 → 全量兼容
    for (const d of doms) {
      if (typeof d === 'string') union.add(d);
    }
  }
  return union;
}

/** 某领域是否已安装（注册表缺失 = 全量兼容 → 视为已安装）。 */
function isDomainInstalled(category, host) {
  const domains = loadInstalledDomains(host);
  if (domains === null) return true; // 全量兼容
  return domains.includes(category);
}

/** 宿主判定，返回 'zcode' | 'claude-code' | 'qoder' | 'unknown'。 */
function detectHost() {
  const forced = String(process.env.ZES_GUARD_HOST || '').trim().toLowerCase();
  if (HOST_IDS.includes(forced)) return forced;

  for (const [host, vars] of HOST_ENV_SIGNALS) {
    if (vars.some((v) => process.env[v])) return host;
  }

  let best = 'unknown';
  let score = 0;
  for (const host of HOST_INFER_ORDER) {
    let s = 0;
    for (const h of hostHomes(host)) {
      try {
        if (fs.statSync(path.join(h, 'expert-system', 'guard')).isDirectory()) {
          s = 2;
          break;
        }
      } catch { /* ignore */ }
      try {
        if (fs.statSync(h).isDirectory()) s = Math.max(s, 1);
      } catch { /* ignore */ }
    }
    if (s > score) {
      best = host;
      score = s;
    }
  }
  return best;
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
};