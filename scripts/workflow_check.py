#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""
工作流阶段完整性核对（机械可验）

设计原则：**纯 Markdown 检查表一定会被跳过，必须机械可验。**
本脚本只做机器能判定的部分——文件存在性、计数对齐、占位符扫描、
账本身份、状态-勾选一致性、delta 来源、派发证据（账本 `## Dispatches`
与计划 `## Review` 的 implementer/reviewer 是否真的存在且不是同一个人）。
语义质量（评审是否到位、根因是否真到位）不由脚本判定，交角色契约与主控。

唯一声明源：config/workflow.json（阶段/门禁/产物/证据级）。
本脚本不内嵌任何阶段常量，避免文档与实现漂移。

用法：
    python scripts/workflow_check.py --change <change> [--plan <plan.md>] [--scale medium]
    python scripts/workflow_check.py --change <change> --json

退出码：
    0  全部通过
    1  有 FAIL 项
    2  参数/环境错误
"""

import argparse
import io
import json
import os
import re
import subprocess
import sys
from datetime import datetime
from pathlib import Path

BASE_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
WORKFLOW_PATH = os.path.join(BASE_DIR, "config", "workflow.json")
CATEGORIES_PATH = os.path.join(BASE_DIR, "config", "categories.json")

OK = "OK"
WARN = "WARN"
FAIL = "FAIL"
SKIP = "SKIP"


def _force_utf8_stdout():
    """让 stdout/stderr 用 UTF-8 输出，避免非 UTF-8 控制台抛 UnicodeEncodeError。

    背景（缺陷 #3 同族，P8 批次二补齐）：中文 Windows 默认代码页 CP936 编不了
    emoji 与 ✅/❌，而本工具的输出会携带账本/计划/路径的内容片段
    （`项目根：%s` 打印、S4.LEDGER_ID 的首行摘要、--json 的
    `ensure_ascii=False`），在 CP936 终端会 UnicodeEncodeError →
    未捕获 traceback、rc=1——门禁工具自己先炸。四个 CLI 入口中本文件
    是最后一个补齐的（另三个见各自同名函数）。

    只挂 main()（CLI 入口），不挂 run()：库调用方不应被改变 stdio 行为。
    不改 ensure_ascii（会把中文与 emoji 全转成 \\uXXXX，破坏可读性与下游断言）；
    errors="replace" 仅作重配失败时的兜底，不得当主手段（emoji 变 ? 是数据损坏）。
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


# ---------------------------------------------------------------------------
# 理由码字典（固定，供测试断言；替代中文字面匹配）
#
# 设计意图：SKIP 只剩一个合法含义——「按声明这项本来就不该查」。
# 其余一切「没查成」都是 FAIL。这条规则由 Report.enforce_reasons() 机械执行，
# 所以未来新增的检查项自动继承，不需要靠 review 抓。
#
# 理由码前缀决定状态是否合法：
#   inapplicable: → SKIP 唯一合法前缀（这项不该查）
#   soft:         → WARN 唯一合法前缀（此刻不必成立，将来才成立）
#   unverifiable: / malformed: / missing: → 必须配 FAIL（查不了 / 格式错 / 应存在而缺）
# ---------------------------------------------------------------------------

REASON_INAPPLICABLE = "inapplicable"
REASON_SOFT = "soft"
REASON_UNVERIFIABLE = "unverifiable"
REASON_MALFORMED = "malformed"
REASON_MISSING = "missing"

VALID_SKIP_PREFIXES = (REASON_INAPPLICABLE + ":",)
VALID_WARN_PREFIXES = (REASON_SOFT + ":",)


# ---------------------------------------------------------------------------
# 基础工具
# ---------------------------------------------------------------------------

def load_workflow():
    with io.open(WORKFLOW_PATH, "r", encoding="utf-8") as f:
        return json.load(f)


_CATEGORY_KEYS_CACHE = {}


def _category_entries():
    """`config/categories.json` 的顶层对象；读不出返回 None。

    返回 None 是「查不了」，与「合法但为空」（空 dict）区分——调用方对两者
    都按 fail-closed 处理，但审计理由码不同（unverifiable vs malformed）。
    结果进程内缓存：run() 每次核对都会用到，重复读盘无意义。
    """
    if "entries" in _CATEGORY_KEYS_CACHE:
        return _CATEGORY_KEYS_CACHE["entries"]
    entries = None
    try:
        with io.open(CATEGORIES_PATH, "r", encoding="utf-8") as f:
            data = json.load(f)
        if isinstance(data, dict):
            entries = data
    except (OSError, ValueError):
        entries = None
    _CATEGORY_KEYS_CACHE["entries"] = entries
    return entries


def _resolve_category_key(value):
    """把账本里的领域值解析成 category key；无法解析返回 None。

    接受三种写法（真实账本三种都出现过）：
      1. 精确 slug：`backend-architecture`
      2. 中文显示名：`后端与架构`（categories.json 的 name 字段）
      3. 带注释的 slug：`backend-architecture（语义覆写）`——取单元格内的 slug

    垃圾值（`no-such-domain-xyz`）解析不出 → 返回 None，调用方按
    malformed:unknown_domain 判 FAIL 且**不豁免**。
    """
    if not value:
        return None
    entries = _category_entries()
    if entries is None:
        return None
    text = str(value).strip()
    if text in entries:
        return text
    for key, entry in entries.items():
        if isinstance(entry, dict) and str(entry.get("name") or "").strip() == text:
            return key
    tokens = re.findall(r"[a-z][a-z0-9-]*", text)
    for tok in sorted(tokens, key=len, reverse=True):
        if tok in entries:
            return tok
    return None


def _category_keys():
    """合法 category key 集合；读不出返回 None（供 main() 的参数校验用）。"""
    entries = _category_entries()
    return None if entries is None else set(entries.keys())


class Report(object):
    def __init__(self):
        self.items = []

    def add(self, gate, check, status, detail="", id=None, reason=None):
        self.items.append({
            "gate": gate, "check": check, "status": status,
            "detail": detail, "id": id, "reason": reason})

    def count(self, status):
        return sum(1 for i in self.items if i["status"] == status)

    def has_fail(self):
        return self.count(FAIL) > 0

    def enforce_reasons(self):
        """INV-R2：状态与理由码必须匹配，否则机械改判 FAIL。

        两件事在这里自动完成，不依赖各检查器自觉：

        1. SKIP 而理由码不以 `inapplicable:` 开头 → 改判 FAIL。
           这是把「拿 SKIP 当放过」在架构上堵死：一处新的 `return SKIP`
           即使忘了写理由，也不会变成假绿。
        2. WARN 而理由码不以 `soft:` 开头 → 改判 FAIL。
           WARN 只允许表达「此刻不必成立」，不允许表达「查不了」。
        """
        for item in self.items:
            reason = item["reason"] or ""
            if item["status"] == SKIP and not reason.startswith(VALID_SKIP_PREFIXES):
                item["status"] = FAIL
                item["reason"] = "inapplicable:invalid"
                item["detail"] = ("[inapplicable:invalid] SKIP 缺少合法理由码"
                                  "（应写明「为何不该查」）；原 detail: " + (item["detail"] or ""))
            elif item["status"] == WARN and not reason.startswith(VALID_WARN_PREFIXES):
                item["status"] = FAIL
                item["reason"] = "malformed:soft_reason"
                item["detail"] = ("[malformed:soft_reason] WARN 只用于「此刻不必成立」，"
                                  "查不了/格式错必须判 FAIL；原 detail: "
                                  + (item["detail"] or ""))

    def render(self):
        lines = []
        cur = None
        for i in self.items:
            if i["gate"] != cur:
                cur = i["gate"]
                lines.append("")
                lines.append("【%s】" % cur)
            mark = {OK: "[ OK ]", WARN: "[WARN]", FAIL: "[FAIL]", SKIP: "[SKIP]"}[i["status"]]
            line = "  %s %s" % (mark, i["check"])
            if i["detail"]:
                line += " —— %s" % i["detail"]
            lines.append(line)
        lines.append("")
        lines.append("汇总：OK %d / WARN %d / FAIL %d / SKIP %d" % (
            self.count(OK), self.count(WARN), self.count(FAIL), self.count(SKIP)))
        return "\n".join(lines)


def read(path):
    """读取文本文件。

    **用 `utf-8-sig` 而非 `utf-8`**（P6 复核审查 A-1 的核心修复）：
    BOM（U+FEFF）在 `utf-8` 下会作为普通字符保留在字符串开头，而
    Python 的 `\\s` 不匹配 U+FEFF、JavaScript 的 `\\s` 匹配 —— 同一行
    在检查器里不算任务、在 OpenSpec 真相源里算任务。

    后果是**假绿**：带 BOM 的 tasks.md 若首行未完成，该行从分子分母
    同时消失（done==total），归档门禁通过；而 `openspec archive` 会按
    真实计数拒绝。Windows 记事本与多数编辑器默认存 UTF-8 with BOM。

    `utf-8-sig` 对不含 BOM 的文件行为与 `utf-8` 完全一致，
    含 BOM 时自动剥掉开头那一个。
    """
    try:
        with io.open(path, "r", encoding="utf-8-sig") as f:
            return f.read()
    except (OSError, UnicodeDecodeError):
        return None


# ---------------------------------------------------------------------------
# tasks.md 勾选解析
#
# 正则直接镜像 OpenSpec 自己的解析器（真相源）：
#   node_modules/@fission-ai/openspec/dist/utils/task-progress.js
# 其注释逐条记录了本类漏洞：只认 `-` 会漏掉 `*`/`+`/`1.` 的任务；
# 锚定列 0 会漏掉嵌套子任务；只认 `[ ]`/`[x]` 会让 `[~]` 缩小分母
# （即「写 [~] 反而让完成度看起来更高」）。这里逐条对齐，避免与真相源漂移。
#
# 关键细节：闭括号后不得紧跟 `(` 或 `[`——那是 Markdown 链接语法
#   （`- [Some doc](./d.md)`），否则每个链接列表都会变成一堆「未完成任务」。
#
# 两处与 JS 真相源的刻意对齐（P6 复核审查发现）：
#   1. `\ufeff?` 前置 —— 即使 read() 已用 utf-8-sig，这里再兜一层：
#      任何来源（含用户手工传入的字符串）带 BOM 都不该让首行任务消失。
#   2. `\d` 全部改成 `[0-9]` —— Python 的 `\d` 是 Unicode 感知的
#      （匹配全角 `１`），JS 的只认 ASCII。不换会导致中文文档里的
#      全角编号在检查器算任务、在真相源不算，分母虚增。
# ---------------------------------------------------------------------------

_TASK_LINE_PATTERN = re.compile(
    r"^\ufeff?\s*(?:[-*+]|[0-9]{1,9}[.)])\s*\[(?:\s*([^\]\s]?)\s*\](?![([])|\s+\])\s*(.*)")


def parse_task_lines(text):
    """逐行解析勾选框，返回 [(done_bool, description), ...]（文档序）。

    每一条匹配到的行都计入，不论它是否在代码围栏/HTML 注释里——
    这是 OpenSpec 的取舍：把示例误当任务是可纠正的假阳性（响），
    而丢掉真实任务是静默的假阴性（不响）。
    """
    out = []
    for line in (text or "").splitlines():
        m = _TASK_LINE_PATTERN.match(line)
        if m:
            mark = (m.group(1) or "").lower()
            out.append((mark == "x", (m.group(2) or "").strip()))
    return out


def count_checkboxes(text):
    """统计 tasks.md 的勾选。只有 x/X 算完成（OpenSpec 归档口径）。

    返回 done/todo/other 三项，且恒有 done + todo + other == 总任务行数。
    口径：空框 [] 算 todo；仅 x/X 算 done（[ x ] 带空格同样算 x，与官方
    task-progress.js 口径一致）；其余非空非 x（[~]/[1] 等）算 other。
    单独分出 other 只为诊断信息更具体（异形标记 vs 空框），不影响完成判定。
    """
    done = todo = other = 0
    for line in (text or "").splitlines():
        m = _TASK_LINE_PATTERN.match(line)
        if not m:
            continue
        mark = (m.group(1) or "").lower()
        if mark == "x":
            done += 1
        elif mark == "":
            todo += 1
        else:
            other += 1
    return {"done": done, "todo": todo, "other": other}


def detect_bullet_styles(text):
    """诊断用：报告 tasks.md 里实际出现过哪些列表符，供 malformed 时提示用户。"""
    styles = []
    for line in (text or "").splitlines():
        m = re.match(r"^\s*([-*+]|\d{1,9}[.)])\s*\[", line)
        if m and m.group(1) not in styles:
            styles.append(m.group(1))
    return styles


# ---------------------------------------------------------------------------
# 段名精确匹配
#
# 修的不是「正则写错」，而是「把前缀匹配当前缀匹配用」：
# `^#+\s*Review` 会命中 `## Review Focus`，于是 S3 的计划必备段
# `## Review Focus` 冒充了 S6 的审查结论段 `## Review`；
# `Spec` 会命中 `## Specification`，架构段会命中 `## Architecture Notes`。
# 必备段检查因此形同虚设——任何段只要「以必备段名开头」就算写了。
# ---------------------------------------------------------------------------

def _section_re(name):
    """精确段名：允许行尾括注（`## Review（审查结论）`），禁止前缀吞并。"""
    return re.compile(
        r"^#{1,6}[ \t]+%s[ \t]*(?:[（(:：][^\n]*)?$" % re.escape(name),
        re.M | re.I)


def strip_code_fences(text):
    """剥离 ``` 围栏块：模板里的示例段不得充当真实证据。"""
    if not text:
        return ""
    return re.sub(r"^[ \t]*```.*?^[ \t]*```[ \t]*$", "", text, flags=re.M | re.S)


def _mask_code_fences(text):
    """把围栏内容替换为空格（保留换行与长度），用于找段尾。

    `section_body(keep_fences=True)` 要保留围栏里的填写内容，但找“下一个
    同级标题”时不能被围栏里的示例标题截断。掩码后只保留围栏外的标题。
    """
    if not text:
        return ""

    def repl(m):
        block = m.group(0)
        return re.sub(r"[^\n]", " ", block)

    return re.sub(r"^[ \t]*```.*?^[ \t]*```[ \t]*$", repl, text,
                  flags=re.M | re.S)


def has_section(text, name):
    """计划/账本里是否存在名为 name 的段（精确匹配，忽略围栏块内的示例）。"""
    return _section_re(name).search(strip_code_fences(text)) is not None


# 围栏行（``` 或 ~~~，允许缩进至多 3 格）。段尾扫描要按行维护状态，
# 不能靠「成对围栏」正则——未闭合的围栏会让围栏内的 `#` 冒充标题。
_FENCE_LINE_RE = re.compile(r"^\s{0,3}(`{3,}|~{3,})")


def _first_heading_outside_fence(body, level):
    """返回第一个「不在围栏内」的 ≤level 级标题的行首偏移；没有则 None。

    修前实测（P1-2 P2）：`## Bug Investigation` 内写

        ```bash
        # 启动服务
        ```

    且围栏未闭合时，`_mask_code_fences` 的成对正则匹配不到该块，
    `# 启动服务` 被当作 1 级标题 → 段解析在 fence 中途截断，`根因：…`
    等后续证据全部丢失。逐行维护 fence 状态即可闭合这条路径。
    """
    heading = re.compile(r"^#{1,%d}[ \t]+\S" % level, re.M)
    fence = None
    offset = 0
    for line in body.splitlines(True):
        m = _FENCE_LINE_RE.match(line)
        if m:
            marker = m.group(1)
            if fence is None:
                fence = marker
            elif marker[0] == fence[0] and len(marker) >= len(fence):
                fence = None
            offset += len(line)
            continue
        if fence is None and heading.match(line):
            return offset
        offset += len(line)
    return None


def section_body(text, name, keep_fences=False):
    """取某段正文（到下一个同级或更高级标题为止）。找不到返回 None。

    keep_fences=False（默认）会剥离 ``` 围栏块——用于「段存在性」判断，
    防模板示例冒充真实段落。

    keep_fences=True 保留围栏内容——用于「段内结论载体」判断。
    理由：`templates/plan-sections.md` 规定 `## Review` 的内容就写在
    ```markdown 围栏里（那是填写位）；若这里也剥掉，模板照抄的文档
    永远被判「段存在但无结论」，而它其实填得好好的。
    实测症状：本计划文档正确写了 spec/quality，却被判 soft:review_section_empty。

    找段尾时必须用掩码后的文本：否则围栏内示例的 `## Review` 会把外层
    真实段截断，模板形态的计划反而假红。
    """
    clean = text if keep_fences else strip_code_fences(text)
    scan = _mask_code_fences(clean) if keep_fences else clean
    m = _section_re(name).search(scan)
    if not m:
        return None
    start = m.end()
    level = len(re.match(r"#+", scan[m.start():]).group(0))
    # 段尾扫描必须维护 fence 状态（修复轮 2 / P1-2 P2）：修前靠
    # `_mask_code_fences` 的「成对围栏」正则，围栏未闭合时围栏内的
    # `# 启动服务` 会被当成 1 级标题，段解析在中途截断、证据全丢。
    body = clean[start:]
    end = _first_heading_outside_fence(body, level)
    return body[:end] if end is not None else body


def strip_quoted_markers(text):
    """剥离「文档里引用的示例」再找标记，避免把说明文字当成真实结论。

    真实场景（本计划文档自身就踩到）：计划文档会写
    「修前：`independence: L0 设想` + `independence: L2` → 判 L0」这类**引用**。
    取最坏值策略下，这些引用会被当成真实标记，
    于是「正确记录了修复内容」的文档反而被判 L2 禁止交付——
    这正是「过度收紧造成假红」的典型形态。

    **剥什么、留什么**（A-6 修复后）：

      剥掉：
        - 行内代码 `` `...` `` 的内容 —— 引用与模板示例都在其中
        - **无键名**的表格行 —— 纯数据对照表（如「| L0 | 独立审查 |」），
          那不是结论，只是级别说明

      保留：
        - **含键名**的表格行 —— 例如 `| independence | L0 |`
          表格是本项目模板的主推排版（Baseline、Integration Verification、
          Triage 全是表格）。整行丢弃会让「用表格填标记」被判缺标记（假红），
          而它对 L0 和 L2 的错法还不一致——L2 本该 FAIL 却变成「缺标记」。

    判据是「行内有没有出现被找的那个键名」。这里不硬编码键名列表，
    而是把整行保留、由调用方的正则去判断——表格行里的 `| independence | L0 |`
    与正文里的 `independence: L0` 会被同一个正则命中，因为 `\\s*[:：]\\s*`
    在表格里退化为 `\\s+|\\s*` 的宽松匹配。
    """
    # 表格行里常见的「键 | 值」分隔：`| key | value |`
    TABLE_KV = re.compile(
        r"\|\s*(?:independence|spec|quality|reviewer|implementer|round)\s*\|",
        re.I)
    out = []
    for line in (text or "").splitlines():
        stripped = line.lstrip()
        if stripped.startswith("|"):
            if TABLE_KV.search(line):
                # 含键名的表格行：把 `| key | value |` 改写成 `key: value`，
                # 让下游正则无需为表格做特殊处理
                cells = [c.strip() for c in line.strip().strip("|").split("|")]
                if len(cells) >= 2 and cells[0] and cells[1]:
                    out.append("%s: %s" % (cells[0], cells[1]))
                else:
                    out.append(line)
            # 无键名的表格行：纯数据对照表，丢弃
            continue
        out.append(re.sub(r"`[^`]*`", "", line))   # 去掉行内代码引用
    return "\n".join(out)


# ---------------------------------------------------------------------------
# 派发证据（账本 `## Dispatches` + 计划 `## Review` 身份行）
#
# `templates/progress.md` 早就定义了派发行格式，`templates/plan-sections.md`
# 也早就要求 `## Review` 写 implementer/reviewer——但本检查器从未解析它们。
# 后果：主控可以在自己会话里实施、又自己审查，只要在账本写一句
# `independence: L0` 就能拿完成态通过，证据链上没有任何机械拦截。
# 本组解析器把「谁派给谁做什么」变成可核对证据，供 S5/S6 消费。
#
# 三条判定纪律：
#   1. 模板示例写在 HTML 注释或代码围栏里 → 必须剥离，示例不是证据
#   2. 专家名必须在 config/experts.json 注册表内，category 必须与注册表一致
#   3. 缺必需字段的派发行仍要返回（malformed=True），不许静默丢行
# ---------------------------------------------------------------------------

DISPATCH_FIELDS = ("role", "agent", "category", "instance", "base",
                   "brief", "report", "changeset")

# 派发行必须带的最小字段集：缺任一即无法判定「谁、哪个域、什么角色」
DISPATCH_REQUIRED_FIELDS = ("role", "agent", "category")

# 「主控自己」的自称：L0（独立子代理审查）声明下这些值不算独立审查
ORCHESTRATOR_LABELS = ("orchestrator", "主控", "main", "self", "controller")

# 非注册表但仍属「独立子代理」的通用类型（宿主内置 general-purpose）
GENERAL_PURPOSE_AGENTS = ("general-purpose", "general_purpose")


def _strip_html_comments(text):
    """剥掉 `<!-- ... -->`（含跨行）。

    模板把示例派发行写在注释里；不剥会让「照抄模板的空账本」直接满足
    派发证据门禁——那是假绿。只剥**已闭合**的注释：未闭合的 `<!--`
    保持原样（宁可多判一条缺证据，也不静默吞掉后面的真实派发行）。
    """
    if not text:
        return ""
    return re.sub(r"<!--.*?-->", "", text, flags=re.S)


_EXPERTS_CACHE = {}


