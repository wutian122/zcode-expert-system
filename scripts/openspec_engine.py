#!/usr/bin/env python3
"""OpenSpec 引擎 —— 内置 CLI（前三个子命令：new-change / status / instructions）。

仅使用 Python 3 标准库（json/os/re/sys/argparse/datetime/pathlib），无第三方依赖。
.openspec.yaml 手写/手读简单键值对，不依赖第三方 YAML 库。
LF 行尾，pathlib 跨平台路径。
"""

import argparse
import json
import os
import re
import shutil
import sys
from datetime import date, datetime
from pathlib import Path

# 四件产物及其在 change 目录下的相对路径（按 OpenSpec/S2 规格）
PRODUCTS = {
    "proposal": "proposal.md",
    "design": "design.md",
    "tasks": "tasks.md",
    "specs": "specs",
}

# I-05：归档前校验 tasks.md 实际勾选。口径与 workflow_check.count_checkboxes
# 一致——空框 [] 算未完成，仅 x/X 算完成（[ x ] 带空格同样算 x）。
# mark 限单字符或空（P1-10）：排除 Markdown 普通链接 `- [文档](url)` 里的
# 多字符 `[文档]`，避免被误当作未完成任务而阻断归档。
# 任务行正则：**必须与 workflow_check._TASK_LINE_PATTERN 逐字符一致**。
#
# 修前有三处与真相源不一致（2026-12-08 复核实测）：
#   ① 缺 `﻿?` → 带 BOM 的 tasks.md 首行 `- [ ]` 被静默丢弃，
#      `set-status --set tasksCompleted=true` 的护栏因此**少算一个未完成任务**
#      （实测 (1,0) vs 应为 (1,1)）——直接削弱归档门禁；
#   ② `\d` 是 Unicode 感知的，全角编号 `１. [x]` 被计入，而真相源不计（分母虚增）；
#   ③ 缺 `(?![([])` 负向断言 → `- [x](./doc.md)` 这类单字符 Markdown 链接
#      被当成任务行。
# 现在整条复制 workflow_check 的实现（含 `\s+\]` 分支），两侧口径由
# tests/test_openspec_engine.py::test_count_task_checkboxes_matches_workflow_check 钉住。
_TASK_LINE_PATTERN = re.compile(
    r"^﻿?\s*(?:[-*+]|[0-9]{1,9}[.)])\s*\[(?:\s*([^\]\s]?)\s*\](?![([])|\s+\])\s*(.*)")


def count_task_checkboxes(text):
    """统计 tasks.md 勾选：返回 (done, todo)。

    空框 [] 算 todo（未完成）；x/X（含 [ x ] 带空格）算 done。
    口径与 `workflow_check.count_checkboxes` **逐字符一致**（见上方正则注释），
    但此处只做二分判定，不单独拆 other（异形标记 [~] 等按未完成处理，更保守）。
    """
    done = todo = 0
    for line in (text or "").splitlines():
        m = _TASK_LINE_PATTERN.match(line)
        if not m:
            continue
        mark = (m.group(1) or "").strip().lower()
        if mark == "x":
            done += 1
        else:
            todo += 1
    return done, todo


# 变更名必须是单段 slug：与 workflow_check.py 的合法 change 名同形态。
# 拒绝 `.`/`..`/路径分隔符与绝对路径，防止 `new-change ../../../evil`
# 把目录创建到 openspec/changes 之外（P0-4）。
_CHANGE_NAME_RE = re.compile(r"^[a-z0-9][a-z0-9._-]*$")

# Windows 保留设备名：`con`/`prn`/`aux`/`nul`/`com1-9`/`lpt1-9`（大小写不敏感，
# 带扩展名同样保留：`con.txt` 也不能落盘）。落盘时 Windows 会拒绝或以设备
# 语义解释，导致 FileNotFoundError 等未捕获异常。
_WINDOWS_RESERVED_RE = re.compile(
    r"^(?:con|prn|aux|nul|com[1-9]|lpt[1-9])(?:\..*)?$", re.I)


def change_dir(root: Path, name: str) -> Path:
    # 库模式抛 ValueError（调用方自行处置）；6 个 CLI 入口捕获后转
    # 「error: ... + return 1」，进程退出码语义不变——勿在库函数里
    # sys.exit，那会以 SystemExit 炸宿主进程。
    if not isinstance(name, str) or not _CHANGE_NAME_RE.fullmatch(name):
        raise ValueError(
            "invalid change name %r: must match %s (single path segment, "
            "no '.'/'..' or path separators)"
            % (name, _CHANGE_NAME_RE.pattern))
    # 先按「规范化后的名字」判归档容器：`archive.` 在 Windows 上落盘为
    # `archive`，会污染保留容器，必须与 `archive` 同等拒绝。
    if name.rstrip(". ").lower() == "archive":
        raise ValueError("'archive' is a reserved container name, not a change")
    # Windows 会静默吃掉文件名尾部的点/空格：`a.` → `a`。这会让两个不同
    # 变更名指向同一目录，也会把 `archive.` 变成 `archive`。显式拒绝。
    if name != name.rstrip(". "):
        raise ValueError(
            "invalid change name %r: trailing dot/space is not allowed "
            "(Windows would truncate it)" % (name,))
    if _WINDOWS_RESERVED_RE.match(name):
        raise ValueError(
            "invalid change name %r: Windows reserved device name" % (name,))
    return root / "openspec" / "changes" / name


def _ensure_within_changes(root: Path, cdir: Path) -> Path:
    """解析后校验变更目录仍在 `<root>/openspec/changes` 之下（P0-4 双保险）。

    change_dir 的白名单已经只允许单段 slug；这里再按 resolve 后的真实
    路径复核一次，防符号链接等绕过。返回解析后的绝对路径。
    """
    changes_root = (root / "openspec" / "changes").resolve()
    resolved = cdir.resolve()
    if resolved == changes_root or changes_root not in resolved.parents:
        raise ValueError(
            "change path escapes %s: %s" % (changes_root, resolved))
    return resolved


def write_metadata(cdir: Path, name: str) -> None:
    """手写 .openspec.yaml，简单键值对，LF 行尾。"""
    lines = [
        "schema: spec-driven",
        f"name: {name}",
        f"created: {date.today().isoformat()}",
        "status: pending",
    ]
    (cdir / ".openspec.yaml").write_text("\n".join(lines) + "\n", encoding="utf-8")


def write_status(cdir: Path, status: dict) -> None:
    """手写 .status.json，简单 JSON，LF 行尾。"""
    (cdir / ".status.json").write_text(
        json.dumps(status, ensure_ascii=False, indent=2),
        encoding="utf-8",
    )


