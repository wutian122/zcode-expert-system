"""轮 17：Qoder 智能体记录层（main.sqlite.agent_profiles）归档/恢复。

背景：Qoder 的智能体列表读数据库记录，删 `~/.qoder*/agents/*.md` 后界面仍显示。
卸载脚本必须把本插件部署的智能体记录一起归档；重装再恢复。

约束：所有测试只操作临时 DB（ZES_QODER_DB）与临时 QODER_HOME，
绝不触碰真实 `%APPDATA%/com.qoder*.app.stable/main.sqlite`。
"""
import json
import os
import sqlite3
import subprocess
import sys
import time
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
MODULE = ROOT / "scripts" / "qoder-agent-records.js"
INSTALLER = ROOT / "scripts" / "install-qoder.js"

NAME_A = "人类学家"
NAME_B = "地理学家"
FILES = ["expert-academic-anthropologist.md",
         "expert-academic-geographer.md"]

SCHEMA = """
CREATE TABLE agent_profiles (
  id TEXT PRIMARY KEY,
  definition_name TEXT,
  definition_source_kind TEXT,
  definition_source_owner_id TEXT,
  archived_at TEXT,
  updated_at TEXT,
  enabled INTEGER,
  revision INTEGER
);
"""


def make_db(path: Path) -> None:
    con = sqlite3.connect(path)
    con.executescript(SCHEMA)
    con.commit()
    con.close()


def insert(path: Path, rows) -> None:
    con = sqlite3.connect(path)
    con.executemany(
        "INSERT INTO agent_profiles (id, definition_name, definition_source_kind,"
        " definition_source_owner_id, archived_at, updated_at, enabled, revision)"
        " VALUES (?,?,?,?,?,?,?,?)",
        rows,
    )
    con.commit()
    con.close()


def fetch(path: Path, name: str):
    con = sqlite3.connect(path)
    row = con.execute(
        "SELECT archived_at, updated_at, enabled, revision FROM agent_profiles"
        " WHERE id = (SELECT min(id) FROM agent_profiles WHERE definition_name=?)",
        (name,),
    ).fetchone()
    con.close()
    return row


def run_module(tmp_path: Path, db: Path, files, restore=False, dry=False,
               timeout=30, sqlite=None, remove=False):
    qoder_dir = tmp_path / ".qoder-cn"
    qoder_dir.mkdir(exist_ok=True)
    code = (
        "const m=require(process.argv[1]);"
        "const r=m.setAgentProfilesArchived({qoderDir:process.argv[2],"
        "agentFiles:JSON.parse(process.argv[3]),"
        "restore:process.argv[4]==='1',dryRun:process.argv[5]==='1',"
        "remove:process.argv[6]==='1'});"
        "process.stdout.write(JSON.stringify(r));"
    )
    env = dict(os.environ)
    env["ZES_QODER_DB"] = str(db)
    if sqlite:
        env["ZES_QODER_SQLITE"] = sqlite
    return subprocess.run(
        ["node", "-e", code, str(MODULE), str(qoder_dir),
         json.dumps(files), "1" if restore else "0",
         "1" if dry else "0", "1" if remove else "0"],
        capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=timeout, env=env,
    )


def fetch_id(path: Path, row_id: str):
    con = sqlite3.connect(path)
    row = con.execute(
        "SELECT archived_at, updated_at, enabled, revision FROM agent_profiles"
        " WHERE id = ?", (row_id,)).fetchone()
    con.close()
    return row