def _load_experts():
    """`config/experts.json` 的 name -> category 映射（懒加载 + 缓存）。

    只含注册表里的真实专家。**读不出时返回 None**——调用方据此判
    `malformed:experts_unreadable`（查不了 ≠ 专家不存在），不把注册表损坏
    印成「这个 agent 不是专家」，避免误导人去改名。合法但为空的注册表
    返回 `{}`（此时任何 agent 都不在册，按缺专家判）。
    """
    if "map" in _EXPERTS_CACHE:
        return _EXPERTS_CACHE["map"]
    mapping = None
    path = os.path.join(BASE_DIR, "config", "experts.json")
    data = None
    try:
        with io.open(path, "r", encoding="utf-8-sig") as f:
            data = json.load(f)
    except (OSError, ValueError):
        data = None
    if data is not None:
        items = []
        if isinstance(data, dict):
            items = data.get("experts") or []
        elif isinstance(data, list):
            items = data
        mapping = {}
        for entry in items:
            if not isinstance(entry, dict):
                continue
            name = str(entry.get("name") or "").strip()
            if name:
                mapping[name] = str(entry.get("category") or "").strip()
    _EXPERTS_CACHE["map"] = mapping
    return mapping


def _workspace_ledger_missing(ctx):
    """workspace 目录在、`progress.md` 却不在 → 账本被删（I3）。

    交付后清理按铁律 11 删的是**整个** workspace；只剩目录而账本没了，
    等于把「无派发记录」伪装成「已清理」，派发门禁必须 FAIL。
    为避免「空目录残留」这类无证据场景误红，只有目录内确有实施产物
    （`task-N-brief.md` / `task-N-report.md`）时才认定为证据缺失。
    """
    workspace = ctx.get("workspace")
    if not workspace or not os.path.isdir(workspace):
        return False
    if os.path.isfile(os.path.join(workspace, "progress.md")):
        return False
    try:
        files = os.listdir(workspace)
    except OSError:
        return False
    return any(re.match(r"^task-[0-9]+-(?:brief|report)\.md$", f) for f in files)



_DISPATCH_LINE_RE = re.compile(
    r"^[ \t]*(?:[-*+][ \t]+)?dispatch[ \t]+(?P<task>\S+)(?P<rest>.*)$", re.I)
_DISPATCH_FIELD_RE = re.compile(
    r"([A-Za-z][A-Za-z0-9_-]*)[ \t]*=[ \t]*(?:\"([^\"]*)\"|'([^']*)'|(\S+))")


def _parse_dispatches(text):
    """解析账本 `## Dispatches` 段，返回结构化派发行列表。

    单行格式（templates/progress.md）：
      dispatch <task> role=<Role> agent="<专家名>" category=<域> instance=<N>
               base=<标识> brief=<path> report=<path> changeset=<path>

    返回 [{"task": "1", "role": "implementer", "agent": "软件架构师",
           "category": "backend-architecture", "instance": "1", ...,
           "raw": "<原始行>", "malformed": False}, ...]

    - HTML 注释与代码围栏先剥掉：模板示例不是证据
    - 段不存在 → 返回 []（「没写」与「写错」在这一层同形，区别由各检查项的
      reason 表达）
    - 缺必需字段 / 任务号位写成 `key=value` 的行仍返回，但 malformed=True
    """
    clean = strip_code_fences(_strip_html_comments(text))
    body = section_body(clean, "Dispatches")
    if body is None:
        return []
    rows = []
    for line in body.splitlines():
        m = _DISPATCH_LINE_RE.match(line)
        if not m:
            continue
        task = m.group("task").strip().strip('"').strip("'")
        row = {"task": task, "raw": line.strip(), "malformed": False}
        for fm in _DISPATCH_FIELD_RE.finditer(m.group("rest")):
            key = fm.group(1).lower()
            if key not in DISPATCH_FIELDS:
                continue
            value = fm.group(2)
            if value is None:
                value = fm.group(3)
            if value is None:
                value = fm.group(4)
            row[key] = (value or "").strip()
        if row.get("role"):
            # `ROLE=Implementer` 与 `role=implementer` 同义：role 值大小写笔误
            # 不得变成「这一侧没派发」（M3，双错归因的源头）。
            row["role"] = row["role"].lower()
        if not task or "=" in task:
            row["malformed"] = True
        for key in DISPATCH_REQUIRED_FIELDS:
            if not row.get(key):
                row["malformed"] = True
        rows.append(row)
    return rows


_REVIEW_IDENTITY_RE = re.compile(
    r"^[ \t]*(?:[-*+][ \t]+)?(implementer|reviewer)[ \t]*[:：][ \t]*([^\n]*)$",
    re.I | re.M)


def _parse_review_identities(text):
    """解析计划 `## Review` 段的 implementer / reviewer 身份行。

    返回 {"implementer": <专家名|None>, "reviewer": <专家名|None>}。
    占位符（`<专家名>`）、空值、`-` 一律算「没写」——模板照抄不是身份声明。
    """
    result = {"implementer": None, "reviewer": None}
    if not text:
        return result
    body = section_body(_strip_html_comments(text), "Review", keep_fences=True)
    if body is None:
        return result
    for m in _REVIEW_IDENTITY_RE.finditer(body):
        key = m.group(1).lower()
        value = (m.group(2) or "").strip().strip("`").strip()
        if value.startswith("<") and value.endswith(">"):
            continue
        if value in ("", "-", "—"):
            continue
        if result.get(key) is None:
            result[key] = value
    return result


def _task_sort_key(task_id):
    """任务号排序键：纯数字按数值，其余按字符串（`任务分析` 这类非数字任务）。"""
    return (0, int(task_id)) if task_id.isdigit() else (1, task_id)


# ---------------------------------------------------------------------------
# 规模 / 裁剪
# ---------------------------------------------------------------------------

TRIM_MODES = ("必", "简", "条", "-")

# 「简」模式下每个阶段保留的机器承重项。定义依据只有一条：
# **该项是下游机械消费的输入，还是给人看的格式？**
#
#   下游消费 → 简也必须查：
#     S3 的计划文件存在（task-brief 要读）、`### Task N:`（task-brief 正则依赖）、
#        勾选框（openspec list --json 的 totalTasks 来源）
#   纯格式/给人看 → 简可省：
#     8 个必备段的「存在性」——脚本无法验证「Architecture 段的内容是否成立」，
#     查 `^## Architecture` 只能证明有人写了标题。
LIGHT_KEEP = {
    "S3": ("plan_exists", "task_titles", "placeholders", "align"),
    "S6": ("independence",),
}


def scale_keys(wf):
    """workflow.json 声明的合法规模键（按声明序）。"""
    return [k for k in wf.get("scale", {}) if not k.startswith("$")]


def normalize_scale(wf, scale):
    """规范化规模值。返回 (key, valid)。

    **严格相等，不做大小写/空白宽容**（有意为之）：
    `--scale` 直接决定哪些门禁执行，属于「判定输入」，不接受猜测。
    `Medium` / ` medium` / `LIGHT` 一律判非法并报错列出合法取值——
    这比「猜成 medium 然后悄悄放行」安全：后者会让一次笔误变成
    一次未经声明的门禁裁剪，而报告里看不出任何异常。
    """
    key = scale if isinstance(scale, str) else ""
    return key, key in scale_keys(wf)


def trim_of(wf, scale_key, sid):
    """该规模下该阶段的裁剪标记。合法规模下必然命中；非法返回 None。"""
    matrix = wf.get("trim_matrix", {})
    row = matrix.get(scale_key)
    if not isinstance(row, dict):
        return None
    return row.get(sid)


def gate_label(wf, sid):
    """门禁显示名从 workflow.json 派生，避免 39 处硬编码各自漂移。"""
    try:
        st = _stage(wf, sid)
    except KeyError:
        return sid
    short = st.get("short") or st.get("name") or sid
    return "%s · %s %s" % (st.get("gate", ""), st["id"], short)


def light_wants(ctx, sid, item):
    """「简」模式下是否检查某个可选项。非「简」时一律检查。"""
    if ctx.get("trim") != "简":
        return True
    keep = LIGHT_KEEP.get(sid)
    if keep is None:
        return True
    return item in keep


# ---------------------------------------------------------------------------
# 各阶段检查
# ---------------------------------------------------------------------------

def _triage_has_domain_rows(ltext):
    """账本 Triage 段是否含 S0 即产生的域路由两行（领域 / 专家）。

    只查 `## Triage` 段内的表格行——C3 约束：Dispatches 派发行 S5 才产生，
    禁查；限定段内也天然把派发行排除在外。行格式对齐 templates/progress.md
    Triage 表与真实账本：
      | 领域（category） | backend-architecture |
      | 专家（name/basis） | 软件架构师（semantic） |
    两行**值均非空**才算「有行」——只补键不填值仍是域路由信息不完整，判缺。
    """
    body = section_body(ltext or "", "Triage")
    if not body:
        return False
    domain_val = None
    expert_val = None
    for line in body.splitlines():
        s = line.strip()
        if not s.startswith("|"):
            continue
        cells = [c.strip() for c in s.strip("|").split("|")]
        if len(cells) < 2:
            continue
        first = cells[0]
        val = cells[1]
        if "领域" in first:
            domain_val = val
        elif "专家" in first:
            expert_val = val
    return bool(domain_val) and bool(expert_val)


def _triage_domain_value(ltext):
    """从账本 `## Triage` 段取「领域（category）」的值；无则返回 None。

    与 `_triage_has_domain_rows` 同源解析（同一表格、同一段内限定），但只
    取领域这一格的值。两者故意分开：`_triage_has_domain_rows` 用于 S0.DOMAIN
    判「两行是否齐备」，本函数用于工作流适用域判定——前者要求两行都非空，
    后者只需要类别一格。

    返回 None 表示「没写 / 读不出 / 行格式不符」，与「写了空值」同形；
    调用方据此走 fail-closed（不豁免），不得把缺失当默认值。
    """
    body = section_body(ltext or "", "Triage")
    if not body:
        return None
    val = None
    for line in body.splitlines():
        s = line.strip()
        if not s.startswith("|"):
            continue
        cells = [c.strip() for c in s.strip("|").split("|")]
        if len(cells) < 2:
            continue
        if "领域" in cells[0]:
            val = cells[1]
    return val or None


def check_S0(ctx, rep, wf):
    """S0：环境探测必须真实发生，规模必须合法可裁剪。"""
    label = gate_label(wf, "S0")

    probed = ctx["env_probed"]
    rep.add(label, "环境已探测（git / openspec root）",
            OK if probed else FAIL,
            ctx["env_summary"] if probed
            else "[unverifiable:root] 项目根不可读：%s" % ctx["root"],
            id="S0.ENV",
            reason=None if probed else "unverifiable:root")

    scale = ctx["scale"]
    valid = ctx["scale_valid"]
    if not scale:
        rep.add(label, "规模已分类", FAIL,
                "[unverifiable:scale] 未提供 --scale；本工具不做推断",
                id="S0.SCALE", reason="unverifiable:scale")
    elif not valid:
        rep.add(label, "规模已分类", FAIL,
                "[unverifiable:scale] scale=%r 不在 %s 内——未知规模无法查裁剪矩阵，"
                "本次按最严（全部阶段按「必」）执行"
                % (scale, "|".join(scale_keys(wf))),
                id="S0.SCALE", reason="unverifiable:scale")
    else:
        row = wf.get("trim_matrix", {}).get(ctx["scale_key"], {})
        rep.add(label, "规模已分类", OK,
                "scale=%s（裁剪：%s）" % (
                    ctx["scale_key"],
                    " ".join("%s=%s" % (k, v) for k, v in row.items()
                             if not k.startswith("$"))),
                id="S0.SCALE")

    # --- S0.DOMAIN（enforce-domain-routing A 案六格判定表，design §3） ---
    #
    # 判定表（首列=账本 Scale，双语）：
    #   任何规模 + 无账本            → SKIP  inapplicable:no_ledger
    #   任何规模 + 账本不可读        → FAIL  malformed_ledger
    #   readonly   + 有账本          → SKIP  inapplicable:readonly_no_ledger_expected（D4）
    #   非只读     + 有账本 + 缺行   → FAIL  s0_domain_missing（A 案执法核心格）
    #   非只读     + 有账本 + 有行   → OK
    #
    # 账本关联（#11）：给了 --plan 时只查 plan 关联 workspace 的账本
    # （find_workspace），**不做 discover_ledger 全仓兜底**——本仓存在遗留
    # 账本（openspec-impl / vendor-skills，均无 Triage 域路由行），扫全仓
    # 会让遗留账本无限期 FAIL。未给 --plan 时沿用 ctx["ledger"]（现有发现
    # 机制，readonly 逃逸守卫依赖它）。
    # Scale 双语（#10）：账本 Scale 段实测写中文（「中任务」「只读」），
    # readonly 判定走 parse_scale_section 的双语解析；解析不出（段缺失/
    # 歧义）回退 --scale。执法偏向：两边都无法确定规模时按非只读执法。
    if ctx["plan"]:
        ws = find_workspace(ctx["root"], ctx["plan"])
        ledger = (os.path.join(ws, "progress.md")
                  if ws and os.path.exists(os.path.join(ws, "progress.md"))
                  else None)
    else:
        ledger = ctx["ledger"]

    if ledger is None:
        rep.add(label, "Triage 域路由行（S0.DOMAIN）", SKIP,
                "[inapplicable:no_ledger] 无关联账本——S0 账本锚不存在，无从执法",
                id="S0.DOMAIN", reason="inapplicable:no_ledger")
        return
    ltext = read(ledger)
    if ltext is None:
        rep.add(label, "Triage 域路由行（S0.DOMAIN）", FAIL,
                "[malformed_ledger] 账本存在但读不出（%s）——「查不了」不允许静默放行"
                % ledger,
                id="S0.DOMAIN", reason="malformed_ledger")
        return
    recorded = parse_scale_section(ltext)
    is_readonly = (recorded == "readonly") if recorded else (ctx["scale_key"] == "readonly")
    if is_readonly:
        rep.add(label, "Triage 域路由行（S0.DOMAIN）", SKIP,
                "[inapplicable:readonly_no_ledger_expected] readonly 按裁剪不产生账本"
                "（D4）——本格判 SKIP，不按账本执法、不造假绿",
                id="S0.DOMAIN", reason="inapplicable:readonly_no_ledger_expected")
        return
    if _triage_has_domain_rows(ltext):
        rep.add(label, "Triage 域路由行（S0.DOMAIN）", OK,
                "Triage 段含域路由两行（领域/专家）——非只读任务执法锚在位",
                id="S0.DOMAIN")
    else:
        rep.add(label, "Triage 域路由行（S0.DOMAIN）", FAIL,
                "[s0_domain_missing] 账本缺 Triage 域路由两行（「领域（category）」"
                "与「专家（name/basis）」）——A 案执法：有账本的非只读任务缺行即 FAIL",
                id="S0.DOMAIN", reason="s0_domain_missing")


def _mtime_day(path):
    """文件 mtime 的本地日期；stat 失败返回 None。"""
    try:
        return datetime.fromtimestamp(os.path.getmtime(path)).strftime("%Y-%m-%d")
    except OSError:
        return None


def _git_tracked(root, rels):
    """返回 rels 中已被 git 跟踪的集合；git 不可用/调用失败返回 None。

    None 表示“无法确认”，调用方不得据此放行，只能退回更严的判据。
    """
    if not rels:
        return set()
    try:
        res = subprocess.run(
            ["git", "-C", root, "ls-files", "--"] + list(rels),
            capture_output=True, text=True, encoding="utf-8",
            errors="replace", timeout=10,
        )
    except (OSError, subprocess.SubprocessError):
        return None
    if res.returncode != 0:
        return None
    return {
        line.strip().replace("\\", "/")
        for line in res.stdout.splitlines() if line.strip()
    }


def check_S1(ctx, rep, wf):
    """S1：阶段一不落盘是设计，这里只查有没有违规落盘。

    本次新增的判据不能只看文件名日期（未带日期的 design 文件会漏检），
    也不能把违规降级成 WARN。新语义：

    - 候选 = 文件名含 today OR mtime 日期 == today，再排除 git 已跟踪文件
      （fresh clone / checkout 当天会把历史文件 mtime 刷成今天）。
    - medium / large / 非法规模：命中候选即 FAIL（design.md 是唯一真相）。
    - light / bug：首段含「非权威」才 OK；缺标注或读不出都 FAIL。
    """
    label = gate_label(wf, "S1")
    specs_dir = os.path.join(ctx["root"], "docs", "superpowers", "specs")
    if not os.path.isdir(specs_dir):
        rep.add(label, "设计未违规落盘（R3）", OK, "docs/superpowers/specs/ 不存在",
                id="S1.DESIGN_LEAK")
        return

    files = [f for f in os.listdir(specs_dir) if f.endswith(".md")]
    candidates = []
    for f in files:
        full = os.path.join(specs_dir, f)
        if ctx["today"] in f or _mtime_day(full) == ctx["today"]:
            candidates.append(f)

    tracked_note = ""
    if candidates:
        rels = [
            os.path.relpath(os.path.join(specs_dir, f), ctx["root"]).replace("\\", "/")
            for f in candidates
        ]
        tracked = _git_tracked(ctx["root"], rels) if ctx.get("git") else set()
        if tracked is None:
            tracked_note = "；未能确认 git 跟踪状态，按未跟踪从严判定"
        else:
            candidates = [
                f for f, rel in zip(candidates, rels) if rel not in tracked
            ]

    if not candidates:
        rep.add(label, "设计未违规落盘（R3）", OK, "无本次设计文件",
                id="S1.DESIGN_LEAK")
        return

    strict = (
        not ctx.get("scale_valid", True)
        or ctx.get("scale_key") in ("medium", "large")
    )
    if strict:
        rep.add(
            label, "设计未违规落盘（R3）", FAIL,
            "[design_not_allowed] %s 规模下 S1 不得落盘，发现本次设计文件：%s%s"
            % (ctx.get("scale") or "未知", ", ".join(candidates[:3]), tracked_note),
            id="S1.DESIGN_LEAK", reason="design_not_allowed",
        )
        return

    unreadable = []
    unmarked = []
    for f in candidates:
        head = read(os.path.join(specs_dir, f))
        if head is None:
            unreadable.append(f)
        elif "非权威" not in head[:200]:
            unmarked.append(f)

    if unreadable:
        rep.add(
            label, "设计未违规落盘（R3）", FAIL,
            "[unverifiable:spec_unreadable] 无法读取候选设计文件：%s%s"
            % (", ".join(unreadable[:3]), tracked_note),
            id="S1.DESIGN_LEAK", reason="unverifiable:spec_unreadable",
        )
    elif unmarked:
        rep.add(
            label, "设计未违规落盘（R3）", FAIL,
            "[design_not_marked] 存在未标注『非权威』的设计文件：%s%s"
            % (", ".join(unmarked[:3]), tracked_note),
            id="S1.DESIGN_LEAK", reason="design_not_marked",
        )
    else:
        rep.add(label, "设计未违规落盘（R3）", OK, "已标注非权威",
                id="S1.DESIGN_LEAK")


def _archived_change_path(root, change):
    """返回 archive/YYYY-MM-DD-<change>/ 的绝对路径，找不到返回 None。"""
    if not change:
        return None
    arch = os.path.join(root, "openspec", "changes", "archive")
    if not os.path.isdir(arch):
        return None
    pat = re.compile(r"^\d{4}-\d{2}-\d{2}-%s$" % re.escape(change))
    for name in sorted(os.listdir(arch)):
        p = os.path.join(arch, name)
        if pat.match(name) and os.path.isdir(p):
            return p
    return None


def _archived_entry(ctx):
    """在 openspec/changes/archive/ 下找「日期前缀 + 精确变更名」的目录名。

    精确匹配，不用子串：旧实现 `ctx["change"] in e` 会让 `my-change`
    命中 `archive/2026-01-01-my-change-v2/`。
    """
    p = _archived_change_path(ctx["root"], ctx.get("change"))
    return os.path.basename(p) if p else None