def cmd_new_change(args) -> int:
    root = Path(args.root).resolve()
    try:
        cdir = _ensure_within_changes(root, change_dir(root, args.name))
    except ValueError as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 1
    if cdir.exists():
        print(f"error: change already exists: {cdir}", file=sys.stderr)
        return 1
    cdir.mkdir(parents=True, exist_ok=True)
    (cdir / "specs").mkdir(exist_ok=True)
    write_metadata(cdir, args.name)
    write_status(cdir, {
        "tasksCompleted": False,
        "specsConsistent": False,
        "testsPassed": False,
        "reviewPassed": False,
        "noBlockers": True,
        "gitStatusOk": True,
        "docsUpdated": True,
        "parked": False,
    })
    print(f"change created: {cdir}")
    return 0


def product_state(cdir: Path, product: str) -> str:
    """状态只判文件是否存在（OpenSpec：status 只判文件存在，别被 done 误导）。"""
    rel = PRODUCTS[product]
    target = cdir / rel
    if product == "specs":
        # 空的 specs/ 子目录不算产物就绪；只有包含具体 spec 时才为 done
        return "done" if (target.is_dir() and any(target.iterdir())) else "pending"
    return "done" if target.is_file() else "pending"


def cmd_status(args) -> int:
    root = Path(args.root).resolve()
    try:
        cdir = change_dir(root, args.change)
    except ValueError as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 1
    if not cdir.exists():
        print(f"error: change not found: {cdir}", file=sys.stderr)
        return 1
    products = {name: product_state(cdir, name) for name in PRODUCTS}
    result = {
        "change": args.change,
        "status": "pending",
        "products": products,
        "applyRequires": [],
        "requires": [],
        "artifactPaths": {},
    }
    # 从 .openspec.yaml 读取 requires 元数据（如果存在）
    meta_path = cdir / ".openspec.yaml"
    meta = {}
    if meta_path.is_file():
        try:
            meta_text = meta_path.read_text(encoding="utf-8")
            meta = {}
            for line in meta_text.splitlines():
                line = line.strip()
                if ":" in line:
                    k, v = line.split(":", 1)
                    meta[k.strip()] = v.strip()
            requires_raw = meta.get("requires", "")
            if requires_raw:
                result["requires"] = [r.strip() for r in requires_raw.split(",") if r.strip()]
            apply_requires_raw = meta.get("applyRequires", "")
            if apply_requires_raw:
                result["applyRequires"] = [r.strip() for r in apply_requires_raw.split(",") if r.strip()]
        except OSError:
            pass
    # artifactPaths：从当前 change 的 artifacts 目录构造（如果存在）
    artifacts_dir = cdir / "artifacts"
    if artifacts_dir.is_dir():
        artifact_paths = {}
        for entry in sorted(artifacts_dir.iterdir()):
            if entry.is_file():
                artifact_paths[entry.name] = str(entry.resolve())
        result["artifactPaths"] = artifact_paths
    # M2 修复：补齐 S8 delta 唯一来源 artifactPaths.specs.existingOutputPaths。
    # 文档（config/workflow.json:336、commands/wf/archive.md:24、stage-S8）声明主控
    # 只认此嵌套字段，但旧实现只产扁平 artifacts 映射，导致 S8 同步机制静默失效。
    # 现从 change 的 specs/*/spec.md 收集 existingOutputPaths，与文档对齐。
    specs_dir = cdir / "specs"
    existing_output_paths = []
    if specs_dir.is_dir():
        for spec_file in sorted(specs_dir.glob("*/spec.md")):
            existing_output_paths.append(str(spec_file.resolve()))
    result["artifactPaths"].setdefault("specs", {})["existingOutputPaths"] = existing_output_paths
    # T-4.5（M7）：非工作流域 change 的 S2/S8 产物不强制（status 报 skipped）。
    # S0 域路由仍必做（status 不含 S0 产物，天然满足）。
    if str(meta.get("workflowApplicable", "")).strip().lower() == "false":
        result["workflowApplicable"] = False
        for name in PRODUCTS:
            result["products"][name] = "skipped: 非工作流域"
    print(json.dumps(result, ensure_ascii=False, indent=2))
    return 0


def _instructions_rules_snapshot(wf_path=None):
    """合并规则快照（P1，2026-12-08）。

    `references/stage-S8-sync-archive.md` 要求「第一次主 spec 写入前取一次
    `instructions specs` 的 rules 快照，失败即停」，但 `instructions` 从未返回
    `rules` 字段——文档承诺的字段不存在，调用方无处可取。

    这里从 `config/workflow.json` 读**已声明**的规则源（不新造规则）：
      · workflow 适用域 `applies_to`
      · 归档条件键（ARCHIVE_CONDITIONS 的 camelCase 名）
      · 必备段清单（templates/plan-sections.md 存在时的 `## ` 标题）
    读不出时返回 `{"available": False, "reason": ...}` —— 调用方据此决定是否
    「失败即停」，而不是拿到一个空对象误以为拿到了规则。
    """
    base = Path(__file__).resolve().parent.parent
    wf_path = Path(wf_path) if wf_path else base / "config" / "workflow.json"
    out = {"available": False}
    try:
        wf = json.loads(wf_path.read_text(encoding="utf-8"))
    except (OSError, ValueError) as exc:
        out["reason"] = "读不到 config/workflow.json：%s" % exc
        return out
    # P1 复核：合法 JSON 但顶层不是对象（list/str/number）时，下面的 .get 会
    # AttributeError 崩栈。这里显式判类型，并按「不可用」返回而不是硬撑。
    if not isinstance(wf, dict):
        out["reason"] = ("config/workflow.json 顶层不是对象（实际 %s）——"
                         "无法作为规则源" % type(wf).__name__)
        return out
    wd = wf.get("workflow_domains")
    if wd is not None and not isinstance(wd, dict):
        out["reason"] = ("workflow_domains 不是对象（实际 %s）" % type(wd).__name__)
        return out
    out["available"] = True
    applies = (wd or {}).get("applies_to")
    out["workflow_domains"] = [str(x) for x in applies] if isinstance(applies, list) else []
    out["archive_conditions"] = [c for c, _s, _l in ARCHIVE_CONDITIONS]
    # 计划必备段：从模板的实际 `## ` 标题提取（围栏外的才算）
    sections = []
    plan_tpl = base / "templates" / "plan-sections.md"
    try:
        text = plan_tpl.read_text(encoding="utf-8")
        in_fence = False
        for line in text.split("\n"):
            s = line.strip()
            if s.startswith("```") or s.startswith("~~~"):
                in_fence = not in_fence
                continue
            if not in_fence and s.startswith("## "):
                sections.append(s[3:].strip())
    except (OSError, UnicodeDecodeError):
        pass
    out["plan_sections"] = sections
    return out


