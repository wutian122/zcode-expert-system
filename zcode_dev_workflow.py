#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""
ZCode Dev Workflow —— 规模轴分诊 + 状态机 + 派发计划

与 zcode_expert_system.py 的分工（两轴正交）：

    zcode_expert_system.py  →  域轴：派哪一位专家（32 类 → 331 专家）
    zcode_dev_workflow.py   →  规模轴：走不走流程、走多长（只读/轻量/中/大/Bug）

先规模后域：规模决定阶段裁剪，域决定 subagent_type。

唯一声明源：config/workflow.json。本模块不自带任何阶段/门禁常量，
全部从声明源读取，避免文档与实现漂移。

命令行用法：
    python zcode_dev_workflow.py triage "<任务描述>" [--files N] [--json]
    python zcode_dev_workflow.py stages <scale>
    python zcode_dev_workflow.py plan "<任务描述>" [--files N]
    python zcode_dev_workflow.py keygen [<密钥路径>]
    python zcode_dev_workflow.py doctor
    python zcode_dev_workflow.py states
    python zcode_dev_workflow.py transition <from> <to>
"""

import hashlib
import hmac
import io
import json
import os
import re
import secrets
import subprocess
import shutil
import sys
from datetime import datetime, timezone

BASE_DIR = os.path.dirname(os.path.abspath(__file__))
# scripts/ 子目录：installed_domains 等辅助模块在此（2026-12-08：修前未加入
# sys.path，导致 _load_installed_domains 永远 ImportError 并静默兜底为全集）。
SCRIPTS_DIR = os.path.join(BASE_DIR, "scripts")
WORKFLOW_PATH = os.path.join(BASE_DIR, "config", "workflow.json")

# ---------------------------------------------------------------------------
# 守卫锚点签名（M3 · docs/guard-fix-plan-v2.md §4）
# ---------------------------------------------------------------------------
#
# 锚点从「可手写的三字段 JSON」升级为「需要密钥才能产出的凭据」：
#   canonical = v2|plan_id|dispatch_id|scale|role|task_hash|issued_at|nonce|
#               project_hash|agent
#   task_hash = sha256(task UTF-8) 的 hex 前 32 位
#   project_hash = sha256(归一后的项目根绝对路径)（跨项目重放挡板）
#   agent = 该锚点对应的 subagent_type（去插件前缀/首尾空白；无则空串）
#   signature = HMAC-SHA256(key, canonical) 的 hex
# Node 侧（hooks/guard-dispatch.mjs）用同一 canonical 验签，两侧必须逐字节互通
# （tests/test_guard_anchor.py::test_python_and_node_signatures_match 交叉验证）。
# sig_version 升 "v2" 后 v1/无签名一律无效（D2 一刀切）。
#
# 密钥是**提高伪造门槛**，不是信任边界：同一 OS 账户可读密钥。真实边界仍是
# 守卫的白名单主门。

GUARD_SIG_VERSION = "v2"
# P1-2（BP-18 收紧）：v3 追加 `degrade_scope` 到 canonical 尾部。只有携带
# `degrade_scope=general-purpose` 的 v3 锚点才能为 general-purpose 降级背书；
# 旧 v2 锚点仍可验签（专家派发不受影响），但 **不再** 可用于 general-purpose。
GUARD_SIG_VERSION_V3 = "v3"
GUARD_DEGRADE_SCOPE_GP = "general-purpose"
GUARD_KEY_ENV = "ZES_GUARD_KEY_FILE"
GUARD_AGENT_PREFIX = "zcode-expert-system:"
# 与守卫目录探测同序（Node 侧 KEY_HOSTS 同源；此处只读不写）。v3.4.0 起仅适配 ZCode。
GUARD_KEY_HOSTS = (".zcode",)
GUARD_KEY_REL = ("expert-system", "guard", "guard.key")


def guard_key_candidates():
    """密钥候选路径：ZES_GUARD_KEY_FILE（测试注入）→ ZCode 用户目录。"""
    out = []
    env = os.environ.get(GUARD_KEY_ENV)
    if env:
        out.append(env)
    home = os.path.expanduser("~")
    for host in GUARD_KEY_HOSTS:
        out.append(os.path.join(home, host, *GUARD_KEY_REL))
    return out


def _key_bytes(raw):
    """密钥文件 → 32 字节 key。64 hex 视为 hex；其余按 utf8 解码后首尾空白剥离。

    与 guard-dispatch.mjs `parseKey` 同语义：Node 侧 `readFileSync(p,'utf8')`
    后 `String(raw).trim()`（JS trim 去全角空白 U+3000 等）。修前 Python 用
    `raw.strip()`（bytes.strip 只去 ASCII 空白），含全角空白的密钥两侧字节
    不同 → 签名/验签不一致。统一为 utf8 解码后 strip 再 encode。
    """
    text = raw.decode("utf-8", "replace").strip()
    if re.fullmatch(r"[0-9a-fA-F]{64}", text or ""):
        return bytes.fromhex(text)
    return text.encode("utf-8")


def load_guard_key():
    """读第一把可用密钥，返回 (path, key) 或 None。只读：不生成、不覆盖。"""
    for path in guard_key_candidates():
        try:
            with io.open(path, "rb") as f:
                raw = f.read()
        except OSError:
            continue
        key = _key_bytes(raw)
        if key:
            return path, key
    return None


def ensure_guard_key(path=None):
    """生成 32 字节 hex 密钥；**绝不覆盖**已有密钥（O_EXCL）。

    供安装器与人工排障使用（CLI 自身不生成密钥：无密钥即不写锚点）。
    重装不得换密钥——换密钥等于让存量锚点全部失效。
    """
    target = path or os.path.join(
        os.path.expanduser("~"), GUARD_KEY_HOSTS[0], *GUARD_KEY_REL)
    parent = os.path.dirname(target)
    if parent:
        os.makedirs(parent, exist_ok=True)
    try:
        fd = os.open(target, os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o600)
    except FileExistsError:
        return target
    except OSError:
        return target
    with os.fdopen(fd, "w", encoding="ascii") as f:
        f.write(secrets.token_hex(32) + "\n")
    return target


def anchor_task_hash(task):
    return hashlib.sha256((task or "").encode("utf-8")).hexdigest()[:32]


def normalize_project_root(path):
    """项目根归一：abspath → 正斜杠 → win32 小写 → 去尾部分隔符。

    与 Node `normalizeRootPath` 逐字节同规则（Windows 大小写与 `\\`/`/` 混用
    会让同一目录算出两个哈希，那条「跨项目重放」防线就会误伤合法锚点）。
    """
    root = os.path.abspath(path).replace("\\", "/")
    if os.name == "nt":
        root = root.lower()
    if len(root) > 1 and root.endswith("/") and not re.fullmatch(r"[a-z]:/", root):
        root = root.rstrip("/")
    return root


def find_project_root(path):
    """从 path 向上找项目根——**与守卫 `findProjectRoot` 同规则**。

    遇 `.git`（文件或目录）→ 停并返回；遇 `.superpowers` → 返回；到盘符根
    仍无边界 → 返回起点。签发侧必须与守卫同口径，否则 `--root` 指向项目
    子目录时锚点会落在守卫根本不枚举的位置（monorepo 子包永久 deny）。
    """
    start = os.path.abspath(path)
    cur = start
    while True:
        if os.path.exists(os.path.join(cur, ".git")):
            return cur
        if os.path.exists(os.path.join(cur, ".superpowers")):
            return cur
        parent = os.path.dirname(cur)
        if parent == cur:
            return start
        cur = parent


def guard_project_hash(path):
    """`project_hash = sha256(归一后的项目根绝对路径)`。"""
    return hashlib.sha256(
        normalize_project_root(path).encode("utf-8")).hexdigest()


def normalize_agent_name(value):
    """派发名归一：去首尾空白 + 去插件前缀（与 Node `normalizeAgent` 同规则）。"""
    name = str(value or "").strip()
    if name.startswith(GUARD_AGENT_PREFIX):
        name = name[len(GUARD_AGENT_PREFIX):]
    return name


def anchor_canonical(plan_id, dispatch_id, scale, role, task, issued_at, nonce,
                     project_hash, agent, degrade_scope=None,
                     sig_version=None):
    """canonical 串：v2 前缀字段顺序不动；v3 在**尾部**追加 degrade_scope。

    与 Node `anchorCanonical` 逐字节互通：v2 锚点验签时 version 段为 'v2'，
    v3 为 'v3' 且末尾多一段 degrade_scope（缺失按空串）。
    """
    version = sig_version or GUARD_SIG_VERSION
    parts = [
        version, plan_id, dispatch_id, scale, role,
        anchor_task_hash(task), issued_at, nonce, project_hash, agent,
    ]
    if version == GUARD_SIG_VERSION_V3:
        parts.append(degrade_scope or "")
    return "|".join(parts)


def sign_anchor_payload(payload, key):
    """就地补 sig_version/key_id/signature（用 payload 现有 issued_at/nonce/
    project_hash/agent）。

    payload 含非空 `degrade_scope` 时按 v3 签名（canonical 尾部追加该字段），
    否则维持 v2——保证旧锚点格式与既有消费方完全兼容。
    """
    scope = payload.get("degrade_scope")
    version = GUARD_SIG_VERSION_V3 if scope else GUARD_SIG_VERSION
    msg = anchor_canonical(
        payload["plan_id"], payload["dispatch_id"], payload["scale"],
        payload["role"], payload["task"], payload["issued_at"],
        payload["nonce"], payload["project_hash"], payload["agent"],
        degrade_scope=scope, sig_version=version)
    payload["sig_version"] = version
    payload["key_id"] = hashlib.sha256(key).hexdigest()[:8]
    payload["signature"] = hmac.new(
        key, msg.encode("utf-8"), hashlib.sha256).hexdigest()
    return payload


def _utc_iso_now():
    """ISO8601 UTC（毫秒 + Z），Node `Date.parse` 可直接解析。"""
    return datetime.now(timezone.utc).isoformat(
        timespec="milliseconds").replace("+00:00", "Z")


def _plan_id_for(plan):
    """plan_id 稳定派生：sha1(task|scale|category)[:12]，写回 domain 并复用。"""
    domain = plan.setdefault("domain", {})
    if not domain.get("plan_id"):
        seed = "%s|%s|%s" % (
            plan.get("task"),
            (plan.get("scale") or {}).get("scale"),
            domain.get("category") or "")
        domain["plan_id"] = hashlib.sha1(
            seed.encode("utf-8")).hexdigest()[:12]
    return domain["plan_id"]


def _qualified_subagent_type(expert_name):
    """子代理派发名（仅 ZCode 宿主）：专家中文裸名。

    与 zcode_expert_system.py 的同名函数保持同构（两处各自独立定义，
    测试互不依赖；改口径时须同步两处）。

    expert_name 为 None/空（域路由降级）时原样返回，由调用方的降级分支
    处理（general-purpose 等内置类型不带插件前缀）。
    """
    return expert_name


_EXPERT_ID_CACHE = {}


def _expert_id_for(expert_name):
    """按专家名反查 config/experts.json 的 id（懒加载 + 缓存）。

    派发锚点以「实际派发的 agent 名」为准；reviewer 的专家与 domain 实施专家
    不同，若沿用 domain.expert_id 会归因错误。查不到返回 None（不猜）。
    """
    if not expert_name:
        return None
    if "map" not in _EXPERT_ID_CACHE:
        mapping = {}
        try:
            with io.open(os.path.join(BASE_DIR, "config", "experts.json"),
                         "r", encoding="utf-8-sig") as f:
                data = json.load(f)
            items = data.get("experts") if isinstance(data, dict) else data
            for entry in (items or []):
                if isinstance(entry, dict) and entry.get("name"):
                    mapping[str(entry["name"]).strip()] = entry.get("id")
        except (OSError, ValueError):
            mapping = None
        _EXPERT_ID_CACHE["map"] = mapping
    mapping = _EXPERT_ID_CACHE["map"]
    if not mapping:
        return None
    name = str(expert_name).strip()
    if name.startswith("zcode-expert-system:"):
        name = name.split(":", 1)[1]
    return mapping.get(name)


def _force_utf8_stdout():
    """让 stdout/stderr 用 UTF-8 输出，避免非 UTF-8 控制台抛 UnicodeEncodeError。

    背景（缺陷 #3）：中文 Windows 默认代码页 CP936 可编码 GB2312 汉字，但无法编码
    emoji（⚙️ U+2699）与 ⇒(U+21D2)、❌(U+274C) 之类的符号——而这些都是
    config/experts.json 与 config/workflow.json 里的真实数据。于是
    `print(json.dumps(..., ensure_ascii=False))` 在 CP936 终端直接抛异常、
    命令 rc=1、stdout 全空。表现像「工具坏了」，实为编码问题。

    为什么不改 ensure_ascii=True：那会把所有中文转成 \\uXXXX，破坏中文可读性，
    也会让按中文字面断言的下游（测试与消费方）失效。

    为什么 errors="replace" 只作兜底：它是「实在重配不了」时的最后手段。
    正常情况下 reconfigure 成功，UTF-8 终端按 UTF-8 解码，emoji 与中文完整保留。
    若把 replace 当主手段，符号会变成 "?"——rc 虽然变 0，但数据被悄悄损坏，
    比崩溃更难发现（tests/test_cli_encoding.py::test_emoji_preserved_not_replaced
    专门盯这一点）。

    幂等：重复调用无副作用（reconfigure 可重复执行）。
    """
    for stream_name in ("stdout", "stderr"):
        stream = getattr(sys, stream_name, None)
        reconfigure = getattr(stream, "reconfigure", None)
        if reconfigure is None:
            # Python < 3.7 或已被重定向为不支持 reconfigure 的对象：保持原状。
            continue
        try:
            reconfigure(encoding="utf-8", errors="replace")
        except (AttributeError, ValueError, OSError):
            # 已 detach / 已关闭 / 被替换成非标准流的场景：不影响主流程。
            pass


# ---------------------------------------------------------------------------
# 声明源加载
# ---------------------------------------------------------------------------

def load_workflow(path=None):
    """读取唯一声明源 config/workflow.json。缺失即抛错，不静默降级。"""
    p = path or WORKFLOW_PATH
    with io.open(p, "r", encoding="utf-8") as f:
        return json.load(f)


# ---------------------------------------------------------------------------
# 规模分诊
# ---------------------------------------------------------------------------

# Bug 信号词：**仅当同时存在「故障语境」时才判 Bug**（见 BUG_CONTEXT）。
# 单靠信号词命中会把「增加异常恢复逻辑」「设计失败重试机制」「重命名 prefix」
# 全部误判成 Bug，从而走错整条根因排查流程。
#
# 本表是「可能是 Bug 的线索」，不是「出现即 Bug」。判 Bug 需要另一个不同词
# 提供语境——**不允许同一个词自我满足**（见 classify_scale 的 self_satisfied 剔除）。
BUG_SIGNALS = (
    "bug", "缺陷", "报错", "异常", "崩溃", "闪退", "失败", "不工作", "没反应",
    "无法", "不能", "错误", "修复", "排查", "故障", "内存泄漏", "死锁",
    "regression", "crash", "error", "broken", "fix",
    # 纯现象陈述（口语/运维常用）
    "挂了", "超时", "白屏", "不恢复", "卡死", "卡住", "宕机",
    "5xx", "返回500", "返回 500",
)

# 故障语境标记：描述的是「已发生的坏行为」，而不是「要做的新东西」。
#
# **本表不得与 BUG_SIGNALS 有交集**（除 PHENOMENON_WORDS 走旁证通道外）：
# 交集会让同一个词自我满足「信号 + 语境共现」，条件自己就成立了。
# P6 之前的实现正是这样（`失败`/`无法`/`不能` 同时在两表），
# 导致「统计失败率」「失败回调处理」被判 Bug。
#
# 所以本表刻意只放**纯语境词**——它们本身不是 Bug 信号，
# 只用来给信号词提供「已发生坏行为」的旁证。
BUG_CONTEXT = (
    # 现状描述
    "为什么", "怎么回事", "怎么办", "老是", "总是", "一直", "忽然", "突然",
    "偶发", "复现", "重现", "抛出", "抛出异常", "返回", "卡住", "卡死",
    "崩溃了", "报错了", "失败了", "不生效", "不工作", "没反应",
    "500", "502", "503", "504", "timeout", "异常了", "有 bug",
    # 排查动作（明确指向已存在的问题）
    "排查", "定位", "根因", "为什么报",
)

# 复核修正（P1-6 回归）：`排查/定位/诊断` 移出 STRONG_BUG 后，「排查 X 故障」
# 这类没有独立语境词的纯排查句会掉 light，跳过根因流程。用「排查动作 + 故障
# 宾语」单独成表判定：既保留「排查方案的风险/根因分析方法论/写一份故障排查
# 手册/整理一下排查思路」不判 Bug，又让「排查 X 故障/耗尽/慢查询」判 Bug。
_TROUBLESHOOT_RE = re.compile(
    r"(?:排查|定位|诊断)[^，。；、,;！？!?\n]{0,14}"
    r"(?:故障|异常|错误|报错|失败|崩溃|宕机|卡死|卡住|超时|白屏|闪退|"
    r"泄漏|死锁|耗尽|丢包|中断|闪断|不可用|连不上|打不开|不工作|"
    r"没反应|无响应|卡顿|延迟|抖动|慢查询|性能|瓶颈|根因)"
    r"(?:的)?(?:原因|问题|现象)?(?=[，。；、,;！？!?\n]|$)")

# 否定语境：这些词把「Bug 信号词」变成「要做的新功能」
FEATURE_CONTEXT = (
    "设计", "实现", "增加", "新增", "添加", "开发", "重命名", "重构",
    "统一", "规划", "写一个", "写个", "做一个", "做个", "搭建", "建设",
    "机制", "策略", "规则", "流程", "页面", "模块", "功能",
)

# 只读信号：请求不含任何写动作
WRITE_SIGNALS = (
    # 基础改动动词
    "改", "加", "创建", "新建", "删除", "移除", "修复", "实现", "开发",
    "写", "重构", "优化", "迁移", "升级", "替换", "接入", "配置",
    # I-04：单字改动动词「变更/改变」。此前缺失导致「数据模型变更」
    # /「接口变更」这类纯名词短语式改动被判只读，进而合规跳过 S1-S8
    # 全部门禁（无账本、无 FAIL 可查）。对照「修改数据模型」能判 large。
    "变更", "改变",
    # 设计/规划类（中文语境下「设计一个 X」几乎总是要落地实现，
    # 纯只读分析会说「分析/解释/评估/看看」，不会说「设计一个」）
    "设计", "规划", "方案设计", "起草", "制定",
    # 口语化改动（原来缺失导致「修一下」「换到」被判只读）
    "修一下", "修下", "改一下", "改下", "调整", "换到", "换成", "替换成",
    "统一", "对齐", "拆分", "合并", "抽取", "封装", "补上", "补齐", "加上",
    "联通", "打通", "上线", "部署", "回滚", "覆盖", "重写",
    # 结构/命名类重构
    "重命名", "改名", "挪", "拆", "并", "抽",
    # 执行/运行类（「训练一个模型」「微调」「跑一次」都是动手做事，不是只读分析）
    "训练", "微调", "跑一次", "跑一下", "执行", "运行", "编译", "构建",
    "生成", "导出", "导入", "批量处理", "清洗",
    # I-N-NEW：搭建/建设此前只在 FEATURE_CONTEXT（:141 新功能语境）与
    # NEW_BUILD_VERBS（能力词守卫）登记，唯本主表缺失——「搭建一个博客系统」
    # 「建设一个数据中台」被判只读，合规跳过 S1-S8 全部门禁。与 I-04「变更」
    # 同族：语境表/守卫表登记了动词、主表缺席（表间一致性校验已固化于
    # test_p4_consistency.py，再缺主表必红）。刻意**不进强动作表 STRONG_WRITE_ACTIONS**：
    # 「帮我看看这个搭建方案合理吗」是评审请求，强动作表会短路
    # readonly_hits 让它误落实施流程（守护反例已固化）。
    "搭建", "建设",
    # 「处理一下/处理下」只收**复合执行形态**（祈使句缓和词）。裸「处理」
    # 刻意不加：实测「怎么处理这个报错」（询问）会失守；「异常处理」
    # （名词语境）同。应急/事件响应是明确的执行任务（处置+复盘+整改），
    # 同样刻意不进强动作表（「应急响应预案帮我评估一下」须保持只读）。
    "处理一下", "处理下", "应急响应", "事件响应",
    # I-2 处置复合形态（遗留-② 最小解）：与「处理一下/处理下」同族。
    # 裸「处置」实测误伤面大（「危废处置资质有哪些」名词语境、「怎么处置
    # 这个告警」询问语境），只收祈使复合形态；裸「处置」句是已知覆盖
    # 缺口（见 README 残余风险），守护反例已固化于 test_scale_triage.py。
    "处置一下", "处置下",
    # A1（v3.2.8，D1=(a)）中文改动动词补缺：删掉/清空/格式化/注释掉/打开/关闭/
    # 重启/新增/做一个/改掉/去掉 此前或只在 NEW_BUILD_VERBS 登记、或完全缺席，
    # 「删掉旧的日志清理脚本」「重启订单服务」被判只读，合规跳过 S1-S8 全部门禁。
    # 刻意**不进强动作表 STRONG_WRITE_ACTIONS**：「怎么打开这个配置」是询问，由只读语境与疑问
    # 语境（_is_question_only）兜住；「新增/做一个/做个」与 NEW_BUILD_VERBS
    # 对齐（表间一致性由 test_p4_consistency.py 盯住）。
    "删掉", "干掉", "移除掉", "去掉", "清掉", "清空", "格式化", "注释掉",
    "打开", "关闭", "开启", "重启", "启动", "停机", "停用", "启用",
    "新增", "做一个", "做个", "改成", "改掉", "换掉", "挪走", "搬到",
    "补全", "填上", "修掉", "拆掉", "合并进", "覆盖掉", "上架", "下架",
    # 修复轮 4（M1，审查建议）：发布/落地/采用/关掉 此前缺席，导致
    # 「分析日志，然后发布到生产」「请分析这个方案，落地到生产」两拍句
    # 因第二拍无词表信号仍判只读（跳过 S1-S8 全部门禁）。
    # 「上线 / 启用」原已在表内，此处一并纳入回归锚（不得移除）。
    # 同样**不进强动作表**：名词化问句（「发布方案是什么」「上线流程
    # 有哪些」）靠后缀剥离仍判只读。
    "发布", "落地", "采用", "关掉",
)

# 英文写动作动词（A1）：此前 WRITE_SIGNALS 零英文动词，英文写任务全落只读。
# 必须经 _word_hit **整词**匹配——裸子串会让 add 命中 address、fix 命中
# prefix/fixture，把评审请求判成实施任务。刻意**只进写信号表、不进
# 强动作表**：强动作表只收中文硬写动词（会短路只读语境），英文词进去会
# 让「看看 update 日志有什么风险」这类评审请求误落实施流程。
# 多词动词（set up / tear down）不入表：未命中任何信号的新兜底是 light
# （可升级不可降级），比硬塞一个会误伤的 `set` 更安全。
ENGLISH_WRITE_VERBS = (
    "implement", "implements", "refactor", "rewrite", "delete", "remove",
    "drop", "create", "add", "build", "fix", "patch", "migrate", "upgrade",
    "downgrade", "replace", "rename", "deploy", "rollback", "revert",
    "optimize", "optimise", "scaffold", "generate", "export", "import",
    "merge", "split", "extract", "wrap", "bump", "wire", "encapsulate",
    "train", "clean", "update", "modify", "develop",
    # P2-1（修复轮 2）：屈折形式补缺。修前「Updated the config and rerun
    # the pipeline」「deleted the old logs」「removing deprecated code」全落
    # light_by_default（「未命中任何写动作信号」），实际是明确的改动任务。
    # 只补**词边界安全**的 -s/-ed/-ing 变形：_word_hit 走整词匹配，
    # `added` 不会命中 address/padding，`merged` 不会命中 unmerged。
    "added", "updates", "updated", "updating", "adds", "adding",
    "deleted", "deleting", "removed", "removing", "creates", "created",
    "creating", "fixed", "fixing", "patched", "patching",
    "migrated", "migrating", "replaced", "replacing", "renamed", "renaming",
    "deployed", "deploying", "generated", "generating",
    "extracted", "extracting", "merged", "merging", "split",
    "refactored", "refactoring", "rewritten", "rewriting",
    "implemented", "implementing", "optimized", "optimizing",
)

# 新建类动词守卫表：能力词（无法/不能）+ 本表动词共现 → 「要新增东西」，
# 不算故障陈述（「增加无法登录时的提示」）。I-1 提升为模块级：
# 一致性校验（test_p4_consistency.py）要求本表实施动词必须在 WRITE_SIGNALS
# 有登记（或显式豁免留档）——此前「搭建」在本表而主表缺席，
# 「搭建一个博客系统」误判只读，整条门禁链被合规跳过。
# 本表补「建设」：原表只有「搭建」，与 FEATURE_CONTEXT 不对称；
# 行为上只影响「无法…建设」的守卫覆盖（新功能方向，保守无实害）。
NEW_BUILD_VERBS = ("增加", "新增", "添加", "实现", "设计", "开发",
                   "做一个", "做个", "写一个", "写个", "搭建", "建设")

# 只读语境标记：明确的「只求理解、不求改动」表述。
# 出现这些词时，即使含「设计/方案/架构」等名词也判只读——
# 「帮我看看这个设计合理吗」是评审请求，不是实现请求。
READONLY_CONTEXT = (
    "分析", "解释", "说明", "讲解", "评估", "审查", "评审", "看看", "看一下", "看下",
    "合理吗", "有没有问题", "有什么风险", "怎么理解", "是什么", "为什么",
    "对比", "比较", "调研", "排查一下原因", "诊断", "审计",
    # 2026-12-08 补：实测「帮我审阅这份合同的风险点」「梳理一下现有接口的调用关系」
    # 「这份需求文档写得怎么样」全部落到 light——它们都是纯理解型请求，但不含
    # 上表任何词。以下四个词只作只读语境，不进强动作表（HARD_WRITE 早已不收它们）。
    "审阅", "梳理", "怎么样", "写得",
)

# 解释/科普意图：这些任务在「讲一个概念」，不是「修一个故障」。
# 用途仅限规模轴：抑制「纯现象陈述」单独成案，避免
# 「说明 Bug/失败 的判定」被判成 Bug 修复。
EXPLAIN_INTENT_WORDS = (
    "说明", "解释", "介绍", "科普", "对比", "是什么", "区别", "定义",
    "含义", "只读", "讲解", "怎么理解",
)

# 成对引号：引号内的短标签/名词通常是「被讨论的对象」，不是任务信号。
# 例如「说明 "Bug/失败" 的判定」里的 Bug/失败 是标签枚举。
META_QUOTE_PAIRS = (
    ('"', '"'), ("'", "'"), ("“", "”"), ("‘", "’"),
    ("「", "」"), ("『", "』"), ("《", "》"), ("`", "`"),
)
# 引号内若含实施动词，说明它是真实任务对象（如「修复「登录页」白屏」），
# 不得剥离——否则会把真正的故障对象一起清掉。
META_PROTECT_VERBS = (
    "修复", "修一下", "修下", "实现", "增加", "新增", "添加", "删除",
    "修改", "调整", "改", "写", "做", "搭建", "建设",
)

# 大任务信号：即使文件数少也升级
LARGE_SIGNALS = (
    "架构", "数据模型", "公共 api", "公共接口", "跨模块", "底层",
    "并发模型", "认证体系", "权限模型", "数据库迁移", "领域模型",
)

# 强故障标记：出现即无条件判 Bug（描述的就是坏现状）。
#
# 本表只放**无可歧义的完成态词**（`崩溃了`/`报错了`/`失败了`/`500`…）。
# 不放**可作名词/配置项的开放词**（`超时`/`白屏`/`挂了`/`闪退`/`失败`）——
# 那些是「现象词」，归 PHENOMENON_WORDS，见下方说明。
#
# **`无法` / `不能` 已移出本表**（缺陷 #9）：它们是「能力缺失」描述，
# 在新功能需求里出现频率高于故障报告
# （「增加无法登录时的提示」「实现一个不能重复提交的表单校验」）。
# 留在强故障表意味着：只要出现这两个词，「新功能语境占优」守卫就被
# `strong_hits` 自己抵消，守卫形同不存在。
STRONG_BUG = ("崩溃了", "报错了", "失败了", "不生效", "不工作", "没反应",
              "内存泄漏", "死锁", "500", "502", "503", "504",
              "为什么报", "老是", "总是", "一直", "偶发", "复现", "重现",
              "不恢复")

# 现象词：**既可作故障描述，也可作名词/配置项**。
#
# 这是 P6 修复的核心（复核审查发现 17/17 条正常需求被误判为 Bug）：
#   `超时` → 「设置请求超时时间为 30 秒」是配置项名，不是故障
#   `白屏` → 「白屏日志采集模块」是模块名
#   `闪退` → 「闪退率统计报表」是统计项
#   `挂了` → 「挂了自动重启策略」是策略名
#   `失败` → 「统计失败率」「失败回调处理」
#
# 判定规则：现象词单独出现**不足以**判 Bug，必须另有**完成态标记**或
# **具体故障语境**（见 PHENOMENON_FAILURE_MARKERS）。
# 把它们放进 STRONG_BUG（出现即判 Bug）会与「信号词 + 语境共现」形成自证：
# 同一个词同时是信号和语境，条件自己就满足了。
PHENOMENON_WORDS = ("挂了", "超时", "白屏", "闪退", "卡死", "卡住", "宕机",
                    "失败", "无法", "不能")

# 现象词要判 Bug，需要一个「确实已经坏了」的旁证。
#
# 两组标记的区别：
#   - 完成态后缀（`了`）：`页面白屏了` / `服务挂了` / `登录失败了`
#   - 持续/重复态（`一直`/`老是`/`总是`/`反复`）：`内存一直涨` / `一直不恢复`
#   - 故障主语（`生产`/`线上`/`接口`/`页面` + 现象词）：本机实测这些主语
#     与现象词的组合基本都是真故障报告，而不是配置动作
#
# 反面样本（必须不判 Bug）：`设置请求超时时间为 30 秒`（无完成态、有配置动词）、
# `超时重试机制`（纯名词）、`统计失败率`（统计动词 + 名词）。
PHENOMENON_FAILURE_MARKERS = (
    "了",            # 完成态：白屏了 / 挂了 / 失败了 / 超时了
    "一直", "老是", "总是", "反复", "持续", "不断",
    "不恢复", "无法恢复", "不可用", "连不上", "打不开",
)


# ---------------------------------------------------------------------------
# 信号词匹配纪律（P8 批次二 Task 5，对齐 zcode_expert_system._keyword_hits）
#
# 为什么不用 \b：Python3 的 \w 把汉字算作词字符，「返回5xx错误」里 `5xx`
# 紧邻汉字时 \b 判定失败——整词匹配会漏掉最常见的中文夹写。
# 这里手工判边界：命中位前一字符与后一字符不得是 [a-z0-9_]
# （汉字/空白/`-`/`.`/`+`/`#` 都算边界——`regression-test` 的 regression
# 仍算独立词，`接口返回500` 的 500 紧邻「回」也仍命中）。
# ---------------------------------------------------------------------------

_ASCII_WORD_CHARS = set("abcdefghijklmnopqrstuvwxyz0123456789_")


def _is_ascii_word(signal):
    """纯 ASCII 词（含 5xx 这类数字词）走整词匹配；含中文的词走子串。"""
    return all(ch.lower() in _ASCII_WORD_CHARS for ch in signal)


def _word_hit(signal, text):
    """信号词命中：ASCII 词整词、中文词子串（尾部数字段做边界）。

    修的破坏（裸子串 `s in text`）：`bug` 命中 de**bug**、`fix` 命中
    **fix**ture、`error` 命中 **error**s、STRONG_BUG 的 `500` 命中 **500**0——
    再叠加独立语境词就凑齐「信号 + 语境共现」，把正常需求判成 Bug。
    B-01：「返回500」尾部数字段被「返回5000」命中——中文词尾部数字段
    后不得紧跟数字（属更长数字串的一部分）。
    大小写维持既有行为：text 已在调用方 lower()，信号词本身全小写。
    """
    if not _is_ascii_word(signal):
        return _chinese_word_hit(signal, text)
    start = text.find(signal)
    n = len(signal)
    while start != -1:
        prev_ch = text[start - 1] if start > 0 else ""
        next_ch = text[start + n] if start + n < len(text) else ""
        if (prev_ch.lower() not in _ASCII_WORD_CHARS
                and next_ch.lower() not in _ASCII_WORD_CHARS):
            return True
        start = text.find(signal, start + 1)
    return False


def _chinese_word_hit(signal, text):
    """含中文信号词的子串匹配，尾部数字段做边界检查。

    修 B-01：「返回500」尾部数字段「500」，文本「返回5000行数据」中
    「500」后紧跟数字「0」，属「5000」的一部分，不得命中；而
    「接口返回500错误」中「500」后是「错」（非数字），仍命中。
    含中文且无数字尾部的词（如「修复」「异常」）维持裸子串，不受影响。
    """
    start = text.find(signal)
    while start != -1:
        n = len(signal)
        next_ch = text[start + n] if start + n < len(text) else ""
        if re.search(r'[0-9]+$', signal) and next_ch.isdigit():
            # 信号词以数字结尾且命中位置后紧跟数字 → 属更长数字串的一部分
            start = text.find(signal, start + 1)
            continue
        return True
    return False


def _write_hits(text):
    """规模轴写动作命中（A1：主表 + 英文动词，统一走 _word_hit）。

    裸子串 `s in text` 是 A1 的第二处根因：`add` 命中 address、`fix` 命中
    prefix——词表补得再多，只要判定不是整词，结论仍不可信。中文词走
    _chinese_word_hit（等价裸子串 + 尾部数字边界），英文词走整词边界。
    """
    hits = [s for s in WRITE_SIGNALS if _word_hit(s, text)]
    hits += [v for v in ENGLISH_WRITE_VERBS if _word_hit(v, text)]
    return hits


# 纯疑问语境标记（A1 兜底改 light 后的只读保留通道）。
#
# 修复轮 2（P1-1）收紧：修前的标记表含裸「吗」「？」「?」，判定只要求
# 「命中标记 且 无写信号」——实测「能顺手把超时时间调成 30 秒吗」
# 「把它删了行不行？」「要不要先把开关关掉？」全部判 readonly_by_question。
# readonly 是「跳过 S1-S8 全部门禁」的最大特权，不能由「句尾有个问号」授予。
#
# 新契约：只保留**解释型疑问**（求理解）——必须命中解释型标记，且不含
# 祈使标记（见 QUESTION_IMPERATIVE_MARKERS），且无写信号。
# 仅「吗/？」不构成只读依据。
QUESTION_MARKERS = (
    "怎么", "如何", "为什么", "是什么", "有哪些", "是否",
    "区别", "含义", "什么", "怎么理解",
)

# 祈使标记：句中有「让谁去做某事」的指令成分——即使带「吗/？」也不是求理解。
QUESTION_IMPERATIVE_MARKERS = (
    "把", "帮我", "给我", "替我", "麻烦", "能不能帮我",
    "要不要", "行不行", "可不可以",
)

# 名词化后缀：`<写动词>+方式/流程/…` 是「被讨论的对象」，不是写动作本身。
# 少了这层豁免，「有哪些部署方式」会因主表收了「部署」被挡在疑问通道之外
# （要求「无写信号」与要求「该句仍 readonly」互相打架）。
QUESTION_NOMINAL_SUFFIXES = (
    "方式", "流程", "方案", "方法", "机制", "区别", "策略", "步骤",
    "规范", "文档",
)

# 只读语境的「第二拍」标记（P1-2，修复轮 3）：先问一句、再动手做一句。
# 与「剥离后残留的写信号」同时成立时，才否决只读语境——单看标记会误伤
# 「先/再」出现在非顺承位置的评审请求，单看写信号会误伤名词/定语用法。
READONLY_EXECUTION_MARKERS = ("然后", "接着", "随后", "之后", "再", "先")


# 名词化「被指称对象」的**左侧**指示词：`这个设计`/`这种部署` 是名词短语，
# 不是动作。右侧后缀表只管「部署方式」，管不到「这个部署」——两个方向都要剥，
# 否则只读语境的评审请求（「帮我看看这个设计合理吗」，`设计` 在 WRITE_SIGNALS
# 里）会被自己句中的名词对象劫持，误落实施流程。
WRITE_NOMINAL_PREFIXES = ("这个", "这种", "这次", "这项", "这些", "上述")

# 处置动词（修复轮 4，M1）：指示词前一位是这些字时，指示词在指代**宾语**，
# 不是把动词名词化——`把这个部署到生产` 里的「这个」是「部署」的宾语，
# 整句是祈使执行；`这个部署方案` 才是名词短语。
DISPOSAL_VERBS = ("把", "将", "让", "给", "对", "为", "替")

# 分句分隔符（修复轮 4，M1）：只读分支必须按子句校验「第二拍」。
# 修前只认顺承词（READONLY_EXECUTION_MARKERS），纯标点/换行分隔的两拍句
# （「审查这个 PR，重启服务」「分析这个方案。部署到生产」「…\n部署到生产」）
# 的第二拍执行被完全无视，整句拿到 readonly（＝跳过 S1-S8 全部门禁）。
# 修复轮 5（M1 收口）：补 全角/半角冒号、破折号/减号、圆括号、竖线——
# 「分析这个方案：部署到生产」「…——部署到生产」「…（部署到生产）」
# 「…|部署到生产」此前切不出第二拍，整句 readonly。括号与竖线在中文里
# 不是分句边界，切开会把括号内的写动词当成执行（fail-closed，已登记）。
CLAUSE_SPLIT_RE = re.compile(r"[，。；、,.;\n：:—－（）()|]")

# 分句校验里**不单独构成第二拍证据**的词：
#   · 设计/规划/起草/制定/方案设计 —— 中文里同时是名词，与只读语境同句时
#     既有契约按名词/定语用法处理（见 :757 对 `分析…并设计提高准确率` 的
#     说明，`设计` 刻意不在强动作表）；
#   · 「并」——同形连词。WRITE_SIGNALS 收它只为「拆并」类重构表述，
#     出现在「并设计…」里是连词而非动作，不能凭一个「并」否决只读。
CLAUSE_SOFT_VERBS = ("设计", "规划", "起草", "制定", "方案设计", "并")

# 顺序承接标记（修复轮 5，M1 收口）：同一分句内「只读词 → 标记 → 写动词」
# 是两拍执行——只读词不得因为「整分句含只读词」就把其后的执行一并豁免。
# 修前 `_has_execution_clause` 按整分句跳过，「分析后部署到生产」
# 「分析并重启服务」「评估后上线」全部掉进只读通道。
SEQUENTIAL_HANDOFF_MARKERS = ("之后", "后", "完", "再", "并")

# 修复轮 6（P1）：此处原有 `SEQUENTIAL_HANDOFF_WINDOW = 3` 的距离约束已删除。
# 修前「顺序标记 → 写动词」必须相隔 ≤3 字，否则不算承接——承接前缀里一旦夹
# 状语或处置词组（`分析后立刻把整个服务重启` 的「立刻把整个服务」、
# `分析后对生产环境做部署` 的「对生产环境做」），整句就被放行成 readonly
# （＝跳过 S1-S8 全部门禁）。窗口本身不承担任何防护：真正的护栏是下方
# `_write_hits(lead_text)`（承接前缀里出现任何写信号即不算承接，
# `分析并设计提高准确率` 被「并」承接的是 soft 的「设计」，「提高」是它的
# 宾语）与 lead_text 的只读词复查这一对判据，二者与距离无关。


def _has_sequential_handoff(clause):
    """分句内是否存在「只读词 → 顺序标记 → 写动词」的两拍承接。

    只看同一分句：跨分句的第二拍由 `_has_execution_clause` 的既有判据负责。
    写动词取 `_question_write_hits`（逐处剥离名词化对象）再滤掉 soft 族。
    """
    hits = [h for h in _question_write_hits(clause)
            if h not in CLAUSE_SOFT_VERBS]
    if not hits:
        return False
    readonly_positions = [clause.find(r) for r in READONLY_CONTEXT if r in clause]
    if not readonly_positions:
        return False
    earliest_readonly = min(readonly_positions)
    for marker in SEQUENTIAL_HANDOFF_MARKERS:
        marker_pos = clause.find(marker)
        while marker_pos != -1:
            body_start = marker_pos + len(marker)
            # 只读词必须在标记之前（「先评估、后执行」；「执行后评估」不走本判据）。
            if marker_pos > earliest_readonly:
                for h in hits:
                    for pos in _iter_write_occurrences(clause, h):
                        lead = pos - body_start
                        # 修复轮 6（P1）：不再限制承接前缀长度（见上方常量处说明），
                        # 只要求写动词出现在标记之后；是否算「承接」全由 lead_text
                        # 的双护栏判定。
                        if lead < 0:
                            continue
                        lead_text = clause[body_start:pos]
                        if _write_hits(lead_text):
                            continue
                        if any(r in lead_text for r in READONLY_CONTEXT):
                            continue
                        return True
            marker_pos = clause.find(marker, marker_pos + 1)
    return False


def _iter_write_occurrences(text, verb):
    """逐个产出 verb 在 text 中的出现位置（英文按整词边界，不吃 address 里的 add）。"""
    if verb.isascii():
        pattern = re.compile(
            r"(?<![A-Za-z0-9_])%s(?![A-Za-z0-9_])" % re.escape(verb))
        for m in pattern.finditer(text):
            yield m.start()
        return
    start = text.find(verb)
    while start != -1:
        yield start
        start = text.find(verb, start + 1)


def _is_nominal_occurrence(text, start, verb):
    """该处出现是否只是「被讨论的名词对象」（名词化豁免的唯一判据）。

    两侧都要看：
      右侧后缀：`部署方式`/`删除流程` —— 动词做定语修饰后缀名词；
      左侧指示：`这个设计`/`这种部署` —— 动词被指示词指称为对象。

    **2026-12-08 对抗验证修正**：修前只看「动词后是否紧跟后缀词」，于是
    `审阅完就删除文档` 里的「删除文档」被当成名词化豁免——因为 `文档` 在
    后缀表里。但这是**动宾结构**（删除的对象是文档），不是「删除文档的方式」。
    判据补一条：动词后若先出现**完成态/体标记**（完/了/掉/好/成/过/起来/
    下去），说明它已作谓语，不是定语 → 不算名词化。
    """
    tail = text[start + len(verb):]
    # 完成态标记紧跟动词 → 已作谓语（`删除完文档`/`删除了文档`），非定语
    if any(tail.startswith(m) for m in _ASPECT_MARKERS):
        return False
    # 左侧是衔接词/副词（就/然后/再/先/并/立刻/马上…）→ 该动词是谓语，
    # 后缀词只是它的**宾语**，不是被修饰的中心词（`审阅完就删除文档`）。
    head = text[:start]
    if any(head.endswith(w) for w in _PREDICATE_LEADS):
        return False
    if any(tail.startswith(suf) for suf in QUESTION_NOMINAL_SUFFIXES):
        return True
    for pre in WRITE_NOMINAL_PREFIXES:
        if not head.endswith(pre):
            continue
        before = head[:-len(pre)]
        # 修复轮 4（M1）：左侧指示词前一位是处置动词时不是名词化。
        # 修前 `_is_nominal_occurrence("把这个部署到生产", 3, "部署")` 为 True，
        # 于是「帮我看看这个脚本，把这个部署到生产」的第二拍被当成名词对象豁免。
        if before and before[-1] in DISPOSAL_VERBS:
            continue
        return True
    return False


# 完成态/体标记（2026-12-08）：紧跟在动词后时，该动词已作谓语而非定语。
_ASPECT_MARKERS = ("完", "了", "掉", "好", "成", "过", "着", "起来", "下去", "一下")

# 谓语前导词（2026-12-08）：紧邻动词左侧出现时，该动词是谓语而非定语。
# `审阅完就删除文档` 的「就」、`分析后然后生成方案` 的「然后」都属此类——
# 后缀词（文档/方案）在这里是**宾语**，不是被修饰的中心词。
_PREDICATE_LEADS = ("就", "然后", "再", "先", "并", "接着", "随后", "立刻",
                    "马上", "立即", "之后", "后", "才", "便", "即")


def _question_write_hits(text):
    """写信号命中：**按出现位置**剥离名词化对象（P1-1，修复轮 3）。

    修前是「按动词」整类豁免（`any(h + suf in text)`）：文本里只要出现过一次
    「部署方式」，该动词的**所有**出现都被清掉——
    「有哪些部署方式，然后部署到线上」的第二处「部署」是真实执行，却因第一处
    的名词化被连带豁免，整句掉进只读通道（= 跳过 S1-S8 全部门禁）。
    现逐处判定：只要有一处不是名词化对象，该动词仍算写信号。
    """
    hits = []
    for h in _write_hits(text):
        for pos in _iter_write_occurrences(text, h):
            if not _is_nominal_occurrence(text, pos, h):
                hits.append(h)
                break
    return hits


# 只读短路的「强写动作」表（P0-A 修复，2026-12-08）。
#
# 修前的破坏（实测）：只读语境分支只检查 12 个 HARD_WRITE 动词，而判写主表
# WRITE_SIGNALS 有 60+ 词。`构建/搭建/训练/生成/导出/封装` 全在主表、全不在
# 短路表，于是「搭建诊断平台」「构建代码审查系统」这类**明确写任务**被判
# readonly——而 readonly 会跳过 S1-S8 全部门禁（fail-open）。
#
# 为什么不能简单用 `write_hits` 或把词全塞进 HARD_WRITE：
#   · WRITE_SIGNALS 含「设计/规划/制定」——`分析并设计提高准确率` 是评审请求，
#     测试明文锁定必须保持 readonly（tests/test_review_round5_fixes.py）；
#   · 单字「改/加/写」在否定句（`不要修改任何文件`）里不是执行。
# 因此本表只收**实施类**动词，且判定时逐处剥离名词化对象与否定语境
# （`搭建方案` 不算、`搭建平台` 算；`不要删除` 不算、`删除流程` 不算）。
STRONG_WRITE_ACTIONS = frozenset(
    # 原 HARD_WRITE（解释位置判定也改用它之后，口径只此一处）
    {"实现", "开发", "重构", "创建", "新建", "删除", "修复", "迁移",
     "升级", "替换", "接入", "配置"}
    | {
        # P0-A 实测误判的实施类动词
        "构建", "搭建", "建设", "训练", "生成", "导出", "封装",
        "批量处理", "清洗", "补齐", "补全", "重写", "部署", "上线",
        "新增", "优化", "跑一次", "跑一下", "做一个", "做个",
        # 常见执行动词：与只读语境同句时同样是真实动作
        "删掉", "清空", "重启", "启动", "停用", "启用",
        # 单字动词不收——它们只在「量词/一下」形态（写一个/改一下/加个）
        # 才算动作，见 STRONG_QUANTIFIED_ACTION_RE；裸「怎么改 X」保持只读。
        #
        # 2026-12-08 补：主表有、强动作表漏的实施类词（实测「写得不好的地方
        # 改掉」被判只读——`改掉` 在主表却不在强动作表，只读短路识别不到）。
        # 只收**明确实施**、名词化频率低的；`设计/规划/制定/起草/方案设计`
        # 与单字/连词（并/写/加/改/拆/抽/挪）刻意保留在外（前者靠量词通道，
        # 后者名词化太频繁）。
        "修一下", "修下", "修掉", "改一下", "改下", "改成", "改掉",
        "移除", "移除掉", "去掉", "清掉", "拆掉", "拆", "拆分", "合并",
        "合并进", "抽取", "换到", "换成", "换掉", "替换成", "搬到", "挪走",
        "补上", "填上", "加上", "对齐", "统一", "打通", "联通", "覆盖",
        "覆盖掉", "注释掉", "格式化", "重命名", "改名",
        "上架", "下架", "停机", "回滚", "发布", "落地", "采用",
        "导入", "导出", "编译", "运行", "执行", "微调", "调整", "处理一下",
        "处理下", "处置一下", "处置下",
        # 「事件响应/应急响应」刻意**不收**：它们是名词短语（「应急响应预案」），
        # 加入强动作表会让「应急响应预案帮我评估一下」误落 light（既有只读契约）。
        "打开", "关闭", "开启", "关掉",
    }
)

# 否定词：紧邻写动词（前 6 字内）出现时，该处不是执行动作。
# 只收多字、无歧义的否定词——裸「别/勿」会命中「特别/区别/类别」。
NEGATION_WORDS = ("不要", "禁止", "无需", "不必", "不得", "不准", "请勿", "勿要")

# 量词/祈使形态的实施动作（P0-A）：`设计一个/一套 X`、`做一套 X`、
# `写一个 X`、`改一下 X`、`加个 X` 是动作；`这个设计`、`分析并设计提高
# 准确率`、`怎么改这个配置` 没有这些形态，保持既有的名词化豁免契约。
STRONG_QUANTIFIED_ACTION_RE = re.compile(
    r"(设计|规划|制定|起草|做|写|改|加)\s*"
    r"(?:一个|一套|一种|一款|一份|一项|一下|个|套|下)")


def _is_negated_occurrence(text, start, verb):
    """该处写动词是否处于否定语境（`不要修改`/`禁止删除`）。"""
    head = text[max(0, start - 6):start]
    return any(n in head for n in NEGATION_WORDS)


def _strong_write_hits(text):
    """只读短路的强写动作命中：逐处剥离名词化与否定语境（P0-A）。

    与 `_question_write_hits` 的区别只在词表：这里只认 STRONG_WRITE_ACTIONS，
    避免「设计/规划/制定」这类名词化高频词把评审请求误落实施流程。

    另加一条**量词形态**通道：`设计一个 X` / `做一套 X` 是动作，而
    `帮我看看这个设计`、`分析并设计提高准确率` 是名词/定语——量词是区分
    两者的最小证据。该通道只认动词+量词紧邻的形态，不放宽单字词表。

    **2026-12-08 对抗验证修正**：量词通道此前不看宾语——`做一下分析`、
    `写一下评审意见` 被判动作（旧版 readonly）。现在宾语含只读词时不计数。
    """
    hits = []
    for h in _write_hits(text):
        if h not in STRONG_WRITE_ACTIONS:
            continue
        for pos in _iter_write_occurrences(text, h):
            if _is_nominal_occurrence(text, pos, h):
                continue
            if _is_negated_occurrence(text, pos, h):
                continue
            if _is_attributive_occurrence(text, pos, h):
                continue
            hits.append(h)
            break
    # 量词形态：`设计/规划/…/做/写/改/加 + 一个/一套/…`
    for m in STRONG_QUANTIFIED_ACTION_RE.finditer(text):
        verb = m.group(1)
        if _is_negated_occurrence(text, m.start(1), verb):
            continue
        # 对抗验证修正：宾语是只读对象（分析/评估/审查/评审/审计/对比…）时
        # 不算实施动作——`做一下分析`、`写一下评审意见` 是评审请求。
        object_part = text[m.end():]
        # 「做一套评估体系」是实施（宾语的中心词是「体系」），「做一下分析」
        # 才是评审——只读词后面若紧跟的是实施对象名词，仍算动作。
        if (any(object_part.startswith(w) for w in _READONLY_OBJECT_HEADS)
                and not any(w + tail in object_part
                            for w in _READONLY_OBJECT_HEADS
                            for tail in _BUILD_OBJECT_TAILS)):
            continue
        if verb not in hits:
            hits.append(verb)
        break
    return hits


# 只读宾语头（2026-12-08）：量词通道后接这些词时，是「对某物做分析」的评审
# 请求，不是实施动作。
_READONLY_OBJECT_HEADS = (
    "分析", "评估", "审查", "评审", "审计", "对比", "比较", "梳理",
    "审阅", "总结", "报告", "说明", "调研", "诊断",
)

# 实施对象中心词：只读词 + 这些词 = 要构建的东西（评估体系、分析系统）。
_BUILD_OBJECT_TAILS = (
    "体系", "系统", "平台", "模块", "服务", "工具", "引擎", "管线", "管道",
    "框架", "组件", "接口", "脚本", "程序", "应用", "产品", "功能",
)


def _is_attributive_occurrence(text, start, verb):
    """该处动词是否作**定语**修饰紧随其后的名词（`部署架构`/`执行计划`）。

    对抗验证实测的回归：强动作表扩充后，`部署架构是什么` 里的「部署」被
    当作动作，叠加 LARGE_SIGNALS 的「架构」直接判 large——纯信息问句升级到
    跑满九阶段。`执行计划`、`启动参数`、`优化建议`、`统一身份认证` 同族。

    判据：动词后紧跟 `_ATTRIBUTIVE_TAILS` 之一，且其后不是完成态标记
    （`部署完` 是谓语，`部署架构` 是定语）。
    """
    tail = text[start + len(verb):]
    # 2026-12-08 复核补：单字写动词紧接疑问焦点（`执行计划怎么写` 的「写」在句尾、
    # 后面是「怎么」）是提问，不是动作。裸单字 + 疑问标记 = 疑问焦点用法。
    if len(verb) == 1 and (not tail or any(tail.startswith(m) for m in QUESTION_MARKERS)):
        return True
    # `回滚的风险`：动词 + 的 + 名词 = 定语（中间的「的」要跳过）
    if tail.startswith("的"):
        tail = tail[1:]
    for t in _ATTRIBUTIVE_TAILS:
        if not tail.startswith(t):
            continue
        rest = tail[len(t):]
        # 2026-12-08 复核补：中心词后若紧跟**另一个中心词**（`身份认证`、
        # `参数配置`），那是复合名词的一部分，不是「动词仍是谓语」的证据。
        # 修前 `统一身份认证是什么` 因「身份」后面还有「认证」被判谓语，
        # 从 HEAD 的 readonly 退化成 medium（我引入的回归）。
        while True:
            _nxt = next((x for x in _ATTRIBUTIVE_TAILS if rest.startswith(x)), None)
            if _nxt is None:
                break
            rest = rest[len(_nxt):]
        # 中心词之后必须是句子的**终点或疑问焦点**，才算「动词+中心词」
        # 构成的完整名词短语：`部署架构是什么`、`执行计划有什么问题`。
        # 若中心词后面还跟着别的词（`优化日志分析流程` 里 `日志` 之后还有
        # `分析流程`），说明它只是多层定语的一层，动词仍是谓语。
        if not rest or rest.startswith(("是什么", "有哪些", "有什么", "如何",
                                        "怎么样", "怎样", "怎么", "的", "吗",
                                        "呢", "。", "？", "?", "，", ",", "和",
                                        "与", "及", "或")):
            return True
        return False
    return False


# 定语中心词（2026-12-08）：动词 + 这些词 = 名词短语（部署架构 / 执行计划）。
_ATTRIBUTIVE_TAILS = (
    "架构", "计划", "参数", "建议", "身份", "认证", "配置项", "策略",
    "拓扑", "规范", "流程", "方案", "机制", "模型", "清单", "报表",
    "日志", "文档", "说明", "指南", "手册", "标准", "口径", "体",
    # 2026-12-08 对抗验证补：`评估一下回滚的风险`、`清理的边界` 同族
    "风险", "问题", "影响", "成本", "边界", "范围", "条件", "前提",
)


def _split_clauses(text):
    """按 `[，。；、,.;\\n]` 切分并去掉空分句（修复轮 4，M1）。"""
    return [c.strip() for c in CLAUSE_SPLIT_RE.split(text or "") if c.strip()]


def _has_execution_clause(text):
    """是否存在与只读语境**分开成句**的执行分句（修复轮 4，M1）。

    判据：分句内没有任何只读语境词，且逐处剥离名词化对象后仍有写信号。

    为什么不只看写信号：名词/定语用法无法穷尽（预案/日志/字段名/准确率…），
    `应急响应预案帮我评估一下`「看看 update 日志里有什么风险」这类单拍评审
    请求里的写动词都是被讨论的对象，裸判会把只读反向劣化成 light。
    与只读语境同处一句的写信号维持豁免——只有它**独立成句**（标点/换行/
    顺承词都算）才是「先问一句、再动手做一句」的第二拍。
    修复轮 5（M1 收口）：含只读词的分句不再整句豁免——分句内「只读词 →
    顺序标记（后/完/之后/再/并）→ 写动词」仍是第二拍（`_has_sequential_handoff`）。
    """
    for clause in _split_clauses(text):
        if any(r in clause for r in READONLY_CONTEXT):
            if _has_sequential_handoff(clause):
                return True
            continue
        # 2026-12-08 对抗验证修正：此处原用 `_question_write_hits`，它**不剥离
        # 否定语境**——`分析一下，不要合并这两个分支` 的「合并」被判执行分句，
        # 而同一句去掉逗号后走 `_strong_write_hits`（剥离否定）判 readonly，
        # 两条判据不一致。现在排除否定语境里的命中。
        hits = [h for h in _question_write_hits(clause)
                if h not in CLAUSE_SOFT_VERBS
                and not _is_negated_hit_in_clause(clause, h)]
        if hits:
            return True
    return False


def _is_negated_hit_in_clause(clause, hit):
    """该分句里 hit 的**所有**出现是否都在否定语境中（是则不算执行）。"""
    positions = list(_iter_write_occurrences(clause, hit))
    if not positions:
        return True
    return all(_is_negated_occurrence(clause, p, hit) for p in positions)


def _is_question_only(text):
    """解释型疑问且无**谓语用法的**写信号——兜底改 light 后仍判只读的疑问通道。

    三条件与：①命中解释型标记；②不含祈使标记；③无写信号（名词化对象态除外）。

    **2026-12-08 复核修正**：修前第 ③ 条只看 `_question_write_hits`（剥名词化），
    于是 `执行计划怎么写`、`启动参数有哪些`、`优化建议有哪些` 这类**纯信息问句**
    被判 medium——因为它们不含任何 `READONLY_CONTEXT` 词（`有哪些`/`怎么写` 不在
    那张表里），落到「有写信号 → 按文件数判中任务」。但句中的「执行/启动/优化」
    都是**定语**（修饰「计划/参数/建议」），不是谓语。
    现在：写信号若**全部**是定语/量词宾语用法，也视为「无有效写信号」。
    """
    t = text or ""
    if not any(m in t for m in QUESTION_MARKERS):
        return False
    if any(m in t for m in QUESTION_IMPERATIVE_MARKERS):
        return False
    if not _question_write_hits(t):
        return True
    # 还有写信号：只有当它们**全都**是定语用法时，才仍算「无有效写信号」
    return _all_write_hits_attributive(t)


def _all_write_hits_attributive(text):
    """文本里每个写信号的**每一处**出现是否都是定语用法。

    空文本或无语料时返回 False（保守：不因「找不到」而放行）。
    只要有一处是谓语用法，就返回 False——保留写任务。
    """
    found_any = False
    for h in _write_hits(text):
        for pos in _iter_write_occurrences(text, h):
            found_any = True
            if _is_negated_occurrence(text, pos, h):
                continue          # 否定语境不算谓语，跳过
            if not _is_attributive_occurrence(text, pos, h):
                return False
    return found_any


def _is_explain_intent(text):
    """任务是否在解释/说明一个概念，而不是修复一个故障。"""
    return any(w in (text or "") for w in EXPLAIN_INTENT_WORDS)


def _strip_meta_spans(text):
    """剥离「被讨论的短标签」：引号内 ≤12 字且不含实施动词时替换为空格。

    真实故障对象会带实施动词（`修复「登录页」白屏`），因此保留；
    `说明 “Bug/失败” 的判定` 里的标签枚举会被清掉。
    代码块整体视为示例，不参与规模信号。
    """
    t = text or ""
    t = re.sub(r"```.*?```", " ", t, flags=re.S)
    for left, right in META_QUOTE_PAIRS:
        pattern = re.compile(
            re.escape(left) + r"([^" + re.escape(right) + r"\n]{1,12})"
            + re.escape(right)
        )

        def repl(m):
            inner = m.group(1)
            if any(v in inner for v in META_PROTECT_VERBS):
                return m.group(0)
            return " "

        t = pattern.sub(repl, t)
    return t


def classify_scale(task_description, file_count=None):
    """规模轴分诊。

    返回 dict：
      scale        只读/轻量/中任务/大任务/Bug 之一（英文键）
      label        中文显示名
      reasons      判定依据列表（必须可复核）
      trim         该规模的阶段裁剪表
      min_gates    该规模的最少门禁清单

    判定顺序（不可颠倒）：
      1. Bug 优先——Bug 有专门的根因流程，规模判定会让它走错路径
      2. 只读——无写动作则直接结束，不进入工程流程
      3. 大任务——架构级信号优先于文件数
      4. 中/轻量——按文件数
    """
    text = (task_description or "").lower()
    # N-03：清洗零宽/不可见字符后再匹配。「修​复登录 bug」中零宽空格
    # 把「修复」切成「修」「复」，导致写动作信号漏判、Bug 被误落只读。
    # 覆盖 ZWSP/ZWJ/ZWNJ/LRM/RLM/BOM/软连字符等常见不可见字符。
    text = re.sub(r"[​-‏⁠-⁤﻿­]", "", text)
    text = _strip_meta_spans(text)
    wf = load_workflow()
    scales = wf["scale"]
    reasons = []

    # --- 1. Bug 判定：信号词 + **独立的**故障语境 ---
    #
    # 两道门槛必须由**不同词**满足。只靠 BUG_SIGNALS 命中会误判新功能请求
    # （「增加异常恢复逻辑」「设计失败重试机制」「重命名 prefix」）；
    # 但若同一个词同时充当「信号」与「语境」，条件就自我满足了。
    #
    # 这正是 P6 复核审查发现的 17/17 误判的结构性根因：
    #   `超时` 同时在两张表 → 「超时重试机制」「统计失败率」全部判 Bug。
    #
    # 修法有两层：
    #   ① 自证剔除：既在 bug_hits 又在 ctx/strong 里的**同一词**剔掉，
    #      要求由另一个词提供语境；
    #   ② 现象词需旁证：`挂了`/`超时`/`白屏`/`闪退` 这类可作名词/配置项的
    #      开放词，必须有完成态或持续态标记（`了`/`一直`/`不恢复`…）才算故障。
    # 五张表统一走 _word_hit（Task 5 同根因不留半成品）：BUG_SIGNALS/BUG_CONTEXT/
    # STRONG_BUG 含 ASCII 词（bug/fix/error/500/timeout…），裸子串会在
    # debug/fixture/errors/5000 上误命中。
    bug_hits = [s for s in BUG_SIGNALS if _word_hit(s, text)]
    bug_ctx_hits = [s for s in BUG_CONTEXT if _word_hit(s, text)]
    feature_ctx_hits = [s for s in FEATURE_CONTEXT if _word_hit(s, text)]
    strong_hits = [s for s in STRONG_BUG if _word_hit(s, text)]
    phenomenon_hits = [s for s in PHENOMENON_WORDS if _word_hit(s, text)]

    independent_ctx = [s for s in bug_ctx_hits if s not in bug_hits]
    independent_strong = [s for s in strong_hits if s not in bug_hits]
    explain_intent = _is_explain_intent(text)
    troubleshoot_hit = bool(_TROUBLESHOOT_RE.search(text))

    # 现象词的判据（三层，见 _has_failure_marker / _phenomenon_as_nominal）：
    #   ① 有完成态/持续态旁证 → 算故障（`页面白屏了`）
    #   ② 现象词被用作名词/配置项 → **不算**故障（`超时重试机制`）
    #   ③ 都不成立时按陈述句处理 → 算故障（`登录失败`、`无法登录`）
    phenomenon_backed = ([s for s in phenomenon_hits
                          if not _phenomenon_word_is_nominal(text, s)
                          and _has_failure_marker(text)]
                         if phenomenon_hits else [])

    # 能力词（`无法`/`不能`）在新功能语境下不算故障。
    #
    # 「增加无法登录时的提示」「实现一个不能重复提交的表单校验」——
    # 这两句的主诉是**要新增东西**，`无法/不能` 只是在描述要新增的校验规则。
    # 而「无法登录模块」「不能提交的流程」没有新建动词（`模块`/`流程` 只是
    # 名词尾巴，不是「增加/实现/设计」这类动作），主诉仍是故障。
    #
    # 判据：能力词 + **新建类**动词 → 不算故障。
    # 只认新建/设计类动词，不认 `模块`/`流程`/`功能` 这类纯名词。
    ABILITY_WORDS = ("无法", "不能")
    # NEW_BUILD_VERBS 已提升为模块级常量（原为函数局部）：
    # 供 test_p4_consistency.py 的表间一致性校验锚定——它是守卫表，
    # 与 WRITE_SIGNALS 主表的成员对应关系必须有测试盯住（I-N-NEW 缺陷）。
    ability_hits = [w for w in ABILITY_WORDS if w in text]
    # 能力词 + 新建动词 → 新功能需求
    if ability_hits and any(v in text for v in NEW_BUILD_VERBS):
        phenomenon_backed = [s for s in phenomenon_backed if s not in ability_hits]
    # 能力词 + 「功能/校验/规则/逻辑/页面/模块」结尾，且能力词后跟长定语
    # （≥4 字）→ 是「某个规则的描述」，不是故障陈述。
    #   例：`不能同时上传两个文件的校验功能`（能力词后 10 字定语 + 「功能」）
    #   反例：`无法登录模块`（能力词后 2 字 `登录` + 「模块」）→ 仍判故障
    elif ability_hits and re.search(
            r"(?:无法|不能).{4,}?(?:功能|校验|规则|逻辑|页面|模块|流程)\s*$", text):
        phenomenon_backed = [s for s in phenomenon_backed if s not in ability_hits]

    if bug_hits and (
            independent_ctx
            or independent_strong
            or (phenomenon_backed and not explain_intent)):
        # 新功能语境占优且无独立强故障/无旁证 → 不判 Bug，按改动处理。
        if feature_ctx_hits and not (independent_strong or phenomenon_backed):
            reasons.append(
                "含 Bug 信号词（%s）但语境是新功能（%s），不判 Bug"
                % ("、".join(bug_hits[:3]), "、".join(feature_ctx_hits[:3]))
            )
        else:
            reasons.append("命中 Bug 信号词：%s" % "、".join(bug_hits[:5]))
            if independent_ctx:
                reasons.append("命中独立故障语境：%s" % "、".join(independent_ctx[:4]))
            if phenomenon_backed and not independent_ctx:
                reasons.append(
                    "现象词有故障旁证（%s）→ 判 Bug" % "、".join(phenomenon_backed[:3]))
            return _build("bug", scales, wf, reasons, fallback="bug_signal")

    # --- 1a（补救支路，R9）：显式修复动作 + 故障信号词，且无新功能语境 ---
    #
    # BUG_CONTEXT 与 BUG_SIGNALS 刻意零交集（P6 防自证），导致
    # 「修复登录接口的鉴权 bug」这类句子：bug/修复 皆是信号词，
    # 句中却无独立语境词（为什么/卡死/500...），走不到 :348 的
    # 门槛，误落 light，根因排查链路丢失。
    #
    # 此处补一条跨表通道：显式修复动词与信号词共现 → 判 Bug。不动
    # BUG_SIGNALS / BUG_CONTEXT 两表，保持零交集；只由修复类动词与
    # bug_hits 共同触发，避免单一词自证。
    #
    # I-01：语境判定改为「位置优先」而非「无新功能语境」。
    #   「修复登录接口的鉴权 bug，顺便增加日志采集」——修复动词在前、
    #   增加在后（次要从句），主诉是 Bug 修复 → 判 Bug。
    #   「增加修复后的日志采集功能」——增加在前（主诉）、修复在后
    #   （定语），主诉是新功能 → 维持 feature_ctx 拦截，不判 Bug。
    HARD_FIX_WORDS = ("修复", "修一下", "修下", "改修", "bugfix",
                      "hotfix", "补丁", "打补丁")
    fix_hits = [w for w in HARD_FIX_WORDS if w in text]
    # 位置优先：新功能动词出现在修复动词之前 → 主诉是新功能，拦截判 Bug
    feature_first = False
    if feature_ctx_hits and fix_hits:
        fix_pos = min(text.find(w) for w in fix_hits if text.find(w) != -1)
        feat_pos = min(text.find(v) for v in feature_ctx_hits if text.find(v) != -1)
        feature_first = feat_pos < fix_pos
    if fix_hits and bug_hits and not feature_first:
        # 自证剔除：`修复` 本身既是修复动作又是 BUG_SIGNALS 成员，
        # 不能自己给自己提供「故障信号」。必须存在第二个故障信号
        # （如 bug / 失败 / 报错），否则「修复 README 错别字」会被误判 Bug。
        other_bug_hits = [s for s in bug_hits if s not in fix_hits]
        if other_bug_hits:
            reasons.append(
                "命中显式修复动作（%s）与故障信号（%s）→ 判 Bug"
                % ("、".join(fix_hits[:3]), "、".join(other_bug_hits[:3]))
            )
            return _build("bug", scales, wf, reasons, fallback="bug_signal")

    # --- 1b. 纯现象陈述：有强故障词/有旁证的现象词，且无新功能语境 ---
    #
    # 这一支补的是「信号词/语境词都没命中，但描述明显是坏现状」的缺口。
    # 例：「内存一直涨」「线上 502 一直不恢复」——一个写动作词都没有，
    # 若走到下面第 2 步就会被判只读，整条根因流程被跳过。
    #
    # 判据保守：必须命中 STRONG_BUG（无可歧义的完成态词），或
    # 现象词 + 故障旁证；且不得有新功能语境。
    # P1-6 第二步回退：pure_signal 必须用 strong_hits（含与 BUG_SIGNALS 重叠的词，
    # 如「不工作」），否则「用户登录不工作」会掉 light。independent_strong 仅用于
    # 上面新功能语境的「自证抵消」判断（:964/:967），那里剔除重叠是合理的。
    pure_signal = strong_hits or phenomenon_backed
    if pure_signal and not feature_ctx_hits and not explain_intent:
        reasons.append(
            "纯现象陈述：命中强故障词/现象旁证（%s）且无新功能语境 → 判 Bug"
            % "、".join(sorted(set(strong_hits + phenomenon_backed))[:4])
        )
        return _build("bug", scales, wf, reasons, fallback="bug_signal")
    if pure_signal and feature_ctx_hits:
        reasons.append(
            "命中强故障词/现象旁证（%s），但与新功能语境（%s）并存 → 不判 Bug"
            % ("、".join(sorted(set(strong_hits + phenomenon_backed))[:3]),
               "、".join(feature_ctx_hits[:3]))
        )

    # --- 1c. 排查动作指向故障对象（复核修正 P1-6 回归）---
    # `排查华为交换机 VLAN 故障` 没有独立语境词，但"排查动作 + 故障宾语"本身
    # 构成故障语境；有新功能语境或解释意图时不触发（`实现一个排查故障的工具`）。
    if troubleshoot_hit and not feature_ctx_hits and not explain_intent:
        reasons.append("排查/定位/诊断动作指向故障对象 → 判 Bug")
        return _build("bug", scales, wf, reasons, fallback="bug_signal")

    # --- 2. 只读判定 ---
    #
    # 只读语境优先：含「分析/解释/看看/合理吗/有什么风险」等纯理解型表述时，
    # 即使出现「设计/方案/架构」这类名词也判只读——
    # 「帮我看看这个设计合理吗」是评审请求，不是实现请求。
    # 例外：同时含明确写动作（实现/改/加/重构…）时仍按改动处理。
    readonly_hits = [s for s in READONLY_CONTEXT if s in text]
    # A1：写动作命中统一走 _write_hits（整词匹配 + 英文动词），不再裸子串。
    write_hits = _write_hits(text)
    # P1-4：HARD_WRITE 移除单字「改/加/写」——_word_hit 对中文单字走
    # _chinese_word_hit（等价裸子串），单字「改」会命中「修改」导致
    # 「不要修改任何文件，只做只读分析」被短路成 light。写判定由 write_hits
    # （WRITE_SIGNALS 含单字，走 _write_hits）兜住，移除单字不影响真实写动作
    # 识别（「修改登录逻辑」仍命中 write_hits → light）。
    #
    # P0-A（2026-12-08）：短路判据从 12 词 HARD_WRITE 升级为
    # _strong_write_hits——逐处剥离名词化对象与否定语境后的强动作命中。
    # 修前「搭建诊断平台」「构建代码审查系统」等 15/20 个写任务被判只读，
    # 合规跳过 S1-S8 全部门禁；修后 `搭建方案` 仍豁免、`搭建平台` 判写。
    strong_write_hits = _strong_write_hits(text)
    # 解释意图只抑制「被解释的动词」，不能吞掉真正的实施动作。
    # 位置优先：`说明修复流程`（说明在前 → 只读） vs
    # `修改登录逻辑，并解释原因`（修改在前 → 仍是写任务）。
    explain_pos = min((text.find(w) for w in EXPLAIN_INTENT_WORDS
                       if text.find(w) != -1), default=None)
    hard_pos = min((text.find(w) for w in strong_write_hits
                    if text.find(w) != -1), default=None)
    explain_only = (
        explain_intent
        and (hard_pos is None or (explain_pos is not None and explain_pos < hard_pos))
    )
    effective_hard_write = [] if explain_only else strong_write_hits

    # P1-2（修复轮 3）：只读语境分支必须校验「祈使 / 后续执行」。
    # 修前只判「无硬写动词」，而只读语境优先——「部署方案是什么？然后部署到 prod」
    # 里「部署」不在 HARD_WRITE，第二段真实执行被完全无视，整句判 readonly。
    #
    # 为什么不是「剥离后仍有写信号就否决」：那会把受保护的评审请求一并降级
    # （实测 5 红）——「应急响应预案帮我评估一下」（`应急响应`+预案）、
    # 「看看 update 日志里有什么风险」（`update`+日志）、
    # 「分析…并设计提高准确率」（`设计`+提高）里的动词都是**名词/定语用法**，
    # 后缀表收不全（预案/日志/准确率…没有穷尽）。
    # 因此改用「顺承标记 + 残留写信号」双条件：顺承标记（然后/再/先/接着…）
    # 是句子里唯一的「第二拍」证据——先问、再动手。只读语境 + 无一拍执行
    # = 评审请求，保持 readonly；带顺承且仍有写信号 = 两拍任务，收紧到 light。
    # 修复轮 4（M1）：不再只依赖顺承词。两条证据任一成立即否决只读：
    #   ① 顺承词（然后/再/先/接着…）+ 全文残留写信号（原有契约，保住无标点
    #      的「先分析日志再部署到生产」）；
    #   ② 分句校验：任一与只读语境分开成句的分句含未被名词化的写信号
    #      （「审查这个 PR，重启服务」「分析这个方案。部署到生产」）。
    execution_followup = (
        (any(m in text for m in READONLY_EXECUTION_MARKERS)
         and bool(_question_write_hits(text)))
        or _has_execution_clause(text)
    )
    if readonly_hits and not effective_hard_write and not execution_followup:
        reasons.append(
            "只读语境（%s）且无硬写动作 → 判只读"
            % "、".join(readonly_hits[:3])
        )
        return _build("readonly", scales, wf, reasons,
                      fallback="readonly_by_context")
    # P1-1（修复轮 2）：解释型疑问通道必须先于「未命中写信号」兜底判定——
    # 「<写动词>+方式/流程/…」的名词化对象不算写信号（_question_write_hits），
    # 否则「有哪些部署方式」会因主表收了「部署」直接掉进 light。
    if _is_question_only(text):
        q_hits = [m for m in QUESTION_MARKERS if m in text]
        reasons.append(
            "解释型疑问（%s）且无写信号 → 判只读（求理解，不做事）"
            % "、".join(q_hits[:3]))
        return _build("readonly", scales, wf, reasons,
                      fallback="readonly_by_question")
    if not write_hits:
        # A1 兜底方向（D1=(a)）：未命中写信号**不再**等于只读。
        # readonly 是「跳过 S1-S8 全部门禁」的最大特权，不能由「未命中」
        # 授予——世界上的动词无穷，词表必然有缺口。仅两条明确语境留只读：
        #   ① 显式只读语境（上面那支）；② 解释型疑问（上面那支）。
        # 其余一律 light：多跑门禁是方向正确的保守，不会静默放行。
        reasons.append(
            "未命中任何写动作信号（改/加/创建/修复/实现/implement/delete…）"
            "且无只读语境 → 兜底判轻量（可升级不可降级）")
        return _build("light", scales, wf, reasons,
                      fallback="light_by_default")

    # --- 3. 大任务 ---
    large_hits = [s for s in LARGE_SIGNALS if s in text]
    if large_hits:
        reasons.append("命中架构级信号：%s" % "、".join(large_hits[:5]))
        return _build("large", scales, wf, reasons, fallback="write_signal")
    if file_count is not None and file_count >= scales["large"]["min_files"]:
        reasons.append("文件数 %d ≥ %d" % (file_count, scales["large"]["min_files"]))
        return _build("large", scales, wf, reasons, fallback="write_signal")

    # --- 4. 中任务 / 轻量 ---
    if file_count is not None:
        # P3-1：fallback=write_signal 时展示命中的写信号词，便于事后回溯
        # 「这条结论是谁批的」；不改变判定结果。疑问分支不加（措辞契约）。
        write_hint = ("；观测到写信号（%s），意图未确认" % "、".join(write_hits[:5])
                      if write_hits else "")
        if file_count <= scales["light"]["max_files"]:
            reasons.append("文件数 %d ≤ %d，且无架构级信号%s" % (
                file_count, scales["light"]["max_files"], write_hint))
            return _build("light", scales, wf, reasons, fallback="write_signal")
        reasons.append("文件数 %d 落在 %d-%d 区间%s" % (
            file_count, scales["medium"]["min_files"],
            scales["medium"]["max_files"], write_hint))
        return _build("medium", scales, wf, reasons, fallback="write_signal")

    # 无文件数：按描述中的多模块信号推断
    multi = [s for s in ("模块", "前端", "后端", "数据库", "接口", "服务", "组件") if s in text]
    if len(multi) >= 2:
        reasons.append("描述涉及多模块（%s），无文件数时保守判为中任务%s" % (
            "、".join(multi[:4]),
            "；观测到写信号（%s），意图未确认" % "、".join(write_hits[:5])
            if write_hits else ""))
        return _build("medium", scales, wf, reasons, fallback="write_signal")

    # P1-1（修复轮 2）：疑问 + 写信号共现时的措辞必须中性。
    # 「怎么打开这个配置」的「打开」是提问的宾语，不是已确认的改动意图；
    # 判定保持 light（保守方向），但理由不得写成「命中写动作」制造错觉。
    question_hits = [m for m in QUESTION_MARKERS if m in text]
    if question_hits:
        reasons.append(
            "句中是疑问表达（%s），动作词只是提问的对象——未获确认改动意图；"
            "按保守方向判轻量（起点可升级，不跳过门禁）"
            % "、".join(question_hits[:3]))
    else:
        reasons.append(
            "未提供文件数且未命中多模块信号，按轻量处理（保守起点，可升级不可降级）%s"
            % ("；观测到写信号（%s），意图未确认" % "、".join(write_hits[:5])
               if write_hits else ""))
    return _build("light", scales, wf, reasons, fallback="write_signal")


def _has_failure_marker(text):
    """现象词是否以「故障陈述」形态出现（而非名词/配置项）。

    现象词（`挂了`/`超时`/`白屏`/`闪退`/`失败`/`无法`/`不能`）在中文里
    既可描述故障，也可作名词/配置项名。三档判据：

      ① 完整态/持续态旁证 → 是故障
         `页面白屏**了**` / `内存**一直**涨` / `502 **一直不恢复**`
      ② 「无法/不能 + 非空内容」→ 是故障（X 无法 Y ＝ 能力缺失陈述）
         `无法登录` / `无法登录模块` / `不能提交的流程`
      ③ 其余情况：**只要现象词没被名词化，就按陈述句处理**
         `登录失败` / `支付回调超时` → 故障
         `超时重试机制` / `统计失败率` → 名词化，非故障（交给
         `_phenomenon_as_nominal` 排除）

    第 ③ 条的偏置是刻意的：漏判只读 → 多走一趟流程；
    误判 Bug → 让人去查不存在的根因。后者代价更高，所以不确定时
    倾向于判 Bug。名词化排除法给了「非故障」一条明确出口。
    """
    t = (text or "")
    # ① 完整态/持续态
    if any(m in t for m in PHENOMENON_FAILURE_MARKERS):
        return True
    # ② 无法/不能 + 非空（X 无法 Y ＝ 能力缺失陈述）
    if _ends_with_phenomenon(t):
        return True
    # ③ 未被名词化的**非能力词**现象词 → 按陈述处理。
    #
    # 注意这里**排除 `无法`/`不能`**：它们是「能力缺失」，单独出现时
    # 在新功能需求里更常见（「增加无法登录时的提示」）。它们只走第 ② 档：
    # 必须构成「X 无法 Y」这种带主语的陈述才算故障。
    # 初版把 `无法`/`不能` 也算进第 ③ 档，导致三条新功能需求被判 Bug。
    ABILITY_WORDS = ("无法", "不能")
    remaining = [w for w in PHENOMENON_WORDS if w not in ABILITY_WORDS]
    return any(word in t for word in remaining)


def _ends_with_phenomenon(text):
    """现象词是否以「陈述」形态出现（而非纯名词短语）。

    `登录失败` → True（陈述句，故障报告）
    `统计失败率` → False（后面跟名词 `率`，由 _phenomenon_as_nominal 拦截）
    `无法登录` → True（「无法 + 动词」＝能力缺失陈述）
    `无法登录模块` → True（功能名词不改变主诉）

    实现上不做复杂的词性判断，只回答一个问题：
    **有没有以「无法/不能 + 非空后缀」的形式出现**。
    这类「X 无法 Y」结构在中文里几乎总是故障陈述，不是名词短语。
    """
    t = (text or "").rstrip(" \t\r\n。！？.!?，,；;")
    if not t:
        return False
    for word in ("无法", "不能"):
        idx = t.find(word)
        if idx >= 0:
            after = t[idx + len(word):].lstrip(" \t的")
            if after:            # 「无法」后面还有内容 → X 无法 Y，是陈述
                return True
    return False


# 名词化尾巴（原 _phenomenon_as_nominal 内表，提到模块级供逐词判定复用）。
_NOMINAL_TAILS = (
    "率", "回调", "机制", "策略", "设置", "配置", "页面", "模块",
    "报表", "日志", "方案", "功能", "提示", "处理", "优化", "采集",
    "监控", "统计", "样式", "流程", "参数", "选项", "开关", "代码",
    "字段", "接口", "文档", "说明", "列表", "表单", "组件", "库",
    "重试", "上报", "埋点", "告警", "分析", "校验",
    "时时间", "时长", "阈值", "上限", "下限",
    "场景", "用例", "分类", "类型", "枚举", "区别", "定义",
    "含义", "说明", "判定",
    "时间", "秒", "毫秒", "分钟",
)


def _phenomenon_word_is_nominal(t, word):
    """单个现象词在 t 中是否被用作名词/配置项（逐词判定，P1-5）。

    判据：该词后面紧跟名词化尾巴，且该词自身不带完成态。
    `挂了自动重启策略` 里 `挂了` 已带「了」，仍算故障陈述。
    """
    idx = 0
    while True:
        idx = t.find(word, idx)
        if idx < 0:
            return False
        has_completion = (word.endswith("了")
                          or t[idx + len(word):].startswith("了"))
        if not has_completion:
            after = t[idx + len(word):].lstrip(" \t的")
            if any(after.startswith(n) for n in _NOMINAL_TAILS):
                return True
        idx += 1


def _phenomenon_as_nominal(text):
    """现象词是否被用作名词/配置项（任一 phenomenon 词名词化即 True）。

    逐词判定见 _phenomenon_word_is_nominal；本函数保留全局语义供其他调用点。
    """
    t = (text or "")
    return any(_phenomenon_word_is_nominal(t, w) for w in PHENOMENON_WORDS)


def _build(scale_key, scales, wf, reasons, fallback=None):
    spec = scales[scale_key]
    out = {
        "scale": scale_key,
        "label": spec["label"],
        "reasons": reasons,
        "criteria": spec["criteria"],
        "trim": wf["trim_matrix"][scale_key],
        "min_gates": wf["minimum_gates"].get(scale_key, []),
        # N-08：从唯一声明源读取，不再硬编码——workflow.json 顶层
        # scale_ratchet 是声明源（workflow_check.py:1826 注释引用它），
        # 硬编码会让配置与实现漂移。兜底保留原文案（配置缺失时不崩）。
        # 注意：不能放在 scale 对象内部——self_check 会把 scale 下每个键
        # 当成一个「规模」，要求 trim_matrix 有对应行（N-08 首版踩过）。
        "ratchet": wf.get("scale_ratchet", "规模只能升级不能降级"),
    }
    # A1 审计字段：这条结论是「谁批的」——write_signal（命中写动作）/
    # bug_signal / readonly_by_context（显式只读语境）/ readonly_by_question
    # （纯疑问句）/ light_by_default（保守兜底）。readonly 的授权来源
    # 必须事后可查，否则「误判只读」永远只能靠复现猜。
    if fallback:
        out["fallback"] = fallback
    return out


def stages_for_scale(scale_key):
    """返回该规模下需要执行的阶段序列（跳过 trim 为 '-' 的阶段）。"""
    wf = load_workflow()
    trim = wf["trim_matrix"].get(scale_key)
    if trim is None:
        raise ValueError("未知规模：%s" % scale_key)
    out = []
    for st in wf["stages"]:
        mark = trim.get(st["id"], "-")
        if mark == "-":
            continue
        out.append({
            "id": st["id"],
            "name": st["name"],
            "mode": mark,          # 必 / 简 / 条
            "gate": st["gate"],
            "components": st["components"],
            "evidence_level": st["evidence_level"],
            "artifacts": st["artifacts"],
            "stop_for_owner": st.get("stop_for_owner", False),
        })
    return out


# ---------------------------------------------------------------------------
# 状态机
# ---------------------------------------------------------------------------

def validate_transition(from_state, to_state):
    """校验状态转移是否合法。非法转移即报错，不做「差不多就行」的放行。"""
    wf = load_workflow()
    st = wf["states"]
    if from_state not in st["list"]:
        return {"valid": False, "reason": "未知源状态：%s" % from_state}
    if to_state not in st["list"]:
        return {"valid": False, "reason": "未知目标状态：%s" % to_state}
    for t in st["transitions"]:
        if t["to"] != to_state:
            continue
        if t["from"] == from_state or t["from"] == "*":
            return {
                "valid": True,
                "transition": t["id"],
                "trigger": t["trigger"],
                "required_evidence": t["evidence"],
            }
    return {"valid": False, "reason": "状态机中不存在 %s → %s 的转移" % (from_state, to_state)}


def states_summary():
    wf = load_workflow()
    st = wf["states"]
    return {
        "states": st["list"],
        "transitions": st["transitions"],
        "invariants": st["invariants"],
        "sdd_report_mapping": st["sdd_report_mapping"],
    }


# ---------------------------------------------------------------------------
# 派发计划：角色 × 专家 二维组合
# ---------------------------------------------------------------------------

def _domain_low_confidence(domain):
    """「域结论是否低置信」的唯一判据（P2-3，修复轮 3）。

    修前 build_dispatch_plan 两处（readonly 分支 / 非只读分支）各内联一份
    `weak_single or (semantic_selection_required and conf < LOW_CONFIDENCE_THRESHOLD)`，
    加上 zcode_expert_system.is_low_confidence 就是**三份**判据：改一处不改另一处，
    blocking 与 clarify_options 的结论就会互相矛盾。现在阈值与 weak_single 的
    判定全部委托 is_low_confidence，本函数只负责「域结论准入」这一层
    （非 heuristic 结论不是词元猜的，不适用低置信阻断）。

    为什么仍在函数内 import：与 _route_domain 同款取舍——zcode_expert_system
    顶层会拉起 llm_client/embedding 探测，上提会改变 CLI 冷启动与
    tests/test_domain_routing_mandatory.py 对「函数内 import」的打点契约（A3/A9）。

    2026-12-10（验收 X4/X5）两处收紧：
      - X4 未装领域回退重算（fallback_from）一律阻断——不依赖 confidence 封顶
        是否仍在；回退专家是机器猜测。
      - X5 Top1 专家仅靠**单个描述词**命中（name_hits=0、desc_hits<=1、
        prompt_hits=0）一律按低置信处理。实测「实现用户登录接口」的 top1 是
        飞书集成开发工程师（desc 命中「登录」，name_hits=0），conf=0.5 恰好
        不触发阈值、blocking=None，dispatches 却已写入该专家——主控跳过精判
        就会照派错误专家。词面巧合不得当作证据。
    """
    detail = domain.get("confidence_detail") or {}
    if detail.get("fallback_from"):
        return True
    if not domain.get("semantic_selection_required"):
        return False
    cands = domain.get("top_candidates") or []
    if cands:
        sd = cands[0].get("score_detail") or {}
        name_hits = int(sd.get("name_hits") or 0)
        desc_hits = int(sd.get("desc_hits") or 0)
        # 无专家名命中、描述**恰好**命中 1 个词 → 词面巧合。
        # 实测「实现用户登录接口」：name=0/desc=1/prompt=2（desc 只命中「登录」，
        # prompt 里「接口/登录」凑数），conf=0.5 恰好绕过阈值——必须阻断。
        # desc=0（只靠 prompt 命中，如 MCP 运维任务命中 DevOps 专家提示词）
        # 与 desc>=2（多个描述词共同命中）都视为有语义证据，不触发本判据。
        if name_hits == 0 and desc_hits == 1:
            return True
    from zcode_expert_system import is_low_confidence
    return bool(is_low_confidence(domain.get("confidence"), detail))


def _low_conf_reason(domain):
    """低置信阻断的**判据来源**（2026-12-10，验收 X5 文案修复）。

    阻断文案此前一律写「置信度 X < 0.5」，而单弱词 / 单词面命中 / 未装域回退
    的置信度可能恰好是 0.5 或更高——文案与实际判据自相矛盾。本函数按
    _domain_low_confidence 的判定顺序给出可读原因，供两处阻断文案引用。
    """
    detail = domain.get("confidence_detail") or {}
    if detail.get("fallback_from"):
        return "未装领域回退重算（fallback_from=%s）" % detail.get("fallback_from")
    cands = domain.get("top_candidates") or []
    if cands:
        sd = cands[0].get("score_detail") or {}
        name_hits = int(sd.get("name_hits") or 0)
        desc_hits = int(sd.get("desc_hits") or 0)
        if name_hits == 0 and desc_hits == 1:
            return "专家匹配仅靠单个描述词命中（name=0/desc=1）"
    if detail.get("weak_single"):
        return "单弱词命中（weak_single）"
    from zcode_expert_system import LOW_CONFIDENCE_THRESHOLD
    return "分类置信度低于阈值 %s" % LOW_CONFIDENCE_THRESHOLD


def _route_domain(task_description, persist=True):
    """域轴路由（D6 第二拍）：全规模（含 readonly）都必须完成。

    返回 (domain, implementer_type)。路由失败不抛——返回 degraded 域 dict，
    blocking 文案由调用方按规模分档（readonly 两档文案 / 非只读降级段）。

    persist（I2，Task 3）：透传给 zcode_expert_system——readonly 场景由
    build_dispatch_plan 传 False（只读分析不写 result-*.json），其余默认
    True 保持既有行为。

    monkeypatch 打点契约（I5）：zcode_expert_system 是**函数内 import**，
    禁止上提到模块顶层——上提即改变降级语义，破坏测试对源模块属性的打点
    （tests/test_domain_routing_mandatory.py 的 A3/A9）。
    """
    try:
        # M-2（修复轮 1）：去重——BASE_DIR 已在 sys.path 时不重复插入
        # （每次 build_dispatch_plan/triage 调用都 insert 会让 sys.path 无限膨胀）
        if BASE_DIR not in sys.path:
            sys.path.insert(0, BASE_DIR)
        from zcode_expert_system import zcode_expert_system
        route = zcode_expert_system(task_description, persist=persist)
        expert = route.get("selected_expert") or {}
        # 语义精判相关字段**必须原样透传**：
        # 本插件不配外部 LLM，Python 侧的 selected_expert 只是词元计数结果。
        # 丢掉 semantic_selection_required 会让消费方以为精判已完成，
        # 直接采信一个「描述里恰好出现某两个字」的巧合命中
        # （实测「修复用户登录接口的鉴权 bug」→ 飞书集成开发工程师）。
        domain = {
            "category": route.get("category"),
            "manager_id": route.get("manager_id"),
            "expert_name": expert.get("name"),
            "expert_id": expert.get("id"),
            "display_name": expert.get("name"),
            "display_label": (
                "专家：%s" % expert.get("name") if expert.get("name")
                else "专家：未选定"),
            "confidence": route.get("confidence"),
            "confidence_detail": route.get("confidence_detail"),
            "alternatives": route.get("alternatives"),
            "semantic_selection_required": route.get("semantic_selection_required"),
            "selection_basis": route.get("selection_basis"),
            "routing_warning": route.get("routing_warning"),
            # P4：判平标记必须透传——score_tied=True 时 expert_name 的取胜依据
            # 是「候选顺序」而非分值，主控必须改判或明示采信理由。
            "score_tied": route.get("score_tied"),
            "top_candidates": [
                {"name": c.get("name"), "score": c.get("score"),
                 "score_detail": c.get("score_detail")}
                for c in (route.get("top_candidates") or [])
            ],
        }
        return domain, expert.get("name")
    except Exception as exc:                       # 路由失败不阻断，但要留痕
        # I1 降级统一：except 是第一降级发射点，degraded 必须显式
        #
        # P1-5：补全语义精判元数据——降级时语义精判**依然待主控完成**
        # （路由都没成功，更不可能已完成语义判断），故置
        # semantic_selection_required=True，避免 build_dispatch_plan 的语义
        # 精判分支静默跳过（W10 降级三件套 degraded + blocking 才完整）。
        return {
            "error": str(exc),
            "degraded": True,
            "semantic_selection_required": True,
            "selection_basis": "heuristic",
            "routing_warning": (
                "域路由失败（%s）：语义精判尚未完成，派发前必须复核领域，"
                "不得采信任何未经领域判断的派发" % str(exc)
            ),
        }, None


def _write_dispatch_artifact(plan, role="analyst", dispatch=None, root=None):
    """域路由成功后落盘 dispatch.json（裁决 2：文件级审计锚点）。

    位置：<项目根>/.superpowers/sdd/dispatch-<YYYYMMDD-HHMMSS+微秒>/dispatch.json
    （时间戳带微秒——同秒并发任务不互覆）。payload 含 A2 契约要求的十项必填
    （task/scale/category/expert_name/expert_id/subagent_type/role/confidence/
    selection_basis/generated_at），另含 display_name/display_label/degraded
    供派发与守卫消费。
    W1：按 role 分别落盘（analyst/implementer/reviewer），并累计到
    domain.dispatch_artifacts——dispatch_artifact 保留最近一条以兼容旧消费方。
    只在「域路由成功」的分支写；blocked/低置信度不写（不构成审计锚点）。
    M-3（修复轮 1）：payload 先于建目录构造——缺键异常不会留下半写目录。
    写盘失败不阻断派发计划生成——审计锚点不是派发前置条件，但留痕不静默。

    root 必须指向老板项目根，而不是插件/技能安装目录；None 时回退 cwd，
    兼容既有库调用。部署后安装目录可能只读或会被重装删除。
    收口轮 10：root 先经 `find_project_root`（与守卫 `findProjectRoot` 同规则）
    归一；若归一结果≠root（如 --root 指到子目录/子包），按真实项目根签发并
    记 `anchor_error` 告警——否则锚点会落在守卫不枚举的位置，造成永久 deny。

    M3（plan v2 §4.2/§4.3）：payload 增加 issued_at/nonce/sig_version/key_id/
    signature。**无密钥即不写锚点**（记 anchor_error）——半可信锚点在守卫侧
    等同于无锚点，写它只会制造「看起来有证据」的假象。

    收口轮 9（canonical v2）：另写 `project_hash`（sha256 归一后的项目根）与
    `agent`（该锚点对应的 subagent_type 归一值，无则空串）。project_hash 挡
    「锚点+账本整包搬到另一个项目」的重放；agent 让审计增强链只承认「本次请求
    的那位专家」的锚点。两者都进 HMAC，改一个字节即失效。
    """
    try:
        d = dispatch or {}
        name = d.get("display_name") or plan["domain"].get("expert_name")
        plan_id = _plan_id_for(plan)
        key = load_guard_key()
        if not key:
            plan["domain"]["anchor_error"] = (
                "缺守卫签名密钥（未找到 %s，或 ~/<host>/%s）：不写无签名锚点。"
                "请运行安装器生成密钥（绝不覆盖已有密钥），或在 shell 里执行 "
                "python zcode_dev_workflow.py keygen 后重跑 plan。"
                % (GUARD_KEY_ENV, "/".join(GUARD_KEY_REL)))
            return
        project_root = find_project_root(root or os.getcwd())
        requested_root = os.path.abspath(root or os.getcwd())
        if normalize_project_root(project_root) != \
                normalize_project_root(requested_root):
            # 收口轮 10（findProjectRoot 对偶）：守卫从子目录 cwd 向上找根，
            # 签发侧若把 --root 子目录当项目根，锚点会写到守卫看不到的地方。
            # 选择「用真实根签发 + 告警」而非「拒写」：保持 monorepo 子包可用，
            # 同时把 root≠项目根这件事显式暴露给主控。
            plan["domain"]["anchor_root_warning"] = True
            plan["domain"]["anchor_error"] = (
                "锚点签发根与项目根不一致：root=%s，findProjectRoot=%s（与守卫"
                "同规则）。已按项目根签发，使守卫在子目录 cwd 下仍能验签；"
                "请确认 --root 未指向项目子目录/子包。"
                % (requested_root, project_root)
            )
        payload = {
            "plan_id": plan_id,
            "dispatch_id": "%s:%s" % (plan_id, role),
            "task": plan["task"],
            "scale": plan["scale"]["scale"],
            "category": plan["domain"].get("category"),
            "expert_name": name,
            "expert_id": (d.get("expert_id") or _expert_id_for(name)),
            "subagent_type": (d.get("subagent_type")
                              or _qualified_subagent_type(name)),
            "display_name": name,
            "display_label": (d.get("display_label")
                              or ("专家：%s" % name if name else "专家：未选定")),
            "role": role,
            "confidence": plan["domain"].get("confidence"),
            "selection_basis": plan["domain"].get("selection_basis"),
            "degraded": bool(plan["domain"].get("degraded")),
            "generated_at": datetime.now().isoformat(),
        }
        # canonical v2 的 project_hash/agent 必须在签名前进 payload：
        # 守卫验签用同一顺序，任何字段缺席都会让两侧 canonical 错位。
        payload["project_hash"] = guard_project_hash(project_root)
        payload["agent"] = normalize_agent_name(payload["subagent_type"])
        # 签名字段晚于 payload 主体：issued_at/nonce 必须先进 payload，
        # 再按 canonical 顺序算 HMAC（顺序固定，两侧实现都不得重排）。
        payload["issued_at"] = _utc_iso_now()
        payload["nonce"] = secrets.token_hex(16)
        # P1-2（BP-18）：light/readonly 规模的锚点额外携带 general-purpose
        # 降级授权（v3 签名内字段）。守卫 degradeGate 只承认带此字段的锚点，
        # 旧 v2 锚点（含存量）不再能为 general-purpose 背书——重跑 plan 即恢复。
        if payload["scale"] in ("readonly", "light"):
            payload["degrade_scope"] = GUARD_DEGRADE_SCOPE_GP
        sign_anchor_payload(payload, key[1])
        sdd_root = os.path.join(project_root, ".superpowers", "sdd")
        ts = datetime.now().strftime("%Y%m%d-%H%M%S%f")
        dispatch_dir = os.path.join(sdd_root, "dispatch-%s" % ts)
        os.makedirs(dispatch_dir, exist_ok=True)
        # 审计锚点是运行时产物，不应污染用户 git status。
        gitignore = os.path.join(sdd_root, ".gitignore")
        if not os.path.exists(gitignore):
            with io.open(gitignore, "w", encoding="utf-8") as f:
                f.write("*\n")
        path = os.path.join(dispatch_dir, "dispatch.json")
        with io.open(path, "w", encoding="utf-8") as f:
            json.dump(payload, f, ensure_ascii=False, indent=2)
        rel = os.path.relpath(path, project_root)
        plan["domain"]["dispatch_artifact"] = rel
        plan["domain"].setdefault("dispatch_artifacts", []).append(
            {"role": role, "path": rel})
    except OSError as exc:
        plan["domain"]["dispatch_artifact_error"] = str(exc)


READONLY_TOOL_POLICY = {
    "mode": "readonly",
    "allowed": [
        "Read", "Grep", "Glob", "SearchWorkspace", "SearchKnowledge",
        "WebFetch", "WebSearch",
        "只读 Bash（rg / ls / git status / git log / git diff / git show）",
    ],
    "denied": [
        "Write", "Edit", "NotebookEdit", "ImageGen", "VideoGen",
        "删除 / 移动 / 复制文件",
        "mkdir / touch / chmod / sed -i / tee",
        "shell 重定向写盘（> / >>）",
        "git add / commit / checkout / reset / restore / clean / stash / push",
        "npm install / pip install / 任何依赖安装或升级",
        "发布、发消息、写外部系统",
        "派发可写的 implementer / reviewer",
    ],
    "rule": "只读任务只能查看、搜索、读取、分析；不得新增、删除、修改任何文件或改变系统状态。",
}

P3_EVIDENCE_BY_SCALE = {
    "readonly": {
        "required": False,
        "reason": "只读任务不写代码；dispatch.json 是审计锚点，分析结论留在会话内",
    },
    "light": {
        "required": True,
        "primary": "计划文档 ## Baseline / ## Review / ## Rulings / ## Integration Verification",
    },
    "medium": {
        "required": True,
        "primary": "计划文档 ## Baseline / ## Review / ## Rulings / ## Integration Verification",
    },
    "large": {
        "required": True,
        "primary": "计划文档 ## Baseline / ## Review / ## Rulings / ## Integration Verification",
    },
    "bug": {
        "required": True,
        "primary": "计划文档 ## Bug Investigation",
        "also": "计划文档 ## Baseline / ## Review / ## Rulings / ## Integration Verification",
        "key_evidence": [
            "入口分诊", "根因调查（9 问）", "假设三段",
            "分级 + 方案（≥2 套）", "副作用自查", "双确认",
            "TDD RED 证据", "red-green 四段复验", "全量回归",
        ],
    },
}


def _p3_evidence_for(scale_key):
    """按规模返回 P3 证据契约；副本避免调用方改到模块常量。"""
    base = P3_EVIDENCE_BY_SCALE.get(scale_key, P3_EVIDENCE_BY_SCALE["medium"])
    out = {}
    for k, v in base.items():
        out[k] = list(v) if isinstance(v, list) else v
    return out


# ---------------------------------------------------------------------------
# T-4.1/T-4.2/T-4.4：工作流适用域（单一声明源 config/workflow.json）
# ---------------------------------------------------------------------------

def _workflow_applies_to():
    """从 workflow.json 唯一声明源读取 workflow_domains.applies_to。

    返回 slug 集合；缺失/损坏时返回空集（防御性，配置任务 T-4.1 庋正）。
    """
    try:
        wf = load_workflow()
        return set((wf.get("workflow_domains") or {}).get("applies_to") or [])
    except (OSError, ValueError):
        return set()


def _all_categories():
    """全集领域 slug（config/categories.json 顶层 key）。读失败返空集。"""
    path = os.path.join(os.path.dirname(os.path.abspath(__file__)),
                        "config", "categories.json")
    try:
        with io.open(path, encoding="utf-8") as f:
            return set(json.load(f).keys())
    except (OSError, ValueError):
        return set()


def _load_installed_domains(host=None):
    """已装领域集合。

    优先级（2026-12-09）：Claude Code 项目级部署注册表
    （`<cwd>/.claude/agents/.zes-registry.json`，见
    `zcode_expert_system._claude_installed_domains`）→ ZCode 注册表。

    ZCode 注册表缺失 / 不可读 / JSON 损坏 → 全量 32 类全集（§1.2.3 向后兼容），
    即「已装 ≠ 适配」时 6 域均视为已装，工作流只对 applies_to 的 6 域生效。
    本函数可被测试 monkeypatch，避免触真实注册表。

    P2 修复：异常兜底由 `set()`（空集）改为全集——与 zcode_expert_system.py
    `_installed_domains` 兜底同义。空集虽在 workflow_applicable_for 里
    `not installed` 同义放行，但语义不一致会误导调用方（空集≠全集），
    统一为全集更安全向后兼容。

    **P0（2026-12-08 修复）**：`installed_domains` 位于 `scripts/` 子目录，
    而本模块只把 BASE_DIR 插入 sys.path —— 修前这里**永远 ImportError**，
    静默兜底为全集 32：「按领域安装」对工作流适用域判定完全失效（装了 1 个域
    与装了 32 个域行为相同）。现在显式把 SCRIPTS_DIR 加入搜索路径。
    """
    try:
        from zcode_expert_system import _claude_installed_domains
        claude = _claude_installed_domains()
        if claude is not None:
            return set(claude)
    except Exception:
        pass
    try:
        if SCRIPTS_DIR not in sys.path:
            sys.path.insert(0, SCRIPTS_DIR)
        from installed_domains import load_installed_domains as _lid
    except ImportError:
        return _all_categories()
    try:
        return set(_lid(host=host))
    except Exception:
        return _all_categories()


def workflow_applicable_for(category, installed=None):
    """判定某领域是否适配工作流（T-4.2/T-4.4）。

    规则：category ∈ applies_to  且 （注册表缺失 或 该域已装）。
    - installed=None：按实际注册表读取（缺失=全量，向后兼容）。
    - installed=集合：主控语义精判覆写入口，以该集合重算（§4.4.2）。
    """
    if not category:
        return False
    applies = _workflow_applies_to()
    if category not in applies:
        return False  # "已装" ≠ "适配"：非 6 域永远不适配工作流
    if installed is None:
        installed = _load_installed_domains()
    # 2026-12-08 修：修前是 `not installed or ...` —— 把**空集**与**缺失**
    # 混为一谈。`domains: []`（显式空注册表，即「一个领域都没装」）会让
    # 这里放行全部 6 适配域，而域路由侧把同一份注册表当作「全部未装」
    # 并阻断所有专家——两条链路的语义正好相反。
    # 现在 `not installed` 只表示「没有已装领域」，不放行；「缺失」由
    # `_load_installed_domains()` 自己兜底为全集（保持向后兼容）。
    return category in installed


def build_dispatch_plan(task_description, scale=None, files=None, root=None):
    """生成派发计划：每条含 role / subagent_type / 契约优先级声明。

    域轴复用 zcode_expert_system（既有路由），不重复实现。

    D6 语句顺序契约（enforce-domain-routing，A9 顺序验收锁定）：
      规模分诊 → 域路由 → 语义精判 blocking → readonly analyst 分支
      → Implementer/Reviewer（非只读）。
    顺序不可颠倒：readonly 分支若抢在域路由/语义精判之前执行，会跳过
    semantic_recheck、按词元巧合派 analyst——正是 W10 要消灭的失效模式。

    root（P2-4，2026-11-19）：git 探测基准目录（项目根）。None 时回退
    进程 cwd（向后兼容既有调用与 monkeypatch.chdir 测试）。传入时
    detect_git 从 root 起探测而非 cwd——避免 cwd 恰位于无关 git 仓库内
    时假阳性伪造 L0 独立性（假阳性比假阴性更险）。
    """
    if scale is None:
        scale = classify_scale(task_description, files)

    # git 探测：决定「变更集从哪来」与「审查独立性能否算 L0」（W7）
    # P2-4：从 root（项目根）起探测，而非进程 cwd——防 cwd 假阳性。
    has_git = detect_git(root)

    plan = {
        "task": task_description,
        "scale": scale,
        "stages": stages_for_scale(scale["scale"]),
        # T-4.3：trim 随规模从唯一声明源带出；非工作域分支会置空。
        "trim": dict(load_workflow()["trim_matrix"].get(scale["scale"], {})),
        "dispatches": [],
        # 证据模式：有 git 用 BASE..HEAD diff；无 git 用文件快照 sha256 差集。
        # 显式暴露，否则消费方无法判断「这次交付的证据链是什么形态」。
        "git": has_git,
        "evidence_mode": "diff(BASE..HEAD)" if has_git else "snapshot(sha256 差集)",
        # P3 证据契约：读到 plan 的人不需要再猜「这次要不要落盘、落到哪」。
        # readonly 不需要 P3；Bug 额外要求 ## Bug Investigation。
        "p3_evidence": _p3_evidence_for(scale["scale"]),
    }
    if scale["scale"] == "readonly":
        plan["tool_policy"] = {
            k: (list(v) if isinstance(v, list) else v)
            for k, v in READONLY_TOOL_POLICY.items()
        }

    # --- 域轴路由（W10 两轴强制：全规模必做，readonly 不再 early return） ---
    # I2 接线（Task 3）：readonly 路由传 persist=False——只读分析不写
    # result-*.json；非只读默认 True 保持既有行为。scale 在此之前已定
    # （规模分诊是 D6 第一拍）。
    domain, implementer_type = _route_domain(
        task_description,
        persist=(scale["scale"] != "readonly"),
    )
    plan["domain"] = domain

    # --- T-4.2/T-4.3：工作流适用域判定与非工作域裁剪 -----------------------
    # winner category ∈ applies_to 且（注册表缺失 或 该域已装）→ True。
    # 跨域按 winner 判（§4.4.1）；主控语义精判覆写由调用方直接覆写
    # plan["workflow_applicable"]（§4.4.2，与 build_dispatch_for_expert 改判同构）。
    _category = (plan.get("domain") or {}).get("category")
    plan["workflow_applicable"] = workflow_applicable_for(_category)

    if not plan["workflow_applicable"]:
        # 九阶段不适用：stages/trim 置空，P3 证据不必落盘（T-4.3.1）。
        plan["stages"] = []
        plan["trim"] = {}
        pe = plan.setdefault("p3_evidence", {})
        pe["required"] = False
        plan["note"] = (
            "非工作流域（%s）：走只读 analyst 主门，不进九阶段。"
            "不得因不进九阶段而降级 general-purpose。" % _category
        )

    # --- M3：账本 plan_id 标记（与 ## Scale 同批写入） -------------------
    # 守卫放行 general-purpose 需以下条件同时成立，其中两条落在账本上：
    # ① progress.md 前 60 行含 `<!-- plan_id: <12hex> -->`；② 该 plan_id 与
    # 签名锚点一致，且锚点 project_hash 等于本项目的根哈希（同根枚举已由
    # 搜索链保证，不再单独作为防护）。plan 输出这里把标记原样给出，主控写账本
    # 时照抄，不再让「plan_id 从哪来」靠猜（缺失即 deny，方向是更严）。
    plan_id = _plan_id_for(plan)
    if plan.get("workflow_applicable"):
        # P1（2026-12-08）全链路绑定：标记必须携带 task/agent，守卫据此把
        # 降级授权绑定到「这个任务的这位 agent」——修前只有 plan_id，
        # 项目里任意未过期锚点都能为任意 general-purpose 派发背书。
        #
        # agent 取**本计划实际会派发的 subagent_type**——锚点的 agent 字段
        # 也由派发方写（_write_dispatch_artifact 的 dispatch.subagent_type），
        # 两者必须同源。此处按「域路由产出的专家」推断；主控改判派发时，
        # 用 build_dispatch_for_expert 重新生成标记即可（标记随计划走）。
        _task_hash = anchor_task_hash(plan.get("task"))
        _subagent = _qualified_subagent_type(
            (plan.get("domain") or {}).get("expert_name"))
        _marker_agent = normalize_agent_name(_subagent)
        plan["ledger"] = {
            "plan_id": plan_id,
            "task_hash": _task_hash,
            "agent": _marker_agent,
            "marker": "<!-- plan_id: %s task: %s -->" % (plan_id, _task_hash)
                      if not _marker_agent else
                      "<!-- plan_id: %s task: %s agent: %s -->"
                      % (plan_id, _task_hash, _marker_agent),
            "where": ".superpowers/sdd/<plan>/progress.md 首 60 行，与 `## Scale` 同批写入",
            # P1-2：锚点版本随规模走——readonly/light 带 degrade_scope 按 v3 签，
            # 其余仍 v2。恒写 v2 会让主控/审计读到与实际签名不符的版本。
            "anchor_sig_version": (
                GUARD_SIG_VERSION_V3
                if (scale or {}).get("scale") in ("readonly", "light")
                else GUARD_SIG_VERSION
            ),
        }
    else:
        # T-4.3.2（T10）：非工作域不产 plan_id、不写 dispatch.json 锚点——
        # 非工作域派发不构成审计锚点（与 readonly 低置信阻断同口径）。
        plan["ledger"] = {
            "plan_id": None,
            "note": "非工作流域（%s）：无账本锚点" % _category,
        }

    # 路由异常 → 显式降级三件套（D5/I1）：degraded（_route_domain 已置）
    # + blocking，不再静默把「路由失败」伪装成正常计划。
    if domain.get("degraded"):
        plan["blocking"] = (
            "域路由失败（%s）：本次派发不构成领域判断——"
            "须向老板澄清任务领域，或用 zcode_expert_system."
            "build_dispatch_for_expert(专家名, 任务) 指定专家后重跑。"
            % domain.get("error")
        )

    # --- 语义精判未完成 → 必须显式要求主控复核，否则这一步永久丢失。 ---
    # 只透传布尔值不够：plan 是「按此派发」的契约，得有一条可执行动作。
    # （D6：本段必须先于 readonly analyst 分支执行，A9 锁序。）
    if domain.get("semantic_selection_required"):
        plan["dispatches"].append({
            "role": "orchestrator",
            "action": "semantic_recheck",
            "note": "Python 侧专家选择只是词元计数（selection_basis=%s）。"
                    "派发前必须复核 domain.top_candidates[].score_detail，"
                    "按业务语义定夺；要改判用 "
                    "zcode_expert_system.build_dispatch_for_expert(专家名, 任务)。"
                    "注意 token/jwt/oauth 按声明序落 security-compliance："
                    "若任务实为「实现/刷新/接入」等功能开发，应改判 "
                    "backend-architecture。"
                    "混合领域任务由主控按主诉领域裁定；改判后以改判专家的 "
                    "category 重算 workflow_applicable（plan 字段可被主控覆写，"
                    "与 build_dispatch_for_expert 改判机制同构，§4.4.2）。"
                    % domain.get("selection_basis"),
        })
        # 高置信度只要求复核，不再制造 blocking；低置信度由下面的分支
        # 置 blocking 并阻断派发。blocking 与派发行并存是旧契约的自相矛盾。
        plan["semantic_recheck"] = {
            "required": True,
            "reason": "heuristic_selection",
            "confidence": domain.get("confidence"),
            "confidence_detail": domain.get("confidence_detail"),
        }

    # --- 只读任务：按域路由结论派 analyst（D3/D6；旧「不分派」契约已删） ---
    #
    # P2（2026-11-23）：只读分支此前只判 `expert_name` 是否为**空**，不判置信度——
    # 非只读路径有 low_conf_heuristic 阻断，只读路径没有，形成护栏不对称。
    # 实测代价：`plan "分析一下 zcode_expert_system.py 的结构"` → conf=0.0312，
    # 仍派发「无障碍审核员」（词元碰巧命中），blocking 只说「精判待完成」，
    # 不提示「分类本身可能是错的」。这里把同一判定搬进只读分支。
    #
    # 注意 semantics_selection_required 与 confidence 的关系：selection_basis
    # 恒为 heuristic（本插件不配 LLM），所以只要 top_candidates 非空就必然置位；
    # 真正决定「分类可不可靠」的是 confidence，不是这个布尔值。
    from zcode_expert_system import LOW_CONFIDENCE_THRESHOLD
    # B2（D7=(a)）：单弱词（weak_single）必须显式阻断——conf 恒被封顶 0.5，
    # 阈值判据（< 0.5）永远看不到它。只判阈值不判 weak_single，等于让
    # 「单个 2 字关键词巧合命中」直接派专家。
    # P2-3（修复轮 3）：判据本体只在 _domain_low_confidence 一处，此处不再内联。
    domain_weak_single = bool(
        (domain.get("confidence_detail") or {}).get("weak_single"))
    readonly_low_conf = _domain_low_confidence(domain)
    weak_single_suffix = (
        "（weak_single 单弱词：只命中单个 2 字关键词或 ≤3 字符 ASCII 缩写，"
        "置信度恒封顶 0.5，阈值判据看不见这条弱证据）" if domain_weak_single else "")

    if scale["scale"] == "readonly":
        plan["note"] = "只读任务：直接分析输出，不进入实施流程"
        plan["parallel"] = {"implementation": "n/a", "reason": "只读任务无实施"}
        expert_name = domain.get("expert_name")
        if expert_name and readonly_low_conf:
            # 低置信度 + heuristic：分类本身不可靠，不按词元兜底专家派 analyst。
            # 与 I-02 同口径，但用 action=blocked_low_confidence（非 analyst 派发），
            # 且**不落盘 dispatch.json**——未定领域的派发不构成审计锚点。
            plan["dispatches"].append({
                "role": "orchestrator",
                "action": "blocked_low_confidence",
                "note": "只读任务未通过低置信闸门（置信度 %.3f，判据：%s）："
                        "分类本身不可靠，不按词元兜底专家（当前建议 %s）派 analyst。"
                        "复核 domain.top_candidates[].score_detail 后按白名单直派："
                        "zcode_expert_system.build_dispatch_for_expert(专家名, 任务) "
                        "取返回的 subagent_type 派发（守卫按 whitelist allow）。"
                        "注意：改判后重跑 plan 不会产锚点（plan 无专家覆盖入参，"
                        "路由结果不变），本条按「无锚点直派」处理并在会话中说明。"
                        % (domain.get("confidence") or 0,
                           _low_conf_reason(domain),
                           expert_name),
            })
            plan.setdefault("blocking", (
                "只读任务低置信度阻断（P2）：置信度 %.3f，判据：%s；"
                "语义精判未完成，词元兜底专家「%s」与任务语义可能无关，不得直接派发。"
                "合规路径：①向老板澄清领域后重跑；②复核 score_detail 后按白名单直派"
                "（build_dispatch_for_expert 取 subagent_type，无锚点，需在会话中说明）。%s"
                % (domain.get("confidence") or 0, _low_conf_reason(domain),
                   expert_name, weak_single_suffix)
            ))
            plan["clarify_options"] = (
                [{"category": domain.get("category"), "expert": expert_name}]
                + [{"category": c, "expert": None}
                   for c in (domain.get("alternatives") or [])]
            )
        elif expert_name:
            # 域路由成功 + 专家已选 → 派 analyst + 落盘 dispatch.json（裁决 2）
            analyst_dispatch = {
                "role": "analyst",
                "subagent_type": _qualified_subagent_type(expert_name),
                "display_name": expert_name,
                "display_label": f"专家：{expert_name}",
                "prompt_prefix": _role_contract_prefix("analyst"),
                "tool_policy": {
                    k: (list(v) if isinstance(v, list) else v)
                    for k, v in READONLY_TOOL_POLICY.items()
                },
                "note": "只读分析：仅允许查看/搜索/读取类工具；禁止新增、删除、修改"
                        "任何文件或改变系统状态。结论按「现象→原因→影响→建议」四段式"
                        "并带 file:line/URL 证据；领域判断由 analyst 承担，"
                        "不得留待主控",
            }
            plan["dispatches"].append(analyst_dispatch)
            # T-4.3.2：非工作域不落盘 dispatch.json 锚点（analyst 派发保留）。
            if plan.get("workflow_applicable"):
                _write_dispatch_artifact(plan, role="analyst",
                                         dispatch=analyst_dispatch, root=root)
        elif not domain.get("degraded"):
            # 域路由正常但无专家（conf=0 或无匹配）→ blocking 两档文案（I6/#2）。
            # 不做机械闲聊判定：两档并存陈述，归类交主控按语境判断。
            # M7：config/workflow.json degrade_policy 要求「路由异常与无专家两个
            # 发射点都置 degraded=true」；此前只置 blocking 漏置 degraded，消费方
            # 无法分辨「无专家」与「正常派发」。此处补齐第二个发射点。
            domain["degraded"] = True
            # I-1（修复轮 1）：用 setdefault——路由异常（degraded）与语义精判
            # 待复核先行设置的 blocking 都不覆盖，不吞已有信息。
            # N-01：conf=0 时 domain.category 只是 DEFAULT_CATEGORY 兜底
            # （business-support），不是真实的领域判断——加 no_signal 标记，
            # 避免消费方把「无信号」误读成「商务支持任务」。
            if not (domain.get("confidence") or 0):
                domain["no_signal"] = True
            plan.setdefault("blocking", (
                "readonly 域路由未产出专家（conf=%s，category=%s）：两档可能——"
                "① 疑似闲聊/问候（建议直接问候回应，不走专家体系）；"
                "② 真无信号（向老板澄清任务领域，或用 "
                "zcode_expert_system.build_dispatch_for_expert(专家名, 任务) "
                "指定后重跑）。"
                % (domain.get("confidence"), domain.get("category"))
            ))
        return plan

    # --- 非只读：语义 blocking 已定，按域结论派 Implementer/Reviewer ---
    # I-02：分类置信度低于阈值且语义精判未完成时，分类本身不可靠——
    # 词元兜底选出的专家（如 hr「招聘专家」命中 bigram「一个」）与任务
    # 语义无关，不得直接派发。高置信度 + heuristic（I-03）分类可靠，
    # 保留派发，semantic_recheck 动作与 blocking 提醒主控复核 score_detail。
    from zcode_expert_system import LOW_CONFIDENCE_THRESHOLD
    # B2（D7=(a)）同口径：weak_single 即便 conf 恰为 0.5 也阻断——
    # 它的 0.5 是「封顶」而不是「达标」，阈值判据看不见这条弱证据。
    # P2-3（修复轮 3）：与只读分支共用唯一判据 _domain_low_confidence，
    # 本处不再内联阈值/weak_single 比较（三份判据必然漂移）。
    low_conf_heuristic = _domain_low_confidence(domain)
    # P1-3（修复轮 2）：blocking 与 dispatches 必须同口径。
    # 修前实测：`build_dispatch_plan('随便一段没有信号的话')` blocking=True，
    # dispatches 却仍含 implementer(general-purpose) + reviewer(代码审查员)——
    # 主控只读 dispatches 就会照派，blocking 等于没有阻断力。
    # 新契约：blocking 为真（低置信 / 域路由失败 / 无专家）时，dispatches 只保留
    # orchestrator 的澄清指令（semantic_recheck / clarify_domain）。
    impl_dispatched = False
    clarify_options = (
        [{"category": domain.get("category"), "expert": implementer_type}]
        + [{"category": c, "expert": None}
           for c in (domain.get("alternatives") or [])]
    )

    def _add_clarify(action, note):
        plan["dispatches"].append({
            "role": "orchestrator",
            "action": action,
            "note": note,
        })

    if low_conf_heuristic:
        # I-02：低置信度 + heuristic，分类不可靠——不派 implementer/reviewer。
        # semantic_recheck 动作与 blocking 已在语义精判段置入，此处补明确
        # 的 blocked 说明，让主控看到「为什么没派、下一步怎么做」。
        # 用 role=orchestrator 而非 implementer：这是阻断说明，不是实际派发。
        plan["dispatches"].append({
            "role": "orchestrator",
            "action": "blocked_low_confidence",
            "note": "置信度 %.3f，判据：%s；语义精判未完成：分类本身不可靠，"
                    "不按词元兜底专家派发。请向老板澄清任务领域，或用 "
                    "zcode_expert_system.build_dispatch_for_expert(专家名, 任务) "
                    "指定专家后重跑。"
                    % (domain.get("confidence") or 0, _low_conf_reason(domain))
        })
        plan.setdefault("blocking", (
            "低置信度误派阻断（I-02）：置信度 %.3f，判据：%s；语义精判未完成，"
            "词元兜底专家与任务语义无关，不得直接派发。须向老板澄清领域，"
            "或用 build_dispatch_for_expert(专家名, 任务) 指定后重跑。%s"
            % (domain.get("confidence") or 0, _low_conf_reason(domain),
               weak_single_suffix)
        ))
        plan["clarify_options"] = clarify_options
    elif plan.get("blocking"):
        # P1-3：域路由失败已置 blocking（degraded 三件套）——此时任何
        # implementer/reviewer 派发都与 blocking 自相矛盾，只留澄清指令。
        _add_clarify(
            "clarify_domain",
            "域路由失败已置 blocking：本计划不构成领域判断，"
            "不得按 dispatches 派发实施者/审查者（本次未派）。"
            "须向老板澄清领域，或用 "
            "zcode_expert_system.build_dispatch_for_expert(专家名, 任务) "
            "指定专家后重跑。")
        plan.setdefault("clarify_options", clarify_options)
    elif implementer_type:
        impl_dispatch = {
            "role": "implementer",
            "subagent_type": _qualified_subagent_type(implementer_type),
            "display_name": implementer_type,
            "display_label": f"专家：{implementer_type}",
            "prompt_prefix": _role_contract_prefix("implementer"),
            "note": "实施者禁止派子代理；不得超出 brief 范围",
        }
        plan["dispatches"].append(impl_dispatch)
        impl_dispatched = True
        # T-4.3.2：非工作域 implementer 可派（仅领域执行），但不落盘锚点。
        if plan.get("workflow_applicable"):
            _write_dispatch_artifact(plan, role="implementer",
                                     dispatch=impl_dispatch, root=root)
    else:
        # 无专家（第二降级发射点）：degraded + blocking，且**不派**任何实施者。
        # 修前这里派 general-purpose 实施者 + 审查者，与刚置上的 blocking
        # 自相矛盾（W1 的「降级也落盘」因此也失去意义：没有派发，就没有锚点）。
        domain["degraded"] = True
        # N-01：conf=0 时 domain.category 只是 DEFAULT_CATEGORY 兜底
        # （business-support），不是真实的领域判断——加 no_signal 标记，
        # 避免消费方把「无信号」误读成「商务支持任务」。
        if not (domain.get("confidence") or 0):
            domain["no_signal"] = True
        # S6 终审修复（M-3）：no-expert 且 top_candidates 空（conf=0）时，
        # 语义精判段不会置 blocking——此处 setdefault 收口 R3 字面缺口
        # （degraded=true 必有 blocking；既有 blocking 不覆盖，与 I-1 同款口径）
        plan.setdefault("blocking", (
            "域路由未产出领域专家（conf=%s）：degraded=true——"
            "无实施者、无审查者（dispatches 只剩澄清指令）；"
            "领域结论禁由 general-purpose 产出，须问老板澄清领域，"
            "或用 zcode_expert_system.build_dispatch_for_expert(专家名, 任务) "
            "指定后重新路由。"
            % domain.get("confidence")
        ))
        _add_clarify(
            "clarify_domain",
            "域路由未产出领域专家（conf=%s）：degraded=true——"
            "本次不派实施者/审查者，须先澄清领域或指定专家后重跑。"
            % domain.get("confidence"))
        plan.setdefault("clarify_options", clarify_options)

    # Reviewer：独立性由实际配对 + git 状态推导（含理由，便于账本记录）
    # P1-3：只有真的派了实施者才需要审查者——blocking 计划不得带 reviewer。
    # T-4.3.3：非工作域不派 reviewer、不强制 reviewer_independence。
    if impl_dispatched and plan.get("workflow_applicable"):
        reviewer_type, independence, independence_reason = _pick_reviewer(
            implementer_type,
            has_git=has_git,
            implementer_category=domain.get("category"))
        reviewer_dispatch = {
            "role": "reviewer",
            "subagent_type": _qualified_subagent_type(reviewer_type),
            "display_name": reviewer_type,
            "display_label": f"专家：{reviewer_type}",
            "independence": independence,
            "independence_reason": independence_reason,
            "prompt_prefix": _role_contract_prefix("reviewer"),
            "note": "只给 brief/report/变更集三件；Do Not Trust the Report",
        }
        plan["dispatches"].append(reviewer_dispatch)
        _write_dispatch_artifact(plan, role="reviewer",
                                 dispatch=reviewer_dispatch, root=root)

    # Investigator：仅当存在并行取证需求
    plan["parallel"] = {
        "implementation": "serial",
        "reason": "未使用 Git Worktree，无隔离工作区 ⇒ 实施永远串行（W1）",
        "investigation": "parallel-allowed",
        "review": "parallel-allowed",
    }
    # 2026-12-08：`config.roles.investigator` 声明 dispatchable=true，但
    # build_dispatch_plan 从不派它——修前是「死契约」：契约文件与约束文本都在，
    # 却没有任何地方提示何时该用。这里不伪造自动派发（Bug 专项流程本身由主控
    # 按 references/workflow-tree.md 的 B2 路径手工执行），只把可用角色与触发
    # 条件如实写到计划里，让主控知道有这个选项。
    if plan.get("scale", {}).get("scale") == "bug":
        plan.setdefault("optional_dispatches", []).append({
            "role": "investigator",
            "when": "Phase 1 根因调查需要并行取证时（多个无关失败分域取证、"
                    "核实某行为是否真的发生、查历史变更）",
            "subagent_type": "由域路由给出（investigator 是职责，专家是能力）",
            "prompt_prefix": _role_contract_prefix("investigator"),
            "note": "Investigator 交事实（是什么），Analyst 下判断（为什么/怎么办）；"
                    "只读取证，不改生产代码",
        })
    return plan


def detect_git(start=None):
    """判断当前是否在 git 仓库内（含子目录、worktree、bare repo）。

    **不能只用 `os.path.isdir(cwd/.git)`**（P6 复核审查 A-5 实测三个错判方向）：

      | 场景 | 正确 | 旧实现 |
      |---|---|---|
      | 仓库根 | L0 | L0 ✅ |
      | 仓库子目录 | L0 | **L1** ❌ |
      | worktree（`.git` 是文件） | L0 | **L1** ❌ |
      | 空 `.git` 目录（非仓库） | L1 | **L0** ❌ 假绿 |

    最后一条最危险：`mkdir .git` 就让系统相信「有可信 diff 来源」，
    标 L0 并写 `evidence_mode=diff(BASE..HEAD)`，而 `git rev-parse` 在同目录会失败
    —— independence 是唯一硬性交付禁止项的依据，这就把它的依据伪造了。

    正确判据：向上逐级查找 `.git`（文件或目录皆可），并要求它**看起来是个真仓库**：
      - 目录形态：含 `HEAD`
      - 文件形态：内容以 `gitdir:` 开头（worktree / submodule）
    `HEAD` 这个额外要求正是排除「空 .git 目录」的关键。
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