def check_S2(ctx, rep, wf):
    """规格产物存在性。路径来自 workflow.json 的 artifacts 声明。

    **三态分流**是这里的核心（缺陷 #1）：
      未初始化 OpenSpec 且调用方未显式 --change、且该规模下 S2 为条件触发
          （trim="条"）→ SKIP（非 OpenSpec 项目是合法形态）
      已显式 --change 却未初始化 OpenSpec → FAIL（调用方声明本阶段适用，
          目录却不存在，事实与声明不符）
      已初始化但变更目录不存在             → FAIL（拼错 / 未创建 / 已归档，
          都不是「不适用」）
    fail-closed：宁可错杀漏报也不放行无法核实的规格。
    """
    label = gate_label(wf, "S2")
    stage = _stage(wf, "S2")
    change_dir = ctx["change_dir"]

    # 变更名本身非法（含 `..` 等）：已在 run() 记过 S0.CHANGE_NAME，
    # 这里不再把它当「目录不存在」重复报，而是明确指向格式问题。
    if ctx.get("change_invalid"):
        rep.add(label, "变更目录存在", FAIL,
                "[malformed:change_name] %r 不是合法变更名，无法定位目录"
                % ctx["change"],
                id="S2.CHANGE_DIR", reason="malformed:change_name")
        return

    if not change_dir or not os.path.isdir(change_dir):
        if ctx.get("change"):
            archived = _archived_entry(ctx)
            if not ctx["openspec"]:
                rep.add(label, "变更目录存在", FAIL,
                        "[unverifiable:no_openspec_root] 未初始化 OpenSpec，"
                        "但已显式声明 --change=%r：无法核验（root:null 不是免责理由）"
                        % ctx["change"],
                        id="S2.CHANGE_DIR", reason="unverifiable:no_openspec_root")
            elif archived:
                rep.add(label, "变更目录存在", FAIL,
                        "[missing:change_dir] 变更 %r 已归档到 %s；"
                        "请核对进行中的变更，不要对已结束的变更做门禁核对"
                        % (ctx["change"], archived),
                        id="S2.CHANGE_DIR", reason="missing:change_dir")
            else:
                rep.add(label, "变更目录存在", FAIL,
                        "[missing:change_dir] openspec/changes/%s 不存在"
                        "（拼写错误？或该变更尚未创建？若尚未进入 S2，请先不要传 --change）"
                        % ctx["change"],
                        id="S2.CHANGE_DIR", reason="missing:change_dir")
        else:
            # 本阶段未被裁剪，但调用方没给 --change。
            # 必/简 → 无法核验（FAIL）；条 → 触发条件不成立（SKIP）。
            trim = ctx.get("trim") or "必"
            if trim in ("必", "简"):
                rep.add(label, "变更目录存在", FAIL,
                        "[unverifiable:change_required] 该规模下 S2 不被裁剪，"
                        "必须提供 --change（当前 scale=%s）" % ctx.get("scale_key"),
                        id="S2.CHANGE_DIR", reason="unverifiable:change_required")
            else:
                rep.add(label, "变更目录存在", SKIP,
                        "[inapplicable:trigger:openspec] scale=%s 下 S2 为条件触发；"
                        "openspec=%s 且未提供 --change，触发条件不成立"
                        % (ctx.get("scale_key"), "有" if ctx.get("openspec") else "无"),
                        id="S2.CHANGE_DIR", reason="inapplicable:trigger:openspec")
        return

    rep.add(label, "变更目录存在", OK, change_dir, id="S2.CHANGE_DIR")

    for art in stage["artifacts"]:
        name = os.path.basename(art["path"].rstrip("/"))
        required = art.get("required", False)
        if art.get("glob"):
            pattern = art["path"]
            base = ctx["root"]
            if ctx.get("change_dir_archived"):
                prefix = "openspec/changes/<change>/"
                if pattern.startswith(prefix):
                    base = ctx["change_dir"]
                    pattern = pattern[len(prefix):]
            found = expand_artifact(base, pattern, ctx["change"])
            if found:
                rep.add(label, "%s（glob）" % name, OK, "%d 个匹配" % len(found),
                        id="S2.ARTIFACT:%s" % name)
            else:
                rep.add(label, "%s（glob）" % name, FAIL,
                        "[missing:%s] 未找到：%s%s" % (
                            name, art["path"],
                            "（required=true）" if required else ""),
                        id="S2.ARTIFACT:%s" % name, reason="missing:%s" % name)
            continue
        p = os.path.join(change_dir, name)
        exists = os.path.exists(p)
        if exists:
            rep.add(label, name, OK, "", id="S2.ARTIFACT:%s" % name)
        elif required:
            rep.add(label, name, FAIL,
                    "[missing:%s] 缺失：%s（required=true）" % (name, p),
                    id="S2.ARTIFACT:%s" % name, reason="missing:%s" % name)
        else:
            # 非必需产物缺失：**不扣分**。
            #
            # 旧实现 emit WARN 但 reason=None，被 enforce_reasons() 机械改判
            # FAIL（malformed:soft_reason）—— 「非必需缺失」变成了 FAIL，
            # 与声明语义完全相反。这里改为不入项：声明本身就是「可选项」，
            # 缺失就是它的预期状态之一，不该产生噪音。
            continue


def _declared_parent_dir(wf, sid, fallback):
    """从配置声明的 glob 产物路径里推出「父目录」，用于逐能力核对。

    A-14 修复的一部分：S8 需要知道「主 spec 放在哪个根目录下」，
    而这个根目录在 `workflow.json` 里已经声明了
    （`openspec/specs/<capability>/spec.md`）。
    旧实现写死 `openspec/specs`，于是改配置不生效。

    取法：找该阶段第一个 `glob: true` 且文件名是 `spec.md` 的产物，
    取它的倒数第二段（`<capability>` 的父级）。
    找不到就用 fallback —— 不因为配置形状意外而让整个检查崩溃。
    """
    try:
        stage = _stage(wf, sid)
    except KeyError:
        return os.path.join(os.getcwd(), fallback)
    for art in stage.get("artifacts", []):
        if not art.get("glob"):
            continue
        if os.path.basename(art["path"].rstrip("/")) != "spec.md":
            continue
        parts = [p for p in art["path"].replace("\\", "/").split("/") if p]
        # parts 形如 ["openspec", "specs", "<capability>", "spec.md"]
        # 父目录 = 去掉最后两段
        if len(parts) >= 3:
            return "/".join(parts[:-2])
    return fallback


def _ledger_completed_ids(ledger_text):
    """账本中标记为完成的任务号集合。

    三处收紧（缺陷 #6）：
      行锚定 `^\\s*`  —— 旧实现 `Task\\s+\\d+.*:\\s*complete` 的 `\\s*` 可跨行，
                         `Task 1:` ⏎ `complete` 会被算成完成。
      词尾 `\\b`      —— `complete_pending` / `complete-x` 不再算完成；
                         同时接受 `completed`（`complete(?:d)?`）这一既有合法写法。
      集合去重        —— 同一 Task 的重试追加行不重复计数。

    同一行可能写多个 complete（`Task 1: complete (a) | Task 2: complete (b)`），
    旧实现的贪婪 `.*` 会把它们合并成 1 条。这里用 `finditer` 而非 `match`，
    逐个提取，同一行多个也能全数计入。
    """
    ids = set()
    pat = re.compile(
        r"(?:^|\s)(?:[-*+]\s*)?Task\s+(\d+)\b[^\n:|]*:\s*complete(?:d)?\b", re.I)
    for line in (ledger_text or "").splitlines():
        clean = line.replace("**", "").replace("__", "").replace("`", "")
        for m in pat.finditer(clean):
            ids.add(m.group(1))
    return ids


def _tasks_done_ids(tasks_text):
    """tasks.md 中已勾选叶子所属的一级任务号。

    返回 (ids, n_done, n_no_id)：
      ids      —— 从 `- [x] 1.1 a` 的描述里提取的 `1`
      n_done   —— 已勾选叶子总数
      n_no_id  —— 没有数字编号的已勾选叶子数

    **`n_no_id` 的用途在 A-5 修复后变了**：它不再决定「是否退化到计数比较」，
    只用来产出「有无编号叶子」的提示。原因：

      `references/stage-S3-plan.md:46` 明文允许 `1 Task ≥ N 叶子`（covers 语法），
      所以「勾选叶子数」与「账本任务号数」本来就不是同一单位。
      原逻辑只要有**一个**叶子没写编号就切到计数比较，于是
          `- [x] 1.1 a` / `- [x] 1.2 b` / `- [x] 无编号 c`  → 3 != 1 → FAIL
      而把第三行改成 `1.3 c` 就 OK。**同一事实，只因一个编号就全红。**

    退化条件改为「**全部**叶子都无编号」——那种情况下确实没有任务号可比，
    计数比较是唯一可行的判据。混合情况一律走 id-set 比较（更精确），
    无编号叶子另出一条 WARN 提示补编号。
    """
    ids, n_done, n_no_id = set(), 0, 0
    for is_done, desc in parse_task_lines(tasks_text):
        if not is_done:
            continue
        n_done += 1
        m = re.match(r"\s*([0-9]+)", desc or "")
        if m:
            ids.add(m.group(1))
        else:
            n_no_id += 1
    return ids, n_done, n_no_id


BUG_EVIDENCE_TOKENS = (
    "入口分诊", "根因", "假设", "方案", "副作用",
    "双确认", "RED", "red-green", "全量回归",
)

# D4：Bug 证据的段内内容校验。修前只做 9 个 token 的**子串存在**判定——
# 整段填「略」也能过（占位词表 TBD|TODO|适当的错误处理|同 Task N 不含「略」）。
# 「略」是常用字（策略/忽略/简要），不做子串扫描：只在**整块有效内容全部
# 由占位语构成**时判占位，避免误伤正常行文。
# 修复轮 3 / P2-1：补「见上文/同上所述/稍后补/待确认」四种常见敷衍写法——
# 它们与「同上/待补」同类，此前全部被当成证据。
BUG_PLACEHOLDER_RE = re.compile(
    r"^(?:略|同上|同上所述|同上文|见上|见上文|待补|稍后补|待定|待确认|"
    r"暂无|略过|n/?a|todo|tbd|—|-|\.{2,}|…)$",
    re.I)
# P0-5 第三轮：编号式模板占位（`决断 1`/`理由 1`/`若错了的代价 1`）与
# 去尖括号后的模板残句（`X 是根因，因为 Y`）。修前只认 `略/TBD` 与 `<...>`，
# 模板原文抄成纯汉字后每段都「有内容、长度够」→ 假绿。保守口径：只收
# 「模板词 + 数字」整段与模板原文残句，不做宽松子串匹配，避免误伤
# 「决断 1 小时后执行」「理由是连接池耗尽」这类真实内容。
_BUG_TEMPLATE_PLACEHOLDER_RE = re.compile(
    r"^(?:决断|理由|代价|若错了的代价)\s*\d+$"
    r"|(?-i:^[XY]$)"
    r"|(?-i:^X\s*是根因(?:[，,]?\s*因为\s*Y)?$)"
    r"|^代码逻辑\s*/\s*构建CI\s*/\s*依赖环境\s*/\s*Web\s*UI\s*/\s*远程服务器"
    r"\s*/\s*工具失灵\s*/\s*性能$",
    re.I)
BUG_EVIDENCE_MIN_CHARS = 3
# P0-5：官方模板用 `<...>` 标占位（`<代码逻辑 / 构建CI / ...>`）。这类
# 尖括号占位不是证据；同时用于 Ruling / Review 裁体判定。
_ANGLE_PLACEHOLDER_RE = re.compile(r"<[^>\n]*>")
_BUG_CMD_RE = re.compile(
    r"(?:^|\s)(?:python|pytest|node|npm|git|bash|sh|curl|make)\b"
    r"|\brc=|\bexit(?:=|_code|码)|passed|failed",
    re.I)
_BUG_HEADING_RE = re.compile(r"^\s{0,3}#{1,6}\s")


def _bug_evidence_blocks(body, token):
    """取 token 的证据块：命中行本身；命中行是标题时连带其正文到下一个标题。

    为什么不能只看「含 token 的行」：现有真实证据普遍写成 `### 根因调查` 标题
    + 下一行内容，只看标题行会把全部合格式证据判成「信息量不足」。
    """
    lines = body.splitlines()
    n = len(lines)
    blocks = []
    for i, line in enumerate(lines):
        if token not in line:
            continue
        if _BUG_HEADING_RE.match(line):
            j = i + 1
            while j < n and not _BUG_HEADING_RE.match(lines[j]):
                j += 1
            blocks.append("\n".join(lines[i:j]))
        else:
            blocks.append(line)
    return blocks


# P0-5 返工：逐行证据判定用到的辅助正则。
#   · 围栏行（``` / ~~~）与水平线不是内容——模板块尾的闭合围栏曾被当证据；
#   · 纯连接词（因为/所以/…）是占位式行文的残渣（`<X 是根因>，因为 <Y>`）；
#   · 只含 emoji/符号的行（分级图例 `🔴 / 🟠 / 🟡 / 🟢`）不是证据。
_BUG_FENCE_RE = re.compile(r"^\s{0,3}(?:`{3,}|~{3,})")
_BUG_HR_RE = re.compile(r"^\s*(?:-{3,}|\*{3,}|_{3,})\s*$")
_BUG_CONNECTIVE_RE = re.compile(
    r"^(?:因为|所以|因此|因而|并且|而且|以及|即|如下|同上|同前)$")
_BUG_WORD_RE = re.compile(r"[0-9A-Za-z\u4e00-\u9fff]")
# 证据取值「压紧」时剥掉的空白/标点。`_bug_line_is_evidence` 对替换前后的
# 取值各压紧一次，两处必须是同一张字符表（P2 遗留修复 3）。
_BUG_COMPACT_RE = re.compile(r"[\s，,；;。:：、/|（）()\[\]{}—–\-]+")


def _bug_line_is_evidence(line, token):
    """单行是否是「有信息量」的证据（P0-5 返工：逐行判定，不整块拼接）。

    官方模板把每个证据值写成 `<代码逻辑 / 构建CI / ...>`；旧实现先按标点
    切分再**整块拼接**算长度，尖括号占位/emoji 图例/闭合围栏都能凑出
    ≥3 个字符。这里逐行剥掉标题、列表符、token、`标签：` 前缀与 `<...>`
    占位，要求剩余内容含字母/数字/汉字且达到最小信息量（或含反引号/
    命令/数字）——标题与图例行都只是标签，不是证据。
    """
    if not line or not line.strip():
        return False
    if _BUG_HEADING_RE.match(line):
        return False
    if _BUG_FENCE_RE.match(line):
        return False
    if _BUG_HR_RE.match(line):
        return False
    raw = re.sub(r"^\s*[-*+]\s+", "", line).strip()
    # P2 遗留修复 3：**先**对未替换 token 的原始取值做一次模板占位匹配。
    # token 恰为「根因」时，下面的 replace 会把模板残句 `X 是根因，因为 Y`
    # 里的「根因」一并抹掉，替换后的占位正则永远匹配不上 → 假绿。
    raw_m = re.match(r"^[^：:\n]{1,40}[：:]\s*(.*)$", raw)
    raw_value = _ANGLE_PLACEHOLDER_RE.sub(
        " ", (raw_m.group(1) if raw_m else raw).strip()).strip()
    if (_BUG_TEMPLATE_PLACEHOLDER_RE.match(raw_value)
            or _BUG_TEMPLATE_PLACEHOLDER_RE.match(
                _BUG_COMPACT_RE.sub("", raw_value))):
        return False
    s = raw.replace(token, " ").strip()
    if not s:
        return False
    m = re.match(r"^[^：:\n]{1,40}[：:]\s*(.*)$", s)
    value = (m.group(1) if m else s).strip()
    value = _ANGLE_PLACEHOLDER_RE.sub(" ", value).strip()
    if not value:
        return False
    compact = _BUG_COMPACT_RE.sub("", value)
    if not compact:
        return False
    if BUG_PLACEHOLDER_RE.match(compact):
        return False
    # P0-5 第三轮：`X 是根因，因为 Y` 这类模板残句（尖括号被抄丢后）不是证据。
    if (_BUG_TEMPLATE_PLACEHOLDER_RE.match(value.strip())
            or _BUG_TEMPLATE_PLACEHOLDER_RE.match(compact)):
        return False
    if _BUG_CONNECTIVE_RE.match(compact):
        return False
    # 纯 emoji/符号行（如分级图例）不是证据：至少要有字母/数字/汉字。
    if not _BUG_WORD_RE.search(compact):
        return False
    if "`" in value:
        return True
    if _BUG_CMD_RE.search(value):
        return True
    if re.search(r"\d", value):
        return True
    return len(compact) >= BUG_EVIDENCE_MIN_CHARS


def _bug_evidence_ok(block, token):
    """证据块是否有最小信息量（D4 契约，P0-5 返工为**逐行**判定）。

    拒绝：占位语（略/同上/见上/待补/N/A/TODO/TBD）、尖括号占位（<...>）、
    空内容（纯标题）、代码围栏行、纯 emoji 图例、纯连接词残渣。
    最小信息量：反引号片段 / 命令行 / 数字 / ≥3 个非占位字符，四者其一。
    （修复轮 2 / P1-2：门槛从 ≥6 降为 ≥3——「根因：缓存未命中」5 字、
    「双确认：已完成」3 字都是真实证据，「短」不等于「空」。）
    """
    return any(_bug_line_is_evidence(line, token)
               for line in (block or "").splitlines())


def _bug_evidence_fingerprint(block, token):
    """证据块去标签后的指纹（P2-1：判「9 块同文」用）。

    剥掉 token 标签、标题符号、标点与空白后比对：`### 根因\n已记录` 与
    `### 双确认\n已记录` 的指纹相同——它们说的是同一句话，等于只写了一处。
    """
    rest = block.replace(token, " ")
    rest = re.sub(r"^\s{0,3}#{1,6}\s*", "", rest, flags=re.M)
    rest = re.sub(r"[\s\-*+，,；;。:：、/|（）()\[\]{}]+", "", rest)
    return rest.lower()


def check_S3(ctx, rep, wf):
    """计划文档：存在 + 必备段 + 任务标题 + 占位符 + 与 tasks.md 对齐。"""
    label = gate_label(wf, "S3")
    stage = _stage(wf, "S3")

    text = read(ctx["plan"]) if ctx["plan"] else None
    if not ctx["plan"]:
        rep.add(label, "计划文档", FAIL,
                "[unverifiable:plan_required] 该规模下 S3 不被裁剪，必须提供 --plan",
                id="S3.PLAN", reason="unverifiable:plan_required")
        return
    if text is None:
        rep.add(label, "计划文档存在", FAIL,
                "[malformed:plan_unreadable] 无法读取 %s" % ctx["plan"],
                id="S3.PLAN", reason="malformed:plan_unreadable")
        return
    rep.add(label, "计划文档存在", OK, ctx["plan"], id="S3.PLAN")

    # 必备段：精确匹配（前缀匹配会让 `## Specification` 冒充 `## Spec`）
    # Bug 规模额外要求 ## Bug Investigation：Bug 专项的关键证据必须落 P3，
    # 不能只留在会话或 P4 workspace。
    sections = list(stage["required_sections"])
    if ctx.get("scale_key") == "bug":
        sections.append("Bug Investigation")
    for sec in sections:
        if not light_wants(ctx, "S3", "sections"):
            continue  # 「简」模式不查段名——它只证明有人写了标题，不证明内容
        has = has_section(text, sec)
        if has:
            rep.add(label, "必备段：%s" % sec, OK, "", id="S3.SECTION:%s" % sec)
        else:
            rep.add(label, "必备段：%s" % sec, FAIL,
                    "[missing:section] 缺 `## %s` 段（精确段名，`## %sXxx` 不算）"
                    % (sec, sec),
                    id="S3.SECTION:%s" % sec, reason="missing:section")

    # Bug P3 证据内容：只查段存在不够，关键证据词必须在段内出现，且**有内容**。
    # D4：修前的 `t not in body` 是纯子串存在判定——整段填「略」照样通过。
    # 契约：每个 token 的证据块必须含最小信息量（反引号片段 / 命令行 / 数字 /
    # ≥3 个非占位字符）；占位语与纯标题一律不算证据。
    # 注意与 light_wants 的交互：本节不读 light_wants——bug 规模下 S3 为「条」
    # 模式时仍需执行，段名可省、证据内容不可省（不然「略」又一次合法）。
    if (ctx.get("scale_key") == "bug"
            and has_section(text, "Bug Investigation")):
        body = section_body(text, "Bug Investigation", keep_fences=True) or ""
        missing = [t for t in BUG_EVIDENCE_TOKENS if t not in body]
        if missing:
            rep.add(label, "Bug 关键证据已落 P3", FAIL,
                    "[missing:bug_evidence] `## Bug Investigation` 缺关键证据：%s"
                    % ", ".join(missing),
                    id="S3.BUG_EVIDENCE", reason="missing:bug_evidence")
        else:
            thin = []
            fingerprints = set()
            for t in BUG_EVIDENCE_TOKENS:
                blocks = _bug_evidence_blocks(body, t)
                ok_blocks = [b for b in blocks if _bug_evidence_ok(b, t)]
                if not ok_blocks:
                    thin.append(t)
                    continue
                fingerprints.add(_bug_evidence_fingerprint(ok_blocks[0], t))
            if thin:
                rep.add(label, "Bug 关键证据已落 P3", FAIL,
                        "[malformed:bug_evidence_placeholder] "
                        "`## Bug Investigation` 这些证据位只有占位语/空内容"
                        "（需反引号片段、命令行、数字或 ≥3 个非占位字符）：%s"
                        % ", ".join(thin),
                        id="S3.BUG_EVIDENCE",
                        reason="malformed:bug_evidence_placeholder")
            elif len(fingerprints) == 1:
                # P2-1（修复轮 3）：9 块同文即无信息——全填「已记录」恰好
                # 达到 ≥3 门槛，每块单独看都「有内容」，整体却只写了一处。
                rep.add(label, "Bug 关键证据已落 P3", FAIL,
                        "[malformed:bug_evidence_placeholder] "
                        "`## Bug Investigation` 9 个证据块去标签后内容**完全相同**"
                        "（%r）——同文即无信息：9 处一致等于只写了一处，"
                        "剩余证据位是抄写。请逐个补上该位特有的证据。"
                        % (next(iter(fingerprints)),),
                        id="S3.BUG_EVIDENCE",
                        reason="malformed:bug_evidence_placeholder")
            else:
                rep.add(label, "Bug 关键证据已落 P3", OK,
                        "入口/根因/假设/方案/双确认/RED/red-green/全量回归 已记录"
                        "（含可核验内容）",
                        id="S3.BUG_EVIDENCE")

    # 任务标题：无论「必」还是「简」都必须查——task-brief 脚本按它解析
    tasks = re.findall(r"^#+\s+Task\s+(\d+)\s*:", text, re.M)
    if tasks:
        rep.add(label, "任务标题格式 '### Task N:'", OK,
                "找到 %d 个 Task：%s" % (len(tasks), ",".join(tasks[:10])),
                id="S3.TASK_TITLES")
    else:
        rep.add(label, "任务标题格式 '### Task N:'", FAIL,
                "[missing:task_title] 一个都没匹配到——task-brief 脚本按 "
                "`### Task N:` 解析，缺了它无法派发",
                id="S3.TASK_TITLES", reason="missing:task_title")

    placeholders = re.findall(r"TBD|TODO|适当的错误处理|同 Task [0-9]", text)
    if placeholders:
        rep.add(label, "无占位符", FAIL,
                "[malformed:placeholder] 命中 %d 处：%s"
                % (len(placeholders), sorted(set(placeholders))),
                id="S3.PLACEHOLDERS", reason="malformed:placeholder")
    else:
        rep.add(label, "无占位符", OK, "", id="S3.PLACEHOLDERS")

    # 双账本对齐：计划 Task 数 ≥ 1 且 tasks.md 有叶子
    if ctx["change_dir"] and os.path.isdir(ctx["change_dir"]):
        ttext = read(os.path.join(ctx["change_dir"], "tasks.md"))
        if ttext is not None:
            leaves = count_checkboxes(ttext)
            total_leaves = leaves["done"] + leaves["todo"] + leaves["other"]
            ok = total_leaves > 0 and len(tasks) >= 1
            rep.add(label, "计划 Task 与 tasks.md 叶子对齐",
                    OK if ok else FAIL,
                    ("tasks.md 叶子 %d 条 / 计划 Task %d 个（1 Task ≥ 1 叶子）"
                     % (total_leaves, len(tasks))) if ok else
                    "[malformed:leaf_align] tasks.md 叶子 %d 条 / 计划 Task %d 个"
                    % (total_leaves, len(tasks)),
                    id="S3.ALIGN",
                    reason=None if ok else "malformed:leaf_align")


