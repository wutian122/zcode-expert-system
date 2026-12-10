#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Workflow 脚本生成器：把 ZES 九阶段的派发计划渲染成 Claude Code Workflow 脚本。

为什么需要生成器（而不是主控手写脚本）
======================================
`hooks/guard-dispatch.mjs` 的 `decideWorkflow()` 对 Workflow 脚本做**静态**
校验：每个 `agent(...)` 必须带**字面量** `agentType`（变量插值/拼接一律拒绝）。
九阶段又是按任务动态选专家的——两者矛盾。生成器在渲染期把专家 id 焙进
脚本，得到一个既有动态选择、又满足字面量约束的结果。

同时它是「专家名 ↔ 中文显示名」的唯一映射点：
  - agentType 用 `config/experts.json` 的 ASCII `id`（Claude Code 子代理名）；
  - label 用中文 `name`（进度树可见「专家：后端架构师」）。

子命令与九阶段的对应
====================
  s1-design        S1 设计会诊（多专家并行出方案，只返回文本、不落盘）
  s5-implement     S5 实施（逐任务串行 implementer→reviewer，W1 禁实施并行）
  s6-review        S6 验证审查（多位异域专家并行只读）
  bug-investigate  Bug Phase1/2 根因调查（多视角并行只读取证）

用法示例
========
  python scripts/workflow_emit.py s1-design \
      --task "实现用户登录接口" --scale medium \
      --expert expert-engineering-backend-architect \
      --expert expert-engineering-code-reviewer

  python scripts/workflow_emit.py s5-implement \
      --task "实现用户登录接口" \
      --implementer expert-engineering-backend-architect \
      --reviewer expert-engineering-code-reviewer \
      --plan docs/superpowers/plans/2026-12-09-login.md --out /tmp/s5.js

  python scripts/workflow_emit.py s6-review \
      --task "..." --expert expert-engineering-code-reviewer \
      --change add-login --plan docs/superpowers/plans/2026-12-09-login.md