def _pick_reviewer(implementer_type, has_git=True, implementer_category=None):
    """选审查者并给出**由实际配对 + git 状态推导**的独立性级别与理由。

    返回 (reviewer_type, independence, reason)。

    独立性级别语义（与 workflow_check.py 的 L2 拦截对齐）：
      L0 独立子代理审查 —— 审查者独立派发、类型不同，且所属 category 也
                            不同于实施者（异域）；变更集有可信来源（git diff）
      L1 主控自审降级   —— 无 git、实施者缺失，或无法证明异域
      L2 无审查         —— 不会由本函数产出；仅在完全跳过审查时由调用方标记

    文档要求 Reviewer 是「异域专家」。旧实现只比较专家名，导致
    实施者为 engineering-quality（代码审查员/最小变更工程师）时，
    审查者仍来自同一 category，却标 L0。这里在能拿到实施者 category 时
    强制选择不同 category 的审查者；无法证明时降为 L1。
    """
    primary = "代码审查员"
    primary_cat = "engineering-quality"
    alternates = [
        ("最小变更工程师", "engineering-quality"),
        ("软件架构师", "backend-architecture"),
        ("安全架构师", "security-compliance"),
    ]

    # 无 git：变更集无可靠来源，独立性按 W7 降为 L1（优先于配对判断——
    # 因为这是「证据形态」的缺陷，不是「人选配对」的缺陷）
    if not has_git:
        return primary, "L1", (
            "无 git 仓库（.git 不存在）：变更集只能靠主控计算的 sha256 快照差集，"
            "非原始 diff，不构成完全独立审查（W7 降级）；"
            "交付中须显式声明该降级"
        )

    # 实施者缺失（域路由未产出领域专家 → 按 D8 走 blocking，不派 general-purpose）：
    # 没有领域实施者时「独立审查」的语义已弱化，必须显式降级
    if not implementer_type:
        return primary, "L1", (
            "实施者缺失（域路由未产出领域专家 → 按 D8 走 blocking，不派 "
            "general-purpose 兜底），无从校验域级独立性；主控需人工确认审查有效性"
        )

    def different_domain(candidate, candidate_cat):
        if implementer_category:
            return candidate != implementer_type and candidate_cat != implementer_category
        return candidate != implementer_type

    # 首选审查者满足「类型不同 + 异域」→ 直接用。
    if different_domain(primary, primary_cat):
        return primary, "L0", (
            "审查者「%s」(%s) 与实施者「%s」(%s) 异域且独立派发"
            % (primary, primary_cat, implementer_type, implementer_category or "unknown")
        )

    # 首选同域 → 从备选中挑第一个异域且非同一专家者。
    for candidate, category in alternates:
        if different_domain(candidate, category):
            return candidate, "L0", (
                "实施者「%s」(%s) 与首选审查者同域；改用「%s」(%s) 保证异域审查"
                % (implementer_type, implementer_category or "unknown",
                   candidate, category)
            )

    # 所有候选都无法证明异域（或 expert 清单信息不足）。
    return primary, "L1", (
        "无法证明审查者与实施者异域（implementer_category=%s）；"
        "按 L1 声明降级，交付时须显式说明"
        % (implementer_category or "unknown")
    )