def check_S4(ctx, rep, wf):
    """基线与账本：防丢的两处重点。"""
    label = gate_label(wf, "S4")

    text = read(ctx["plan"]) if ctx["plan"] else None
    if not ctx["plan"]:
        rep.add(label, "基线记录", FAIL,
                "[unverifiable:plan_required] 该规模下 S4 不被裁剪，必须提供 --plan",
                id="S4.BASELINE", reason="unverifiable:plan_required")
        return
    if text is None:
        # 提供了但读不出 ≠ 没提供（A-9 同族）：前者是 Q2 失败（malformed），
        # 报错该指向文件编码/权限；混同的文案会教用户去补传 --plan。
        rep.add(label, "基线记录", FAIL,
                "[malformed:plan_unreadable] 无法读取 %s" % ctx["plan"],
                id="S4.BASELINE", reason="malformed:plan_unreadable")
        return

    has_baseline = has_section(text, "Baseline")
    if has_baseline:
        rep.add(label, "基线主副本在计划文档（防 workspace 删除丢失）", OK, "",
                id="S4.BASELINE")
    else:
        rep.add(label, "基线主副本在计划文档（防 workspace 删除丢失）", FAIL,
                "[missing:baseline] 计划文档缺 `## Baseline` 段——"
                "基线证据会在删 workspace 时消失",
                id="S4.BASELINE", reason="missing:baseline")

    ledger = ctx["ledger"]
    if not ledger:
        # 账本缺失的三态分流（A-4 修复）。
        #
        # 原实现一律判 `missing:ledger` FAIL —— 但「交付完成 + workspace 已按
        # 铁律 11 清理」是**正常终态**，按规范做完交付的项目回查门禁必然 rc=1。
        # 更糟的是原提示给的出路是「请用 --scale light」——教人用降级绕门禁。
        #
        # 正确做法照 check_S5 已有的范式：按 tasks.md 是否还有未完成项区分。
        #   全部完成 + 无账本 → WARN soft:workspace_cleaned（正常清理）
        #   仍有未完成 / tasks.md 不可读 → FAIL missing:ledger（证据缺失）
        ttext = None
        if ctx["change_dir"] and os.path.isdir(ctx["change_dir"]):
            ttext = read(os.path.join(ctx["change_dir"], "tasks.md"))
        leaves = count_checkboxes(ttext) if ttext is not None else None
        unfinished = (leaves["todo"] + leaves["other"]) if leaves else 0
        if leaves is not None and unfinished == 0:
            rep.add(label, "账本存在", WARN,
                    "[soft:workspace_cleaned] 无账本，但 tasks.md 已全部完成——"
                    "疑似交付后按铁律 11 清理（正常终态）；若为交付前核对请补 --plan",
                    id="S4.LEDGER", reason="soft:workspace_cleaned")
        else:
            why = ("tasks.md 不可读，无法判断是否已完成"
                   if leaves is None
                   else "tasks.md 仍有 %d 项未完成" % unfinished)
            rep.add(label, "账本存在", FAIL,
                    "[missing:ledger] 找不到 .superpowers/sdd/<plan>/progress.md，"
                    "且 %s——实施证据缺失" % why,
                    id="S4.LEDGER", reason="missing:ledger")
        return
    ltext = read(ledger)
    if ltext is None:
        # 账本存在但读不出 ≠ 空账本（A-9）：前者是 Q2 失败（malformed），
        # 后者才是格式问题。混同会把「读不出」印成「空账本」误导排查方向。
        rep.add(label, "账本首行为身份行（INV4）", FAIL,
                "[malformed:ledger_unreadable] 账本存在但读不出（无效 UTF-8 / 权限），"
                "身份行无从核验",
                id="S4.LEDGER_ID", reason="malformed:ledger_unreadable")
        return
    first = ltext.splitlines()[0] if ltext else ""
    if first.startswith("# SDD ledger — plan:"):
        # P1-2：只校验前缀会让占位/错误计划账本通过；有 --plan 时比对身份。
        owner = first.split("plan:", 1)[1].strip() if "plan:" in first else ""
        plan_path = ctx.get("plan")
        if plan_path:
            identity = _plan_identity(ctx["root"], plan_path)
            plan_abs = os.path.abspath(plan_path)
            if not _same_plan_identity(owner, identity, plan_abs):
                rep.add(label, "账本首行为身份行（INV4）", FAIL,
                        "[malformed:ledger_identity_mismatch] 账本身份行路径与计划不符："
                        "账本=%s 计划=%s" % (owner[:80], plan_path[:80]),
                        id="S4.LEDGER_ID", reason="malformed:ledger_identity_mismatch")
                return
        rep.add(label, "账本首行为身份行（INV4）", OK, first[:80], id="S4.LEDGER_ID")
    else:
        rep.add(label, "账本首行为身份行（INV4）", FAIL,
                "[malformed:ledger_identity] 首行必须是 `# SDD ledger — plan: <计划路径>`；"
                "实际：%s" % (first[:80] or "空账本"),
                id="S4.LEDGER_ID", reason="malformed:ledger_identity")


_MANAGERS_CACHE = {}
_PLUGIN_PREFIX = "zcode-expert-system:"


def _load_managers():
    """`config/categories.json` 的 manager 名集合（懒加载 + 缓存）。

    与 _load_experts 同款语义：读不出返回 None（查不了 ≠ 不存在），
    合法但为空返回 set()。
    """
    if "set" in _MANAGERS_CACHE:
        return _MANAGERS_CACHE["set"]
    names = None
    path = os.path.join(BASE_DIR, "config", "categories.json")
    try:
        with io.open(path, "r", encoding="utf-8-sig") as f:
            data = json.load(f)
    except (OSError, ValueError):
        data = None
    if data is not None:
        names = set()
        if isinstance(data, dict):
            for entry in data.values():
                if isinstance(entry, dict):
                    mgr = str(entry.get("manager") or "").strip()
                    if mgr:
                        names.add(mgr)
    _MANAGERS_CACHE["set"] = names
    return names


def _normalize_agent(agent):
    """剥掉宿主的 `zcode-expert-system:` 限定前缀，得到裸专家名。"""
    value = str(agent or "").strip()
    if value.startswith(_PLUGIN_PREFIX):
        value = value[len(_PLUGIN_PREFIX):]
    return value


def _check_dispatch_subagent_type(ctx, rep, label, rows):
    """M3/audit D3：全部 role 的派发 agent 必须属于白名单。

    白名单 = config/experts.json 专家名 ∪ config/categories.json manager 名
    （audit:428-431）；剥 `zcode-expert-system:` 前缀后精确匹配（audit:438）。
    general-purpose 仅 light 规模降 WARN，其余 FAIL（audit:470）。
    无派发行 SKIP；白名单读不出 FAIL（fail-closed）。
    """
    cid = "S5.DISPATCH_SUBAGENT_TYPE"
    real_rows = [r for r in rows if not r.get("malformed")]
    if not real_rows:
        rep.add(label, "派发子代理类型合规", SKIP,
                "[inapplicable:no_dispatch_rows] 无合法派发行，无从核对",
                id=cid, reason="inapplicable:no_dispatch_rows")
        return
    experts = _load_experts()
    managers = _load_managers()
    if experts is None or managers is None:
        rep.add(label, "派发子代理类型合规", FAIL,
                "[malformed:experts_unreadable] experts/categories 注册表读不出，"
                "白名单无从核对",
                id=cid, reason="malformed:experts_unreadable")
        return
    whitelist = set(experts.keys()) | set(managers)
    light = ctx.get("scale_key") == "light"
    degraded = bool(ctx.get("degraded"))
    hard, soft = [], []
    for r in real_rows:
        raw = (r.get("agent") or "").strip()
        if not raw:
            continue
        agent = _normalize_agent(raw)
        role = (r.get("role") or "").strip()
        if agent.lower() in ORCHESTRATOR_LABELS:
            hard.append("%s 的「%s」是主控自称，不是可派发的专家" % (role, raw))
        elif agent in whitelist:
            continue
        elif agent.lower() in GENERAL_PURPOSE_AGENTS:
            # D8（2026-11-30 老板拍板）：域路由无专家时插件侧保持 fail-closed——
            # 继续 blocking、不派 general-purpose、不落实施锚点。因此这条 soft
            # 不是「插件合法降级」的放行契约，只是对**历史/手写派发行**的容忍
            # （light 规模下机械执行可能由主控自己写下这些行）。新派发不应依赖它。
            if light or degraded:
                soft.append("%s（%s）未绑定域专家（light/degraded 仅容忍历史行，"
                            "建议改派域专家）" % (role, raw))
            else:
                hard.append("%s 用了 %s（仅 light/degraded 允许降级）"
                            % (role, raw))
        else:
            hard.append("%s 的「%s」不在 experts/categories 白名单内"
                        % (role, raw))
    if hard:
        rep.add(label, "派发子代理类型合规", FAIL,
                "[missing:unregistered_subagent] %s" % "；".join(hard[:3]),
                id=cid, reason="missing:unregistered_subagent")
    elif soft:
        rep.add(label, "派发子代理类型合规", WARN,
                "[soft:general_purpose] %s" % "；".join(soft[:3]),
                id=cid, reason="soft:general_purpose")
    else:
        rep.add(label, "派发子代理类型合规", OK,
                "%d 条派发行 agent 均在 experts/categories 白名单内"
                % len(real_rows),
                id=cid)


def _check_s5_dispatches(ctx, rep, label):
    """S5 派发证据：完成任务的 implementer 派发行 / 专家真实性 / 孤儿 report。

    适用范围（判定矩阵）：只对**账本完成集**执法。无 workspace、无账本、
    完成集为空一律 `inapplicable:` SKIP——交付后清理与未开工都不是缺陷。
    light 只降 `general-purpose` 一项为 soft WARN，implementer 缺失仍 FAIL。
    """
    ids = (("S5.DISPATCH_IMPLEMENTER", "实施者派发证据"),
           ("S5.DISPATCH_ORPHAN_REPORT", "report 与派发行一一对应"),
           ("S5.IMPLEMENTER_IS_EXPERT", "实施者是注册表内专家"))

    def skip_all(reason, detail):
        for cid, name in ids:
            rep.add(label, name, SKIP, "[%s] %s" % (reason, detail),
                    id=cid, reason=reason)

    if not ctx.get("workspace") or not os.path.isdir(ctx["workspace"]):
        skip_all("inapplicable:no_workspace",
                 "workspace 不存在或已删（可能已按铁律 11 清理），派发证据无从核对")
        return
    if _workspace_ledger_missing(ctx):
        # workspace 在、brief/report 在、账本不在：删账本不是清理（I3）。
        # 一条 FAIL 说清，其余两项记 blocked，不让检查项凭空消失（M2 同族）。
        rep.add(label, "实施者派发证据", FAIL,
                "[missing:ledger] workspace 存在且已有 brief/report，但 "
                "progress.md 缺失——删掉账本不等于没派发，完成态证据必须可核",
                id="S5.DISPATCH_IMPLEMENTER", reason="missing:ledger")
        for cid, name in ids[1:]:
            rep.add(label, name, SKIP,
                    "[inapplicable:ledger_evidence] 账本缺失"
                    "（已由 S5.DISPATCH_IMPLEMENTER 判 FAIL），本项无从核对",
                    id=cid, reason="inapplicable:ledger_evidence")
        return
    if not ctx["ledger"]:
        skip_all("inapplicable:no_ledger", "无账本，无派发记录可核")
        return
    ltext = read(ctx["ledger"])
    if ltext is None:
        # 账本存在但读不出：整类证据「查不了」→ FAIL（fail-closed）。
        # 与 check_S6 的 S6.INDEPENDENCE 早退同构：一条 FAIL 说清，不造三条噪音。
        rep.add(label, "实施者派发证据", FAIL,
                "[malformed:ledger_unreadable] 账本存在但读不出，派发证据无从核对",
                id="S5.DISPATCH_IMPLEMENTER", reason="malformed:ledger_unreadable")
        return

    completed = _ledger_completed_ids(ltext)
    if not completed:
        skip_all("inapplicable:no_completed_task",
                 "账本无完成行（无 `Task N: complete`），无完成态需要派发证据")
        return

    rows = _parse_dispatches(ltext)
    _check_dispatch_subagent_type(ctx, rep, label, rows)
    impl_rows = [r for r in rows if r.get("role") == "implementer"]
    impl_tasks = set(r["task"] for r in impl_rows)

    # --- S5.DISPATCH_IMPLEMENTER ---
    malformed = [r for r in rows if r.get("malformed")]
    missing = sorted((t for t in completed if t not in impl_tasks),
                     key=_task_sort_key)
    if malformed:
        rep.add(label, "实施者派发证据", FAIL,
                "[malformed:dispatch_line] 派发行缺必需字段（role/agent/category）"
                "或任务号位非法：%s"
                % "; ".join(r["raw"][:70] for r in malformed[:3]),
                id="S5.DISPATCH_IMPLEMENTER", reason="malformed:dispatch_line")
    elif missing:
        rep.add(label, "实施者派发证据", FAIL,
                "[missing:implementer_dispatch] 完成的任务 %s 没有 implementer "
                "派发行——没有派发就没有实施者，「主控自己改码」不得判完成"
                % ",".join(missing),
                id="S5.DISPATCH_IMPLEMENTER", reason="missing:implementer_dispatch")
    else:
        rep.add(label, "实施者派发证据", OK,
                "%d 条 implementer 派发行覆盖完成任务 %s"
                % (len(impl_rows), ",".join(sorted(completed, key=_task_sort_key))),
                id="S5.DISPATCH_IMPLEMENTER")

    # --- S5.DISPATCH_ORPHAN_REPORT ---
    # 两个方向都查：report 存在但没人派发（孤儿）；派发行的 report 指向别的
    # 任务（张冠李戴，同一份 report 不会被两个任务共用）。
    report_files, orphans = [], []
    for fname in sorted(os.listdir(ctx["workspace"])):
        m = re.match(r"^task-([0-9]+)-report\.md$", fname)
        if not m:
            continue
        report_files.append(fname)
        if m.group(1) not in impl_tasks:
            orphans.append(fname)
    mismatched = []
    for r in impl_rows:
        m = re.search(r"task-([0-9]+)-report\.md$", r.get("report") or "")
        if m and m.group(1) != r["task"]:
            mismatched.append("%s→%s" % (r["task"], r.get("report")))
    if mismatched:
        rep.add(label, "report 与派发行一一对应", FAIL,
                "[malformed:report_mismatch] 派发行的 report 指向别的任务：%s"
                % ", ".join(mismatched[:3]),
                id="S5.DISPATCH_ORPHAN_REPORT", reason="malformed:report_mismatch")
    elif orphans:
        rep.add(label, "report 与派发行一一对应", FAIL,
                "[missing:dispatch_for_report] 有 report 却没有对应任务的 implementer "
                "派发行：%s——report 来源不明" % ", ".join(orphans[:3]),
                id="S5.DISPATCH_ORPHAN_REPORT", reason="missing:dispatch_for_report")
    else:
        rep.add(label, "report 与派发行一一对应", OK,
                "%d 份 task-N-report.md 均有 implementer 派发行" % len(report_files),
                id="S5.DISPATCH_ORPHAN_REPORT")

    # --- S5.IMPLEMENTER_IS_EXPERT ---
    if not impl_rows:
        # 没有 implementer 派发行时「是不是注册表专家」无从判定；缺派发本身
        # 已由 S5.DISPATCH_IMPLEMENTER 判 FAIL（rc 已非零），这里不重复判红。
        rep.add(label, "实施者是注册表内专家", SKIP,
                "[inapplicable:no_implementer_dispatch] 无 implementer 派发行，"
                "专家真实性无从核对（缺派发已由 S5.DISPATCH_IMPLEMENTER 判 FAIL）",
                id="S5.IMPLEMENTER_IS_EXPERT",
                reason="inapplicable:no_implementer_dispatch")
        return

    experts = _load_experts()
    if experts is None:
        # 注册表读不出 ≠ 专家不存在（M4）：查不了是 malformed，不是 missing。
        rep.add(label, "实施者是注册表内专家", FAIL,
                "[malformed:experts_unreadable] config/experts.json 读不出，"
                "专家真实性无从核对",
                id="S5.IMPLEMENTER_IS_EXPERT", reason="malformed:experts_unreadable")
        return
    hard, soft = [], []
    for r in impl_rows:
        agent = _normalize_agent(r.get("agent"))
        category = (r.get("category") or "").strip()
        if agent.lower() in ORCHESTRATOR_LABELS:
            hard.append("「%s」是主控自称，不是可派发的专家" % agent)
        elif agent in experts:
            registered = experts[agent]
            if category and registered and category != registered:
                hard.append("%s 的 category=%s 与注册表 %s 不一致"
                            % (agent, category, registered))
        elif agent.lower() in GENERAL_PURPOSE_AGENTS:
            if ctx.get("scale_key") == "light":
                soft.append("%s 未绑定域专家（light 允许，建议改派域专家）" % agent)
            else:
                hard.append("%s 不是注册表专家（仅 light 允许降级）" % agent)
        else:
            hard.append("%s 不在 config/experts.json 注册表内" % agent)

    if hard:
        rep.add(label, "实施者是注册表内专家", FAIL,
                "[missing:implementer_expert] %s" % "；".join(hard[:3]),
                id="S5.IMPLEMENTER_IS_EXPERT", reason="missing:implementer_expert")
    elif soft:
        rep.add(label, "实施者是注册表内专家", WARN,
                "[soft:implementer_general_purpose] %s" % "；".join(soft[:3]),
                id="S5.IMPLEMENTER_IS_EXPERT",
                reason="soft:implementer_general_purpose")
    else:
        rep.add(label, "实施者是注册表内专家", OK,
                "%d 条 implementer 派发行的 agent/category 与注册表一致"
                % len(impl_rows),
                id="S5.IMPLEMENTER_IS_EXPERT")