def test_archive_only_matching_active_user_rows(tmp_path):
    db = tmp_path / "main.sqlite"
    make_db(db)
    insert(db, [
        ("1", NAME_A, "user", "qoder-cn", None, "t0", 1, 3),
        ("2", NAME_A, "user", "someone", None, "t0", 1, 3),
        ("3", NAME_A, "system", "qoder-cn", None, "t0", 1, 3),
        ("4", "无关智能体", "user", "qoder-cn", None, "t0", 1, 3),
        ("5", NAME_B, "user", "qoder", "2026-01-01", "2026-01-01", 0, 9),
    ])
    before = db.read_bytes()
    res = run_module(tmp_path, db, FILES)
    assert res.returncode == 0, res.stderr
    out = json.loads(res.stdout)
    assert out["matched"] == 1 and out["changed"] == 1

    row = fetch(db, NAME_A)
    assert row[0] and row[1] == row[0]      # archived_at == updated_at
    assert row[2] == 0 and row[3] == 4       # enabled=0, revision+1

    con = sqlite3.connect(db)
    untouched = con.execute(
        "SELECT archived_at, enabled, revision FROM agent_profiles"
        " WHERE id IN ('2','3','4')").fetchall()
    archived_b = con.execute(
        "SELECT archived_at, enabled, revision FROM agent_profiles WHERE id='5'"
    ).fetchone()
    con.close()
    assert untouched == [(None, 1, 3)] * 3
    assert archived_b == ("2026-01-01", 0, 9)

    backup = Path(out["backupDir"])
    assert fetch_id(backup / "main.sqlite", "1") == (None, "t0", 1, 3)
    assert not (backup / "main.sqlite-wal").exists()
    assert out["rowIds"] == ["1"]


def test_archive_wal_db_snapshot_is_consistent(tmp_path):
    db = tmp_path / "main.sqlite"
    make_db(db)
    con = sqlite3.connect(db)
    con.execute("PRAGMA journal_mode=WAL")
    con.execute(
        "INSERT INTO agent_profiles VALUES ('1',?,'user','qoder-cn',NULL,'t0',1,7)",
        (NAME_A,))
    con.commit()
    try:
        assert (tmp_path / "main.sqlite-wal").exists()
        res = run_module(tmp_path, db, FILES)
        assert res.returncode == 0, res.stderr
        out = json.loads(res.stdout)
        assert out["changed"] == 1
        snap = Path(out["backupDir"]) / "main.sqlite"
        assert fetch_id(snap, "1") == (None, "t0", 1, 7)   # 含 WAL 已提交数据
        assert fetch_id(db, "1")[0] is not None
    finally:
        con.close()


def test_archive_reports_already_archived_instead_of_zero_silence(tmp_path):
    db = tmp_path / "main.sqlite"
    make_db(db)
    insert(db, [("1", NAME_A, "user", "qoder-cn",
                 "2026-01-01", "2026-01-01", 0, 2)])
    res = run_module(tmp_path, db, FILES)
    assert res.returncode == 0, res.stderr
    out = json.loads(res.stdout)
    assert out["matched"] == 0 and out["alreadyArchived"] == 1


def test_dry_run_counts_without_writing(tmp_path):
    db = tmp_path / "main.sqlite"
    make_db(db)
    insert(db, [("1", NAME_A, "user", "qoder-cn", None, "t0", 1, 1)])
    before = db.read_bytes()
    res = run_module(tmp_path, db, FILES, dry=True)
    assert res.returncode == 0, res.stderr
    out = json.loads(res.stdout)
    assert out == {"status": "ok", "matched": 1, "changed": 0,
                   "dryRun": True}
    assert db.read_bytes() == before
    assert not (tmp_path / ".qoder-cn" / "expert-system").exists()


def test_restore_reactivates_only_owned_archived_rows(tmp_path):
    db = tmp_path / "main.sqlite"
    make_db(db)
    insert(db, [
        ("1", NAME_A, "user", "qoder", "2026-01-01", "2026-01-01", 0, 5),
        ("2", NAME_A, "user", "someone", "2026-01-01", "2026-01-01", 0, 5),
        ("3", NAME_B, "user", "qoder-cn", None, "t0", 1, 2),
    ])
    res = run_module(tmp_path, db, FILES, restore=True)
    assert res.returncode == 0, res.stderr
    out = json.loads(res.stdout)
    assert out["matched"] == 1 and out["changed"] == 1
    assert fetch(db, NAME_A) == (None, fetch(db, NAME_A)[1], 1, 6)
    con = sqlite3.connect(db)
    other = con.execute(
        "SELECT archived_at, enabled, revision FROM agent_profiles WHERE id='2'"
    ).fetchone()
    active_b = con.execute(
        "SELECT archived_at, enabled, revision FROM agent_profiles WHERE id='3'"
    ).fetchone()
    con.close()
    assert other == ("2026-01-01", 0, 5)
    assert active_b == (None, 1, 2)