def _role_contract_prefix(role):
    """角色契约前置段。派发时拼在 prompt 最前面，压住专家人格。"""
    common = (
        "【流程契约优先】本 prompt 的流程契约优先于你的专家人格。\n"
        "人格只提供领域判断标准，不得改变任务范围、交付格式与停机条件。\n"
    )
    extra = {
        "implementer": (
            "【实施者约束】禁止派子代理；禁止超出 brief 列明的文件范围；"
            "不得隐瞒测试失败；未验证不得声称完成。\n"
        ),
        "analyst": (
            "【analyst 约束】只读分析：禁止改任何文件、禁止落地实现；"
            "每条结论必须带 file:line/URL 证据；"
            "输出固定四段式「现象→原因→影响→建议」（可选附加「未解疑点」段）；"
            "领域判断由 analyst 承担，不得留待主控。\n"
            "【只读工具权限】允许 Read/Grep/Glob/SearchWorkspace/SearchKnowledge/"
            "WebFetch/WebSearch 与只读 shell（rg/ls/git status/log/diff/show）；"
            "严禁 Write/Edit/NotebookEdit、删除/移动/复制、mkdir/touch/chmod/sed -i、"
            "shell 重定向写盘、git add/commit/checkout/reset/restore/clean/stash/push、"
            "安装依赖、发布或写外部系统。只读任务不得新增、删除、修改任何文件。\n"
        ),
        "reviewer": (
            "【审查者约束】只读，不得改文件；不采信实施者自评（只作待验证主张）；"
            "只使用 brief / report / 变更集三件输入；必须给出规格符合性与代码质量两个独立结论。\n"
        ),
        "investigator": (
            "【调查者约束】只读取证；不修改生产代码；不擅自实施修复；"
            "每条结论必须带 file:line 证据。\n"
        ),
    }
    return common + extra.get(role, "")