def check_S5(ctx, rep, wf):
    """每任务产物 + 三元对齐。

    三元对齐的判据从「计数相等」改为「任务号集合相等」（缺陷 #6 的语义层）：
    `references/stage-S3-plan.md:46` 明文允许一个 Task 覆盖多个叶子
    （`1 Task ≥ 1 叶子`），计数相等在这个合法形态下必然假红；
    反过来说，计数相等也证明不了「是同一批任务」。
    只有叶子无数字编号时才退化回计数比较。
    """
    label = gate_label(wf, "S5")

    if not ctx["workspace"]:
        # 交付后 workspace 已按铁律 11 清理属正常态；但「变更未完成 + 无 workspace」
        # 是证据缺失，不能静默。
        ttext = (read(os.path.join(ctx["change_dir"], "tasks.md"))
                 if ctx["change_dir"] and os.path.isdir(ctx["change_dir"]) else None)
        leaves = count_checkboxes(ttext) if ttext is not None else None
        unfinished = leaves and (leaves["todo"] + leaves["other"]) > 0
        if unfinished:
            rep.add(label, "任务产物", FAIL,
                    "[missing:workspace] tasks.md 仍有 %d 项未完成，"
                    "但找不到 .superpowers/sdd/<plan>/；实施证据缺失"
                    % (leaves["todo"] + leaves["other"]),
                    id="S5.WORKSPACE", reason="missing:workspace")
        else:
            rep.add(label, "任务产物", SKIP,
                    "[inapplicable:no_workspace] 无 SDD workspace（可能已按铁律 11 清理）",
                    id="S5.WORKSPACE", reason="inapplicable:no_workspace")
        # 派发证据同样按 inapplicable SKIP（交付后清理是正常终态，不得误红），
        # 但要显式出项——「该查的项凭空消失」与「查过且干净」不是一回事。
        _check_s5_dispatches(ctx, rep, label)
        return

    files = os.listdir(ctx["workspace"]) if os.path.isdir(ctx["workspace"]) else []
    briefs = [f for f in files if re.match(r"task-\d+-brief\.md$", f)]
    reports = [f for f in files if re.match(r"task-\d+-report\.md$", f)]
    # P1-8（中等严格度）：brief/report 数量 ≥ tasks.md 已完成任务数（不强制任务号
    # 一一对应，避免命名歧义误伤）；无已完成项时保持"至少一份"语义。
    ttext = (read(os.path.join(ctx["change_dir"], "tasks.md"))
             if ctx["change_dir"] and os.path.isdir(ctx["change_dir"]) else None)
    done_count = count_checkboxes(ttext)["done"] if ttext is not None else 0
    need = max(done_count, 1)
    if len(briefs) >= need:
        rep.add(label, "任务 brief 已生成", OK,
                "%d 份（已完成 %d 项）" % (len(briefs), done_count), id="S5.BRIEF")
    else:
        rep.add(label, "任务 brief 已生成", FAIL,
                "[missing:brief] brief %d 份 < 需要 %d 份（已完成 %d 项，workspace 存在但产物不足）"
                % (len(briefs), need, done_count),
                id="S5.BRIEF", reason="missing:brief")
    if len(reports) >= need:
        rep.add(label, "实施报告已生成", OK,
                "%d 份（已完成 %d 项）" % (len(reports), done_count), id="S5.REPORT")
    else:
        rep.add(label, "实施报告已生成", FAIL,
                "[missing:report] report %d 份 < 需要 %d 份（已完成 %d 项，workspace 存在但产物不足）"
                % (len(reports), need, done_count),
                id="S5.REPORT", reason="missing:report")

    if ctx["change_dir"] and os.path.isdir(ctx["change_dir"]):
        ttext = read(os.path.join(ctx["change_dir"], "tasks.md"))
        ltext = read(ctx["ledger"]) if ctx["ledger"] else None
        # 证据面显式化（A-9 同族）：tasks.md/账本「存在但读不出」不得静默蒸发——
        # 三元对齐是 S5 的机器承重项，读不出=查不了=FAIL（malformed:*）。
        # ctx["ledger"] 非空已由 run() 用 os.path.exists 保证文件存在，
        # 故 ltext None 即「读不出」；tasks.md 需 os.path.isfile 区分「缺失」与「读不出」。
        if ttext is None and os.path.isfile(os.path.join(ctx["change_dir"], "tasks.md")):
            rep.add(label, "三元对齐：tasks.md 勾选 == ledger complete（INV2/INV6）",
                    FAIL, "[malformed:tasks_unreadable] tasks.md 存在但读不出，"
                    "三元对齐无从核对",
                    id="S5.TRIAD", reason="malformed:tasks_unreadable")
        elif ltext is None and ctx["ledger"]:
            rep.add(label, "三元对齐：tasks.md 勾选 == ledger complete（INV2/INV6）",
                    FAIL, "[malformed:ledger_unreadable] 账本存在但读不出，"
                    "三元对齐无从核对",
                    id="S5.TRIAD", reason="malformed:ledger_unreadable")
        elif ttext is not None and ltext is not None:
            done_ids, n_done, n_no_id = _tasks_done_ids(ttext)
            ledger_ids = _ledger_completed_ids(ltext)

            # 退化条件：**全部**叶子都无编号（A-5 修复）。
            # 原条件是「有一个就退化」，导致文档允许的 `1 Task ≥ N 叶子`
            # 在混入任一无编号叶子时必然假红。
            all_unnumbered = n_done > 0 and n_no_id == n_done
            if all_unnumbered:
                ok = n_done == len(ledger_ids)
                basis = "count"
                detail = "勾选 %d / ledger complete %d（全部叶子无编号，按计数比较）" % (
                    n_done, len(ledger_ids))
            else:
                ok = done_ids == ledger_ids
                basis = "id-set"
                detail = "已完成任务号 %s / ledger complete %s" % (
                    sorted(done_ids), sorted(ledger_ids))
                if n_no_id:
                    detail += "；另有 %d 个无编号叶子未参与比较" % n_no_id

            # 无编号叶子单独出提示：不影响主判据，但留下可操作信息。
            # 这是「把不可判定项显式化」——不改判据，只提示补编号。
            if n_no_id and not all_unnumbered:
                rep.add(label, "叶子编号完整性", WARN,
                        "[soft:unnumbered_leaf] 有 %d 个已勾选叶子没写数字编号，"
                        "未参与任务号比较；建议补成 `- [x] N.M 描述` 以便精确核对"
                        % n_no_id,
                        id="S5.LEAF_NUMBERING", reason="soft:unnumbered_leaf")

            if ok:
                rep.add(label, "三元对齐：tasks.md 勾选 == ledger complete（INV2/INV6）",
                        OK, "%s（basis=%s）" % (detail, basis), id="S5.TRIAD")
            else:
                rep.add(label, "三元对齐：tasks.md 勾选 == ledger complete（INV2/INV6）",
                        FAIL, "[malformed:triad] %s（basis=%s）" % (detail, basis),
                        id="S5.TRIAD", reason="malformed:triad")

    # 派发证据（G5）：完成态必须有 implementer 派发行，专家名必须真实
    _check_s5_dispatches(ctx, rep, label)


def _check_review_identities(ctx, rep, label, ptext, rows):
    """计划 `## Review` 的 implementer / reviewer 身份行（S6.REVIEW_IDENTITIES）。

    只依赖计划文档：账本缺席（`rows is None`）时仍要查，不随账本类检查一起
    蒸发（M1）。身份齐备且有派发行时，与账本 `## Dispatches` 对照（I2）——
    只查「计划写没写」等于不查，写反了照样绿。
    """
    cid = "S6.REVIEW_IDENTITIES"
    name = "审查身份已声明（implementer / reviewer）"
    if ptext is None:
        rep.add(label, name, SKIP,
                "[inapplicable:no_plan] 无计划文档，`## Review` 身份行无从核对",
                id=cid, reason="inapplicable:no_plan")
        return
    identities = _parse_review_identities(ptext)
    missing_keys = [k for k in ("implementer", "reviewer")
                    if not identities.get(k)]
    if missing_keys:
        if ctx.get("scale_key") == "light":
            rep.add(label, name, WARN,
                    "[soft:missing_review_identities] 计划 `## Review` 缺 %s 行"
                    "（light 允许，medium/large/bug 必须写）"
                    % "/".join("%s:" % k for k in missing_keys),
                    id=cid, reason="soft:missing_review_identities")
        else:
            rep.add(label, name, FAIL,
                    "[missing:review_identities] 计划 `## Review` 缺 %s 行——"
                    "身份不落纸就无法核对「谁实施、谁审查」"
                    % "/".join("%s:" % k for k in missing_keys),
                    id=cid, reason="missing:review_identities")
        return

    def agents_of(role):
        seen = []
        for r in (rows or []):
            if r.get("role") != role:
                continue
            agent = _normalize_agent(r.get("agent"))
            if agent and agent not in seen:
                seen.append(agent)
        return seen

    mismatched = []
    if rows is not None:
        impl_agents, rev_agents = agents_of("implementer"), agents_of("reviewer")
        # 只在账本该侧**确有**派发行时对照：该侧零派发已由 S5/S6 对应项判 FAIL；
        # 而 L1（主控自审）本就不要求 reviewer 派发，不能让身份对照变相强制它
        # 伪造一条（I1 的语义不能被 I2 绕回来取消）。
        if impl_agents and identities["implementer"] not in impl_agents:
            mismatched.append("计划 implementer=%s 不在 role=implementer 派发行（%s）中"
                              % (identities["implementer"], ",".join(impl_agents)))
        if rev_agents and identities["reviewer"] not in rev_agents:
            mismatched.append("计划 reviewer=%s 不在 role=reviewer 派发行（%s）中"
                              % (identities["reviewer"], ",".join(rev_agents)))
    if mismatched:
        rep.add(label, name, FAIL,
                "[malformed:identity_mismatch] %s——计划与账本对不上，"
                "「谁实施、谁审查」无从确认" % "；".join(mismatched),
                id=cid, reason="malformed:identity_mismatch")
        return
    rep.add(label, name, OK,
            "implementer=%s / reviewer=%s"
            % (identities["implementer"], identities["reviewer"]),
            id=cid)


def _check_s6_dispatches(ctx, rep, label, ltext, ptext, worst):
    """S6 派发证据：reviewer 派发行 / 与实施者不同人 / L0 必须有独立派发 / 身份行。

    三个账本类检查按证据三态分流：workspace 整删（交付后清理）与未开工 → SKIP；
    workspace 在而 `progress.md` 被删、且已有 brief/report → FAIL missing:ledger
    （删账本不是清理）。身份行只依赖计划文档，**不随账本缺席蒸发**——
    四项检查永远各出一项。
    """
    ledger_ids = (("S6.REVIEWER_DISPATCH", "审查者派发证据（G6）"),
                  ("S6.REVIEWER_DIFFERENT_EXPERT", "审查者与实施者非同人"),
                  ("S6.L0_REQUIRES_DISPATCH", "L0 必须有独立审查派发"))

    # 账本类证据统一结论：gate 非 None 时三项全按此结论出项。
    gate = None   # (status, reason, detail)
    if not ctx.get("workspace") or not os.path.isdir(ctx["workspace"]):
        gate = (SKIP, "inapplicable:no_workspace",
                "workspace 不存在或已删（可能已按铁律 11 清理），派发证据无从核对")
    elif _workspace_ledger_missing(ctx):
        # 本 workspace 的账本被删（brief/report 还在）：不许拿别的 workspace
        # 的账本顶替，也不许当成「已清理」——直接判证据缺失（I3）。
        gate = (FAIL, "missing:ledger",
                "workspace 存在且已有 brief/report，但 progress.md 缺失——"
                "删掉账本不等于没派发，完成态证据必须可核")
    elif not ctx["ledger"]:
        gate = (SKIP, "inapplicable:no_ledger", "无账本，无派发记录可核")
    elif ltext is None:
        gate = (FAIL, "malformed:ledger_unreadable",
                "账本存在但读不出，审查派发证据无从核对")
    elif not _ledger_completed_ids(ltext):
        gate = (SKIP, "inapplicable:no_completed_task",
                "账本无完成行（无 `Task N: complete`），无完成态需要审查派发证据")

    if gate is not None:
        status, reason, detail = gate
        for cid, name in ledger_ids:
            if status == FAIL and cid == "S6.REVIEWER_DISPATCH":
                rep.add(label, name, FAIL, "[%s] %s" % (reason, detail),
                        id=cid, reason=reason)
            elif status == FAIL:
                rep.add(label, name, SKIP,
                        "[inapplicable:ledger_evidence] 账本证据不可用"
                        "（已由 S6.REVIEWER_DISPATCH 判 FAIL），本项无从核对",
                        id=cid, reason="inapplicable:ledger_evidence")
            else:
                rep.add(label, name, SKIP, "[%s] %s" % (reason, detail),
                        id=cid, reason=reason)
        _check_review_identities(ctx, rep, label, ptext, None)
        return

    rows = _parse_dispatches(ltext)
    rev_rows = [r for r in rows if r.get("role") == "reviewer"]
    impl_rows = [r for r in rows if r.get("role") == "implementer"]

    # --- S6.REVIEWER_DISPATCH ---
    # 只有真的声明 L0 才要求 reviewer 派发行（I1）：L1 声称的是「主控自审」，
    # 本来就没有独立子代理可派，逼它伪造一条 reviewer 行才是错的门禁。
    if worst is None:
        rep.add(label, "审查者派发证据（G6）", SKIP,
                "[inapplicable:no_independence] 独立性标记缺失，是否声称独立审查"
                "无从判定（已由 S6.INDEPENDENCE 判 FAIL）",
                id="S6.REVIEWER_DISPATCH", reason="inapplicable:no_independence")
    elif worst != "L0":
        rep.add(label, "审查者派发证据（G6）", SKIP,
                "[inapplicable:not_l0] 声明级别 %s，未声称独立子代理审查"
                "（L1 降级的留痕由 S6.RULINGS 核）" % worst,
                id="S6.REVIEWER_DISPATCH", reason="inapplicable:not_l0")
    elif rev_rows:
        rep.add(label, "审查者派发证据（G6）", OK,
                "%d 条 reviewer 派发行" % len(rev_rows), id="S6.REVIEWER_DISPATCH")
    else:
        rep.add(label, "审查者派发证据（G6）", FAIL,
                "[missing:reviewer_dispatch] `independence: L0` 却有完成任务 %s，"
                "没有任何 reviewer 派发行——完成态缺审查派发证据"
                % ",".join(sorted(_ledger_completed_ids(ltext), key=_task_sort_key)),
                id="S6.REVIEWER_DISPATCH", reason="missing:reviewer_dispatch")

    # --- S6.REVIEWER_DIFFERENT_EXPERT ---
    # 判据是**身份**（同名＝同一席专家，I1：subagent_type 不得与实施者相同）。
    # 先做 reviewer 行的注册表反查（I4）：agent 必须真实存在、category 必须与
    # 注册表一致——否则「改一个 category」就能把自审说成异域审查。
    rev_cat = {}
    for r in rev_rows:
        agent = _normalize_agent(r.get("agent"))
        if agent:
            rev_cat.setdefault(agent, (r.get("category") or "").strip())
    impl_cat = {}
    for r in impl_rows:
        agent = _normalize_agent(r.get("agent"))
        if agent:
            impl_cat.setdefault(agent, (r.get("category") or "").strip())

    experts = _load_experts()
    registered_same = sorted(set(rev_cat) & set(impl_cat) & set(experts or ()))
    reviewer_unknown, reviewer_mismatch, reviewer_general_soft = [], [], []
    for agent, category in sorted(rev_cat.items()):
        if agent.lower() in ORCHESTRATOR_LABELS:
            reviewer_unknown.append("「%s」是主控自称，不是可派发的专家" % agent)
        elif experts and agent in experts:
            registered = experts[agent]
            if category and registered and category != registered:
                reviewer_mismatch.append("%s 的 category=%s 与注册表 %s 不一致"
                                         % (agent, category, registered))
        elif agent.lower() in GENERAL_PURPOSE_AGENTS:
            if ctx.get("scale_key") == "light":
                reviewer_general_soft.append(
                    "%s 未绑定域专家（light 允许，建议改派域专家）" % agent)
            else:
                reviewer_unknown.append(
                    "%s 不是注册表专家（仅 light 允许降级）" % agent)
        elif experts is None:
            # 注册表读不出：不是「不在册」，是查不了（M4 同族）。
            reviewer_unknown.append("%s 的注册表资格无从核对（experts 读不出）" % agent)
        else:
            reviewer_unknown.append("%s 不在 config/experts.json 注册表内" % agent)

    if not rev_cat:
        rep.add(label, "审查者与实施者非同人", SKIP,
                "[inapplicable:missing_reviewer_dispatch] 没有任何 reviewer 派发行，"
                "同人判据无从核对（缺派发已由对应检查项判 FAIL）",
                id="S6.REVIEWER_DIFFERENT_EXPERT",
                reason="inapplicable:missing_reviewer_dispatch")
    elif registered_same:
        # 注册表专家名→域是 1:1，自述 category 改不动事实（C1）：
        # 同名即同一席专家自审，无视自述 category 一律 FAIL。
        rep.add(label, "审查者与实施者非同人", FAIL,
                "[forbidden:reviewer_same_as_implementer] reviewer 与 implementer "
                "是同一位注册表专家：%s——自己审查自己，独立性不成立"
                % ", ".join(registered_same[:3]),
                id="S6.REVIEWER_DIFFERENT_EXPERT",
                reason="forbidden:reviewer_same_as_implementer")
    elif experts is None:
        rep.add(label, "审查者与实施者非同人", FAIL,
                "[malformed:experts_unreadable] config/experts.json 读不出，"
                "reviewer 行无从反查（agent 真实性 / category 一致性都查不了）",
                id="S6.REVIEWER_DIFFERENT_EXPERT",
                reason="malformed:experts_unreadable")
    elif reviewer_unknown:
        rep.add(label, "审查者与实施者非同人", FAIL,
                "[missing:reviewer_expert] reviewer 行不是可派发的注册表专家：%s"
                % "；".join(reviewer_unknown[:3]),
                id="S6.REVIEWER_DIFFERENT_EXPERT", reason="missing:reviewer_expert")
    elif reviewer_mismatch:
        rep.add(label, "审查者与实施者非同人", FAIL,
                "[malformed:reviewer_category_mismatch] %s——自述 category 改不动"
                "注册表事实，按注册表判定" % "；".join(reviewer_mismatch[:3]),
                id="S6.REVIEWER_DIFFERENT_EXPERT",
                reason="malformed:reviewer_category_mismatch")
    elif not impl_cat:
        rep.add(label, "审查者与实施者非同人", SKIP,
                "[inapplicable:missing_implementer_dispatch] 没有 implementer "
                "派发行，同人判据无从核对（缺派发已由对应检查项判 FAIL）",
                id="S6.REVIEWER_DIFFERENT_EXPERT",
                reason="inapplicable:missing_implementer_dispatch")
    elif reviewer_general_soft:
        rep.add(label, "审查者与实施者非同人", WARN,
                "[soft:reviewer_general_purpose] %s"
                % "；".join(reviewer_general_soft[:3]),
                id="S6.REVIEWER_DIFFERENT_EXPERT",
                reason="soft:reviewer_general_purpose")
    else:
        # 判据是**身份**（注册表专家同名已在上面拦掉）：
        #   同名 + 非注册表 agent + 明确不同域 → 允许但 WARN
        #   同名 + 同域（或任一域缺失，无法证明不同）→ FAIL
        #   异名 + 同域 → 允许但 WARN soft:same_domain_review（异域审查更优）
        same_name_hard, same_name_soft = [], []
        for agent in sorted(rev_cat):
            if agent not in impl_cat:
                continue
            if agent.lower() in GENERAL_PURPOSE_AGENTS:
                # 非注册表 agent 没有可信的 category 背书，无法证明“不同域”。
                same_name_hard.append(agent)
                continue
            reviewer_category, impler_category = rev_cat[agent], impl_cat[agent]
            if reviewer_category and impler_category \
                    and reviewer_category != impler_category:
                same_name_soft.append("%s（%s vs %s）"
                                      % (agent, impler_category, reviewer_category))
            else:
                same_name_hard.append(agent)
        same_domain = []
        for reviewer_agent, reviewer_category in sorted(rev_cat.items()):
            if reviewer_agent in impl_cat or not reviewer_category:
                continue
            for impler_agent, impler_category in sorted(impl_cat.items()):
                if reviewer_category == impler_category:
                    same_domain.append("%s↔%s（%s）" % (reviewer_agent, impler_agent,
                                                      reviewer_category))
        if same_name_hard:
            rep.add(label, "审查者与实施者非同人", FAIL,
                    "[forbidden:reviewer_same_as_implementer] reviewer 与 implementer "
                    "是同一位专家：%s——自己审查自己，独立性不成立"
                    % ", ".join(same_name_hard[:3]),
                    id="S6.REVIEWER_DIFFERENT_EXPERT",
                    reason="forbidden:reviewer_same_as_implementer")
        elif same_name_soft or same_domain:
            rep.add(label, "审查者与实施者非同人", WARN,
                    "[soft:same_domain_review] 审查与实施的席位同域或同名跨域，"
                    "建议改派异域专家：%s"
                    % ", ".join((same_name_soft + same_domain)[:3]),
                    id="S6.REVIEWER_DIFFERENT_EXPERT",
                    reason="soft:same_domain_review")
        else:
            rep.add(label, "审查者与实施者非同人", OK,
                    "reviewer=%s / implementer=%s"
                    % (",".join(sorted(rev_cat)), ",".join(sorted(impl_cat))),
                    id="S6.REVIEWER_DIFFERENT_EXPERT")

    # --- S6.L0_REQUIRES_DISPATCH ---
    if worst is None:
        rep.add(label, "L0 必须有独立审查派发", SKIP,
                "[inapplicable:no_independence] 独立性标记缺失，L0 声明无从判定"
                "（已由 S6.INDEPENDENCE 判 FAIL）",
                id="S6.L0_REQUIRES_DISPATCH", reason="inapplicable:no_independence")
    elif worst != "L0":
        rep.add(label, "L0 必须有独立审查派发", SKIP,
                "[inapplicable:not_l0] 声明级别 %s，未声称独立子代理审查" % worst,
                id="S6.L0_REQUIRES_DISPATCH", reason="inapplicable:not_l0")
    elif not rev_rows:
        rep.add(label, "L0 必须有独立审查派发", FAIL,
                "[missing:reviewer_dispatch] `independence: L0` 却没有任何 reviewer "
                "派发行——L0（独立子代理审查）声明不成立",
                id="S6.L0_REQUIRES_DISPATCH", reason="missing:reviewer_dispatch")
    else:
        independent = []
        for r in rev_rows:
            agent = _normalize_agent(r.get("agent"))
            if agent and agent.lower() not in ORCHESTRATOR_LABELS:
                independent.append(agent)
        if not independent:
            rep.add(label, "L0 必须有独立审查派发", FAIL,
                    "[forbidden:l0_self_review] reviewer 派发行的 agent 是主控自称"
                    "（%s）——主控自己审查不得标 L0"
                    % ",".join(sorted({_normalize_agent(r.get("agent"))
                                       for r in rev_rows})[:3]),
                    id="S6.L0_REQUIRES_DISPATCH", reason="forbidden:l0_self_review")
        elif experts is None:
            rep.add(label, "L0 必须有独立审查派发", FAIL,
                    "[malformed:experts_unreadable] config/experts.json 读不出，"
                    "L0 的 reviewer 资格无从核对",
                    id="S6.L0_REQUIRES_DISPATCH", reason="malformed:experts_unreadable")
        else:
            unknown = [a for a in independent
                       if a not in experts]
            if unknown:
                rep.add(label, "L0 必须有独立审查派发", FAIL,
                        "[missing:reviewer_expert] L0 的 reviewer 不在 "
                        "config/experts.json 注册表内：%s" % ", ".join(sorted(set(unknown))[:3]),
                        id="S6.L0_REQUIRES_DISPATCH", reason="missing:reviewer_expert")
            else:
                rep.add(label, "L0 必须有独立审查派发", OK,
                        "reviewer 派发行：%s" % ", ".join(sorted(set(independent))[:3]),
                        id="S6.L0_REQUIRES_DISPATCH")

    # --- S6.REVIEW_IDENTITIES（含与账本派发行的对照）---
    _check_review_identities(ctx, rep, label, ptext, rows)


_RULING_LINE_RE = re.compile(
    r"^[ \t]*(?:[-*+][ \t]+)?Ruling[ \t]*[:：][ \t]*(.*)$", re.M)