def test_schema_mismatch_aborts(tmp_path):
    db = tmp_path / "main.sqlite"
    con = sqlite3.connect(db)
    con.execute("CREATE TABLE agent_profiles (definition_name TEXT)")
    con.commit()
    con.close()
    res = run_module(tmp_path, db, FILES)
    assert res.returncode != 0
    assert "缺少字段" in (res.stderr + res.stdout)


def test_missing_db_is_noop(tmp_path):
    db = tmp_path / "absent.sqlite"
    res = run_module(tmp_path, db, FILES)
    assert res.returncode == 0, res.stderr
    out = json.loads(res.stdout)
    assert out["status"] == "no-db" and out["changed"] == 0
    assert not db.exists()


def test_no_agent_names_is_noop(tmp_path):
    db = tmp_path / "main.sqlite"
    make_db(db)
    res = run_module(tmp_path, db, [])
    assert res.returncode == 0, res.stderr
    assert json.loads(res.stdout)["matched"] == 0


def test_busy_shm_does_not_block_main_db_backup(tmp_path):
    db = tmp_path / "main.sqlite"
    make_db(db)
    insert(db, [("1", NAME_A, "user", "qoder-cn", None, "t0", 1, 1)])
    # 模拟 Qoder 运行时独占 -shm：附文件备份失败不得阻断主库备份与归档。
    (tmp_path / "main.sqlite-shm").mkdir()
    res = run_module(tmp_path, db, FILES)
    assert res.returncode == 0, res.stderr
    out = json.loads(res.stdout)
    assert out["changed"] == 1
    backup = Path(out["backupDir"])
    assert (backup / "main.sqlite").exists()
    assert fetch(db, NAME_A)[0] is not None


def test_python_fallback_remove_deletes_rows(tmp_path):
    """Python 回退路径：remove=true 直接删除行（卸载默认语义）。

    2026-12-01 起卸载改为「直接删除」而非「归档」——归档会让记录留在
    Qoder「已归档」标签里，老板要求彻底消失。
    """
    db = tmp_path / "main.sqlite"
    make_db(db)
    insert(db, [("1", NAME_A, "user", "qoder-cn", None, "t0", 1, 1)])
    res = run_module(tmp_path, db, FILES, sqlite="python", remove=True)
    assert res.returncode == 0, res.stderr + res.stdout
    body = json.loads(res.stdout)
    assert body["changed"] == 1
    # 行已被删除
    assert fetch(db, NAME_A) is None

    # dry-run 不删
    insert(db, [("1", NAME_A, "user", "qoder-cn", None, "t0", 1, 1)])
    dry = run_module(tmp_path, db, FILES, sqlite="python", remove=True, dry=True)
    assert dry.returncode == 0
    assert json.loads(dry.stdout)["matched"] == 1
    assert fetch(db, NAME_A) is not None


def test_count_mismatch_rolls_back(tmp_path):
    db = tmp_path / "main.sqlite"
    make_db(db)
    insert(db, [("1", NAME_A, "user", "qoder-cn", None, "t0", 1, 1)])
    con = sqlite3.connect(db)
    con.execute(
        "CREATE TRIGGER ignore_update BEFORE UPDATE ON agent_profiles"
        " BEGIN SELECT RAISE(IGNORE); END")
    con.commit()
    con.close()
    res = run_module(tmp_path, db, FILES)
    assert res.returncode != 0
    assert "预期更新" in (res.stderr + res.stdout)
    assert fetch(db, NAME_A) == (None, "t0", 1, 1)


def test_locked_db_aborts(tmp_path):
    db = tmp_path / "main.sqlite"
    make_db(db)
    insert(db, [("1", NAME_A, "user", "qoder-cn", None, "t0", 1, 1)])
    con = sqlite3.connect(db, timeout=1)
    con.execute("BEGIN EXCLUSIVE")
    con.execute("UPDATE agent_profiles SET updated_at='locked' WHERE id='1'")
    try:
        start = time.time()
        res = run_module(tmp_path, db, FILES, timeout=20)
        assert res.returncode != 0
        assert time.time() - start < 20
        body = (res.stderr + res.stdout).lower()
        assert "locked" in body or "busy" in body
    finally:
        con.rollback()
        con.close()
    assert fetch(db, NAME_A) == (None, "t0", 1, 1)