退出码：0 成功；1 校验失败（专家未注册/未部署/渲染自检失败）；2 参数错误。
"""

import argparse
import io
import json
import os
import re
import sys
from pathlib import Path

BASE_DIR = Path(__file__).resolve().parent.parent
TEMPLATE_DIR = BASE_DIR / "templates" / "workflows"
ROLE_DIR = BASE_DIR / "references" / "roles"
REFERENCE_DIR = BASE_DIR / "references"
VENDOR_DIR = BASE_DIR / "vendor" / "skills"
CONFIG_DIR = BASE_DIR / "config"
REGISTRY_REL = Path(".claude") / "agents" / ".zes-registry.json"

# 阶段契约（操作说明）按阶段 id 映射到 references/ 下的文件
STAGE_CONTRACT_FILES = {
    "S2": "stage-S2-spec.md",
    "S8": "stage-S8-sync-archive.md",
}

# 默认审视角度（专家数多于/少于视角数时循环取用）
DEFAULT_ANGLES = {
    "s1-design": [
        "架构与可扩展性",
        "风险、边界与失败模式",
        "可运维性与交付成本",
    ],
    "s6-review": [
        "spec 符合性",
        "代码质量与可维护性",
        "安全与边界条件",
    ],
    "bug-investigate": [
        "报错与堆栈阅读",
        "复现与最小化",
        "最近变更考古（git diff / 新依赖 / 配置变更）",
        "调用链回溯（沿调用链找到坏值源头）",
    ],
    "bug-solutions": [
        "最小修复（改动最小、风险最低）",
        "根治修复（消除根因，含防御性加固）",
        "权衡方案（范围 / 风险 / 工作量折中）",
    ],
}

PLACEHOLDER_RE = re.compile(r"__[A-Z][A-Z0-9_]*__")
AGENT_CALL_RE = re.compile(r"\bagent\s*\(")
LITERAL_AGENT_TYPE_RE = re.compile(r"agentType\s*:\s*(['\"])([^'\"]+)\1")


class UsageError(ValueError):
    """调用方参数错误（rc=2），区别于内容/校验失败（rc=1）。"""


def _force_utf8_stdout():
    """中文 Windows 终端 CP936 下必须切 UTF-8，否则 emoji/中文抛
    UnicodeEncodeError 导致 rc=1、stdout 全空（与 zcode_expert_system 等
    5 个既有 CLI 入口同一契约）。"""
    for stream_name in ("stdout", "stderr"):
        stream = getattr(sys, stream_name, None)
        reconfigure = getattr(stream, "reconfigure", None)
        if reconfigure is None:
            continue
        try:
            reconfigure(encoding="utf-8", errors="replace")
        except (AttributeError, ValueError, OSError):
            pass


def load_json(path):
    with io.open(path, "r", encoding="utf-8") as f:
        return json.load(f)


def load_experts():
    data = load_json(CONFIG_DIR / "experts.json")
    experts = data if isinstance(data, list) else data.get("experts", [])
    return [e for e in experts if isinstance(e, dict) and e.get("id")]


def expert_index():
    return {e["id"]: e for e in load_experts()}


def load_role(name):
    path = ROLE_DIR / f"{name}.md"
    if not path.exists():
        raise FileNotFoundError("角色契约不存在：%s" % path)
    return path.read_text(encoding="utf-8")


def load_stage_contract(stage_id):
    """读 references/stage-*.md（阶段操作说明），内嵌进专家 prompt。"""
    fname = STAGE_CONTRACT_FILES.get(stage_id)
    if not fname:
        raise FileNotFoundError("未登记的阶段契约：%s" % stage_id)
    path = REFERENCE_DIR / fname
    if not path.exists():
        raise FileNotFoundError("阶段契约不存在：%s" % path)
    return path.read_text(encoding="utf-8")


def load_vendor_skill(name):
    """读 vendor/skills/<name>/SKILL.md（收编的技能即方法契约的单一源）。"""
    path = VENDOR_DIR / name / "SKILL.md"
    if not path.exists():
        raise FileNotFoundError("技能不存在：%s" % path)
    return path.read_text(encoding="utf-8")


def load_bug_evidence_tokens():
    """9 个 Bug 证据位直接取自 workflow_check.py 的常量（禁止手写第二份）。"""
    try:
        scripts_dir = str(BASE_DIR / "scripts")
        if scripts_dir not in sys.path:
            sys.path.insert(0, scripts_dir)
        from workflow_check import BUG_EVIDENCE_TOKENS
        return list(BUG_EVIDENCE_TOKENS)
    except ImportError as exc:
        raise FileNotFoundError(
            "无法从 workflow_check.py 读取 BUG_EVIDENCE_TOKENS：%s" % exc)


def load_template(stage):
    path = TEMPLATE_DIR / f"{stage}.js.tmpl"
    if not path.exists():
        raise FileNotFoundError("模板不存在：%s" % path)
    return path.read_text(encoding="utf-8")


def load_registry(root):
    """读项目级部署注册表；不存在返回 None（警告而非阻断：允许先渲染后部署）。"""
    path = Path(root) / REGISTRY_REL
    if not path.exists():
        return None
    try:
        data = load_json(path)
    except (OSError, ValueError):
        return None
    ids = set()
    for a in data.get("agents", []) or []:
        if isinstance(a, dict) and a.get("id"):
            ids.add(a["id"])
    return ids


def expert_label(expert):
    return "专家：%s" % (expert.get("name") or expert["id"])


def sql_quote(text):
    """JSON 字符串字面量（JS 可直接作为字符串使用）。"""
    return json.dumps(text, ensure_ascii=False)


def build_thunks(experts, angles, phase_title, schema_name, count=None):
    """生成 parallel 的 thunk 列表。

    count 缺省 = 专家数（s1/s6：一专家一席）；
    bug-investigate 传视角数，专家按 i % len(experts) 循环——同一专家可以
    多实例承担不同视角（独立上下文），视角覆盖不因专家少而缩水。
    """
    total = len(experts) if count is None else count
    lines = []
    for i in range(total):
        e = experts[i % len(experts)]
        angle = angles[i % len(angles)]
        lines.append(
            "  () => agent(buildPrompt(%s), { agentType: %s, label: %s, "
            "phase: %s, schema: %s })," % (
                sql_quote(angle),
                sql_quote(e["id"]),
                sql_quote(expert_label(e)),
                sql_quote(phase_title),
                schema_name,
            )
        )
    return "\n".join(lines)


def parse_plan_tasks(plan_path):
    """从计划文档解析 `### Task N: 标题`（S3 的格式契约）。"""
    text = Path(plan_path).read_text(encoding="utf-8")
    tasks = []
    for m in re.finditer(r"^###\s+Task\s+(\d+)\s*[:：]\s*(.+?)\s*$", text, re.MULTILINE):
        tasks.append({"n": int(m.group(1)), "title": m.group(2).strip()})
    return tasks


def render_template(stage, mapping):
    raw = load_template(stage)
    rendered = raw
    for key, value in mapping.items():
        rendered = rendered.replace(key, value)
    return rendered


def self_check(rendered, allowed_ids):
    """守卫同款静态约束的自检：字面量 agentType + 白名单 + 无占位符残留。"""
    problems = []
    leftover = PLACEHOLDER_RE.findall(rendered)
    if leftover:
        problems.append("占位符未替换：%s" % ", ".join(sorted(set(leftover))))
    segments = AGENT_CALL_RE.split(rendered)[1:]
    if not segments:
        problems.append("脚本中没有任何 agent(...) 调用")
    for i, seg in enumerate(segments, 1):
        m = LITERAL_AGENT_TYPE_RE.search(seg)
        if not m:
            problems.append("第 %d 个 agent(...) 缺字面量 agentType" % i)
            continue
        if m.group(2) not in allowed_ids:
            problems.append("第 %d 个 agent(...) 的 agentType 不在允许集合：%s"
                            % (i, m.group(2)))
    return problems


def cmd_s1(args, experts_by_id, registry_ids):
    experts = [experts_by_id[e] for e in args.expert]
    angles = args.angle or DEFAULT_ANGLES["s1-design"]
    mapping = {
        "__TASK_JSON__": sql_quote(args.task),
        "__SCALE_JSON__": sql_quote(args.scale),
        "__ROLE_PREFIX_JSON__": sql_quote(load_role("analyst")),
        "__EXPERT_THUNKS__": build_thunks(experts, angles, "S1 设计", "DESIGN_SCHEMA"),
        "__EXPERT_COUNT__": str(len(experts)),
    }
    return "s1-design", mapping, [e["id"] for e in experts]


def cmd_s6(args, experts_by_id, registry_ids):
    experts = [experts_by_id[e] for e in args.expert]
    angles = args.angle or DEFAULT_ANGLES["s6-review"]
    mapping = {
        "__TASK_JSON__": sql_quote(args.task),
        "__ROLE_PREFIX_JSON__": sql_quote(load_role("reviewer")),
        "__CHANGE_JSON__": sql_quote(args.change or ""),
        "__PLAN_JSON__": sql_quote(args.plan or ""),
        "__EXPERT_THUNKS__": build_thunks(experts, angles, "S6 审查", "REVIEW_SCHEMA"),
        "__EXPERT_COUNT__": str(len(experts)),
    }
    return "s6-review", mapping, [e["id"] for e in experts]


def cmd_s2(args, experts_by_id, registry_ids):
    """S2 规格规划：领域专家写四件产物；可选只读规格审查。"""
    if not args.change:
        raise UsageError("s2-spec 必须提供 --change（kebab-case 变更名）")
    if not args.author:
        raise UsageError("s2-spec 必须提供 --author（规格作者专家 id）")
    author = experts_by_id[args.author]
    mapping = {
        "__TASK_JSON__": sql_quote(args.task),
        "__CHANGE_JSON__": sql_quote(args.change),
        "__ROOT_JSON__": sql_quote(args.root),
        "__TOOL_ROOT_JSON__": sql_quote(BASE_DIR.as_posix()),
        "__STAGE_CONTRACT_JSON__": sql_quote(load_stage_contract("S2")),
        "__AUTHOR_ID__": author["id"],
        "__AUTHOR_LABEL_JSON__": sql_quote(expert_label(author)),
    }
    allowed = [author["id"]]

    if args.reviewer:
        rev = experts_by_id[args.reviewer]
        if rev["id"] == author["id"]:
            raise UsageError("author 与 reviewer 不得是同一专家（规格审查独立性）")
        mapping["__REVIEW_BLOCK__"] = (
            "phase('S2 规格审查')\n"
            "const REVIEW_PREFIX = " + sql_quote(load_role("reviewer")) + "\n"
            "const SPEC_REVIEW_SCHEMA = {\n"
            "  type: 'object',\n"
            "  properties: {\n"
            "    spec_pass: { type: 'boolean', description: '七项规格审查是否全部通过' },\n"
            "    seven_checks: {\n"
            "      type: 'array',\n"
            "      items: {\n"
            "        type: 'object',\n"
            "        properties: {\n"
            "          check: { type: 'string' },\n"
            "          pass: { type: 'boolean' },\n"
            "          note: { type: 'string' },\n"
            "        },\n"
            "        required: ['check', 'pass'],\n"
            "      },\n"
            "    },\n"
            "    findings: { type: 'array', items: { type: 'string' } },\n"
            "    summary: { type: 'string' },\n"
            "  },\n"
            "  required: ['spec_pass', 'seven_checks', 'findings', 'summary'],\n"
            "}\n"
            "const review = await agent(\n"
            "  `${REVIEW_PREFIX}\\n---\\n` +\n"
            "  `你是本 change 的规格审查者，只读。change：${CHANGE}，项目根：${ROOT}。\\n` +\n"
            "  `逐条核对七项规格审查（需求完整性/歧义/设计覆盖/数据接口明确/任务覆盖/验收条件/相互矛盾），` +\n"
            "  `并对照 python ${TOOL_ROOT}/scripts/openspec_engine.py status 与 validate 的实际输出；不得修改任何文件。\\n` +\n"
            "  `流程契约优先于专家人格。`,\n"
            "  {\n"
            "    agentType: '" + rev["id"] + "',\n"
            "    label: " + sql_quote(expert_label(rev)) + ",\n"
            "    phase: 'S2 规格审查',\n"
            "    schema: SPEC_REVIEW_SCHEMA,\n"
            "  }\n"
            ")"
        )
        mapping["__RETURN_BLOCK__"] = "{ author, review }"
        allowed.append(rev["id"])
    else:
        mapping["__REVIEW_BLOCK__"] = "const review = null"
        mapping["__RETURN_BLOCK__"] = (
            "{ author, review: null, "
            "note: '未配置规格审查者：主控须按七项规格审查清单人工核对' }")
    return "s2-spec", mapping, allowed


def cmd_s8(args, experts_by_id, registry_ids):
    """S8 归档前只读审校：机械同步与归档留给主控。"""
    if not args.change:
        raise UsageError("s8-archive 必须提供 --change（OpenSpec 变更名）")
    if len(args.expert) != 1:
        raise UsageError("s8-archive 需要且仅需要一位 --expert（归档审校者）")
    expert = experts_by_id[args.expert[0]]
    mapping = {
        "__TASK_JSON__": sql_quote(args.task),
        "__CHANGE_JSON__": sql_quote(args.change),
        "__PLAN_JSON__": sql_quote(args.plan or ""),
        "__ROOT_JSON__": sql_quote(args.root),
        "__TOOL_ROOT_JSON__": sql_quote(BASE_DIR.as_posix()),
        "__STAGE_CONTRACT_JSON__": sql_quote(load_stage_contract("S8")),
        "__REVIEW_ROLE_JSON__": sql_quote(load_role("reviewer")),
        "__EXPERT_ID__": expert["id"],
        "__EXPERT_LABEL_JSON__": sql_quote(expert_label(expert)),
    }
    return "s8-archive", mapping, [expert["id"]]


def cmd_bug(args, experts_by_id, registry_ids):
    experts = [experts_by_id[e] for e in args.expert]
    angles = args.angle or DEFAULT_ANGLES["bug-investigate"]
    mapping = {
        "__TASK_JSON__": sql_quote(args.task),
        "__ROLE_PREFIX_JSON__": sql_quote(load_role("investigator")),
        "__INVESTIGATOR_THUNKS__": build_thunks(
            experts, angles, "Bug 根因调查", "FINDING_SCHEMA",
            count=max(len(experts), len(angles))),
    }
    return "bug-investigate", mapping, [e["id"] for e in experts]


def cmd_bug_solutions(args, experts_by_id, registry_ids):
    """Bug Phase 3 方案会诊：≥2 套方案（minimum_gates），双确认在 Workflow 外。"""
    if len(args.expert) < 2:
        raise UsageError(
            "bug-solutions 至少需要两位 --expert（minimum_gates：≥2 套方案 + 分级 + 副作用自查）")
    experts = [experts_by_id[e] for e in args.expert]
    angles = args.angle or DEFAULT_ANGLES["bug-solutions"]
    findings = ""
    if args.findings:
        p = Path(args.findings)
        findings = (p.read_text(encoding="utf-8")
                    if p.exists() and p.is_file() else args.findings)
    mapping = {
        "__TASK_JSON__": sql_quote(args.task),
        "__ROOT_JSON__": sql_quote(args.root),
        "__FINDINGS_JSON__": sql_quote(findings),
        "__ROLE_PREFIX_JSON__": sql_quote(load_role("analyst")),
        "__DEBUG_SKILL_JSON__": sql_quote(load_vendor_skill("zes-systematic-debugging")),
        "__EXPERT_THUNKS__": build_thunks(experts, angles, "Bug 方案会诊", "SOLUTION_SCHEMA"),
        "__EXPERT_COUNT__": str(len(experts)),
    }
    return "bug-solutions", mapping, [e["id"] for e in experts]


def cmd_bug_evidence(args, experts_by_id, registry_ids):
    """Bug 证据核对：机械判定复用 workflow_check（bug 模式），agent 只解释缺口。"""
    if len(args.expert) != 1:
        raise UsageError("bug-evidence 需要且仅需要一位 --expert（证据核对者）")
    if not args.plan:
        raise UsageError("bug-evidence 必须提供 --plan（计划文档路径）")
    if not Path(args.plan).exists():
        raise UsageError("计划文件不存在：%s" % args.plan)
    expert = experts_by_id[args.expert[0]]
    tokens = load_bug_evidence_tokens()
    mapping = {
        "__TASK_JSON__": sql_quote(args.task),
        "__PLAN_JSON__": sql_quote(args.plan),
        "__ROOT_JSON__": sql_quote(args.root),
        "__TOOL_ROOT_JSON__": sql_quote(BASE_DIR.as_posix()),
        "__REVIEW_ROLE_JSON__": sql_quote(load_role("reviewer")),
        "__EVIDENCE_TOKENS_JSON__": json.dumps(tokens, ensure_ascii=False),
        "__EXPERT_ID__": expert["id"],
        "__EXPERT_LABEL_JSON__": sql_quote(expert_label(expert)),
    }
    return "bug-evidence", mapping, [expert["id"]]


def cmd_s5(args, experts_by_id, registry_ids):
    if not args.plan:
        raise UsageError("s5-implement 必须提供 --plan（S3 产出的实施计划路径）")
    if not Path(args.plan).exists():
        raise UsageError("计划文件不存在：%s" % args.plan)
    tasks = parse_plan_tasks(args.plan)
    if not tasks:
        raise ValueError("计划中没有 `### Task N:` 条目（S5 的格式契约）：%s" % args.plan)

    plan_stem = Path(args.plan).stem
    brief_dir = args.brief_dir or str(Path(".superpowers") / "sdd" / plan_stem)
    for t in tasks:
        t["brief"] = str(Path(brief_dir) / ("task-%d-brief.md" % t["n"]))
        t["report"] = str(Path(brief_dir) / ("task-%d-report.md" % t["n"]))

    impl = experts_by_id[args.implementer]
    rev = experts_by_id[args.reviewer]
    if impl["id"] == rev["id"]:
        raise UsageError("implementer 与 reviewer 不得是同一专家（审查独立性 I1）")

    mapping = {
        "__TASK_JSON__": sql_quote(args.task),
        "__IMPL_ROLE_JSON__": sql_quote(load_role("implementer")),
        "__REV_ROLE_JSON__": sql_quote(load_role("reviewer")),
        "__TASKS_JSON__": json.dumps(tasks, ensure_ascii=False, indent=2),
        "__IMPL_ID__": impl["id"],
        "__IMPL_LABEL_JSON__": sql_quote(expert_label(impl)),
        "__REV_ID__": rev["id"],
        "__REV_LABEL_JSON__": sql_quote(expert_label(rev)),
    }
    return "s5-implement", mapping, [impl["id"], rev["id"]]


COMMANDS = {
    "s1-design": cmd_s1,
    "s2-spec": cmd_s2,
    "s5-implement": cmd_s5,
    "s6-review": cmd_s6,
    "s8-archive": cmd_s8,
    "bug-investigate": cmd_bug,
    "bug-solutions": cmd_bug_solutions,
    "bug-evidence": cmd_bug_evidence,
}


def build_parser():
    ap = argparse.ArgumentParser(
        description="把 ZES 九阶段派发计划渲染成 Claude Code Workflow 脚本（专家 id 字面量化）")
    ap.add_argument("stage", choices=sorted(COMMANDS), help="阶段段名")
    ap.add_argument("--task", required=True, help="任务原文")
    ap.add_argument("--expert", action="append", default=[],
                    help="专家 id（可重复；s1/s6/bug 用）")
    ap.add_argument("--implementer", help="S5 实施者专家 id")
    ap.add_argument("--reviewer", help="S5 审查者 / S2 规格审查者专家 id（不得与实施者/作者相同）")
    ap.add_argument("--author", help="S2 规格作者专家 id")
    ap.add_argument("--scale", default="medium",
                    help="规模（readonly|light|medium|large|bug），默认 medium")
    ap.add_argument("--plan", help="实施计划文档路径（s5 必填；s6 可选）")
    ap.add_argument("--change", help="OpenSpec change 名（s6 可选）")
    ap.add_argument("--brief-dir", dest="brief_dir",
                    help="S5 brief/report 目录（默认 .superpowers/sdd/<plan stem>）")
    ap.add_argument("--angle", action="append", default=[],
                    help="审视角度（可重复；缺省按阶段默认角度循环）")
    ap.add_argument("--findings",
                    help="Bug 根因调查结论（文本，或指向结论文件的路径；bug-solutions 用）")
    ap.add_argument("--root", default=os.getcwd(),
                    help="项目根（读 .claude/agents/.zes-registry.json）；默认 cwd")
    ap.add_argument("--out", help="输出文件路径；缺省输出到 stdout")
    return ap


def main(argv=None):
    _force_utf8_stdout()
    ap = build_parser()
    args = ap.parse_args(argv)

    experts_by_id = expert_index()
    if args.stage == "s5-implement":
        needed = [x for x in (args.implementer, args.reviewer) if x]
        if len(needed) < 2:
            print("参数错误：s5-implement 需要 --implementer 与 --reviewer", file=sys.stderr)
            return 2
    elif args.stage == "s2-spec":
        if not args.author:
            print("参数错误：s2-spec 需要 --author（--reviewer 可选）", file=sys.stderr)
            return 2
        needed = [args.author] + ([args.reviewer] if args.reviewer else [])
    elif args.stage == "s8-archive":
        if len(args.expert) != 1:
            print("参数错误：s8-archive 需要且仅需要一位 --expert（归档审校者）",
                  file=sys.stderr)
            return 2
        needed = args.expert
    elif args.stage == "bug-solutions":
        if len(args.expert) < 2:
            print("参数错误：bug-solutions 至少需要两位 --expert（≥2 套方案）",
                  file=sys.stderr)
            return 2
        needed = args.expert
    elif args.stage == "bug-evidence":
        if len(args.expert) != 1 or not args.plan:
            print("参数错误：bug-evidence 需要一位 --expert 与 --plan", file=sys.stderr)
            return 2
        needed = args.expert
    else:
        if not args.expert:
            print("参数错误：%s 至少需要一个 --expert" % args.stage, file=sys.stderr)
            return 2
        needed = args.expert

    missing = [e for e in needed if e not in experts_by_id]
    if missing:
        print("专家 id 不在 config/experts.json：%s" % ", ".join(missing), file=sys.stderr)
        return 1

    registry_ids = load_registry(args.root)
    if registry_ids is not None:
        undeployed = [e for e in needed if e not in registry_ids]
        if undeployed:
            print("专家尚未部署到 %s：%s" % (REGISTRY_REL.as_posix(), ", ".join(undeployed)),
                  file=sys.stderr)
            print("请先运行：node scripts/claude-agents.js install --domains ... "
                  "--experts %s" % ",".join(undeployed), file=sys.stderr)
            return 1
    else:
        print("[warn] 未找到部署注册表 %s；跳过「已部署」校验（请确认已运行 claude-agents.js）"
              % REGISTRY_REL.as_posix(), file=sys.stderr)

    try:
        stage, mapping, allowed_ids = COMMANDS[args.stage](args, experts_by_id, registry_ids)
        rendered = render_template(stage, mapping)
    except UsageError as exc:
        print(str(exc), file=sys.stderr)
        return 2
    except (ValueError, FileNotFoundError) as exc:
        print(str(exc), file=sys.stderr)
        return 1

    problems = self_check(rendered, set(allowed_ids))
    if problems:
        print("渲染自检失败（守卫会拒绝该脚本）：", file=sys.stderr)
        for p in problems:
            print("  - %s" % p, file=sys.stderr)
        return 1

    if args.out:
        Path(args.out).write_text(rendered, encoding="utf-8")
        print("已渲染：%s（%d 位专家，%d 行）"
              % (args.out, len(allowed_ids), rendered.count("\n") + 1), file=sys.stderr)
    else:
        sys.stdout.write(rendered)
    return 0


if __name__ == "__main__":
    sys.exit(main())