def cmd_instructions(args) -> int:
    root = Path(args.root).resolve()
    try:
        cdir = change_dir(root, args.change)
    except ValueError as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 1
    if not cdir.exists():
        print(f"error: change not found: {cdir}", file=sys.stderr)
        return 1
    # apply 不是四件产物，而是实施模式入口（AGENTS.md：「instructions apply 取
    # contextFiles/动态指令与 progress」）。返回实施上下文来源，不校验产物存在。
    if args.id == "apply":
        tasks_path = cdir / "tasks.md"
        specs_dir = cdir / "specs"
        # P1：补齐文档承诺的 progress / sourcePath / rules。
        progress = {
            "done": 0, "todo": 0, "total": 0,
        }
        if tasks_path.is_file():
            try:
                text = tasks_path.read_text(encoding="utf-8")
                done, todo = count_task_checkboxes(text)
                progress = {"done": done, "todo": todo, "total": done + todo}
            except (OSError, UnicodeDecodeError):
                # P1 复核：GBK 编码的 tasks.md（中文 Windows 用户手改）会抛
                # UnicodeDecodeError（ValueError 子类，**不是** OSError）——
                # 只捕 OSError 会让 instructions/set-status 崩栈。
                pass
        result = {
            "template": "apply",
            "resolvedOutputPath": str(tasks_path),
            "required": False,
            "exists": tasks_path.is_file(),
            "contextFiles": [str(tasks_path)] if tasks_path.is_file() else [],
            "sourcePath": str(tasks_path),
            "progress": progress,
            "rules": _instructions_rules_snapshot(),
            "specsDir": str(specs_dir),
            "note": "实施模式：按 tasks.md 逐任务最小改动并立即勾选；无计划文档、"
                    "不建 progress.md、账本即 tasks.md 勾选",
        }
        print(json.dumps(result, ensure_ascii=False, indent=2))
        return 0
    if args.id not in PRODUCTS:
        print(f"error: unknown product id: {args.id}", file=sys.stderr)
        return 1
    rel = PRODUCTS[args.id]
    target = cdir / rel
    exists = target.is_dir() if args.id == "specs" else target.is_file()
    result = {
        "template": args.id,
        "resolvedOutputPath": str(target),
        "required": True,
        "exists": exists,
        "sourcePath": str(target),
        "rules": _instructions_rules_snapshot(),
    }
    print(json.dumps(result, ensure_ascii=False, indent=2))
    return 0


def _split_sections(text: str):
    """按 ## 标题切分 Markdown，返回 [(header 或 None, [lines], ...)]。
    仅做行级/段落级判断，不依赖第三方 Markdown 库。"""
    sections = []
    cur_header = None
    cur_lines = []
    for line in text.split("\n"):
        if line.startswith("## "):
            sections.append((cur_header, cur_lines))
            cur_header = line[2:].strip()
            cur_lines = []
        else:
            cur_lines.append(line)
    sections.append((cur_header, cur_lines))
    return sections


def _section_lines(sections, header):
    for h, lines in sections:
        if h == header:
            return list(lines)
    return []


def _has_purpose(sections) -> bool:
    lines = _section_lines(sections, "Purpose")
    return any(l.strip() for l in lines)


def cmd_validate_change(args) -> int:
    """validate --change <name>：检查四件产物是否完整，输出 JSON，rc=0 无论 valid 与否。"""
    root = Path(args.root).resolve()
    try:
        cdir = change_dir(root, args.change)
    except ValueError as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 1
    if not cdir.exists():
        print(f"error: change not found: {cdir}", file=sys.stderr)
        return 1
    missing = []
    for fname in ("proposal.md", "design.md", "tasks.md"):
        if not (cdir / fname).is_file():
            missing.append(fname)
    specs_dir = cdir / "specs"
    spec_found = False
    if specs_dir.is_dir():
        for entry in specs_dir.iterdir():
            if entry.is_dir() and (entry / "spec.md").is_file():
                spec_found = True
                break
    if not spec_found:
        missing.append("specs/spec.md")
    # T-4.5（M7）：非工作流域 change 不强制 S2/S8 产物（九阶段不适用）。
    meta_path = cdir / ".openspec.yaml"
    workflow_applicable = True
    if meta_path.is_file():
        try:
            for line in meta_path.read_text(encoding="utf-8").splitlines():
                line = line.strip()
                if line.lower().startswith("workflowapplicable:"):
                    workflow_applicable = \
                        line.split(":", 1)[1].strip().lower() != "false"
                    break
        except OSError:
            pass
    if not workflow_applicable:
        missing = []
    valid = len(missing) == 0
    print(json.dumps({"change": args.change, "valid": valid, "missing": missing,
                      "workflowApplicable": workflow_applicable},
                     ensure_ascii=False, indent=2))
    return 0


def _find_change_spec(cdir: Path):
    """在 change 目录下找 specs 产物：返回 (capability, spec_path)。找不到返回 (None, None)。"""
    specs_dir = cdir / "specs"
    if not specs_dir.is_dir():
        return None, None
    for entry in sorted(specs_dir.iterdir()):
        if entry.is_dir() and (entry / "spec.md").is_file():
            return entry.name, entry / "spec.md"
    return None, None


def _find_change_specs(cdir: Path):
    """在 change 目录下找所有 specs 产物：返回 [(capability, spec_path), ...]（P1-9）。"""
    specs_dir = cdir / "specs"
    if not specs_dir.is_dir():
        return []
    out = []
    for entry in sorted(specs_dir.iterdir()):
        if entry.is_dir() and (entry / "spec.md").is_file():
            out.append((entry.name, entry / "spec.md"))
    return out


def _unified_diff(before, after, filename):
    """`before`→`after` 的 unified diff 文本；无差异返回空字符串。

    仅用于 `--dry-run` 预演（P1，2026-12-08）：让调用方在不写盘的前提下看到
    将要发生什么。diff 文本按行比较，不做上下文折叠——spec 文件通常只有几百行。
    """
    if (before or "") == (after or ""):
        return ""
    import difflib
    return "".join(difflib.unified_diff(
        (before or "").splitlines(keepends=True),
        (after or "").splitlines(keepends=True),
        fromfile="a/" + filename, tofile="b/" + filename))