@pytest.mark.skipif(sys.platform != "win32", reason="win32 path policy")
def test_sandbox_guard_rejects_temp_qoder_dir_with_real_home(tmp_path):
    code = (
        "const m=require(process.argv[1]);"
        "try{m.resolveQoderDbPath(process.argv[2],JSON.parse(process.argv[3]));"
        "process.stdout.write('NO_THROW')}catch(e){process.stdout.write(e.code||e.message)}"
    )
    env = {"USERPROFILE": str(tmp_path / "home"), "HOME": str(tmp_path / "home")}
    res = subprocess.run(
        ["node", "-e", code, str(MODULE), str(tmp_path / "elsewhere" / ".qoder-cn"),
         json.dumps(env)],
        capture_output=True, text=True, encoding="utf-8",
        errors="replace", timeout=20)
    assert res.returncode == 0, res.stderr
    assert res.stdout == "sandbox_mismatch"


def test_python_zero_match_and_rollback(tmp_path):
    """零匹配时 changed=0（不报 alreadyArchived）；行数不符时回滚且不删。"""
    db = tmp_path / "main.sqlite"
    make_db(db)
    insert(db, [("x", "别的智能体", "user", "qoder-cn", None, "t0", 1, 1)])
    zero = run_module(tmp_path, db, FILES, sqlite="python", remove=True)
    assert zero.returncode == 0, zero.stderr + zero.stdout
    assert json.loads(zero.stdout)["changed"] == 0

    insert(db, [("1", NAME_A, "user", "qoder-cn", None, "t0", 1, 1)])
    con = sqlite3.connect(db)
    con.execute(
        "CREATE TRIGGER ignore_delete BEFORE DELETE ON agent_profiles"
        " BEGIN SELECT RAISE(IGNORE); END")
    con.commit()
    con.close()
    bad = run_module(tmp_path, db, FILES, sqlite="python", remove=True)
    assert bad.returncode != 0
    assert fetch(db, NAME_A) == (None, "t0", 1, 1)


def test_file_name_extraction_matches_deployed_names():
    code = (
        "const m=require(process.argv[1]);"
        "process.stdout.write(JSON.stringify(m.namesForFiles("
        "JSON.parse(process.argv[2]))));"
    )
    res = subprocess.run(
        ["node", "-e", code, str(MODULE), json.dumps(FILES)],
        capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=20,
    )
    assert res.returncode == 0, res.stderr
    assert json.loads(res.stdout) == [NAME_A, NAME_B]


@pytest.mark.skipif(sys.platform != "win32", reason="win32 path policy")
def test_db_path_does_not_escape_sandbox_home(tmp_path):
    code = (
        "const m=require(process.argv[1]);"
        "process.stdout.write(m.resolveQoderDbPath(process.argv[2],"
        "JSON.parse(process.argv[3])));"
    )
    real_profile = r"C:\Users\someone"
    sandbox = str(tmp_path)
    env = {
        "USERPROFILE": sandbox, "HOME": sandbox,
        "APPDATA": real_profile + r"\AppData\Roaming",
    }
    res = subprocess.run(
        ["node", "-e", code, str(MODULE), sandbox + r"\.qoder-cn",
         json.dumps(env)],
        capture_output=True, text=True, encoding="utf-8",
        errors="replace", timeout=20)
    assert res.returncode == 0, res.stderr
    resolved = Path(res.stdout)
    assert str(resolved).lower().startswith(sandbox.lower())
    assert "com.qodercn.app.stable" in resolved.parts
    assert real_profile.lower() not in str(resolved).lower()

    normal = dict(env)
    normal["APPDATA"] = sandbox + r"\AppData\Roaming"
    res2 = subprocess.run(
        ["node", "-e", code, str(MODULE), sandbox + r"\.qoder-cn",
         json.dumps(normal)],
        capture_output=True, text=True, encoding="utf-8",
        errors="replace", timeout=20)
    assert res2.returncode == 0, res2.stderr
    assert res2.stdout == sandbox + r"\AppData\Roaming\com.qodercn.app.stable\main.sqlite"