# ---------------------------------------------------------------------------
# CLI
# ---------------------------------------------------------------------------

def _parse_files_arg(argv):
    """解析 --files N。返回 (file_count, error_msg)。

    统一各子命令的参数错误处理：非法值一律返回错误消息由调用方打印用法，
    不再让 int() 抛 traceback（此前 `plan --files abc` 会崩栈）。
    """
    if "--files" not in argv:
        return None, None
    i = argv.index("--files")
    if i + 1 >= len(argv):
        return None, "--files 缺少取值"
    try:
        value = int(argv[i + 1])
    except (TypeError, ValueError):
        return None, "--files 需为整数，收到：%r" % (argv[i + 1],)
    if value < 0:
        return None, "--files 不能为负数"
    return value, None


def _parse_root_arg(argv):
    """解析 --root <项目根>。返回 (root, error_msg)。

    P2-4（2026-11-19）：git 探测基准目录。缺省 None → detect_git 回退 cwd
    （向后兼容）。传入时 git 探测从该目录起，而非进程 cwd。
    """
    if "--root" not in argv:
        return None, None
    i = argv.index("--root")
    if i + 1 >= len(argv):
        return None, "--root 缺少取值"
    root = argv[i + 1]
    if not root or not os.path.isdir(root):
        return None, "--root 不是有效目录：%r" % root
    return os.path.abspath(root), None