def _merge_section_idempotent(dst, lines):
    """把 delta 段落并入已有段落，**按 requirement 块去重**（P1 幂等，2026-12-08）。

    修前的破坏（实测）：ADDED/MODIFIED/RENAMED 一律 `dst.extend(lines)`，
    同一 delta 连续合并两次，`### Requirement: Foo` 就会出现两条、三次三条；
    而 `references/stage-S8-sync-archive.md` 与 `commands/wf/archive.md` 都明写
    「幂等」——文档承诺与实现相反。

    **块边界只认 `### `（恰好三级）**：`#### Scenario:` 是块内子标题，不是块边界。
    第一版实现用 `startswith("###")`，把 `#### Scenario` 也当标题——两个
    Requirement 下同名的「成功」场景会互相覆盖，**首轮合并就静默丢场景**。
    这是复核时实测发现的回归，已由 `_is_block_header` 修正。

    合并语义（三条，均为「不丢数据」优先）：
      · 新块 → 追加到段尾；
      · 同名块 → **逐行合并**：先保留主 spec 的全部行（含 delta 未提及的
        场景与细节），再把 delta 中主 spec 没有的行按序补上。这样既幂等
        （第二次没有新行可补），又满足 stage-S8「MODIFIED 保留 delta 未提及
        的既有场景」；
      · 无 `### ` 标题的段落 → 行级去重追加（兼容行级 delta）。

    **前导文字保留**：delta 段内第一个 `### ` 之前的说明行同样并入（第一版
    直接丢弃，属回归）——行级去重，不重复。
    """
    incoming = list(lines or [])
    if not any(_is_block_header(ln) for ln in incoming):
        # 行级 delta：逐行去重追加（顺序保持，首次出现的为准）
        _append_lines_dedup(dst, incoming)
        return

    lead, existing = _split_blocks(dst)
    new_lead, new_blocks = _split_blocks(incoming)

    # 前导文字：并入 lead（行级去重），不再丢弃
    _append_lines_dedup(lead, new_lead)

    by_title = {title: i for i, (title, _b) in enumerate(existing)}
    for title, block_lines in new_blocks:
        _strip_trailing_blanks(block_lines)
        if title in by_title:
            # 逐行合并：主 spec 的内容一行不丢，只补 delta 里的新行
            _append_lines_dedup(existing[by_title[title]][1], block_lines)
        else:
            by_title[title] = len(existing)
            existing.append((title, list(block_lines)))

    rebuilt = list(lead)
    for _title, block_lines in existing:
        rebuilt.extend(block_lines)
    dst[:] = rebuilt


def _remove_blocks(lines, removed):
    """按块删除：REMOVED 点名的行若处于某个 `### Requirement:` 块内，整块删除。

    三种命中形态（对抗验证实测补充）：
      1. REMOVED 直接点名块标题（`### Requirement: Foo`）→ 整块删；
      2. REMOVED 点名块内的某一行（`- desc`）→ **连同所属块一起删**
         （修前只删那一行，遗留 `#### Scenario` 与步骤行）；
      3. REMOVED 点名非块内的普通行 → 只删该行。
    """
    # 先定位：哪些块被 REMOVED 波及
    hit_blocks = set()
    cur_title = None
    for ln in lines:
        s = str(ln).strip()
        if _is_block_header(ln):
            cur_title = s
            if s in removed:
                hit_blocks.add(s)
        elif cur_title is not None and s and s in removed:
            # 块内某行被点名 → 整块删除
            hit_blocks.add(cur_title)

    out = []
    skip = False
    for ln in lines:
        s = str(ln).strip()
        if _is_block_header(ln):
            skip = s in hit_blocks
            if not skip:
                out.append(ln)
            continue
        if skip:
            continue
        if s and s in removed:
            continue
        out.append(ln)
    while out and not str(out[-1]).strip():
        out.pop()
    return out


def _is_block_header(line):
    """是否 requirement 块标题：`### ` 恰好三级（`#### ` 是块内子标题）。"""
    s = str(line).lstrip()
    return s.startswith("### ") or s.rstrip() == "###"


def _strip_trailing_blanks(lines):
    while lines and not str(lines[-1]).strip():
        lines.pop()


def _append_lines_dedup(dst, incoming):
    """按行去重追加：已出现的非空行不再重复；空行只在必要时补一个。"""
    seen = {str(ln).strip() for ln in dst if str(ln).strip()}
    for ln in incoming:
        s = str(ln).strip()
        if s and s in seen:
            continue
        # 连续空行折叠为一个（防「每轮多一行」的非幂等膨胀）
        if not s and dst and not str(dst[-1]).strip():
            continue
        dst.append(ln)
        if s:
            seen.add(s)


def _split_blocks(all_lines):
    """→ (前导行, [(块标题, [块内行])])。块边界只认 `### `。"""
    lead, blocks = [], []
    cur = None
    for ln in all_lines:
        if _is_block_header(ln):
            cur = (str(ln).strip(), [ln])
            blocks.append(cur)
        elif cur is None:
            lead.append(ln)
        else:
            cur[1].append(ln)
    return lead, blocks
    dst[:] = rebuilt