def _ruling_is_meaningful(rest):
    """Ruling 是否满足固定三段格式（决断 — 理由 — 错了的代价），P0-5。

    旧实现只校验 `Ruling:` 前缀，模板里的示例占位行（甚至是三行示例）
    都会被当成「降级已留痕」。现在要求至少三段、每段剥掉 `<...>` 占位后
    仍有非占位内容。

    P0-5 第三轮：①中文双破折号（`——`）先归一为单 `—`，再按「两侧带空格」
    的 `—`/`-` 切分——`a-b-c` 这类无空格 slug 不会被误切成三段；
    ②编号式模板占位（`决断 1`/`理由 1`/`若错了的代价 1`）判非真实内容。

    P0-5 第四轮：上一轮只把 `——` 归一成单 `—`，但切分要求两侧带空格，
    中文标准排版恰恰不带空格 → 整段切不开判 False。改为归一化阶段就把
    多字符破折号替换成**带空格的单 em dash**，再走既有切分：
      ① `—{2,}`（中文 `——` / 连续 em dash，带不带空格都收）；
      ② 单个无空格 `—`（`用Redis—多实例共享—成本`）——中文单破折号同样常不带
         空格，一并归一；单个 `—` 无空格在日常文本里没有别的语义；
      ③ ASCII `-{2,}`（`--`）——`-` 与 `—` 字符不同，与 ①② 互不干扰，
         顺序无依赖，但按「先 em dash 家族、后 ASCII」书写便于阅读。
    **不归一**单个 ASCII `-`：`a-b-c` 这类 slug 必须保持 False。

    P2 遗留修复 4：任一段是**纯连接词**（因为/所以/因此/…/同上/同前，压紧
    标点后整段相等）→ False。上一轮只查「非空 / 非占位词 / 非编号模板占位」，
    `x — 因为 — y` 的三段都有内容、长度够 → 假绿；`_bug_line_is_evidence`
    早已用 `_BUG_CONNECTIVE_RE` 拒绝这类残渣，Ruling 侧补同一条规则。
    （正则与判定顺序均不变，只是在逐段循环里多一条拒绝项。）
    """
    text = rest or ""
    # ① em dash 连续（`——` / `—-`…）
    text = re.sub(r"\s*—{2,}\s*", " — ", text)
    # ② 单个 em dash（含已带空格的幂等归一）
    text = re.sub(r"\s*—\s*", " — ", text)
    # ③ ASCII 双连字符（单个 `-` 不动，保护 slug）
    text = re.sub(r"\s*-{2,}\s*", " — ", text)
    parts = [p.strip() for p in re.split(r"\s+(?:—+|-)\s+", text)]
    if len(parts) < 3:
        return False
    for part in parts:
        part = _ANGLE_PLACEHOLDER_RE.sub(" ", part)
        part = re.sub(r"^[\s\-–—:：，,]+|[\s\-–—:：，,]+$", "", part)
        if not part or BUG_PLACEHOLDER_RE.match(part):
            return False
        if _BUG_TEMPLATE_PLACEHOLDER_RE.match(part):
            return False
        # P2 遗留修复 4：纯连接词段（`x — 因为 — y`）不是决断/理由/代价。
        # 按压紧标点后的形态比对，`因为。` 这类带尾标点的残渣同样拒绝。
        if _BUG_CONNECTIVE_RE.match(_BUG_COMPACT_RE.sub("", part)):
            return False
    return True


def _has_meaningful_ruling(body):
    """段内是否存在至少一条合规 Ruling 行。"""
    return any(_ruling_is_meaningful(m.group(1))
               for m in _RULING_LINE_RE.finditer(body or ""))


def check_S6(ctx, rep, wf):
    """审查独立性标记 + Rulings / Review 段。

    independence 是**全流程唯一硬性交付禁止项**（L2 = 禁止交付），
    所以取值策略必须偏保守：文本顺序不是契约，账本是「裁决 + 讨论 + 历史」
    混写的自由文本，无法机械判定哪句是最终结论。取**最坏值**——
    它单调且有界，只能造成假红（清掉一行即可），不可能造成假绿（禁止交付项失效）。

    旧实现用 `re.search` 取**首个**匹配，于是「independence: L0 设想」这几个字
    就能把末位的 L2 洗白——实测判 `[ OK ] 级别 L0`。
    """
    label = gate_label(wf, "S6")

    # review-<N>.md 的存在性（P9 复审收口：本项前置——后面的 INDEPENDENCE
    # FAIL/SKIP 早退路径不得吞掉它，报告完整性）：config/workflow.json S6
    # artifacts 声明 required:true，旧实现从不列 workspace 目录 → 声明无人
    # 消费（实测满绿假绿）。硬约束（A-14 裁决）：workspace 已删必须
    # inapplicable——交付后跨阶段核对不能因 workspace 清理而假红。
    workspace = ctx.get("workspace") or ""
    if not workspace or not os.path.isdir(workspace):
        rep.add(label, "审查报告 review-<N>.md", SKIP,
                "[inapplicable:no_workspace] workspace 不存在或已删，审查报告无从核对",
                id="S6.REVIEW_REPORT", reason="inapplicable:no_workspace")
    else:
        reviews = sorted(f for f in os.listdir(workspace)
                         if re.match(r"^review-[0-9]+\.md$", f))
        if reviews:
            rep.add(label, "审查报告 review-<N>.md", OK, ", ".join(reviews[:3]),
                    id="S6.REVIEW_REPORT")
        else:
            rep.add(label, "审查报告 review-<N>.md", FAIL,
                    "[missing:review_report] workspace 存在但零个 review-<N>.md"
                    "（config/workflow.json S6 声明 required:true）",
                    id="S6.REVIEW_REPORT", reason="missing:review_report")

    ltext = read(ctx["ledger"]) if ctx["ledger"] else None
    ptext = read(ctx["plan"]) if ctx["plan"] else None

    # 证据三态（A-9 同族）：「没有证据」才能 SKIP；「有证据但读不出」是
    # Q2 失败 → FAIL。混同会让独立性核验（L2 = 禁止交付的唯一硬项）
    # 被静默归为「不该查」。
    #
    # 这两条分支**不再早退**（M2）：独立性标记查不了，不等于派发证据与
    # 计划侧身份行也不该查——四项 S6 派发检查必须各出一项。
    order = {"L0": 0, "L1": 1, "L2": 2}
    marker = re.compile(r"independence\s*[:：]\s*(L[012])\b", re.I)
    worst = None
    if ctx["ledger"] and ltext is None:
        rep.add(label, "审查独立性标记 L0/L1/L2", FAIL,
                "[malformed:ledger_unreadable] 账本存在但读不出，独立性标记无从核验",
                id="S6.INDEPENDENCE", reason="malformed:ledger_unreadable")
    # SKIP 仅限「证据确实不存在」（计划 Task 6 第 3 条，P9 复审 🟡 收口）：
    # ctx 里声明了 plan 但读不出 ≠ 没有证据——「声明了却查不出」按
    # missing:independence 落 FAIL（fail-closed），不把「查不了」印成「不该查」。
    elif not ctx["ledger"] and not ctx["plan"]:
        rep.add(label, "审查独立性标记 L0/L1/L2", SKIP,
                "[inapplicable:no_evidence] 无账本与计划，无从核验独立性",
                id="S6.INDEPENDENCE", reason="inapplicable:no_evidence")
    else:
        hits = []  # [(来源, 级别)]
        for src, txt in (("ledger", ltext), ("plan", ptext)):
            if txt is None:
                continue
            # 标记取值：剥引用（行内代码 / 表格行），但**保留围栏内容**——
            # templates/plan-sections.md 规定 ## Review 的内容就写在 ```markdown 里。
            whole = marker.findall(strip_quoted_markers(txt))
            # 优先只认 ## Review 段内的标记；段内没有才回退到全文（遗留写法）
            body = section_body(txt, "Review", keep_fences=True)
            in_section = marker.findall(strip_quoted_markers(body)) if body is not None else []
            for lvl in (in_section or whole):
                hits.append((src, lvl.upper()))

        if not hits:
            rep.add(label, "审查独立性标记 L0/L1/L2", FAIL,
                    "[missing:independence] 未找到 independence 标记——"
                    "L2（无审查）禁止交付，缺标记等同未审查",
                    id="S6.INDEPENDENCE", reason="missing:independence")
        else:
            worst_src, worst = max(hits, key=lambda h: order[h[1]])
            all_hits = ",".join("%s:%s" % (s, l) for s, l in hits)
            if worst == "L2":
                rep.add(label, "审查独立性标记 L0/L1/L2", FAIL,
                        "[forbidden:independence_l2] 级别 L2（无审查，禁止交付）；"
                        "全部标记：%s（取最坏值）" % all_hits,
                        id="S6.INDEPENDENCE", reason="forbidden:independence_l2")
            else:
                rep.add(label, "审查独立性标记 L0/L1/L2", OK,
                        "级别 %s（来源 %s；全部标记：%s）" % (worst, worst_src, all_hits),
                        id="S6.INDEPENDENCE")

    if ptext is not None:
        if light_wants(ctx, "S6", "rulings"):
            # 段存在性按剥围栏判断（模板示例不得冒充）；Ruling 行按保留围栏
            # 判断——templates/plan-sections.md 规定段内容写在 ```markdown 里。
            has_rulings = has_section(ptext, "Rulings")
            rulings_body = (section_body(ptext, "Rulings", keep_fences=True)
                            if has_rulings else None)
            has_ruling_lines = bool(rulings_body) and bool(
                _RULING_LINE_RE.search(rulings_body))
            has_ruling = bool(rulings_body) and _has_meaningful_ruling(
                rulings_body)
            if rulings_body is None:
                # L1 = 主控自审降级。降级本身允许，但**必须留裁决**——
                # 没有 Ruling 行就没有任何痕迹说明「为什么不是独立审查」。
                if worst == "L1":
                    rep.add(label, "Rulings 已持久化到计划文档", FAIL,
                            "[missing:rulings_l1] independence: L1（主控自审降级）"
                            "却没有 `## Rulings` 段与 `Ruling:` 行——降级无留痕",
                            id="S6.RULINGS", reason="missing:rulings_l1")
                else:
                    rep.add(label, "Rulings 已持久化到计划文档", WARN,
                            "[soft:missing_rulings] 计划文档缺 `## Rulings` 段——"
                            "删 workspace 后决策永久丢失",
                            id="S6.RULINGS", reason="soft:missing_rulings")
            elif has_ruling_lines and not has_ruling:
                # P0-5 返工：只要写了 `Ruling:` 行，就必须是真实三段。
                # 旧实现只在 L1 下校验 meaningful——L0 + 模板占位
                # （<决断 1> — <理由 1> — <若错了的代价 1>）直接 OK。
                rep.add(label, "Rulings 已持久化到计划文档", FAIL,
                        "[malformed:rulings_template] `## Rulings` 段含 "
                        "`Ruling:` 行，但没有任何一条是真实三段"
                        "（`决断 — 理由 — 若错了的代价`）——尖括号占位或"
                        "不足三段不算留痕",
                        id="S6.RULINGS", reason="malformed:rulings_template")
            elif not has_ruling_lines and worst == "L1":
                rep.add(label, "Rulings 已持久化到计划文档", FAIL,
                        "[missing:rulings_l1] independence: L1（主控自审降级）"
                        "但 `## Rulings` 段没有任何 `Ruling:` 行——降级无留痕",
                        id="S6.RULINGS", reason="missing:rulings_l1")
            elif not has_ruling_lines:
                rep.add(label, "Rulings 已持久化到计划文档", WARN,
                        "[soft:empty_rulings] `## Rulings` 段存在但没有 "
                        "`Ruling:` 行——决策未落纸（删 workspace 后不可追）。"
                        "若本次有降级裁决，请补"
                        "`Ruling: 决断 — 理由 — 错了的代价`",
                        id="S6.RULINGS", reason="soft:empty_rulings")
            else:
                rep.add(label, "Rulings 已持久化到计划文档", OK, "", id="S6.RULINGS")

        # 段存在 ≠ 结论已写：必须看到结论载体（spec/quality/三态/independence）
        #
        # 注意 section_body 只取「## Review」到下一个同级标题之间的正文。
        # 若结论写在 `## Review` 下的子标题（`### 批次 P0 审查结论`）里，
        # 那仍在同一段内，会被正常读取；但如果文档把结论写在别的二级段
        # （例如 `## Integration Verification`）里，就不该算「Review 段有结论」。
        body = section_body(ptext, "Review", keep_fences=True)
        if body is None:
            # 退一步：全文里是否有 Review 类承载段（`## Review（…）` 已被
            # _section_re 覆盖，这里只处理「结论段换了标题」的宽松情形）
            rep.add(label, "审查结论已持久化", WARN,
                    "[soft:missing_review_section] 计划文档缺 `## Review` 段"
                    "（注意 `## Review Focus` 不算）",
                    id="S6.REVIEW", reason="soft:missing_review_section")
        else:
            # P0-5：结论载体必须有真实取值。官方模板把取值写成
            # `<✅ SPEC-OK | ❌ SPEC-FAIL>` / `quality: <APPROVED | ...>`；
            # 旧实现只认 `quality:` 前缀、裸词又命中占位枚举，整份模板被
            # 判「有结论」。先剥尖括号占位，再要求 quality 后跟具体结论值。
            carrier_text = _ANGLE_PLACEHOLDER_RE.sub(
                " ", strip_quoted_markers(body))
            carriers = re.findall(
                r"spec\s*[:：]\s*(?:✅|❌)"
                r"|quality\s*[:：]\s*(?:APPROVED|NEEDS_FIX|BLOCKED)\b"
                r"|(?<![A-Za-z_])(?:APPROVED|NEEDS_FIX|BLOCKED)\b"
                r"|independence\s*[:：]\s*L[012]\b", carrier_text, re.I)
            if carriers:
                rep.add(label, "审查结论已持久化", OK,
                        "%d 处结论载体" % len(carriers), id="S6.REVIEW")
            else:
                rep.add(label, "审查结论已持久化", WARN,
                        "[soft:review_section_empty] `## Review` 段存在但无结论载体"
                        "（需 spec ✅/❌、quality、三态或 independence）",
                        id="S6.REVIEW", reason="soft:review_section_empty")

    # 派发证据（G6）：L0 必须有 reviewer 派发行，且审查者不得是实施者本人
    _check_s6_dispatches(ctx, rep, label, ltext, ptext, worst)


def check_S7(ctx, rep, wf):
    label = gate_label(wf, "S7")
    text = read(ctx["plan"]) if ctx["plan"] else None
    if not ctx["plan"]:
        rep.add(label, "集成后重测记录", FAIL,
                "[unverifiable:plan_required] 该规模下 S7 不被裁剪，必须提供 --plan",
                id="S7.INTEGRATION", reason="unverifiable:plan_required")
        return
    if text is None:
        # 提供了但读不出 ≠ 没提供（A-9 同族，对齐 check_S3 先例）。
        rep.add(label, "集成后重测记录", FAIL,
                "[malformed:plan_unreadable] 无法读取 %s" % ctx["plan"],
                id="S7.INTEGRATION", reason="malformed:plan_unreadable")
        return
    if has_section(text, "Integration Verification"):
        rep.add(label, "集成后重测已记录", OK, "", id="S7.INTEGRATION")
    else:
        rep.add(label, "集成后重测已记录", FAIL,
                "[missing:integration_verification] 计划文档缺 "
                "`## Integration Verification`——不得沿用集成前结果",
                id="S7.INTEGRATION", reason="missing:integration_verification")


def _line_is_parked(line):
    """单行是否构成 PARKED 残留证据（复核修正：表格行也要认）。

    排除：引用说明行（`>` 开头）、粗体说明行、模板文案「尤其不能省」。
    表格行按单元格判定——`| 2 | … | PARKED | - |` 的 Status 单元格命中即算；
    非表格行保留原判定（`|` 少于 2 个且含 PARKED）。
    """
    s = line.strip()
    if "PARKED" not in s.upper():
        return False
    if s.startswith(">") or "**" in s or "尤其不能省" in s:
        return False
    if s.startswith("|"):
        cells = [c.strip().strip("`*_ ") for c in s.strip("|").split("|")]
        return any(re.match(r"^PARKED\b", c, re.I) for c in cells)
    return s.count("|") < 2


def check_S8(ctx, rep, wf):
    """归档条件：只认 x/X，且不能有 PARKED 残留。

    这里的核心修复是**不再提前 `return`**：tasks.md 解析不出勾选框
    不等于「本阶段不适用」，而是格式非法——必须 FAIL，且
    PARKED / 主 spec / 归档目录三项检查仍要照常执行。
    旧实现在 total==0 时 `return`，一次格式问题就能让归档门禁整段消失。
    """
    label = gate_label(wf, "S8")
    if not ctx["change_dir"] or not os.path.isdir(ctx["change_dir"]):
        rep.add(label, "归档条件", SKIP,
                "[inapplicable:no_change] 无变更目录，归档条件无从核对",
                id="S8.ARCHIVE_GATE", reason="inapplicable:no_change")
        return

    tpath = os.path.join(ctx["change_dir"], "tasks.md")
    ttext = read(tpath)
    if ttext is None:
        rep.add(label, "completedTasks == totalTasks（只认 x/X）", FAIL,
                "[missing:tasks_md] 变更目录存在但读不到 tasks.md",
                id="S8.COUNT", reason="missing:tasks_md")
    else:
        c = count_checkboxes(ttext)
        total = c["done"] + c["todo"] + c["other"]
        if total == 0:
            styles = detect_bullet_styles(ttext)
            rep.add(label, "completedTasks == totalTasks（只认 x/X）", FAIL,
                    "[malformed:tasks_md] tasks.md 存在但解析不到任何勾选框；"
                    "识别到的列表符：%s（支持 -, *, +, 1./1)）"
                    % (",".join(styles) if styles else "无"),
                    id="S8.COUNT", reason="malformed:tasks_md")
        else:
            all_done = c["todo"] == 0 and c["other"] == 0
            detail = "%d/%d 完成；未完成 %d；异形标记 %d" % (
                c["done"], total, c["todo"], c["other"])
            if all_done:
                rep.add(label, "completedTasks == totalTasks（只认 x/X）", OK,
                        detail, id="S8.COUNT")
            else:
                rep.add(label, "completedTasks == totalTasks（只认 x/X）", FAIL,
                        "[malformed:incomplete] " + detail, id="S8.COUNT",
                        reason="malformed:incomplete")

    # PARKED：优先读 .status.json（与 openspec_engine.py archive-change 一致），
    # 退化到账本正则检查（保留对旧项目的兼容）。
    #
    # P1-4：两处口径统一——**任一**出现 PARKED 即判 FAIL。旧实现在
    # .status.json 存在且 parked=false 时直接 OK，不查账本，账本中真实
    # 存在的 PARKED 任务被漏判，违反 W8「PARKED 默认禁归档」。
    # openspec_engine.py archive-change 只读 .status.json（无账本上下文），
    # 本检查器有账本，故在 .status.json 未标记时仍以账本兜底，两工具
    # 对「已标记」的判定一致，对「账本残留」由本检查器补位。
    status_path = os.path.join(ctx["change_dir"], ".status.json")
    status_text = read(status_path)
    parked_from_status = False
    status_corrupt = False
    if status_text is not None:
        try:
            status = json.loads(status_text)
        except (json.JSONDecodeError, ValueError):
            # M3 修复：损坏的 .status.json 必须产 malformed FAIL，不得静默置 {} 放行
            # （W8：PARKED 默认禁归档；元数据损坏时无法确认，必须显式告警）
            status_corrupt = True
            status = {}
        parked_from_status = _status_flag(status, "parked", "PARKED")
    if status_corrupt:
        rep.add(label, "无 PARKED 残留（W8）", FAIL,
                "[malformed:status_json] .status.json 存在但无法解析——"
                "无法确认是否有 PARKED 残留，须修复元数据",
                id="S8.PARKED", reason="malformed:status_json")
    elif parked_from_status:
        rep.add(label, "无 PARKED 残留（W8）", FAIL,
                "[forbidden:parked] .status.json 中 parked=true——默认禁归档，须迁出到新 change",
                id="S8.PARKED", reason="forbidden:parked")
    elif ctx["ledger"] is None:
        # .status.json 未标记 parked 且无账本：以 .status.json 为准（若无则
        # 无法确认，显式 WARN 而非静默 OK）
        if status_text is None:
            rep.add(label, "无 PARKED 残留（W8）", WARN,
                    "[soft:no_ledger] 无账本且无 .status.json，无法确认是否有 PARKED 残留",
                    id="S8.PARKED", reason="soft:no_ledger")
        else:
            rep.add(label, "无 PARKED 残留（W8）", OK, "", id="S8.PARKED")
    else:
        # .status.json 未标记 parked：查账本兜底
        ltext = read(ctx["ledger"])
        if ltext is None:
            rep.add(label, "无 PARKED 残留（W8）", FAIL,
                    "[malformed:ledger_unreadable] 账本存在但读不出，「无残留」无法证明",
                    id="S8.PARKED", reason="malformed:ledger_unreadable")
        elif ltext == "":
            rep.add(label, "无 PARKED 残留（W8）", WARN,
                    "[soft:ledger_empty] 账本存在但为空（无身份行），证明力不完整",
                    id="S8.PARKED", reason="soft:ledger_empty")
        else:
            # 复核修正：表格行按单元格判定（Tasks 表 Status=PARKED 必须抓到），
            # 非表格行保留原判定；模板说明行/引用行仍排除。
            parked = sum(1 for line in ltext.splitlines()
                         if _line_is_parked(line))
            if parked == 0:
                rep.add(label, "无 PARKED 残留（W8）", OK, "", id="S8.PARKED")
            else:
                rep.add(label, "无 PARKED 残留（W8）", FAIL,
                        "[forbidden:parked] %d 处 parked——默认禁归档，须迁出到新 change"
                        % parked, id="S8.PARKED", reason="forbidden:parked")

    # 主 spec：优先逐个能力核对，退化到目录存在性
    #
    # **路径从配置派生，不硬编码**（A-14 修复）：旧实现写死 `openspec/specs`，
    # 实测把声明改成 `specs2/<capability>/spec.md` 并把证据搬过去后，
    # S8 仍报 `openspec/specs` 缺失 —— 「读了文件但不按配置读」。
    # 这是任何字面量扫描都抓不到的形态，只能靠行为测试盯住。
    specs_dir = os.path.join(ctx["root"],
                             _declared_parent_dir(wf, "S8", fallback="openspec/specs"))
    caps = sorted({p.name for p in Path(ctx["change_dir"], "specs").glob("*")
                   if p.is_dir()}) if os.path.isdir(
                       os.path.join(ctx["change_dir"], "specs")) else []
    if caps:
        missing = [c for c in caps
                   if not os.path.isfile(os.path.join(specs_dir, c, "spec.md"))]
        if not missing:
            # P0-1：文件存在 ≠ 内容合法。与 openspec_engine.validate-specs 同口径
            # 做真实内容校验（## Purpose 非空），缺 Purpose 的主 spec 判 FAIL，
            # 否则「文件存在就 OK」的假绿会让污染的 spec 被归档。
            #
            # 复用 openspec_engine 的切分/校验逻辑，保持两工具口径一致，
            # 避免在检查器里重新手写一份规则导致再次漂移。
            purpose_bad = []
            try:
                from openspec_engine import _split_sections, _has_purpose
            except Exception:
                _split_sections = None
                _has_purpose = None
            if _split_sections is not None:
                for c in caps:
                    main_spec = os.path.join(specs_dir, c, "spec.md")
                    try:
                        text = read(main_spec)
                    except OSError:
                        text = None
                    if text is None:
                        continue
                    if not _has_purpose(_split_sections(text)):
                        purpose_bad.append(c)
            if purpose_bad:
                rep.add(label, "主 spec 已同步（逐能力）", FAIL,
                        "[missing:spec_sync] %d 个主 spec 缺非空 ## Purpose：%s（%s/<cap>/spec.md）"
                        % (len(purpose_bad), "、".join(purpose_bad), specs_dir),
                        id="S8.SPEC_SYNC", reason="missing:spec_sync")
            else:
                rep.add(label, "主 spec 已同步（逐能力）", OK,
                        "%d 个能力均已同步且含非空 ## Purpose" % len(caps), id="S8.SPEC_SYNC")
        else:
            rep.add(label, "主 spec 已同步（逐能力）", FAIL,
                    "[missing:spec_sync] 未同步的能力：%s（应在 %s/<cap>/spec.md）"
                    % (", ".join(missing), specs_dir), id="S8.SPEC_SYNC",
                    reason="missing:spec_sync")
    elif os.path.isdir(specs_dir):
        rep.add(label, "主 spec 目录存在（sync 后）", OK, specs_dir, id="S8.SPEC_SYNC")
    else:
        rep.add(label, "主 spec 目录存在（sync 后）", WARN,
                "[soft:no_specs_dir] %s 不存在，可能未 sync" % specs_dir,
                id="S8.SPEC_SYNC", reason="soft:no_specs_dir")

    # 归档目录：精确匹配 + 缺失也要产出检查项（旧实现整块消失）
    archived = _archived_entry(ctx)
    arch = os.path.join(ctx["root"], "openspec", "changes", "archive")
    if archived:
        rep.add(label, "归档目录已生成", OK, archived, id="S8.ARCHIVE")
    elif ctx.get("change"):
        rep.add(label, "归档目录已生成",
                FAIL if ctx.get("expect_archive") else WARN,
                ("[missing:archive_entry] archive/ 下无 `YYYY-MM-DD-%s` 目录"
                 % ctx["change"]) if ctx.get("expect_archive") else
                "[soft:future_event:archive] 变更尚未归档（若此刻正在归档，请加 --expect-archive）",
                id="S8.ARCHIVE",
                reason="missing:archive_entry" if ctx.get("expect_archive")
                else "soft:future_event:archive")
    else:
        rep.add(label, "归档目录已生成", SKIP,
                "[inapplicable:no_change] 无变更名，无从核对归档目录",
                id="S8.ARCHIVE", reason="inapplicable:no_change")