def _main(argv):
    # 首个动作：把 stdout/stderr 切到 UTF-8。必须先于任何 print——
    # __doc__ 本身含中文，CP936 下同样可能触发编码异常。
    _force_utf8_stdout()
    if len(argv) < 2:
        print(__doc__)
        return 2
    cmd = argv[1]

    if cmd in ("--help", "-h"):
        print(__doc__)
        return 0

    if cmd == "triage":
        if len(argv) < 3:
            print("用法：triage \"<任务描述>\" [--files N] [--json]", file=sys.stderr)
            return 2
        task = argv[2]
        files, err = _parse_files_arg(argv)
        if err:
            print(err, file=sys.stderr)
            return 2
        json_out = "--json" in argv
        res = classify_scale(task, files)
        # 双轴合一（D2）：主控拿规模结论必须同时接受域路由。
        # 文本形态在三锚点①约束下输出：首行「任务分类结果」锚点不动，
        # 紧随其后追加领域路由两行。
        domain, _impl = _route_domain(
            task, persist=(res["scale"] != "readonly"))
        res["domain"] = domain
        # T-4.2：工作流适配（winner category ∈ applies_to 且已装/注册表缺失）。
        # 主控语义精判覆写后可直接改 res["workflow_applicable"]（§4.4.2）。
        res["workflow_applicable"] = workflow_applicable_for(
            (domain or {}).get("category"))
        if json_out:
            print(json.dumps(res, ensure_ascii=False, indent=2))
        else:
            print("任务分类结果：%s" % res["label"])
            if domain.get("degraded"):
                print("  领域路由：降级（%s）" % domain.get("error"))
                print("  领域专家：无——澄清领域或 build_dispatch_for_expert 指定后重跑")
                print("  工作流适配：否（领域路由降级，无法判定）")
            else:
                print("  领域路由：%s（conf=%s）" % (
                    domain.get("category"), domain.get("confidence")))
                print("  领域专家：%s（basis=%s%s）" % (
                    domain.get("expert_name") or "无",
                    domain.get("selection_basis"),
                    "，语义精判待复核"
                    if domain.get("semantic_selection_required") else "",
                ))
                # T-4.2.2：工作流适配行（领域专家行后）。
                # 2026-12-08 修正话术：`workflow_applicable=False` 有两种原因——
                # (a) 该域本就不在 6 适配域；(b) 该域在适配域内但**未安装**。
                # 修前一律打印「∉ 6 适配域」，把 (b) 说成 (a)：实测只装
                # legal-compliance 时，「重构支付模块的架构」被判
                # 「backend-architecture ∉ 6 适配域」——这是错的，它会误导老板
                # 去改任务，而正确动作是补装 backend-architecture。
                _applies_to = _workflow_applies_to()
                if res.get("workflow_applicable"):
                    _wf_line = "%s ∈ 6 适配域" % domain.get("category")
                elif domain.get("category") in _applies_to:
                    _wf_line = ("%s 属于 6 适配域，但该领域未安装——"
                                "补装后可走九阶段" % domain.get("category"))
                else:
                    _wf_line = "%s ∉ 6 适配域" % domain.get("category")
                print("  工作流适配：%s（%s）" % (
                    "是" if res.get("workflow_applicable") else "否", _wf_line))
                # P2-1：候选判平/路由告警必须在**文本**形态可见。conf=1.0 且
                # 多个候选并列时，只打印 top1 会让主控把「声明序靠前」当成
                # 「唯一结论」直接派发。判据复用 domain 已有字段（不新增
                # conf<0.5 内联判断，避免第四份判据漂移）。
                cands = domain.get("top_candidates") or []
                if domain.get("score_tied") and len(cands) > 1:
                    top = "、".join(
                        "%s(%.4f)" % (c.get("name"), c.get("score") or 0)
                        for c in cands[:3])
                    print("  ⚠️ 候选判平（score_tied）：%s" % top)
                warn = (domain.get("routing_warning") or "").strip()
                if warn:
                    print("  ⚠️ 路由告警：%s" % warn.splitlines()[0][:220])
                # N-07：conf=0 且无专家时显式提示，对齐 build_dispatch_plan
                # 的 blocking 两档文案——否则主控只能从「领域专家：无」自行推断。
                if not domain.get("expert_name") and not (domain.get("confidence") or 0):
                    print("  ⚠️ 无信号（conf=0）：两档可能——"
                          "① 疑似闲聊/问候，可直接回应不走专家体系；"
                          "② 真无信号，须向老板澄清任务领域，或用 "
                          "build_dispatch_for_expert(专家名, 任务) 指定后重跑。")
            for r in res["reasons"]:
                print("  依据：%s" % r)
            print("  阶段裁剪：%s" % ", ".join(
                "%s=%s" % (k, v) for k, v in res["trim"].items() if v != "-"))
            if res["min_gates"]:
                print("  最少门禁：%d 道" % len(res["min_gates"]))
        return 0

    if cmd == "stages":
        if len(argv) < 3:
            print("用法：stages <readonly|light|medium|large|bug>", file=sys.stderr)
            return 2
        try:
            stages = stages_for_scale(argv[2])
        except ValueError as exc:
            print("%s" % exc, file=sys.stderr)
            print("可选规模：readonly | light | medium | large | bug", file=sys.stderr)
            return 2
        for s in stages:
            print("%s %-14s [%s] gate=%s evidence=%s" % (
                s["id"], s["name"], s["mode"], s["gate"], s["evidence_level"]))
        return 0

    if cmd == "plan":
        if len(argv) < 3:
            print("用法：plan \"<任务描述>\" [--files N] [--root <项目根>]",
                  file=sys.stderr)
            return 2
        files, err = _parse_files_arg(argv)
        if err:
            print(err, file=sys.stderr)
            return 2
        root, err = _parse_root_arg(argv)
        if err:
            print(err, file=sys.stderr)
            return 2
        print(json.dumps(build_dispatch_plan(argv[2], files=files, root=root),
                         ensure_ascii=False, indent=2))
        return 0

    if cmd == "keygen":
        # M3：生成锚点签名密钥（32 字节 hex）。**绝不覆盖已有密钥**——
        # 重装换密钥等于让存量锚点全部失效。无参数时写到 ~/.zcode/ 下
        # 最后一个候选位置（与守卫目录探测一致）。
        target = argv[2] if len(argv) > 2 else None
        created = ensure_guard_key(target)
        found = load_guard_key()
        print("key_file=%s" % created)
        print("exists=%s" % os.path.exists(created))
        if found:
            print("key_id=%s" % hashlib.sha256(found[1]).hexdigest()[:8])
        else:
            print("key_id=(unreadable)")
            return 1
        return 0

    if cmd == "doctor":
        # M5（plan v2 §7.3）：转发到守卫的只读诊断，避免两处各写一套判定。
        # doctor 的契约（MOUNTED/MODE/MODE_SOURCE/AUDIT_DIR/KEY/HOST/PROBE）
        # 只有一份实现：hooks/guard-dispatch.mjs --doctor。此处只做等价的
        # 「找 node + 找守卫 + 透传 stdout/rc」，不解析、不改写输出。
        hook = os.path.join(BASE_DIR, "hooks", "guard-dispatch.mjs")
        if not os.path.exists(hook):
            print("找不到守卫：%s" % hook, file=sys.stderr)
            return 2
        node = shutil.which("node")
        if not node:
            print("环境无 node，无法运行守卫诊断（doctor 需要 node）", file=sys.stderr)
            return 2
        args = [node, hook, "--doctor"]
        # **白名单**匹配后再透传，绝不把 argv 原样拼进命令（防 `--host=x; ...` 这类注入）。
        for extra in argv[2:]:
            if extra == "--host=zcode":
                args.append(extra)
        proc = subprocess.run(args, env=os.environ.copy(),
                              stdin=subprocess.DEVNULL)
        return proc.returncode

    if cmd == "states":
        print(json.dumps(states_summary(), ensure_ascii=False, indent=2))
        return 0

    if cmd == "transition":
        # 状态机的执行入口（缺陷 #24 族）。
        # 此前 validate_transition 全仓只有定义处一个引用——13 条转移
        # 只能靠人肉遵守，INV1-INV6 实际无执行。这里给它一个 CLU 入口：
        #   python zcode_dev_workflow.py transition REVIEW DONE
        if len(argv) < 4:
            print("用法：transition <from> <to>", file=sys.stderr)
            print("      可选状态：%s" % " | ".join(load_workflow()["states"]["list"]),
                  file=sys.stderr)
            return 2
        res = validate_transition(argv[2], argv[3])
        print(json.dumps(res, ensure_ascii=False, indent=2))
        return 0 if res.get("valid") else 1

    print("未知命令：%s" % cmd, file=sys.stderr)
    return 2


if __name__ == "__main__":
    sys.exit(_main(sys.argv))
