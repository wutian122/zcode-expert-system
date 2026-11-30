'use strict';
/**
 * 守卫的用户级落位（plan v2 §4.3、§7.4）——**安装器唯一写入口**。
 *
 * 只写 `<hostHome>/expert-system/guard/` 下两个文件：
 *   - `mode.default`：有效模式的默认值（缺省 shadow）。`ZES_GUARD_MODE`
 *     无法经 `hooks.json` 注入（process 型钩子 schema 无 env 字段），
 *     所以「装完是 shadow 还是 enforce」必须落在用户级文件里。
 *     **已存在不覆盖**——重装不得抹掉老板的手工选择。
 *   - `guard.key`：锚点签名密钥（32 字节 hex）。**绝不覆盖**：换密钥等于让
 *     存量锚点全部失效（守卫把验签失败的锚点一律当「无锚点」）。
 *
 * 一致性约束：守卫 `hooks/guard-dispatch.mjs` 的 `installerDefaultMode()`
 * 与本文件的写入口径必须同源（`off < shadow < enforce`，非法值 fail-closed）。
 * 插件目录内**不新增** `guard-config.json`：那等于给受控方造一个看起来是
 * 信任根的东西，而信任根只能收紧、不能由受控方声明。
 *
 * 安全：本模块只在安装器流程内被调用，路径一律由调用方传入的 hostHome 决定；
 * 测试用临时 HOME 覆盖。dry-run 时只打印计划，零写入。
 */

const fs = require('fs');
const path = require('path');
const crypto = require('crypto');

const MODE_RANK = { off: 0, shadow: 1, enforce: 2 };
const DEFAULT_MODE = 'shadow';
const GUARD_DIR_REL = path.join('expert-system', 'guard');

/** `~/.<host>/expert-system/guard` */
function guardDir(hostHome) {
  return path.join(hostHome, GUARD_DIR_REL);
}

function modeDefaultPath(hostHome) {
  return path.join(guardDir(hostHome), 'mode.default');
}

function guardKeyPath(hostHome) {
  return path.join(guardDir(hostHome), 'guard.key');
}

/** 读已有默认模式；缺失/不可读 → null。 */
function readModeDefault(hostHome) {
  try {
    const raw = fs.readFileSync(modeDefaultPath(hostHome), 'utf8').trim().toLowerCase();
    return raw || null;
  } catch {
    return null;
  }
}

/**
 * 写 `mode.default`。
 * @returns {{path: string, mode: string|null, created: boolean, dryRun?: boolean}}
 */
function writeModeDefault(hostHome, value = DEFAULT_MODE, opts = {}) {
  const { dryRun = false, logger = null } = opts;
  const log = typeof logger === 'function' ? logger : () => {};
  const mode = String(value == null ? DEFAULT_MODE : value).trim().toLowerCase();
  if (!Object.prototype.hasOwnProperty.call(MODE_RANK, mode)) {
    // 非法值直接拒绝：静默写坏值等于把守卫的模式交给一个拼写错误
    throw new Error(`非法的模式默认值: ${value}（只接受 off | shadow | enforce）`);
  }
  const target = modeDefaultPath(hostHome);
  if (fs.existsSync(target)) {
    const current = readModeDefault(hostHome);
    log(`  模式默认值已存在，保留不动: ${target}（mode=${current || 'unreadable'}）`);
    return { path: target, mode: current, created: false };
  }
  if (dryRun) {
    log(`  [dry-run] 将写入模式默认值: ${target}（mode=${mode}）`);
    return { path: target, mode, created: false, dryRun: true };
  }
  fs.mkdirSync(path.dirname(target), { recursive: true });
  fs.writeFileSync(target, `${mode}\n`, 'utf8');
  log(`  模式默认值已写入: ${target}（mode=${mode}）`);
  return { path: target, mode, created: true };
}

/**
 * 生成/沿用锚点签名密钥（32 字节 hex，0600 尽力）。
 * 已存在 → 读回，**绝不覆盖**。
 * @returns {{path: string, keyId: string|null, created: boolean, dryRun?: boolean}}
 */
function ensureGuardKey(hostHome, opts = {}) {
  const { dryRun = false, logger = null } = opts;
  const log = typeof logger === 'function' ? logger : () => {};
  const target = guardKeyPath(hostHome);
  if (fs.existsSync(target)) {
    let keyId = null;
    try {
      const raw = fs.readFileSync(target, 'utf8').trim();
      const buf = /^[0-9a-fA-F]{64}$/.test(raw)
        ? Buffer.from(raw, 'hex') : Buffer.from(raw, 'utf8');
      keyId = crypto.createHash('sha256').update(buf).digest('hex').slice(0, 8);
    } catch {
      keyId = null;
    }
    log(`  签名密钥已存在，保留不动: ${target}（key_id=${keyId || 'unreadable'}）`);
    return { path: target, keyId, created: false };
  }
  if (dryRun) {
    log(`  [dry-run] 将生成签名密钥: ${target}`);
    return { path: target, keyId: null, created: false, dryRun: true };
  }
  fs.mkdirSync(path.dirname(target), { recursive: true });
  try {
    // wx = O_CREAT|O_EXCL：并发安装也不会互相覆盖
    fs.writeFileSync(target, `${crypto.randomBytes(32).toString('hex')}\n`,
      { encoding: 'utf8', mode: 0o600, flag: 'wx' });
  } catch (err) {
    if (err && err.code === 'EEXIST') {
      return ensureGuardKey(hostHome, opts);
    }
    log(`  ⚠️  签名密钥写入失败（守卫会按无密钥处理，plan 不写锚点）: ${err.message}`);
    return { path: target, keyId: null, created: false };
  }
  return { path: target, keyId: guardKeyIdOf(target), created: true };
}

function guardKeyIdOf(file) {
  try {
    const raw = fs.readFileSync(file, 'utf8').trim();
    const buf = /^[0-9a-fA-F]{64}$/.test(raw)
      ? Buffer.from(raw, 'hex') : Buffer.from(raw, 'utf8');
    return crypto.createHash('sha256').update(buf).digest('hex').slice(0, 8);
  } catch {
    return null;
  }
}

module.exports = {
  MODE_RANK,
  DEFAULT_MODE,
  guardDir,
  modeDefaultPath,
  guardKeyPath,
  readModeDefault,
  writeModeDefault,
  ensureGuardKey,
};