def _merge_delta_into_main(main_text: str, delta_text: str,
                           capability: str = None) -> str:
    """把 delta spec 合并进主 spec（行级/段落级规则）。

    规则：
    - 主 spec 的 ## Purpose 权威不动（不被 delta 覆盖）。
    - 新建主 spec 时：delta 有 ## Purpose 则原样复制；否则写明确 TBD 占位，
      保证紧接着的 validate-specs 不会因为“刚同步就缺 Purpose”而失败。
    - ## Requirements：保留主 spec 既有场景，追加 delta 未提及的新场景（去重）。
    - ## ADDED / ## MODIFIED / ## REMOVED / ## RENAMED：按段落原文合并记录。
    - 其他未知段落：新增则追加，已存在则并入。
    """
    main_secs = _split_sections(main_text or "")
    delta_secs = _split_sections(delta_text)

    main_by_header = {}
    main_order = []
    leading = []
    for h, lines in main_secs:
        if h is None:
            leading = list(lines)
            continue
        if h not in main_by_header:
            main_by_header[h] = []
            main_order.append(h)
        main_by_header[h].extend(lines)

    result = {h: list(lines) for h, lines in main_by_header.items()}
    result_order = list(main_order)
    main_has_purpose = _has_purpose(main_secs)
    delta_purpose = []
    for h, lines in delta_secs:
        if h == "Purpose":
            delta_purpose = list(lines)
            break

    def _ensure(header):
        if header not in result:
            result[header] = []
            result_order.append(header)
        return result[header]

    # 同一 delta 里 MODIFIED 段的块标题（2026-12-08）。
    #
    # 文档约定「ADDED 已存在 → 视为隐式 MODIFIED」，但修前 delta 里同时出现
    # `## ADDED Requirements / ### Requirement: S` 与
    # `## MODIFIED Requirements / ### Requirement: S` 时，两段各留一份同名块，
    # 主 spec 出现两条同名需求——归档复验与后续合并都会看到重复。
    # 现在：ADDED 遇到 MODIFIED 里出现过的同名块就跳过（交给 MODIFIED 处理）。
    _modified_titles = set()
    for _h, _lines in delta_secs:
        if _h and _h.startswith("MODIFIED"):
            _lead, _blocks = _split_blocks(_lines)
            _modified_titles.update(t for t, _b in _blocks)

    for h, lines in delta_secs:
        if h is None:
            continue
        if h == "Purpose":
            # 主 spec Purpose 权威不动；新主 spec 的 Purpose 在循环后补齐。
            continue
        if h == "Requirements":
            dst = _ensure("Requirements")
            for line in lines:
                s = line.strip()
                if s and s not in dst:
                    dst.append(s)
        elif h.startswith("ADDED"):
            # 同名块已在 MODIFIED 段声明 → 本次按「隐式 MODIFIED」处理，跳过
            _lead, _blocks = _split_blocks(lines)
            _kept = []
            for _t, _b in _blocks:
                if _t in _modified_titles:
                    continue
                _kept.extend(_b)
            _merge_section_idempotent(_ensure(h), _kept + _lead)
        elif h.startswith("MODIFIED"):
            _merge_section_idempotent(_ensure(h), lines)
        elif h.startswith("REMOVED"):
            # P2-1（老板批准 2026-11-18）：REMOVED 整块移除（stage-S8:29/125）。
            #
            # 修前两处缺陷（2026-12-08 对抗验证实测）：
            #   ① 只取 `result.get("Requirements")`——而本引擎把需求写进
            #      `## ADDED Requirements` / `## MODIFIED Requirements` 段，
            #      REMOVED 对自身产物**永远不生效**；
            #   ② 按行精确匹配删除——块形态（`### Requirement: Foo` 带
            #      `- desc` 与 `#### Scenario: S`）只删得掉标题与描述行，
            #      遗留孤儿 Scenario 与步骤行，破坏规格结构。
            # 现在：遍历所有段，**按块**删除；REMOVED 段本身不写入主 spec
            # （归档复验要求「REMOVED 消失」）。
            removed = {ln.strip() for ln in lines if ln.strip()}
            if removed:
                for header in list(result_order):
                    result[header] = _remove_blocks(result[header], removed)

        elif h.startswith("RENAMED"):
            _merge_section_idempotent(_ensure(h), lines)
        else:
            _merge_section_idempotent(_ensure(h), lines)

    if not main_has_purpose:
        if any(line.strip() for line in delta_purpose):
            result["Purpose"] = delta_purpose
        else:
            label = capability or "<capability>"
            result["Purpose"] = [
                "",
                "TBD: 请补充 %s 能力的目标与边界。" % label,
            ]
        if "Purpose" in result_order:
            result_order.remove("Purpose")
        result_order.insert(0, "Purpose")

    out = []
    if leading:
        out.extend(leading)
    for h in result_order:
        # 跳过被清空的段（2026-12-08）：ADDED 里的同名块交给 MODIFIED 之后，
        # ADDED 段可能一行不剩——留一个空段头是无意义的残留（`## ADDED
        # Requirements` 后面直接跟下一个段头）。
        if not any(str(ln).strip() for ln in result[h]):
            continue
        out.append(f"## {h}")
        out.extend(result[h])
    return "\n".join(out).rstrip("\n") + "\n"


def cmd_sync_specs_change(args) -> int:
    """sync-specs --change <name>：所有 capability 的 delta 合并进主 spec，输出 JSON，rc=0。

    P1-9：多 capability change 全部同步（原实现只同步第一个）。
    P0-2 安全契约：--dry-run 只计算不写入；正常执行时对主 spec 做
    .bak-<ts> 备份后再覆盖，保证合并出错可回滚。
    """
    root = Path(args.root).resolve()
    try:
        cdir = change_dir(root, args.change)
    except ValueError as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 1
    if not cdir.exists():
        print(f"error: change not found: {cdir}", file=sys.stderr)
        return 1
    specs = _find_change_specs(cdir)
    if not specs:
        print(f"error: specs product not found in change: {cdir}", file=sys.stderr)
        return 1
    results = []
    for capability, delta_path in specs:
        main_dir = root / "openspec" / "specs" / capability
        # P1-9 复审：dry-run 不建目录（只读预演无副作用）；非 dry-run 才 mkdir。
        if not args.dry_run:
            main_dir.mkdir(parents=True, exist_ok=True)
        main_path = main_dir / "spec.md"
        main_text = main_path.read_text(encoding="utf-8") if main_path.is_file() else ""
        delta_text = delta_path.read_text(encoding="utf-8")
        main_has_purpose = _has_purpose(_split_sections(main_text))
        delta_has_purpose = _has_purpose(_split_sections(delta_text))
        purpose_mode = ("main" if main_has_purpose
                        else ("delta" if delta_has_purpose else "placeholder"))
        merged = _merge_delta_into_main(main_text, delta_text, capability)
        if args.dry_run:
            # 2026-12-08：补上文档承诺的「将要写入的差异」。
            #
            # 修前 dry-run 只给 target 路径，调用方无法据此预判合并结果——
            # docstring 与 `set-status` 的 `--dry-run` 都写着「只打印差异」。
            # 现在给 `changed`（是否真有变化）+ `diff`（unified diff 文本）：
            # 幂等时 diff 为空字符串，调用方可据此判断「这次 sync 什么也不会改」。
            diff_text = _unified_diff(main_text, merged, main_path.name)
            results.append({
                "change": args.change,
                "capability": capability,
                "dry_run": True,
                "target": str(main_path),
                "changed": bool(diff_text),
                "diff": diff_text,
                "purpose": purpose_mode,
                "purpose_placeholder": purpose_mode == "placeholder",
            })
            continue
        backup_path = None
        merged_bytes = merged.encode("utf-8")
        # 2026-12-08：**合并没有改变主 spec 就不备份**。
        #
        # 修前每次 sync 都无条件新建一份 .bak-<ts>，从不清理——重复执行 N 次
        # 就在工作区堆 N 个备份（只被 .gitignore 挡住，不进版本库，但仍在）。
        # 幂等的含义正是「重复执行不产生新东西」：内容没变，就没有可回滚的
        # 状态变化，不该留下备份。
        if main_path.is_file() and main_path.read_bytes() != merged_bytes:
            # 只保留最近一份备份：先清掉同一主 spec 的历史 .bak-*，再写新的。
            # 备份是「上一次合并前」的回滚点，保留多份只会无限增长。
            for old_bak in main_path.parent.glob(main_path.name + ".bak-*"):
                try:
                    old_bak.unlink()
                except OSError:
                    pass
            ts = datetime.now().strftime("%Y%m%d-%H%M%S%f")
            backup_path = main_path.with_name(f"{main_path.name}.bak-{ts}")
            # 逐字节复制（2026-12-08 对抗验证）：修前是
            # `backup_path.write_text(main_text)` —— 重新序列化会在 Windows 上
            # 把 LF 全转成 CRLF，备份与原文**不逐字节等价**，「可回滚」承诺
            # 因此失效。copy2 保留原始字节与 mtime。
            shutil.copy2(str(main_path), str(backup_path))
        # 写回也走二进制：merged 内部用 \n 拼接，text 模式在 Windows 会转 CRLF，
        # 与仓库 .gitattributes 的 eol=lf 冲突（每次 sync 都产生虚假 diff）。
        main_path.write_bytes(merged_bytes)
        results.append({
            "change": args.change,
            "capability": capability,
            "merged": True,
            "target": str(main_path),
            "backup": str(backup_path) if backup_path else None,
            "purpose": purpose_mode,
            "purpose_placeholder": purpose_mode == "placeholder",
            **({"purpose_hint": "主 spec 已写入 TBD Purpose，请补充后再归档"}
               if purpose_mode == "placeholder" else {}),
        })
    print(json.dumps({
        "change": args.change,
        "count": len(results),
        "capabilities": results,
    }, ensure_ascii=False, indent=2))
    return 0