def _installer_env(tmp_path, db):
    home = tmp_path / "home"
    home.mkdir()
    qoder = home / ".qoder-cn"
    qoder.mkdir()
    env = dict(os.environ)
    env.update({
        "HOME": str(home), "USERPROFILE": str(home),
        "HOMEDRIVE": str(home.anchor), "HOMEPATH": str(home)[2:],
        "QODER_HOME": str(qoder), "ZES_QODER_DB": str(db),
    })
    return env, qoder


def test_installer_uninstall_deletes_agent_records(tmp_path):
    """卸载默认**删除**记录（方案 A）：重装后记录重新创建为 enabled。

    2026-12-01 起卸载不再归档——归档会让记录留在 Qoder「已归档」标签里。
    """
    db = tmp_path / "main.sqlite"
    make_db(db)
    env, qoder = _installer_env(tmp_path, db)

    inst = subprocess.run(
        ["node", str(INSTALLER)], capture_output=True, text=True, encoding="utf-8", errors="replace",
        timeout=300, env=env)
    assert inst.returncode == 0, inst.stdout + inst.stderr
    manifest = json.loads(
        (qoder / "expert-system" / "qoder-deployed.json").read_text("utf-8"))
    assert manifest["agentNames"].get(FILES[0]) == NAME_A

    insert(db, [
        ("row-a", NAME_A, "user", "qoder-cn", None, "t0", 1, 1),
        ("row-b", NAME_B, "user", "qoder-cn", "2026-01-01", "2026-01-01", 0, 9),
    ])

    uninst = subprocess.run(
        ["node", str(INSTALLER), "--uninstall"], capture_output=True,
        text=True, encoding="utf-8", errors="replace", timeout=300, env=env)
    assert uninst.returncode == 0, uninst.stdout + uninst.stderr
    # 两个文件都在 FILES 里 → A、B 两行都被删除（remove 不看 archived_at）
    assert fetch(db, NAME_A) is None
    assert fetch(db, NAME_B) is None
    backup_root = qoder / "expert-system" / "backups"
    assert list(backup_root.glob("qoder-db-*/main.sqlite"))
    state_file = qoder / "expert-system" / "qoder-agent-records.json"
    state = json.loads(state_file.read_text("utf-8"))
    assert set(state["rowIds"]) == {"row-a", "row-b"}

    # 重装：install 会重新插入 enabled=1 的记录
    again = subprocess.run(
        ["node", str(INSTALLER)], capture_output=True, text=True, encoding="utf-8", errors="replace",
        timeout=300, env=env)
    assert again.returncode == 0, again.stdout + again.stderr


def test_install_archives_stale_agent_record_via_deployed_name(tmp_path):
    db = tmp_path / "main.sqlite"
    make_db(db)
    env, qoder = _installer_env(tmp_path, db)
    agents_dir = qoder / "agents"
    agents_dir.mkdir()
    (agents_dir / "manager-old.md").write_text(
        '---\nname: "旧经理"\ndescription: "old"\ncolor: blue\n---\n\n'
        "<!-- zcode-expert-system:qoder-adapter -->\n\n# old\n", encoding="utf-8")
    manifest_dir = qoder / "expert-system"
    manifest_dir.mkdir()
    (manifest_dir / "qoder-deployed.json").write_text(json.dumps({
        "host": "qoder", "version": "0.0.0",
        "agents": ["manager-old.md"],
    }), encoding="utf-8")
    insert(db, [("1", "旧经理", "user", "qoder-cn", None, "t0", 1, 1)])

    res = subprocess.run(
        ["node", str(INSTALLER)], capture_output=True, text=True,
        encoding="utf-8", errors="replace", timeout=300, env=env)
    assert res.returncode == 0, res.stdout + res.stderr
    assert not (agents_dir / "manager-old.md").exists()
    assert fetch(db, "旧经理")[0] is not None
    assert fetch(db, "旧经理")[2] == 0


def test_uninstall_dry_run_does_not_touch_db_or_files(tmp_path):
    db = tmp_path / "main.sqlite"
    make_db(db)
    env, qoder = _installer_env(tmp_path, db)
    inst = subprocess.run(
        ["node", str(INSTALLER)], capture_output=True, text=True,
        encoding="utf-8", errors="replace", timeout=300, env=env)
    assert inst.returncode == 0, inst.stdout + inst.stderr
    insert(db, [("1", NAME_A, "user", "qoder-cn", None, "t0", 1, 1)])

    dry = subprocess.run(
        ["node", str(INSTALLER), "--uninstall", "--dry-run"],
        capture_output=True, text=True, encoding="utf-8",
        errors="replace", timeout=300, env=env)
    assert dry.returncode == 0, dry.stdout + dry.stderr
    assert fetch(db, NAME_A) == (None, "t0", 1, 1)
    assert (qoder / "expert-system" / "qoder-deployed.json").exists()
    assert (qoder / "skills" / "zcode-expert-system" / "SKILL.md").exists()