# ---------------------------------------------------------------------------
# 辅助
# ---------------------------------------------------------------------------

def _status_flag(status: dict, *keys) -> bool:
    """与 openspec_engine.py 的 _status_flag 语义一致：任一键存在且为真即 true。"""
    for k in keys:
        if k in status and status[k]:
            return True
    return False


def _stage(wf, sid):
    for s in wf["stages"]:
        if s["id"] == sid:
            return s
    raise KeyError(sid)


def expand_artifact(root, pattern, change):
    """按占位符逐层枚举子目录展开 artifact 路径，返回实际存在的路径列表。

    相比旧的 `while "<" in seg: seg = dirname(seg)` + 全树 `os.walk`：
    旧实现在 `<capability>/spec.md` 这类形态下会把 seg 退化成空串，
    等于 walk 整个仓库根（无界）；且依赖「占位符嵌套深度」这个隐式前提。
    本实现逐层枚举，天然有界，且不会越出 artifact 声明的前缀。

    占位符（含 `<...>`）的段必须在目录位置——它表示「枚举这一层的子目录」。
    若占位符出现在文件名位置，无法枚举，返回空列表（由调用方报 malformed）。
    """
    rel = (pattern or "").replace("<change>", change or "")
    parts = [p for p in rel.replace("\\", "/").split("/") if p]
    if not parts:
        return []
    if "<" in parts[-1]:
        return []                      # 文件名位占位符 → 无法定位

    cur = [root]
    for idx, part in enumerate(parts):
        nxt = []
        last = (idx == len(parts) - 1)
        for base in cur:
            if "<" in part:
                if not os.path.isdir(base):
                    continue
                for name in sorted(os.listdir(base)):
                    sub = os.path.join(base, name)
                    if os.path.isdir(sub):
                        nxt.append(sub)
            else:
                p = os.path.join(base, part)
                if os.path.exists(p) or last:
                    nxt.append(p)
        cur = nxt
        if not cur:
            return []
    return [p for p in cur if os.path.exists(p)]


def detect_git_root(start=None):
    """Return the enclosing git work-tree root, or None.

    sdd-workspace roots the SDD directory at `git rev-parse --show-toplevel`.
    workflow_check must use the same root so invoking /wf:check from a
    subdirectory still finds `.superpowers/sdd/` and the ledger.
    """
    cur = os.path.abspath(start or os.getcwd())
    while True:
        candidate = os.path.join(cur, ".git")
        if os.path.isdir(candidate):
            if os.path.isfile(os.path.join(candidate, "HEAD")):
                return cur
        elif os.path.isfile(candidate):
            try:
                with open(candidate, "r", encoding="utf-8", errors="replace") as f:
                    head = f.read(64)
                if head.lstrip().startswith("gitdir:"):
                    return cur
            except OSError:
                pass
        parent = os.path.dirname(cur)
        if parent == cur:
            return None
        cur = parent


def _detect_git_repo(start=None):
    """判断是否在 git 仓库内（与 zcode_dev_workflow.detect_git 同口径）。

    空 `.git` 目录不算仓库（目录形态须含 HEAD）；文件形态须以 `gitdir:` 开头
    （worktree / submodule）。向上逐级查找，到根才放弃。
    """
    cur = os.path.abspath(start or os.getcwd())
    while True:
        candidate = os.path.join(cur, ".git")
        if os.path.isdir(candidate):
            if os.path.isfile(os.path.join(candidate, "HEAD")):
                return True
        elif os.path.isfile(candidate):
            try:
                with open(candidate, "r", encoding="utf-8", errors="replace") as f:
                    head = f.read(64)
                if head.lstrip().startswith("gitdir:"):
                    return True
            except OSError:
                pass
        parent = os.path.dirname(cur)
        if parent == cur:
            return False
        cur = parent


def detect_env(root):
    """探测环境：git / openspec root。只读，不产生任何副作用。

    git 判定与 zcode_dev_workflow.detect_git 同口径（_detect_git_repo），
    不再用裸 os.path.exists(.git)——空 `.git` 目录会假阳性。
    """
    has_git = _detect_git_repo(root)
    os_dir = os.path.join(root, "openspec")
    has_openspec = os.path.isdir(os_dir)
    parts = []
    parts.append("git=%s" % ("有" if has_git else "无"))
    parts.append("openspec=%s" % ("有" if has_openspec else "无"))
    return {
        "git": has_git,
        "openspec": has_openspec,
        "summary": ", ".join(parts),
    }


def _normalize_identity(value):
    """Normalize Git Bash / Windows / POSIX path spellings for ownership compare."""
    if not value:
        return ""
    v = value.strip().replace("\\", "/")
    # Git Bash: /c/Users/...  -> C:/Users/...
    m = re.match(r"^/([A-Za-z])/(.*)$", v)
    if m:
        v = "%s:/%s" % (m.group(1).upper(), m.group(2))
    if os.name == "nt":
        v = v.lower()
    return v


def _plan_identity(root, plan_path):
    """sdd-workspace 写入 plan-path 的身份值（repo-relative 或 absolute）。"""
    plan_abs = os.path.abspath(plan_path)
    root_abs = os.path.abspath(root)
    try:
        rel = os.path.relpath(plan_abs, root_abs)
        if not rel.startswith(".."):
            return _normalize_identity(rel)
    except ValueError:
        pass
    return _normalize_identity(plan_abs)


def _workspace_owner(workspace):
    text = read(os.path.join(workspace, "plan-path"))
    return _normalize_identity(text) if text is not None else None


def _same_plan_identity(owner, identity, plan_abs):
    target_abs = _normalize_identity(plan_abs)
    return owner in (identity, target_abs)


def find_workspace(root, plan_path):
    """定位 SDD workspace。

    以 sdd-workspace 的命名与 plan-path 为唯一依据：
      1. 先按 plan-path 所有权标记精确匹配（支持 <slug>-<parent>-N 去歧义目录）
      2. 兼容无 marker 的旧目录：<slug>、<slug>-<parent>、<slug>-<parent>-N

    旧实现把顺序写成 <parent>-<slug>，与 sdd-workspace 实际生成规则相反，
    且不读 plan-path，同名计划冲突时会误报/串账。
    """
    base = os.path.join(root, ".superpowers", "sdd")
    if not os.path.isdir(base):
        return None
    plan_abs = os.path.abspath(plan_path)
    candidates = [
        name for name in sorted(os.listdir(base))
        if os.path.isdir(os.path.join(base, name))
    ]

    identity = _plan_identity(root, plan_path)
    for name in candidates:
        owner = _workspace_owner(os.path.join(base, name))
        if owner and _same_plan_identity(owner, identity, plan_abs):
            return os.path.join(base, name)

    slug = os.path.splitext(os.path.basename(plan_path))[0]
    parent = os.path.basename(os.path.dirname(plan_path))
    preferred = [slug, "%s-%s" % (slug, parent)]
    preferred += sorted(
        name for name in candidates
        if name.startswith("%s-%s-" % (slug, parent))
    )
    for name in preferred:
        cand = os.path.join(base, name)
        if not os.path.isdir(cand):
            continue
        owner = _workspace_owner(cand)
        # 有 owner 但不是本计划 → 绝不串账；无 owner 的旧目录保持兼容采用。
        if owner and not _same_plan_identity(owner, identity, plan_abs):
            continue
        return cand
    return None


def discover_ledger(root):
    """在没有 `--plan` 的情况下找账本。

    **为什么必须有它（P6 复核审查 A-2）**：
    `ctx["ledger"]` 原先只从 `find_workspace(plan)` 推导，于是不给 `--plan`
    时 `ctx["ledger"]` 恒为 None → 「规模与账本一致」交叉校验整体短路。
    实测后果是一条零门槛后门：
        有未完成任务 + `--scale readonly` + 不给 `--plan` → **rc=0**
        同一夹具给出 `--plan` → rc=1（账本 scale 冲突）
    即任何变更只要声称只读、不传计划，就能拿到「无 FAIL 项」。

    现在改为：`--plan` 缺失时在 `.superpowers/sdd/` 下枚举候选 workspace，
    取**唯一一个**带 progress.md 的用于交叉校验。
    - 命中 0 个 → 返回 (None, None)：确实没有账本，不做交叉校验
    - 命中 1 个 → 返回其账本路径
    - 命中多个 → 返回 (None, "多条候选")：歧义，交给调用方报 WARN
      （不猜，猜错会拿错误账本判冲突）
    """
    base = os.path.join(root, ".superpowers", "sdd")
    if not os.path.isdir(base):
        return None, None
    candidates = []
    for name in sorted(os.listdir(base)):
        ledger = os.path.join(base, name, "progress.md")
        if os.path.isfile(ledger):
            candidates.append(ledger)
    if len(candidates) == 1:
        return candidates[0], None
    if len(candidates) > 1:
        return None, "多条候选：%s" % ", ".join(
            os.path.basename(os.path.dirname(p)) for p in candidates[:4])
    return None, None


# ---------------------------------------------------------------------------
# 自检：配置 ↔ 代码一致性
#
# 回答「谁验证验证器」的第一层：这个脚本本身是用来验证修复质量的，
# 它自己坏掉时不能指望它自证。所以把「配置声明的形状」与「代码期望的形状」
# 做机械比对，任何一侧漂移都当场暴露（rc=2），而不是等到第 12 步炸。
#
# 注意：这里只校验**结构**（id 集合、门禁覆盖、裁剪矩阵完整性），
# 不校验语义（评审是否到位、根因是否真到位）——那交角色契约与主控。
# ---------------------------------------------------------------------------

CHECKER_IDS = ("S0", "S1", "S2", "S3", "S4", "S5", "S6", "S7", "S8")


def self_check(wf):
    """返回 drift 列表；空列表表示配置与代码一致。"""
    errors = []
    stage_ids = [s["id"] for s in wf.get("stages", [])]

    # 1. 检查器注册表 ↔ 声明源双射
    if set(stage_ids) != set(CHECKER_IDS):
        errors.append("检查器注册表与 stages 不一致：声明 %s / 代码 %s"
                      % (sorted(stage_ids), sorted(CHECKER_IDS)))

    # 2. 每个 stage 引用的门禁必须存在
    gates = wf.get("gates", {})
    for s in wf.get("stages", []):
        for gid in str(s.get("gate", "")).split("+"):
            gid = gid.strip()
            if gid and gid not in gates:
                errors.append("%s 引用了未声明的门禁 %r" % (s["id"], gid))

    # 3. 裁剪矩阵：行与规模键一致、每格取值合法
    keys = scale_keys(wf)
    matrix = wf.get("trim_matrix", {})
    declared_rows = set(k for k in matrix if not k.startswith("$"))
    if declared_rows != set(keys):
        errors.append("trim_matrix 行与 scale 键不一致：矩阵 %s / 规模 %s"
                      % (sorted(declared_rows), sorted(keys)))
    for sc in keys:
        row = matrix.get(sc) or {}
        for sid in stage_ids:
            mark = row.get(sid)
            if mark not in TRIM_MODES:
                errors.append("trim_matrix[%s][%s] = %r 不是合法裁剪标记 %s"
                              % (sc, sid, mark, "/".join(TRIM_MODES)))

    # 4. 门禁标签派生依赖 short 字段
    for s in wf.get("stages", []):
        if not s.get("short"):
            errors.append("%s 缺 short 字段——gate_label() 会退化成全名" % s["id"])

    # 5. glob 产物的路径必须可定界
    #
    # 只对 `glob: true` 的产物要求「文件名位置不得是占位符」——因为 glob 产物
    # 由 expand_artifact() 逐层枚举目录来定位，文件名位若放占位符则无从枚举。
    # 非 glob 产物的文件名占位符是合法的：`task-<N>-brief.md`、
    # `review-<N>.md` 这类由 check_S5/check_S6 用正则匹配，不经过 expand_artifact。
    # `review-<N>.md` 的存在性由 check_S6 的 S6.REVIEW_REPORT 项核对；
    # 其余检查读的是账本与计划文本。
    # （初版把规则套到全部产物，实测误报 9 处，全部是合法写法。）
    for s in wf.get("stages", []):
        for a in s.get("artifacts", []):
            if not a.get("glob"):
                continue
            base = os.path.basename(a["path"].rstrip("/"))
            if "<" in base:
                errors.append("%s 的 glob 产物路径不可定界（文件名位含占位符，"
                              "expand_artifact 无法枚举）：%s" % (s["id"], a["path"]))

    # 6. L2 必须仍被标注为禁止交付（check_S6 的输出文案依赖此事实）
    levels = wf.get("reviewer_independence", {}).get("levels", {}) or {}
    l2 = levels.get("L2")
    hint = l2 if isinstance(l2, str) else str(
        (l2 or {}).get("deliverable") or (l2 or {}).get("note")
        or (l2 or {}).get("meaning") or "")
    if "禁止" not in hint:
        errors.append("reviewer_independence.levels.L2 未标注禁止交付——"
                      "S6 的 L2 拦截语义失去依据（当前值：%r）" % (l2,))

    # 7. 「简」模式保留项必须引用真实存在的阶段
    for sid in LIGHT_KEEP:
        if sid not in stage_ids:
            errors.append("LIGHT_KEEP 声明了不存在的阶段 %r" % sid)

    # 8. component_registry 必须覆盖所有 stages[].components；internal 路径必须存在；
    #    required: true 的资产缺失即配置漂移。
    registry = wf.get("component_registry", {}) or {}
    reg_keys = set(registry.keys())
    _root = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
    for s in wf.get("stages", []):
        for comp in s.get("components", []):
            if comp not in reg_keys:
                errors.append("stage %s 的组件 %r 未在 component_registry 登记" % (s["id"], comp))
            else:
                entry = registry[comp]
                internal = entry.get("internal")
                if internal and not os.path.exists(os.path.join(_root, internal)):
                    # P2-1：部署布局备用候选。部署下 _root = <技能根>/skills/zcode-expert-system/，
                    # 技能文件在 <技能根>/skills/zes-*/<文件>；取父目录 + internal
                    # 倒数第二段目录名 + 文件名作为备用候选，存在则不报 DRIFT。
                    parts = internal.split("/")
                    if len(parts) < 2:
                        errors.append("组件 %r 的 internal 路径畸形（段数不足）：%s" % (comp, internal))
                        continue
                    backup = os.path.join(os.path.dirname(_root), parts[-2], parts[-1])
                    if not os.path.exists(backup):
                        errors.append("组件 %r 声明的 internal 路径不存在：%s" % (comp, internal))
                if entry.get("required") is True:
                    scripts = entry.get("scripts") or {}
                    for script_name, script_rel in scripts.items():
                        if not os.path.exists(os.path.join(_root, script_rel)):
                            errors.append("组件 %r 的必需脚本 %s 路径不存在：%s"
                                          % (comp, script_name, script_rel))

    # 9. workflow_domains.applies_to 存在性 + 成员合法性（T-4.1，P1=A 单一声明源）
    #    applies_to 成员必须是 config/categories.json 的 key——写错 slug 会让
    #    工作流适用域判定静默漂移（拼错的域永远不适配，且无人察觉）。
    wd = wf.get("workflow_domains")
    if not isinstance(wd, dict):
        errors.append("缺 workflow_domains 块（工作流适用域唯一声明源，T-4.1）")
    else:
        applies = wd.get("applies_to")
        if not isinstance(applies, list) or not applies:
            errors.append("workflow_domains.applies_to 必须是非空列表")
        else:
            try:
                with io.open(CATEGORIES_PATH, "r", encoding="utf-8") as f:
                    cat_keys = set(json.load(f).keys())
            except (OSError, ValueError):
                cat_keys = None
            if cat_keys is not None:
                bad = [m for m in applies if m not in cat_keys]
                if bad:
                    errors.append("workflow_domains.applies_to 含非 categories.json "
                                  "key 的成员：%r" % bad)

    return errors


def explain(ctx):
    """解析明细：FAIL 时让用户 30 秒自查是不是格式问题，而不是怀疑工具。"""
    lines = ["", "解析明细"]
    if ctx.get("change_dir"):
        tp = os.path.join(ctx["change_dir"], "tasks.md")
        ttext = read(tp)
        if ttext is None:
            lines.append("  tasks.md: 读不到 %s" % tp)
        else:
            c = count_checkboxes(ttext)
            lines.append("  tasks.md: done=%d todo=%d other=%d，列表符=%s"
                         % (c["done"], c["todo"], c["other"],
                            ",".join(detect_bullet_styles(ttext)) or "无"))
    if ctx.get("ledger"):
        ltext = read(ctx["ledger"])
        lines.append("  ledger complete 行：%s"
                     % ((",".join(sorted(_ledger_completed_ids(ltext))) or "无")
                        if ltext is not None else "读不出"))
    if ctx.get("plan"):
        ptext = read(ctx["plan"])
        secs = (re.findall(r"^#{1,6}[ \t]+(.+?)[ \t]*$", ptext, re.M)
                if ptext is not None else [])
        lines.append("  计划段名：%s"
                     % ((", ".join(secs[:14]) or "无")
                        if ptext is not None else "读不出"))
    lines.append("")
    return "\n".join(lines)


# ---------------------------------------------------------------------------
# 主流程
# ---------------------------------------------------------------------------