def _status_flag(status: dict, *keys) -> bool:
    for k in keys:
        if k in status and status[k]:
            return True
    return False


# 七个归档条件（P0-B）：camelCase ←→ snake_case 两种写法都认（历史账本混用），
# 与 archive-change 的 required 表同源，禁止第二份清单。
ARCHIVE_CONDITIONS = (
    ("tasksCompleted", "tasks_completed", "所有必须完成的任务已完成"),
    ("specsConsistent", "specs_consistent", "规格与实现一致"),
    ("testsPassed", "tests_passed", "测试验证通过"),
    ("reviewPassed", "review_passed", "代码审查通过"),
    ("noBlockers", "no_blockers", "无未解决阻断问题"),
    ("gitStatusOk", "git_status_ok", "Git 状态符合要求"),
    ("docsUpdated", "docs_updated", "必要文档已更新"),
)


def _load_status(cdir: Path):
    """读 .status.json；缺失/损坏返回 (None, 错误消息)。"""
    status_path = cdir / ".status.json"
    if not status_path.is_file():
        return None, f".status.json not found: {cdir}"
    try:
        data = json.loads(status_path.read_text(encoding="utf-8"))
    except (json.JSONDecodeError, OSError) as exc:
        return None, f".status.json invalid: {exc}"
    if not isinstance(data, dict):
        return None, f".status.json must be an object: {cdir}"
    return data, None


def cmd_set_status(args) -> int:
    """set-status <name>：归档条件的唯一写入通道（P0-B）。

    修前的破坏：`new-change` 把四个条件写死为 false，而引擎**没有任何**
    命令能把它们置 true，文档也没教手工改 `.status.json`——按文档流程走，
    `archive-change` 永久拒绝归档（死锁）。用户只能手改元数据，等于绕过工具。

    本命令的契约（不放松归档校验，只补上写入侧）：
      1. 只写 `.status.json`，不碰 tasks.md / specs —— 那些是别的门禁的产物；
      2. `--set k=v` 可重复；键必须是七个条件之一（或 `parked`）；
         值只认 true/false（也接受 1/0/yes/no），其余报错；
      3. `--clear` 把指定键恢复为「未声明」（从文件里删除该键），
         用于「我确实不知道」而不是假装 false；
      4. **一致性护栏**：`tasksCompleted=true` 时若 tasks.md 仍有未勾选任务，
         直接拒绝写入（不许把声明写成与事实相反）；
      5. `--dry-run` 只打印将要写入的差异，不落盘。
    """
    root = Path(args.root).resolve()
    try:
        cdir = _ensure_within_changes(root, change_dir(root, args.name))
    except ValueError as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 1
    if not cdir.exists():
        print(f"error: change not found: {cdir}", file=sys.stderr)
        return 1

    status, err = _load_status(cdir)
    if status is None:
        print(f"error: {err}", file=sys.stderr)
        return 1

    known = {camel for camel, _snake, _label in ARCHIVE_CONDITIONS}
    truthy = ("true", "1", "yes", "y", "on")
    falsy = ("false", "0", "no", "n", "off")

    updates = {}
    clears = set()

    def _canonical(key):
        """把 snake_case/大小写变体收敛到 camelCase；未知键返回 None。"""
        for camel, snake, _label in ARCHIVE_CONDITIONS:
            if key in (camel, snake, camel.lower(), snake.lower()):
                return camel
        if key in ("parked", "PARKED"):
            return "parked"
        return None

    for raw in args.set or []:
        if "=" not in raw:
            print(f"error: --set 需要 k=v 形式，收到 {raw!r}", file=sys.stderr)
            return 2
        k, v = raw.split("=", 1)
        key = _canonical(k.strip())
        if key is None:
            print("error: 未知条件 %r；可选：%s（或 parked）"
                  % (k.strip(), "|".join(sorted(known))), file=sys.stderr)
            return 2
        val = v.strip().lower()
        if val in truthy:
            updates[key] = True
        elif val in falsy:
            updates[key] = False
        else:
            print("error: %s 的值必须是 true/false（也接受 1/0/yes/no），收到 %r"
                  % (key, v), file=sys.stderr)
            return 2

    for raw in args.clear or []:
        key = _canonical(str(raw).strip())
        if key is None:
            print("error: 未知条件 %r（--clear）" % raw, file=sys.stderr)
            return 2
        clears.add(key)

    if not updates and not clears:
        print("error: 没有要修改的条件（用 --set k=v 或 --clear k）", file=sys.stderr)
        return 2

    # 护栏：声明 tasksCompleted=true 必须与 tasks.md 事实一致。
    if updates.get("tasksCompleted") is True:
        tasks_path = cdir / "tasks.md"
        if tasks_path.is_file():
            try:
                tasks_text = tasks_path.read_text(encoding="utf-8")
            except (OSError, UnicodeDecodeError) as exc:
                print(f"error: tasks.md read failed: {exc}", file=sys.stderr)
                return 1
            done, todo = count_task_checkboxes(tasks_text)
            if todo > 0:
                print("error: tasksCompleted=true 与事实不符：tasks.md 仍有 %d 项"
                      "未勾选（已完成 %d）——先完成任务再声明归档条件"
                      % (todo, done), file=sys.stderr)
                return 1

    new_status = dict(status)
    for key, val in updates.items():
        new_status[key] = val
    for key in clears:
        new_status.pop(key, None)

    if args.dry_run:
        print(json.dumps({
            "change": args.name,
            "dry_run": True,
            "before": status,
            "after": new_status,
        }, ensure_ascii=False, indent=2))
        return 0

    write_status(cdir, new_status)
    print(json.dumps({
        "change": args.name,
        "updated": sorted(updates),
        "cleared": sorted(clears),
        "status": new_status,
    }, ensure_ascii=False, indent=2))
    return 0