def test_install_preflight_lock_aborts_before_writes(tmp_path):
    db = tmp_path / "main.sqlite"
    make_db(db)
    env, qoder = _installer_env(tmp_path, db)
    con = sqlite3.connect(db, timeout=1)
    con.execute("BEGIN EXCLUSIVE")
    try:
        res = subprocess.run(
            ["node", str(INSTALLER)], capture_output=True, text=True,
            encoding="utf-8", errors="replace", timeout=120, env=env)
        assert res.returncode != 0
        assert not (qoder / "skills" / "zcode-expert-system").exists()
        assert not (qoder / "expert-system" / "qoder-deployed.json").exists()
    finally:
        con.rollback()
        con.close()


def test_uninstall_zero_match_aborts_unless_skipped(tmp_path):
    db = tmp_path / "main.sqlite"
    make_db(db)
    env, qoder = _installer_env(tmp_path, db)
    inst = subprocess.run(
        ["node", str(INSTALLER)], capture_output=True, text=True,
        encoding="utf-8", errors="replace", timeout=300, env=env)
    assert inst.returncode == 0, inst.stdout + inst.stderr
    insert(db, [("x", "别的智能体", "user", "qoder-cn", None, "t0", 1, 1)])

    blocked = subprocess.run(
        ["node", str(INSTALLER), "--uninstall"], capture_output=True,
        text=True, encoding="utf-8", errors="replace", timeout=120, env=env)
    assert blocked.returncode != 0
    assert "匹配到 0 行" in (blocked.stdout + blocked.stderr)
    assert (qoder / "skills" / "zcode-expert-system" / "SKILL.md").exists()
    assert fetch(db, "别的智能体") == (None, "t0", 1, 1)

    forced = subprocess.run(
        ["node", str(INSTALLER), "--uninstall", "--skip-agent-records"],
        capture_output=True, text=True, encoding="utf-8",
        errors="replace", timeout=300, env=env)
    assert forced.returncode == 0, forced.stdout + forced.stderr

    # 二次卸载：清单与子代理都已不存在，记录层不应因“零匹配”误伤
    again = subprocess.run(
        ["node", str(INSTALLER), "--uninstall"], capture_output=True,
        text=True, encoding="utf-8", errors="replace", timeout=120, env=env)
    assert again.returncode == 0, again.stdout + again.stderr


def test_uninstall_aborts_before_deletion_when_db_locked(tmp_path):
    db = tmp_path / "main.sqlite"
    make_db(db)
    env, qoder = _installer_env(tmp_path, db)
    inst = subprocess.run(
        ["node", str(INSTALLER)], capture_output=True, text=True, encoding="utf-8", errors="replace",
        timeout=300, env=env)
    assert inst.returncode == 0, inst.stdout + inst.stderr
    insert(db, [("1", NAME_A, "user", "qoder-cn", None, "t0", 1, 1)])

    con = sqlite3.connect(db, timeout=1)
    con.execute("BEGIN EXCLUSIVE")
    try:
        blocked = subprocess.run(
            ["node", str(INSTALLER), "--uninstall"], capture_output=True,
            text=True, encoding="utf-8", errors="replace", timeout=120, env=env)
        assert blocked.returncode != 0
        assert "智能体记录" in (blocked.stdout + blocked.stderr)
        assert (qoder / "expert-system" / "qoder-deployed.json").exists()
        assert (qoder / "skills" / "zcode-expert-system" / "SKILL.md").exists()
    finally:
        con.rollback()
        con.close()

    forced = subprocess.run(
        ["node", str(INSTALLER), "--uninstall", "--skip-agent-records"],
        capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=300, env=env)
    assert forced.returncode == 0, forced.stdout + forced.stderr
    assert not (qoder / "expert-system" / "qoder-deployed.json").exists()
