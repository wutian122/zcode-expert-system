/**
 * Qoder 智能体记录层归档（v3.2.8 · 轮 17）。
 *
 * Qoder 的智能体列表读 `main.sqlite.agent_profiles`，不是 Qoder 主目录下的
 * `agents` 正文文件。只删正文文件会留下「已在外部删除」的幽灵记录。
 *
 * 卸载时归档本插件部署的记录（archived_at + enabled=0 + revision+1），
 * 重装按**归档时记录的行 ID**恢复，不会误启用用户手动归档的专家。
 *
 * 安全边界：VACUUM INTO 做一致性快照 → 事务内更新并核对影响行数；
 * schema 不符 / 锁冲突 / 行数不符一律中止（安装器决定是否带
 * --skip-agent-records 继续）。dry-run 只读不写。
 */
'use strict';

const fs = require('fs');
const path = require('path');
const { spawnSync } = require('child_process');

const REQUIRED_COLUMNS = [
  'definition_name', 'definition_source_kind', 'definition_source_owner_id',
  'archived_at', 'updated_at', 'enabled', 'revision',
];
const OWNER_SQL = "definition_source_owner_id IN ('qoder-cn', 'qoder')";

class AgentRecordsError extends Error {
  constructor(code, message) {
    super(message);
    this.code = code;
  }
}

function appDirName(qoderDir) {
  return path.basename(qoderDir).toLowerCase() === '.qoder-cn'
    ? 'com.qodercn.app.stable' : 'com.qoder.app.stable';
}

function isInside(child, parent) {
  const rel = path.relative(path.resolve(parent), path.resolve(child));
  return rel === '' || (!rel.startsWith('..') && !path.isAbsolute(rel));
}

function resolveQoderDbPath(qoderDir, env = process.env) {
  if (env.ZES_QODER_DB) return path.resolve(env.ZES_QODER_DB);
  const app = appDirName(qoderDir);
  const home = env.USERPROFILE || env.HOME || require('os').homedir();
  // 沙箱硬闸：临时 QODER_HOME + 真实 HOME 的组合最常见于测试脚本，
  // 一旦缺少 ZES_QODER_DB 就会定位到真实用户库。拒绝，避免误写。
  if (!isInside(qoderDir, home) && env.ZES_QODER_ALLOW_EXTERNAL !== '1') {
    throw new AgentRecordsError('sandbox_mismatch',
      `Qoder 目录不在当前 HOME 下，拒绝定位数据库：${qoderDir}（HOME=${home}）。`
      + '测试请设置 ZES_QODER_DB；确需外部目录请设 ZES_QODER_ALLOW_EXTERNAL=1。');
  }
  if (process.platform === 'win32') {
    const profile = env.USERPROFILE || env.HOME || home;
    const insideProfile = (p) => {
      const rel = path.relative(path.resolve(profile), path.resolve(p));
      return rel === '' || (!rel.startsWith('..') && !path.isAbsolute(rel));
    };
    // 测试/沙箱会改 HOME 而不改 APPDATA；此时绝不能去碰真实用户库。
    const base = env.APPDATA && insideProfile(env.APPDATA)
      ? env.APPDATA
      : path.join(home, 'AppData', 'Roaming');
    return path.join(base, app, 'main.sqlite');
  }
  if (process.platform === 'darwin') {
    return path.join(home, 'Library', 'Application Support', app, 'main.sqlite');
  }
  return path.join(env.XDG_CONFIG_HOME || path.join(home, '.config'), app,
    'main.sqlite');
}