def cmd_archive_change(args) -> int:
    """archive-change <name>：七条件逐条检查后归档到 archive/YYYY-MM-DD-<change>。

    P0-3 安全契约：--dry-run 只校验不移动；正常归档前对变更目录做
    .bak-<ts> 备份，移动成功后清理备份（成功才清，失败保留供回滚）。
    """
    root = Path(args.root).resolve()
    try:
        cdir = _ensure_within_changes(root, change_dir(root, args.name))
    except ValueError as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 1
    if not cdir.exists():
        print(f"error: change not found: {cdir}", file=sys.stderr)
        return 1
    status, err = _load_status(cdir)
    if status is None:
        print(f"error: {err}", file=sys.stderr)
        return 1

    # W8：存在 PARKED 任务，默认禁止归档
    if _status_flag(status, "parked", "PARKED"):
        print(f"error: PARKED tasks present, archive prohibited (W8): {cdir}", file=sys.stderr)
        return 1

    failed = [label for camel, snake, label in ARCHIVE_CONDITIONS
              if not _status_flag(status, camel, snake)]
    if failed:
        print(f"error: archive conditions not met: {', '.join(failed)}", file=sys.stderr)
        print("      提示：用 `openspec_engine.py set-status %s --set <条件>=true` "
              "逐项声明（引擎不提供其它写入通道）" % args.name, file=sys.stderr)
        return 1

    # I-05：七标志全 true 只是手工维护的元数据，必须与 tasks.md 实际勾选
    # 状态核对。tasks.md 存在时，有未勾选任务则拒绝归档；不存在时
    # 无账本可查，沿用 status 标志（保持既有口径）。
    tasks_path = cdir / "tasks.md"
    if tasks_path.is_file():
        try:
            tasks_text = tasks_path.read_text(encoding="utf-8")
        except (OSError, UnicodeDecodeError) as exc:
            # P1 复核：GBK tasks.md 抛 UnicodeDecodeError（非 OSError），必须一并捕
            print(f"error: tasks.md read failed: {exc}", file=sys.stderr)
            return 1
        done, todo = count_task_checkboxes(tasks_text)
        if todo > 0:
            print(
                f"error: archive blocked: tasks.md has {todo} unchecked "
                f"task(s) ({done} done)",
                file=sys.stderr)
            return 1

    # 变更目录只允许标准产物（含引擎元数据与 artifacts）；插件运行时残留
    # （如 .mimosa）混入时拒绝归档——备份在归档成功后即删，无清理兜底
    allowed = {"proposal.md", "design.md", "tasks.md", "specs",
               ".openspec.yaml", ".status.json", "artifacts"}
    extras = sorted(e.name for e in cdir.iterdir() if e.name not in allowed)
    if extras:
        print(f"error: non-standard entries in change dir, archive blocked: "
              f"{', '.join(extras)}: {cdir}", file=sys.stderr)
        return 1

    archive_root = root / "openspec" / "changes" / "archive"
    target = archive_root / f"{date.today().isoformat()}-{args.name}"
    if target.exists():
        print(f"error: archive target already exists: {target}", file=sys.stderr)
        return 1

    if args.dry_run:
        print(json.dumps({
            "change": args.name,
            "dry_run": True,
            "target": str(target),
        }, ensure_ascii=False, indent=2))
        return 0

    # P1-11：dry-run 只读预演不建目录；正常归档才创建 archive 根目录。
    archive_root.mkdir(parents=True, exist_ok=True)

    # 备份变更目录（.bak-<ts>），作为移动操作的回滚点
    ts = datetime.now().strftime("%Y%m%d-%H%M%S%f")
    backup_dir = cdir.with_name(f"{cdir.name}.bak-{ts}")
    shutil.copytree(str(cdir), str(backup_dir))

    # 归档前把元数据 status 更新为 archived（备份在前，替换失误可从 .bak 回滚）
    meta_path = cdir / ".openspec.yaml"
    if meta_path.is_file():
        text = meta_path.read_text(encoding="utf-8")
        updated = re.sub(r"^status:.*$", "status: archived",
                         text, count=1, flags=re.MULTILINE)
        if updated != text:
            meta_path.write_text(updated, encoding="utf-8")

    try:
        shutil.move(str(cdir), str(target))
    except OSError as exc:
        # 移动失败：保留备份，便于回滚（不静默失败）
        print(f"error: archive move failed: {exc}", file=sys.stderr)
        return 1

    # 移动成功：清理备份（成功才清）。清理失败**不**改归档结论——归档已生效，
    # 误报失败会让调用方重试并撞 "target already exists"（P3-4 相邻缺口）。
    warnings = []
    try:
        shutil.rmtree(str(backup_dir))
    except OSError as exc:
        warnings.append("backup cleanup failed: %s" % exc)

    out = {
        "change": args.name,
        "archived": True,
        "target": str(target),
    }
    if warnings:
        out["warnings"] = warnings
    print(json.dumps(out, ensure_ascii=False, indent=2))
    return 0


def cmd_validate_specs(args) -> int:
    """validate-specs：验证 openspec/specs/ 下所有 spec.md（Purpose 非空、退役不留空 Requirements）。"""
    root = Path(args.root).resolve()
    specs_root = root / "openspec" / "specs"
    issues = []
    if specs_root.is_dir():
        for cap_dir in sorted(specs_root.iterdir()):
            if not cap_dir.is_dir():
                continue
            spec_path = cap_dir / "spec.md"
            if not spec_path.is_file():
                continue
            capability = cap_dir.name
            text = spec_path.read_text(encoding="utf-8")
            sections = _split_sections(text)
            if not _has_purpose(sections):
                issues.append(f"{capability}: 缺少非空的 ## Purpose")
            # 能力退役：文中出现 退役/retired 时，## Requirements 不得为空
            is_retired = ("退役" in text) or ("retired" in text.lower())
            if is_retired:
                req_lines = _section_lines(sections, "Requirements")
                if not any(l.strip() for l in req_lines):
                    issues.append(f"{capability}: 已退役但 ## Requirements 为空")
    valid = len(issues) == 0
    print(json.dumps({"valid": valid, "issues": issues}, ensure_ascii=False, indent=2))
    return 0