def run(change=None, plan=None, scale=None, root=None, expect_archive=False,
        workflow_domain=None):
    wf = load_workflow()
    if root:
        root = os.path.abspath(root)
    else:
        # 与 sdd-workspace 同口径：git 仓库内始终以 work-tree 根为项目根。
        root = detect_git_root(os.getcwd()) or os.path.abspath(os.getcwd())
    env = detect_env(root)

    # 相对路径按 --root 解析，不按进程 cwd——否则跨目录核对会静默指向错误文件
    if plan and not os.path.isabs(plan):
        plan = os.path.join(root, plan)

    scale_key, scale_valid = normalize_scale(wf, scale)

    # --change 只允许单段名字：`../../docs` 会让 change_dir 逃出 openspec/changes/
    change_ok = bool(change) and re.match(r"^[A-Za-z0-9][A-Za-z0-9._-]*$", change or "")
    change_invalid = bool(change) and not change_ok

    ctx = {
        "root": root,
        "change": change,
        "change_dir": (os.path.join(root, "openspec", "changes", change)
                       if change and change_ok else None),
        "change_invalid": change_invalid,
        "plan": os.path.abspath(plan) if plan else None,
        "scale": scale,
        "scale_key": scale_key,
        "scale_valid": scale_valid,
        "today": datetime.now().strftime("%Y-%m-%d"),
        # 环境探测必须真实发生：旧实现写死 True，导致 --root 指向不存在目录
        # 也报 `[ OK ] 环境已探测`（实测 rc=0）。
        "env_probed": os.path.isdir(root),
        "env_summary": env["summary"],
        "git": env["git"],
        "openspec": env["openspec"],
        "expect_archive": expect_archive,
        "trim": None,
    }
    # 归档后核验：active change 已移走，但 --expect-archive 的语义是
    # “此刻正在/已经归档”。把 change_dir 切到 archive 副本，S2/S3/S5/S8
    # 才能继续读同构产物，而不是在 S2.CHANGE_DIR 永久 FAIL。
    if (expect_archive and change_ok
            and not os.path.isdir(ctx["change_dir"])):
        archived_path = _archived_change_path(root, change)
        if archived_path:
            ctx["change_dir"] = archived_path
            ctx["change_dir_archived"] = True

    ctx["workspace"] = find_workspace(root, ctx["plan"]) if ctx["plan"] else None
    ctx["ledger"] = (os.path.join(ctx["workspace"], "progress.md")
                     if ctx["workspace"] and os.path.exists(
                         os.path.join(ctx["workspace"], "progress.md")) else None)
    # 不给 --plan 时也要能找到账本，否则「规模与账本一致」交叉校验会短路，
    # 形成「声称 readonly + 不传计划 ⇒ rc=0」的后门（P6 A-2）。
    ctx["ledger_ambiguous"] = None
    if ctx["ledger"] is None:
        discovered, ambiguity = discover_ledger(root)
        if discovered:
            ctx["ledger"] = discovered
        elif ambiguity:
            ctx["ledger_ambiguous"] = ambiguity

    rep = Report()

    # P3-3：消费 ctx["ledger_ambiguous"]（旧实现只写不读，歧义静默）。
    # 多账本并存导致 discover_ledger 无法唯一确定账本时，以 WARN 告知，
    # 不致 rc≠0（WARN 不触发失败），保持 fail-closed 粒度仅补通知。
    if ctx.get("ledger_ambiguous"):
        rep.add(gate_label(wf, "S0"), "账本唯一性", WARN,
                "[warn:ledger_ambiguous] %s —— 多个 progress.md 候选，未做规模与账本交叉校验"
                % ctx["ledger_ambiguous"],
                id="S0.LEDGER_AMBIGUOUS", reason="soft:ledger_ambiguous")

    # --change 名非法：先记一条，后续 S2 据此 FAIL
    if change_invalid:
        rep.add(gate_label(wf, "S0"), "变更名格式合法", FAIL,
                "[malformed:change_name] %r 不是合法的变更名（只允许字母数字与 ._-），"
                "且 `..` 会逃出 openspec/changes/" % change,
                id="S0.CHANGE_NAME", reason="malformed:change_name")

    # 只读误标防护（R-A）：声明 readonly 却给了 change/plan —— 自相矛盾。
    #
    # 为什么是 **FAIL** 而不是 WARN（P6 复核审查 A-2）：
    # 只读任务按 trim_matrix 不产生 change 也不产生 plan，所以「声明只读
    # 却指名变更/计划」不是「将来才成立的可宽限项」，而是**当下的矛盾**。
    # 判 WARN 时它不足以让 rc≠0——实测「有未完成任务 + readonly + 不给 --plan」
    # 得到 rc=0，唯一信号就是这条 WARN。那就是一道后门。
    if scale_valid and scale_key == "readonly" and (change or plan):
        rep.add(gate_label(wf, "S0"), "规模标注自洽", FAIL,
                "[malformed:readonly_mismatch] 声明 --scale readonly 却提供了 "
                "%s——只读任务按 trim_matrix 不产生 change 也不产生 plan；"
                "这是自相矛盾的声明，且 readonly 会跳过 S1-S8 全部门禁"
                % "/".join(x for x in (("--change" if change else None),
                                       ("--plan" if plan else None)) if x),
                id="S0.SCALE_MISMATCH", reason="malformed:readonly_mismatch")

    _BY_ID = {"S0": check_S0, "S1": check_S1, "S2": check_S2, "S3": check_S3,
              "S4": check_S4, "S5": check_S5, "S6": check_S6, "S7": check_S7,
              "S8": check_S8}
    # 检查器注册表与声明源必须一致（--self-check 也查这条，这里防运行时缺项）
    stage_ids = [s["id"] for s in wf["stages"]]
    checkers = [(_BY_ID[sid], sid) for sid in stage_ids if sid in _BY_ID]

    # T-4.5（P0-C 修复）：工作流适用域判定——**只能由分类结果推导**。
    #
    # 修前的破坏（实测 A/B）：账本里写一行「工作流适配：否」即可让九个阶段
    # 全部 SKIP，rc 从 1 变 0；`--workflow-domain <非6域>` 亦同。判据是
    # **被检查者自己写的字**，等于把门禁的开关交给了被锁的人——与设计文档
    # 十一节已承认的「--scale 是调用方自报」同构，且路径更短（连参数都不用）。
    #
    # 新契约（四条）：
    #   ① 适用性只来自分类结果：账本 `## Triage` 的「领域（category）」值，
    #      且该值必须**是 categories.json 的合法 key** 才参与推导——垃圾值
    #      不得成为豁免依据（否则写个不存在的 slug 就能跳过门禁）。
    #   ② `--workflow-domain` **永不参与判定**，只做核对：与账本分类不一致
    #      判 FAIL；账本没有可核对的分类时也判 FAIL（无法核验的声明不放行）。
    #   ③ 缺 Triage 段/领域行时**不 SKIP**：交给 S0.DOMAIN 按规模判定
    #      （非 readonly 缺域路由行本就是 FAIL），不做默认豁免。
    #   ④ categories.json 读不出 → 无法验证分类值 → 不豁免（fail-closed）。
    _applies_to = set((wf.get("workflow_domains") or {}).get("applies_to") or [])
    ledger_domain = None
    if ctx.get("ledger"):
        _ltext = read(ctx["ledger"])
        # 显式三态：读不出（None）与真空（""）不混同（P8 护栏）——
        # 读不出不豁免；读得出才取分类值。
        if _ltext is not None:
            ledger_domain = _triage_domain_value(_ltext)

    # ① 分类值必须可解析为合法 category key；否则既不能豁免、也不能静默放行。
    #    接受 slug / 中文名 / 带注释的 slug（见 _resolve_category_key）。
    _cat_entries = _category_entries()
    if ledger_domain is not None:
        _resolved = _resolve_category_key(ledger_domain)
        if _cat_entries is None:
            rep.add(gate_label(wf, "S0"), "工作流适用域分类可核验", FAIL,
                    "[unverifiable:categories_unreadable] 读不出 config/categories.json，"
                    "无法验证账本 Triage 的领域值 %r——按 fail-closed 不承认该分类"
                    % ledger_domain,
                    id="S0.WORKFLOW_DOMAIN_UNKNOWN",
                    reason="unverifiable:categories_unreadable")
            ledger_domain = None
        elif _resolved is None:
            rep.add(gate_label(wf, "S0"), "工作流适用域分类可核验", FAIL,
                    "[malformed:unknown_domain] 账本 Triage 的领域值 %r 无法解析为"
                    " categories.json 的合法 key/中文名——不能据此判定工作流适用性"
                    % ledger_domain,
                    id="S0.WORKFLOW_DOMAIN_UNKNOWN",
                    reason="malformed:unknown_domain")
            ledger_domain = None
        else:
            ledger_domain = _resolved

    # ② 调用方声明只做核对，不参与判定：任何无法核对/不一致都 FAIL。
    if workflow_domain is not None:
        if ledger_domain is None:
            rep.add(gate_label(wf, "S0"), "工作流适用域声明可核对", FAIL,
                    "[unverifiable:workflow_domain_unverified] 传入了 "
                    "--workflow-domain=%r，但账本没有可核对的 Triage 分类结果——"
                    "适用性只由分类结果推导，本参数不能替代分类，也无法被核验"
                    % workflow_domain,
                    id="S0.WORKFLOW_DOMAIN_MISMATCH",
                    reason="unverifiable:workflow_domain_unverified")
        elif workflow_domain != ledger_domain:
            rep.add(gate_label(wf, "S0"), "工作流适用域声明一致", FAIL,
                    "[malformed:workflow_domain_mismatch] --workflow-domain=%r 与账本"
                    " Triage 分类 %r 不一致——适用性以分类结果为准，参数不得覆盖它；"
                    "若分类确已改判，请先更新账本 Triage 段并记 Ruling"
                    % (workflow_domain, ledger_domain),
                    id="S0.WORKFLOW_DOMAIN_MISMATCH",
                    reason="malformed:workflow_domain_mismatch")

    # ③/④ 唯一判据：账本分类结果（无分类 = 不豁免）。
    non_workflow = bool(ledger_domain) and ledger_domain not in _applies_to

    for fn, sid in checkers:
        if non_workflow:
            rep.add(gate_label(wf, sid), "阶段已裁剪（非工作流域）", SKIP,
                    "[inapplicable:workflow_domain] 分类 %r ∉ workflow_domains.applies_to"
                    "（来源：账本 Triage）" % ledger_domain,
                    id="%s.WORKFLOW_DOMAIN" % sid,
                    reason="inapplicable:workflow_domain")
            continue
        trim = "必" if not scale_valid else trim_of(wf, scale_key, sid)
        if trim == "-":
            rep.add(gate_label(wf, sid), "阶段已裁剪（trim_matrix）", SKIP,
                    "[inapplicable:trim] %s 在 scale=%s 下为 '-'"
                    % (sid, scale_key or "-"),
                    id="%s.TRIM" % sid, reason="inapplicable:trim")
            continue
        ctx["trim"] = trim or "必"
        before = len(rep.items)
        try:
            fn(ctx, rep, wf)
        except Exception as exc:                     # 单阶段异常不拖垮整体
            rep.add(gate_label(wf, sid), "执行异常", FAIL,
                    "[unverifiable:exception] %s: %s" % (type(exc).__name__, exc),
                    id="%s.EXCEPTION" % sid, reason="unverifiable:exception")
        # INV-R1 无静默：未被裁剪的阶段必须至少产出一条检查项。
        # 这一条独立于各检查器实现——即使未来某人又写了一处提前 return 也不会静默。
        if len(rep.items) == before:
            rep.add(gate_label(wf, sid), "阶段未产出检查项", FAIL,
                    "[unverifiable:no_items] 该阶段在被裁剪之外却没有任何检查项——"
                    "疑似检查器提前返回",
                    id="%s.STAGE_EMPTY" % sid, reason="unverifiable:no_items")

    # 账本规模与 --scale 交叉校验（R-B）：只靠调用方自报挡不住「标 readonly 逃门禁」
    if scale_valid and ctx["ledger"]:
        _apply_ledger_scale_conflict(ctx, rep, wf, scale_key)

    rep.enforce_reasons()
    return rep, ctx


# 规模标签 ↔ 英文键的映射。
#
# 为什么需要它（P6 复核审查 A-3）：
#   `templates/progress.md` 规定 `## Scale` 填**中文**
#   （`<只读 | 轻量 | 中任务 | 大任务 | Bug>`），而旧实现只认英文键。
#   双向都错：填空模板会被正则命中 `Bug` 判成 scale=bug（假红）；
#   如实填「轻量」则正则不命中、检测静默 return（假绿）。
SCALE_LABEL = {
    "只读": "readonly",
    "轻量": "light",
    "中任务": "medium",
    "大任务": "large",
    "bug": "bug",
}


def parse_scale_section(text):
    """从 `## Scale` 段解析规模键。无法确定时返回 None。

    三条规则：
      1. **先剥模板占位符**：`<只读 | 轻量 | ... | Bug>` 是待填格式，
         不是真实取值。不剥会让「照抄模板」被判 scale=bug 冲突。
      2. 同时接受中文标签与英文键（见 SCALE_LABEL）。
      3. **出现多个不同规模 → 返回 None**（视为无法确定，不猜）。
         猜错的代价是「降级检测」失效或误报冲突，两个方向都坏。

    段缺失或只有占位符时返回 None——调用方据此跳过检查（不是判冲突）。
    """
    body = section_body(text or "", "Scale")
    if not body:
        return None

    # 1. 剥模板占位符：`<...>` 内的内容是待填说明，不是取值
    clean = re.sub(r"<[^>\n]*>", " ", body)

    found = set()
    # 中文标签（先匹配长的，避免「大任务」被「任务」之类吃掉）
    for label in sorted(SCALE_LABEL, key=len, reverse=True):
        if label in clean.lower():
            found.add(SCALE_LABEL[label])
    # 英文键（整词，避免 `bug` 命中 `debug`）
    for key in ("readonly", "light", "medium", "large", "bug"):
        if re.search(r"\b%s\b" % key, clean, re.I):
            found.add(key)

    if len(found) != 1:
        return None          # 0 个 = 未填；多个 = 歧义，都不猜
    return found.pop()


def _apply_ledger_scale_conflict(ctx, rep, wf, scale_key):
    """账本记录的 ## Scale 与 --scale 不一致 → FAIL。

    账本是 S0 的产出，留了当时的分类结论；与最终 --scale 冲突说明中途改了口径，
    而规格明确「规模只能升级不能降级」（workflow.json scale.ratchet）。
    """
    ltext = read(ctx["ledger"])
    if ltext is None:
        # 账本存在但读不出：交叉校验「查不了」→ FAIL（A-9）。
        # 旧实现压成空串后静默 return，而 readonly 下账本是唯一检查对象，
        # 整次核对就此空转还 rc=0（实测后门）。
        rep.add(gate_label(wf, "S0"), "规模与账本一致", FAIL,
                "[malformed:ledger_unreadable] 账本存在但读不出，规模交叉校验无从进行",
                id="S0.SCALE_CONFLICT", reason="malformed:ledger_unreadable")
        return
    recorded = parse_scale_section(ltext)
    if recorded is None:
        # 未填或歧义：不判冲突（无法确定就不猜），但要留痕。
        # 三态再分（A-9）：缺段与「有段但查不出」是两种失败——
        #   缺段：readonly 下账本是唯一检查对象，缺段=整次核对空转 → FAIL；
        #         其他规模下账本缺段属历史格式包袱，维持静默（防大面积假红，
        #         proj 夹具的常规账本就没有 Scale 段）。
        #   有段但未填/歧义/只有占位符：查了但查不出结论 → WARN（A-15 裁决范围，不升级）。
        if not section_body(ltext, "Scale"):
            if scale_key == "readonly":
                rep.add(gate_label(wf, "S0"), "规模与账本一致", FAIL,
                        "[missing:scale_section] 账本缺 `## Scale` 段——S0 产出缺失"
                        "（readonly 下账本唯一，缺段即整次核对空转）",
                        id="S0.SCALE_CONFLICT", reason="missing:scale_section")
        else:
            rep.add(gate_label(wf, "S0"), "规模与账本一致", WARN,
                    "[soft:scale_unparsable] 账本 `## Scale` 段无法确定规模"
                    "（未填 / 填了多个 / 只有模板占位符）",
                    id="S0.SCALE_CONFLICT", reason="soft:scale_unparsable")
        return
    if recorded == scale_key:
        return
    order = {k: i for i, k in enumerate(scale_keys(wf))}
    downgrade = order.get(scale_key, 99) < order.get(recorded, -1)
    # M1 修复：降级时产独立 reason=ratchet_downgrade，使门禁报告可机械识别降级；
    # 升级（非降级冲突）保持原 malformed:scale_conflict。两者均 FAIL，但 reason 区分。
    rep.add(gate_label(wf, "S0"), "规模与账本一致", FAIL,
            "[malformed:%s] 账本记录 scale=%s，而 --scale=%s%s；"
            "规模只能升级不能降级——请修正 --scale 或更新账本"
            % ("ratchet_downgrade" if downgrade else "scale_conflict",
               recorded, scale_key, "（疑似降级）" if downgrade else ""),
            id="S0.SCALE_CONFLICT",
            reason="ratchet_downgrade" if downgrade else "malformed:scale_conflict")


def _emit_evidence(root, ctx, rep, rc):
    """C 层：把本次核对结果写成独立证据片段，不改账本。

    位置：<workspace>/evidence/verify-<ts>.json（无 workspace 时落到
    <root>/.superpowers/sdd/evidence/）。追加式独立文件——不双写 progress.md，
    避免打断账本哈希链；workflow_check 保持「事后验证者」定位。
    """
    try:
        base = ctx.get("workspace") or os.path.join(root, ".superpowers", "sdd")
        ev_dir = os.path.join(base, "evidence")
        os.makedirs(ev_dir, exist_ok=True)
        ts = datetime.now().strftime("%Y%m%d-%H%M%S%f")
        path = os.path.join(ev_dir, "verify-%s.json" % ts)
        payload = {
            "schema_version": 1,
            "checked_at": datetime.now().isoformat(),
            "scale": ctx.get("scale_key"),
            "change": ctx.get("change"),
            "plan": ctx.get("plan"),
            "verdict": "fail" if rep.has_fail() else "pass",
            "rc": rc,
            "summary": {s: rep.count(s) for s in (OK, WARN, FAIL, SKIP)},
            "items": [{"id": i.get("id"), "status": i.get("status"),
                       "reason": i.get("reason"), "detail": i.get("detail")}
                      for i in rep.items],
        }
        with io.open(path, "w", encoding="utf-8") as f:
            json.dump(payload, f, ensure_ascii=False, indent=2)
        return path
    except OSError:
        return None


def main(argv=None):
    _force_utf8_stdout()
    wf = load_workflow()
    ap = argparse.ArgumentParser(description="工作流阶段完整性核对")
    ap.add_argument("--change", help="OpenSpec change 名")
    ap.add_argument("--plan", help="实施计划文档路径")
    ap.add_argument("--scale", help="规模：%s" % "|".join(scale_keys(wf)))
    ap.add_argument("--root", help="项目根（默认当前目录）")
    ap.add_argument("--json", action="store_true", help="输出 JSON")
    ap.add_argument("--expect-archive", action="store_true",
                    help="此刻正在归档：归档目录缺失判 FAIL 而非 WARN")
    ap.add_argument("--self-check", action="store_true",
                    help="只校验配置与代码的一致性（不核项目内容），rc=2 表示有 drift")
    ap.add_argument("--explain", action="store_true",
                    help="打印 tasks.md / 账本 / 计划的解析明细，便于自查格式问题")
    ap.add_argument("--emit-evidence", action="store_true",
                    help="把核对结果落盘为独立证据片段"
                         "（evidence/verify-<ts>.json），不改账本")
    ap.add_argument("--workflow-domain", metavar="<slug>",
                    help="核对工作流适用域分类：与账本 Triage 的领域值比对；"
                         "不一致判 FAIL。适用性本身只由分类结果推导，"
                         "本参数不能单独触发豁免（P0-C）")
    args = ap.parse_args(argv)

    # 非法 --scale 走参数错误（rc=2），与「内容不合格」（rc=1）区分开。
    # 不做宽容匹配：`Medium`/` medium` 一律拒绝——门禁参数不接受猜测，
    # 否则一次笔误会变成一次未经声明的门禁裁剪，而报告里看不出异常。
    # 这里显式 print + return 2 而非 argparse.error()（后者抛 SystemExit），
    # 使 main() 保持「返回码函数」契约，便于被测试与库调用方直接消费。
    if args.scale is not None:
        _, valid = normalize_scale(wf, args.scale)
        if not valid:
            print("参数错误：--scale 取值非法：%r（可选：%s）"
                  % (args.scale, "|".join(scale_keys(wf))), file=sys.stderr)
            return 2

    # T-4.5：--workflow-domain 非法 slug 校验（对齐 --scale 非法 rc=2）。
    # applies_to 成员必须是 categories.json 的 key（T-4.1 self_check 已守卫）。
    try:
        with io.open(CATEGORIES_PATH, "r", encoding="utf-8") as f:
            cat_keys = set(json.load(f).keys())
    except (OSError, ValueError):
        cat_keys = None
    if args.workflow_domain is not None:
        if cat_keys is None or args.workflow_domain not in cat_keys:
            print("参数错误：--workflow-domain 取值非法：%r（可选：%s）"
                  % (args.workflow_domain, "|".join(sorted(cat_keys or []))),
                  file=sys.stderr)
            return 2

    if args.self_check:
        errors = self_check(wf)
        print("配置自检")
        if errors:
            for e in errors:
                print("  [DRIFT] %s" % e)
            print("\n结论：发现 %d 处配置与代码漂移。" % len(errors))
            return 2
        print("  [ OK ] 配置与代码一致")
        print("\n结论：无漂移。")
        return 0

    rep, ctx = run(change=args.change, plan=args.plan,
                   scale=args.scale, root=args.root,
                   expect_archive=args.expect_archive,
                   workflow_domain=args.workflow_domain)
    rc = 1 if rep.has_fail() else 0
    ev_path = None
    if args.emit_evidence:
        ev_path = _emit_evidence(ctx["root"], ctx, rep, rc)

    if args.json:
        obj = {
            "root": ctx["root"],
            "change": ctx["change"],
            "plan": ctx["plan"],
            "scale": ctx["scale_key"],
            "env": {"git": ctx["git"], "openspec": ctx["openspec"]},
            "workspace": ctx["workspace"],
            "summary": {s: rep.count(s) for s in (OK, WARN, FAIL, SKIP)},
            "items": rep.items,
        }
        if ev_path:
            obj["evidence_path"] = ev_path
        print(json.dumps(obj, ensure_ascii=False, indent=2))
    else:
        print("工作流完整性核对")
        print("项目根：%s" % ctx["root"])
        print("变更：%s | 计划：%s | 规模：%s" % (
            ctx["change"] or "-", ctx["plan"] or "-", ctx["scale_key"] or "-"))
        print("环境：%s" % ctx["env_summary"])
        if args.explain:
            print(explain(ctx))
        print(rep.render())
        if rep.has_fail():
            print("\n结论：存在 FAIL 项，不得进入下一阶段。")
        else:
            print("\n结论：无 FAIL 项（WARN 项需人工确认）。")

    return 1 if rep.has_fail() else 0


if __name__ == "__main__":
    sys.exit(main())