/** 从 agents/*.md 的 frontmatter 提取显示名（与 Qoder definition_name 一致）。 */
function displayNameOfFile(file) {
  const src = path.join(__dirname, '..', 'agents', file);
  try {
    const text = fs.readFileSync(src, 'utf8').slice(0, 4000);
    const m = text.match(/^name:\s*(.+)$/m);
    return m ? m[1].trim().replace(/^["']|["']$/g, '') : null;
  } catch {
    return null;
  }
}

function namesForFiles(files) {
  const out = [];
  for (const file of files || []) {
    const name = displayNameOfFile(file);
    if (name) out.push(name);
  }
  return [...new Set(out)];
}

function buildFilter(restore, { names, rowIds, remove = false }) {
  // remove=true（卸载直接删除）：不看 archived_at，删掉所有匹配行。
  const cond = remove ? [
    "definition_source_kind = 'user'",
    OWNER_SQL,
  ] : [
    restore ? 'archived_at IS NOT NULL' : 'archived_at IS NULL',
    "definition_source_kind = 'user'",
    OWNER_SQL,
  ];
  const params = [];
  if (Array.isArray(rowIds) && rowIds.length) {
    cond.push(`id IN (${rowIds.map(() => '?').join(',')})`);
    params.push(...rowIds);
  } else if (names && names.length) {
    cond.push(`definition_name IN (${names.map(() => '?').join(',')})`);
    params.push(...names);
  } else {
    return null;
  }
  return { where: cond.join(' AND '), params };
}

function backupSnapshot(db, qoderDir, stamp) {
  const dir = path.join(qoderDir, 'expert-system', 'backups',
    `qoder-db-${stamp}`);
  fs.mkdirSync(dir, { recursive: true });
  const dest = path.join(dir, 'main.sqlite');
  // 一致性快照：直接拷 main/-wal/-shm 在 Qoder 运行时既会 EBUSY，
  // 也可能拿到主库落后于 WAL 的混合状态；VACUUM INTO 由 SQLite 生成
  // 单文件一致副本（含全部已提交事务）。
  db.exec(`VACUUM INTO '${dest.replace(/'/g, "''")}'`);
  return dir;
}

function columnsOf(db) {
  return db.prepare('PRAGMA table_info(agent_profiles)').all().map(r => r.name);
}

function countRows(db, filter) {
  return Number(db.prepare(
    `SELECT count(*) AS n FROM agent_profiles WHERE ${filter.where}`)
    .get(...filter.params).n);
}

function alreadyArchivedCount(db, names) {
  if (!names || !names.length) return 0;
  const filter = buildFilter(true, { names });
  return filter ? countRows(db, filter) : 0;
}

function runWithNodeSqlite({ dbPath, names, rowIds, restore, remove, dryRun,
  qoderDir, logger }) {
  const { DatabaseSync } = require('node:sqlite');
  const db = new DatabaseSync(dbPath, { readOnly: dryRun });
  try {
    db.exec('PRAGMA busy_timeout = 5000');
    const missing = REQUIRED_COLUMNS.filter(c => !columnsOf(db).includes(c));
    if (missing.length) {
      throw new AgentRecordsError('schema_mismatch',
        `agent_profiles 缺少字段：${missing.join(', ')}`);
    }
    const filter = buildFilter(restore, { names, rowIds, remove });
    if (!filter) return { matched: 0, changed: 0, rowIds: [] };
    if (dryRun) {
      return { matched: countRows(db, filter), changed: 0, dryRun: true };
    }

    const stamp = new Date().toISOString().replace(/[:.]/g, '-');
    const backupDir = backupSnapshot(db, qoderDir, stamp);
    const now = new Date().toISOString();
    let changed = 0;
    let ids = [];
    db.exec('BEGIN IMMEDIATE');
    try {
      const expected = countRows(db, filter);
      if (remove) {
        // 卸载直接删除：整行移除，Qoder 界面不再显示该智能体。
        const rows = db.prepare(
          `DELETE FROM agent_profiles
            WHERE ${filter.where} RETURNING id`).all(...filter.params);
        changed = rows.length;
        ids = rows.map(r => r.id);
      } else {
        const setSql = restore
          ? 'archived_at = NULL, updated_at = ?, enabled = 1'
          : 'archived_at = ?, updated_at = ?, enabled = 0';
        const setParams = restore ? [now] : [now, now];
        const rows = db.prepare(
          `UPDATE agent_profiles SET ${setSql}, revision = revision + 1
           WHERE ${filter.where} RETURNING id`).all(...setParams, ...filter.params);
        changed = rows.length;
        ids = rows.map(r => r.id);
      }
      if (changed !== expected) {
        throw new AgentRecordsError('count_mismatch',
          `预期更新 ${expected} 行，实际 ${changed} 行`);
      }
      db.exec('COMMIT');
    } catch (err) {
      try { db.exec('ROLLBACK'); } catch { /* ignore */ }
      throw err;
    }
    return {
      matched: changed, changed, backupDir, rowIds: ids,
      alreadyArchived: (!restore && !remove && !changed)
        ? alreadyArchivedCount(db, names) : undefined,
    };
  } finally {
    db.close();
  }
}

function pythonCandidates() {
  return process.platform === 'win32'
    ? [['python'], ['python3'], ['py', '-3']]
    : [['python3'], ['python']];
}

function runWithPython({ dbPath, names, rowIds, restore, remove, dryRun, qoderDir }) {
  const py = String.raw`
import json, sqlite3, sys, os, datetime
cfg = json.load(sys.stdin)
names = cfg["names"]; row_ids = cfg["rowIds"]; restore = cfg["restore"]
remove = bool(cfg.get("remove"))
dry = cfg["dryRun"]; dbp = cfg["dbPath"]
con = sqlite3.connect(dbp, timeout=5)
con.execute("PRAGMA busy_timeout = 5000")
if dry:
    con.execute("PRAGMA query_only = ON")
cur = con.cursor()
cols = [r[1] for r in cur.execute("PRAGMA table_info(agent_profiles)")]
need = ["definition_name","definition_source_kind","definition_source_owner_id",
        "archived_at","updated_at","enabled","revision"]
miss = [c for c in need if c not in cols]
if miss:
    print(json.dumps({"error":"schema_mismatch","message":"agent_profiles 缺少字段："+", ".join(miss)}))
    sys.exit(3)
conds = (["definition_source_kind = 'user'",
          "definition_source_owner_id IN ('qoder-cn','qoder')"] if remove else
         ["archived_at IS NOT NULL" if restore else "archived_at IS NULL",
          "definition_source_kind = 'user'",
          "definition_source_owner_id IN ('qoder-cn','qoder')"])
params = []
if row_ids:
    conds.append("id IN (" + ",".join("?" * len(row_ids)) + ")")
    params += row_ids
elif names:
    conds.append("definition_name IN (" + ",".join("?" * len(names)) + ")")
    params += names
else:
    print(json.dumps({"matched":0,"changed":0,"rowIds":[]})); sys.exit(0)
where = " WHERE " + " AND ".join(conds)
def count(cond):
    return cur.execute("SELECT count(*) FROM agent_profiles" + cond, params).fetchone()[0]
if dry:
    print(json.dumps({"matched": count(where), "changed": 0, "dryRun": True})); sys.exit(0)
stamp = datetime.datetime.utcnow().strftime("%Y-%m-%dT%H-%M-%S-%fZ")
now = datetime.datetime.utcnow().strftime("%Y-%m-%dT%H:%M:%S.%f")[:-3]+"Z"
set_sql = ("archived_at=NULL, updated_at=?, enabled=1" if restore
           else "archived_at=?, updated_at=?, enabled=0")
set_params = [now] if restore else [now, now]
bdir = os.path.join(cfg["qoderDir"], "expert-system", "backups", "qoder-db-"+stamp)
os.makedirs(bdir, exist_ok=True)
dest = os.path.join(bdir, "main.sqlite").replace("'", "''")
try:
    cur.execute("VACUUM INTO '%s'" % dest)
except Exception as e:
    print(json.dumps({"error":"backup_failed","message":"数据库一致性备份失败："+str(e)}))
    sys.exit(5)
changed = 0; ids = []
try:
    cur.execute("BEGIN IMMEDIATE")
    expected = count(where)
    if remove:
        sql = "DELETE FROM agent_profiles" + where + " RETURNING id"
        rows = cur.execute(sql, params).fetchall()
    else:
        sql = "UPDATE agent_profiles SET " + set_sql + ", revision = revision + 1" + where + " RETURNING id"
        rows = cur.execute(sql, set_params + params).fetchall()
    changed = len(rows); ids = [r[0] for r in rows]
    if changed != expected:
        raise RuntimeError("count_mismatch expected %d got %d" % (expected, changed))
    con.commit()
except Exception as e:
    con.rollback(); print(json.dumps({"error":"write_failed","message":str(e)})); sys.exit(4)
out = {"matched": changed, "changed": changed, "backupDir": bdir, "rowIds": ids}
if (not restore) and changed == 0 and names:
    cond = (" WHERE archived_at IS NOT NULL AND definition_source_kind='user'"
            " AND definition_source_owner_id IN ('qoder-cn','qoder')"
            " AND definition_name IN (" + ",".join("?" * len(names)) + ")")
    out["alreadyArchived"] = cur.execute(
        "SELECT count(*) FROM agent_profiles" + cond, names).fetchone()[0]
print(json.dumps(out))
`;
  let lastErr;
  for (const [cmd, ...pre] of pythonCandidates()) {
    const res = spawnSync(cmd, [...pre, '-c', py], {
      input: JSON.stringify({ dbPath, names, rowIds, restore, remove, dryRun, qoderDir }),
      encoding: 'utf8', timeout: 30000,
      env: { ...process.env, PYTHONUTF8: '1', PYTHONIOENCODING: 'utf-8' },
    });
    if (res.error && res.error.code === 'ENOENT') {
      lastErr = res.error;
      continue;
    }
    if (res.error || res.status !== 0) {
      let msg = (res.stderr || res.stdout || '').trim();
      try { msg = JSON.parse(res.stdout).message || msg; } catch { /* ignore */ }
      throw new AgentRecordsError('python_failed', msg || 'Python sqlite 归档失败');
    }
    return JSON.parse(res.stdout.trim());
  }
  throw new AgentRecordsError('python_unavailable',
    `找不到可用的 Python：${lastErr ? lastErr.message : 'python/python3/py'}`);
}

/**
 * @returns {{status:'no-db'|'ok', matched:number, changed:number,
 *   backupDir?:string, dryRun?:boolean, rowIds?:string[],
 *   alreadyArchived?:number}}
 * @throws {AgentRecordsError} 锁冲突 / schema 不匹配 / 行数不符 / 运行环境不支持
 */
function setAgentProfilesArchived({
  qoderDir, agentFiles, agentNames = null, rowIds = null, restore = false,
  remove = false, dryRun = false, logger = () => {},
}) {
  const dbPath = resolveQoderDbPath(qoderDir);
  if (!fs.existsSync(dbPath)) return { status: 'no-db', matched: 0, changed: 0 };
  const provided = (agentFiles || [])
    .map(f => (agentNames && agentNames[f]) || null)
    .filter(Boolean);
  const names = [...new Set([...provided, ...namesForFiles(agentFiles)])];
  if (!names.length && !(rowIds && rowIds.length)) {
    return { status: 'ok', matched: 0, changed: 0, dryRun, rowIds: [] };
  }
  let hasNodeSqlite = true;
  try { require('node:sqlite'); } catch { hasNodeSqlite = false; }
  if (process.env.ZES_QODER_SQLITE === 'python') hasNodeSqlite = false;
  const args = { dbPath, names, rowIds, restore, remove, dryRun, qoderDir, logger };
  const result = hasNodeSqlite ? runWithNodeSqlite(args) : runWithPython(args);
  const action = remove ? '删除' : (restore ? '恢复' : '归档');
  logger(`  智能体记录${action}：匹配 ${result.matched} 行`
    + `，${remove ? '删除' : '更新'} ${result.changed} 行`
    + `${result.backupDir ? `（DB 快照 ${result.backupDir}）` : ''}`);
  return { status: 'ok', ...result };
}

function qoderProcessRunning() {
  if (process.env.ZES_QODER_DB) return false;   // 测试/沙箱不探测真实进程
  try {
    if (process.platform === 'win32') {
      const res = spawnSync('tasklist', ['/FO', 'CSV', '/NH'],
        { encoding: 'utf8', timeout: 3000 });
      if (res.status !== 0 || !res.stdout) return false;
      return /^"[^"]*qoder[^"]*\.exe"/im.test(res.stdout);
    }
    const names = process.platform === 'darwin'
      ? ['Qoder', 'Qoder CN'] : ['qoder'];
    return names.some(n => spawnSync('pgrep', ['-x', n],
      { timeout: 3000 }).status === 0);
  } catch {
    return false;
  }
}

module.exports = {
  AgentRecordsError,
  resolveQoderDbPath,
  displayNameOfFile,
  namesForFiles,
  qoderProcessRunning,
  setAgentProfilesArchived,
};