def cmd_list_changes(args) -> int:
    """list --root <根>：列出所有 change 目录及其状态，输出 JSON，rc=0。
    
    输出：
    {
        "changes": [
            {"name": "add-user-auth", "path": "...", "status": "pending", "products": {...}},
            ...
        ],
        "root": "<根目录绝对路径>"
    }
    """
    # --root 缺省（None）时 fallback 到 cwd，与父 --root 语义一致。
    # 旧实现直接 Path(None).resolve() 崩溃（list 必崩）。
    root = Path(getattr(args, "root", os.getcwd()) or os.getcwd()).resolve()
    changes_dir = root / "openspec" / "changes"
    changes = []
    if changes_dir.is_dir():
        for entry in sorted(changes_dir.iterdir()):
            if not entry.is_dir():
                continue
            # P1-2：archive/ 是归档容器而非 pending 变更，跳过（对齐官方 openspec 口径）
            if entry.name == 'archive':
                continue
            cdir = entry
            # 读取元数据，兼容无 .openspec.yaml 的旧 change
            meta_path = cdir / ".openspec.yaml"
            name = entry.name
            status = "pending"
            if meta_path.is_file():
                try:
                    for line in meta_path.read_text(encoding="utf-8").splitlines():
                        line = line.strip()
                        if line.startswith("status:"):
                            status = line.split(":", 1)[1].strip()
                            break
                except OSError:
                    pass
            # products 状态
            products = {name_: product_state(cdir, name_) for name_ in PRODUCTS}
            # 2026-12-08：补 totalTasks / completedTasks（文档与 commands/wf/archive.md
            # 都要求这两个字段，修前 list 从不返回）。计数复用 count_task_checkboxes，
            # 与归档门禁同一口径（同一正则、同一 BOM/全角/链接处理）。
            done = todo = 0
            tasks_path = cdir / "tasks.md"
            if tasks_path.is_file():
                try:
                    done, todo = count_task_checkboxes(
                        tasks_path.read_text(encoding="utf-8"))
                except (OSError, UnicodeDecodeError):
                    # 读不出按 0/0（与「无 tasks.md」同形），由调用方按需再查
                    done = todo = 0
            changes.append({
                "name": name,
                "path": str(cdir),
                "status": status,
                "products": products,
                "completedTasks": done,
                "totalTasks": done + todo,
            })
    print(json.dumps({
        "changes": changes,
        "root": str(root),
        "openspec": changes_dir.is_dir(),
    }, ensure_ascii=False, indent=2))
    return 0


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="openspec_engine.py")
    parser.add_argument("--root", default=os.getcwd(), help="仓库根目录（默认 cwd）")
    sub = parser.add_subparsers(dest="command", required=True)

    p_new = sub.add_parser("new-change", help="创建 change 目录 + 元数据文件")
    p_new.add_argument("name", help="change 名（kebab-case）")
    p_new.set_defaults(func=cmd_new_change)

    p_status = sub.add_parser("status", help="读取变更状态")
    p_status.add_argument("--change", required=True, help="change 名")
    # 2026-12-08：--json 是兼容开关（输出本就是 JSON）。修前 argparse 直接拒，
    # 而 vendor/skills/zes-openspec-* 与部分文档按 `status --json` 调用。
    p_status.add_argument("--json", action="store_true",
                          help="兼容开关：输出本就是 JSON，此参数不改变行为")
    p_status.set_defaults(func=cmd_status)

    p_setstatus = sub.add_parser(
        "set-status",
        help="写入归档条件（唯一写入通道；tasksCompleted 与 tasks.md 交叉校验）")
    p_setstatus.add_argument("name", help="change 名")
    p_setstatus.add_argument("--set", action="append", metavar="KEY=VALUE",
                             help="置条件（可重复），如 tasksCompleted=true")
    p_setstatus.add_argument("--clear", action="append", metavar="KEY",
                             help="删除该键（恢复「未声明」，可重复）")
    p_setstatus.add_argument("--dry-run", action="store_true",
                             help="只打印前后差异，不落盘")
    p_setstatus.set_defaults(func=cmd_set_status)

    p_instr = sub.add_parser("instructions", help="读取产物模板 + resolvedOutputPath")
    p_instr.add_argument("id", help="产物 id（proposal/design/tasks/specs/apply）")
    p_instr.add_argument("--change", required=True, help="change 名")
    # P1（2026-12-08）：`--json` 是**兼容开关**——本命令输出本来就是 JSON，
    # 加上它不应报错。修前 argparse 直接拒（rc=2），而
    # references/workflow-tree.md:48 按 `instructions apply --change X --json` 调用，
    # 文档给的命令跑不通。
    p_instr.add_argument("--json", action="store_true",
                         help="兼容开关：输出本就是 JSON，此参数不改变行为")
    p_instr.set_defaults(func=cmd_instructions)

    p_validate = sub.add_parser("validate", help="验证 change 四件产物完整")
    p_validate.add_argument("--change", required=True, help="change 名")
    p_validate.set_defaults(func=cmd_validate_change)

    p_sync = sub.add_parser("sync-specs", help="delta 合并进主 spec")
    p_sync.add_argument("--change", required=True, help="change 名")
    p_sync.add_argument("--dry-run", action="store_true",
                        help="只计算合并结果，不写主 spec、不产生备份")
    p_sync.set_defaults(func=cmd_sync_specs_change)

    p_archive = sub.add_parser("archive-change", help="归档 change")
    p_archive.add_argument("name", help="change 名")
    p_archive.add_argument("--dry-run", action="store_true",
                           help="只校验七条件、目录标准性与目标路径，不移动、不备份")
    p_archive.set_defaults(func=cmd_archive_change)

    p_validatespecs = sub.add_parser("validate-specs", help="验证主 spec")
    p_validatespecs.set_defaults(func=cmd_validate_specs)

    p_list = sub.add_parser("list", help="列出所有 change 及其状态")
    # P3-6：default=argparse.SUPPRESS，子命令未传 --root 时不覆盖顶层已设值
    # （旧 default=None 会把顶层 --root 静默覆盖为 None，回落 cwd）。
    # 显式传 `list --root X` 时仍生效；两者都不传时由 cmd_list_changes 用 getattr 兜底 cwd。
    p_list.add_argument("--root", default=argparse.SUPPRESS,
                        help="仓库根目录（优先于顶层 --root；缺省用顶层 --root 或 cwd）")
    p_list.add_argument("--json", action="store_true",
                        help="兼容开关：输出本就是 JSON，此参数不改变行为")
    p_list.set_defaults(func=cmd_list_changes)

    return parser


def main(argv=None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    return args.func(args)


def _force_utf8_stdout():
    """让 stdout/stderr 用 UTF-8 输出，避免非 UTF-8 控制台抛 UnicodeEncodeError。

    中文 Windows 默认代码页 CP936 可编码 GB2312 汉字，但无法编码 emoji
    （⚙️ U+2699）与 ⇒(U+21D2) 等符号。本脚本 :569 等处 print(json.dumps
    (..., ensure_ascii=False)) 会把含 emoji 的路径/内容原样透出，CP936
    终端下抛 UnicodeEncodeError，rc=1、stdout 全空。

    与 zcode_expert_system.py / zcode_dev_workflow.py / skill_entry.py
    / scripts/workflow_check.py 的同名函数保持一致（R10 补齐最后一个入口）。
    """
    for stream_name in ("stdout", "stderr"):
        stream = getattr(sys, stream_name, None)
        reconfigure = getattr(stream, "reconfigure", None)
        if reconfigure is None:
            continue
        try:
            reconfigure(encoding="utf-8", errors="replace")
        except (AttributeError, ValueError, OSError):
            pass


if __name__ == "__main__":
    _force_utf8_stdout()
    sys.exit(main())
