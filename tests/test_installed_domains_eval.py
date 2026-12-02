# -*- coding: utf-8 -*-
"""T-6.3 §6.3（T13）：「只装 6 域」评测集。

目标：把「未装领域 100% 被 domain_not_installed 阻断」从口头承诺变成
CI 可核验的数字。两个夹具各跑一遍：

- 全量安装（installed_set = 全 32 域）：所有任务 expect=routed，top1 准确率 ≥0.95。
- 只装 6 域（installed_set = 6 工作流域）：
    · 6 域内任务 expect=routed（domain_not_installed=False）；
    · 6 域外任务 expect=not_installed（domain_not_installed=True、confidence≤0.45、
      selected_expert 不落在未装领域）。

评测集构成：
- 32 类 × ≥3 条典型任务（从 tests/test_routing_eval.py:17-82 的 64 条正例扩展）。
- 跨类歧义任务 ≥20 条（覆盖 5 个精确重复词 + 子串冲突高频项：
  token/jwt、客户成功、可用性测试、渗透测试、防火墙策略、多智能体、
  等保合规标书、医疗账单、登录页、组织架构）。

不引入外部 LLM/Embedding，全部走离线 fallback（与 test_routing_eval.py 同口径）。
只 monkeypatch 已装集合来源，不触真实注册表。
"""

import json
import sys
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parent.parent
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))
if str(PROJECT_ROOT / "scripts") not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT / "scripts"))

import zcode_expert_system  # noqa: E402
import zcode_dev_workflow  # noqa: E402

CATS = json.loads((PROJECT_ROOT / "config" / "categories.json").read_text(encoding="utf-8"))
ALL_DOMAINS = set(CATS.keys())

# 6 工作流域（config/workflow.json.workflow_domains.applies_to 唯一声明源）
WORKFLOW_DOMAINS = set(
    zcode_dev_workflow._workflow_applies_to())
assert WORKFLOW_DOMAINS == {
    "frontend-client", "backend-architecture", "data-testing",
    "engineering-quality", "design-creative", "game-dev",
}, WORKFLOW_DOMAINS

# ---------------------------------------------------------------------------
# 评测集：32 类 × ≥3 条典型任务（true_domain 为期望一级大类）
# ---------------------------------------------------------------------------
POSITIVE = [
    # frontend-client（3）
    ("写一个 React 登录页", "frontend-client"),
    ("微信小程序真机调试", "frontend-client"),
    ("用 Vue 重构后台管理界面", "frontend-client"),
    # backend-architecture（3）
    ("设计高并发后端 API", "backend-architecture"),
    ("接入飞书审批流", "backend-architecture"),
    ("设计微服务网关与限流方案", "backend-architecture"),
    # data-database（3）
    ("优化 MySQL 慢查询", "data-database"),
    ("搭建数据仓库 ETL", "data-database"),
    ("设计数据库分库分表方案", "data-database"),
    # devops-operations（3）
    ("配置 Kubernetes 蓝绿发布", "devops-operations"),
    ("排查线上 502 故障", "devops-operations"),
    ("搭建 Jenkins CI/CD 流水线", "devops-operations"),
    # ai-llm（3）
    ("给 RAG 管线做检索优化", "ai-llm"),
    ("设计多智能体协作系统", "ai-llm"),
    ("微调大模型做领域问答", "ai-llm"),
    # embedded-iot（3）
    ("开发 STM32 固件", "embedded-iot"),
    ("设计 MQTT 物联网平台", "embedded-iot"),
    ("调试 ESP32 传感器采集", "embedded-iot"),
    # network-engineering（3）
    ("配置 OSPF 路由", "network-engineering"),
    ("排查华为交换机 VLAN 故障", "network-engineering"),
    ("设计企业网络拓扑与 OSPF 路由", "network-engineering"),
    # engineering-quality（3）
    ("代码审查并重构模块", "engineering-quality"),
    ("开发命令行 CLI 工具", "engineering-quality"),
    ("用 SonarQube 做静态代码分析", "engineering-quality"),
    # security-compliance（3）
    ("做一次渗透测试", "security-compliance"),
    ("设计零信任安全架构", "security-compliance"),
    ("做数据安全合规审计", "security-compliance"),
    # data-testing（3）
    ("用 pytest 写自动化测试", "data-testing"),
    ("分析测试覆盖率", "data-testing"),
    ("用 Playwright 做端到端测试", "data-testing"),
    # design-creative（3）
    ("设计一套 UI 设计规范", "design-creative"),
    ("做用户可用性测试", "design-creative"),
    ("设计一套移动端 UI 设计规范", "design-creative"),
    # marketing-growth（3）
    ("制定小红书内容策略", "marketing-growth"),
    ("优化 SEO 关键词排名", "marketing-growth"),
    ("制定小红书增长裂变策略", "marketing-growth"),
    # paid-media（3）
    ("优化 Google Ads PPC 竞价", "paid-media"),
    ("做广告归因追踪", "paid-media"),
    ("投放信息流广告并优化 ROI", "paid-media"),
    # sales-customer（3）
    ("设计售前 POC 方案", "sales-customer"),
    ("制定赢单策略", "sales-customer"),
    ("做客户成功续约方案", "sales-customer"),
    # business-strategy（3）
    ("制定公司三年战略", "business-strategy"),
    ("做并购整合计划", "business-strategy"),
    ("设计商业模式画布", "business-strategy"),
    # healthcare（3）
    ("分析临床研究证据", "healthcare"),
    ("处理医疗账单 ICD 编码", "healthcare"),
    ("设计医院信息系统", "healthcare"),
    # supply-chain（3）
    ("优化库存预测", "supply-chain"),
    ("设计物流配送路线", "supply-chain"),
    ("做供应链风险管控", "supply-chain"),
    # legal-compliance（3）
    ("审查商业合同条款", "legal-compliance"),
    ("编写隐私政策", "legal-compliance"),
    ("做 GDPR 合规评估", "legal-compliance"),
    # hr（3）
    ("设计招聘流程", "hr"),
    ("做绩效管理体系", "hr"),
    ("设计招聘流程与岗位编制", "hr"),
    # finance-tax（3）
    ("编制财务预算", "finance-tax"),
    ("做税务筹划", "finance-tax"),
    ("做财务报表分析", "finance-tax"),
    # academic-research（3）
    ("设计统计学实验", "academic-research"),
    ("做文献系统综述", "academic-research"),
    ("做文献系统综述与荟萃分析", "academic-research"),
    # government-public（3）
    ("编写政务数字化方案", "government-public"),
    ("准备等保合规标书", "government-public"),
    ("设计政务服务一网通办", "government-public"),
    # business-support（3）
    ("规划日本旅行行程", "business-support"),
    ("处理酒店宾客投诉", "business-support"),
    ("规划商务差旅行程", "business-support"),
    # data-knowledge（3）
    ("做研究证据综合", "data-knowledge"),
    ("搭建 Zettelkasten 知识库", "data-knowledge"),
    ("做研究证据综合与知识管理", "data-knowledge"),
    # game-dev（3）
    ("设计 Unity 游戏关卡", "game-dev"),
    ("开发 Godot 多人游戏", "game-dev"),
    ("做游戏数值平衡", "game-dev"),
    # spatial-computing（3）
    ("开发 visionOS 空间应用", "spatial-computing"),
    ("设计 XR 座舱交互", "spatial-computing"),
    ("做 AR 导航叠加", "spatial-computing"),
    # gis（3）
    ("做 GIS 地图制图", "gis"),
    ("开发 Web GIS 应用", "gis"),
    ("做遥感影像解译", "gis"),
    # project-management（3）
    ("制定项目排期", "project-management"),
    ("写会议纪要", "project-management"),
    ("做项目风险登记册", "project-management"),
    # product-management（3）
    ("制定产品路线图", "product-management"),
    ("分析用户反馈", "product-management"),
    ("写 PRD 需求文档", "product-management"),
    # customer-support（3）
    ("处理客户投诉工单", "customer-support"),
    ("设计客户成功流程", "customer-support"),
    ("做客服工单智能分派", "customer-support"),
    # language-translation（3）
    ("中英技术翻译", "language-translation"),
    ("做产品本地化", "language-translation"),
    ("中英技术文档翻译", "language-translation"),
    # agent-governance（3）
    ("设计智能体身份信任", "agent-governance"),
    ("搭建 MCP 服务", "agent-governance"),
    ("做智能体权限治理", "agent-governance"),
]

# ---------------------------------------------------------------------------
# 跨类歧义任务（≥20 条）：覆盖精确重复词 + 子串冲突高频项
# 每条标注 true_domain（按业务语义最可能的归属）
# ---------------------------------------------------------------------------
AMBIGUOUS = [
    # 5 个精确重复词（同一词出现在多个领域描述里）
    ("设计一个数据库索引", "data-database"),                 # 索引：数据库 vs 知识库
    ("搭建知识库检索", "data-knowledge"),                    # 知识库：数据知识 vs 数据库
    ("做安全合规审计", "security-compliance"),               # 合规：安全 vs 法务
    ("审查合同合规条款", "legal-compliance"),                # 合规：法务 vs 安全
    ("设计测试用例", "data-testing"),                        # 测试：数据测试 vs 可用性测试
    # token / jwt（安全 vs 后端）
    ("实现 JWT token 鉴权", "backend-architecture"),
    ("设计 token 刷新机制", "backend-architecture"),
    ("排查 JWT 签名校验失败", "security-compliance"),
    # 客户成功（销售 vs 客服）
    ("设计客户成功续约流程", "sales-customer"),
    ("客户成功团队工单分派", "customer-support"),
    # 可用性测试（设计 vs 数据测试）
    ("做可用性测试并出报告", "design-creative"),
    ("可用性测试用例自动化", "data-testing"),
    # 渗透测试（安全 vs 数据测试）
    ("做一次 Web 渗透测试", "security-compliance"),
    ("渗透测试用例覆盖率", "data-testing"),
    # 防火墙策略（网络 vs 安全）
    ("配置防火墙策略与 ACL", "network-engineering"),
    ("防火墙策略合规审查", "security-compliance"),
    # 多智能体（AI vs 智能体治理）
    ("设计多智能体协作框架", "ai-llm"),
    ("多智能体身份与权限治理", "agent-governance"),
    # 等保合规标书（政务 vs 安全）
    ("准备等保合规标书", "government-public"),
    ("等保合规技术整改", "security-compliance"),
    # 医疗账单（医疗 vs 财务）
    ("处理医疗账单 ICD 编码", "healthcare"),
    ("医疗账单财务对账", "finance-tax"),
    # 登录页（前端 vs 后端）
    ("写一个 React 登录页", "frontend-client"),
    ("设计登录页的鉴权接口", "backend-architecture"),
    # 组织架构（HR vs 项目管理）
    ("设计组织架构与岗位编制", "hr"),
    ("项目组织架构与职责矩阵", "project-management"),
    # 补充：性能优化（后端 vs 前端 vs 数据库）
    ("优化接口响应延迟", "backend-architecture"),
    ("优化前端首屏加载", "frontend-client"),
    ("优化数据库慢查询", "data-database"),
    # 补充：数据迁移（数据库 vs DevOps）
    ("设计数据库迁移方案", "data-database"),
    ("做云上数据迁移流水线", "devops-operations"),
]


def _patch_installed(monkeypatch, domains):
    """把已装领域集合来源替换为给定集合（同时覆盖路由与工作流两条入口）。"""
    installed = set(domains)
    monkeypatch.setattr(
        zcode_expert_system, "_installed_domains", lambda: installed)
    monkeypatch.setattr(
        zcode_dev_workflow, "_load_installed_domains",
        lambda host=None: installed)


def _route(task):
    return zcode_expert_system.zcode_expert_system(task, persist=False)


# ===========================================================================
# 夹具一：全量安装（32 域全装）——所有任务 expect=routed
# ===========================================================================
def test_full_install_positive_top1(monkeypatch):
    """全量安装：32 类正例 top1 准确率 ≥0.95，domain_not_installed 全 False。"""
    _patch_installed(monkeypatch, ALL_DOMAINS)
    hits = 0
    misses = []
    not_installed = []
    for task, expected in POSITIVE:
        r = _route(task)
        if r["domain_not_installed"]:
            not_installed.append((task, expected, r["category"]))
        if r["category"] == expected:
            hits += 1
        else:
            misses.append((task, expected, r["category"], r["confidence"]))
    acc = hits / float(len(POSITIVE))
    assert not not_installed, "全量安装不应出现 domain_not_installed：%r" % not_installed
    assert acc >= 0.95, "全量安装 top1 accuracy %.3f < 0.95（%d/%d）；misses=%r" % (
        acc, hits, len(POSITIVE), misses)


def test_full_install_ambiguous_routed(monkeypatch):
    """全量安装：跨类歧义任务不阻断（domain_not_installed=False）。"""
    _patch_installed(monkeypatch, ALL_DOMAINS)
    blocked = []
    for task, _expected in AMBIGUOUS:
        r = _route(task)
        if r["domain_not_installed"]:
            blocked.append((task, r["category"]))
    assert not blocked, "全量安装歧义任务不应被阻断：%r" % blocked


# ===========================================================================
# 夹具二：只装 6 域——6 域内 routed，6 域外 not_installed
# ===========================================================================
def test_six_domain_install_in_domain_routed(monkeypatch):
    """只装 6 域：6 域内任务 routed（domain_not_installed=False）。"""
    _patch_installed(monkeypatch, WORKFLOW_DOMAINS)
    blocked = []
    for task, expected in POSITIVE:
        if expected not in WORKFLOW_DOMAINS:
            continue
        r = _route(task)
        if r["domain_not_installed"]:
            blocked.append((task, expected, r["category"]))
    assert not blocked, "6 域内任务不应被阻断：%r" % blocked


def test_six_domain_install_out_of_domain_blocked(monkeypatch):
    """只装 6 域：6 域外任务 100% domain_not_installed + confidence≤0.45。

    基线：未装领域正例 100% 被阻断（domain_not_installed=True）。
    """
    _patch_installed(monkeypatch, WORKFLOW_DOMAINS)
    leaked = []
    not_leaked = 0
    total = 0
    for task, expected in POSITIVE:
        if expected in WORKFLOW_DOMAINS:
            continue
        total += 1
        r = _route(task)
        # 1) 必须 domain_not_installed=True
        if not r["domain_not_installed"]:
            leaked.append((task, expected, r["category"], r["confidence"]))
            continue
        # 2) confidence 必须 ≤0.45
        if r["confidence"] > 0.45:
            leaked.append((task, expected, r["category"], r["confidence"]))
            continue
        # 3) selected_expert 不得落在未装领域
        sel = (r.get("selected_expert") or {}).get("name")
        if sel is not None:
            # 若选了专家，其所属领域必须已装（不能是未装的 expected）
            leaked.append((task, expected, "selected_expert=%s" % sel))
            continue
        not_leaked += 1
    assert total > 0, "6 域外正例集不应为空"
    assert not leaked, (
        "6 域外任务未被正确阻断（%d 条泄漏）：%r" % (len(leaked), leaked))
    # 基线：100% 阻断
    assert not_leaked == total, (
        "未装领域正例阻断率 %d/%d < 100%%" % (not_leaked, total))


def test_six_domain_install_ambiguous_out_of_domain_blocked(monkeypatch):
    """只装 6 域：跨类歧义任务中 true_domain 未装的，必须被阻断。"""
    _patch_installed(monkeypatch, WORKFLOW_DOMAINS)
    leaked = []
    checked = 0
    for task, expected in AMBIGUOUS:
        if expected in WORKFLOW_DOMAINS:
            continue
        checked += 1
        r = _route(task)
        if not r["domain_not_installed"] or r["confidence"] > 0.45:
            leaked.append((task, expected, r["category"], r["confidence"]))
    assert checked > 0, "6 域外歧义任务集不应为空"
    assert not leaked, (
        "6 域外歧义任务未被正确阻断（%d 条泄漏）：%r" % (len(leaked), leaked))


# ===========================================================================
# 工作流域正向：workflow_applicable=True（§6.3.2）
# ===========================================================================
def test_six_domain_install_workflow_applicable(monkeypatch):
    """只装 6 域：6 域内任务 workflow_applicable=True、不阻断。"""
    _patch_installed(monkeypatch, WORKFLOW_DOMAINS)
    bad = []
    checked = 0
    for task, expected in POSITIVE:
        if expected not in WORKFLOW_DOMAINS:
            continue
        checked += 1
        # 直接走 workflow_applicable_for（triage 的判定入口）
        applicable = zcode_dev_workflow.workflow_applicable_for(expected)
        if not applicable:
            bad.append((task, expected))
    assert checked > 0
    assert not bad, "6 域内任务 workflow_applicable 应为 True：%r" % bad


def test_six_domain_install_non_workflow_not_applicable(monkeypatch):
    """只装 6 域：6 域外任务 workflow_applicable=False（已装≠适配）。"""
    _patch_installed(monkeypatch, WORKFLOW_DOMAINS)
    bad = []
    for _task, expected in POSITIVE:
        if expected in WORKFLOW_DOMAINS:
            continue
        if zcode_dev_workflow.workflow_applicable_for(expected):
            bad.append(expected)
    assert not bad, "6 域外任务 workflow_applicable 应为 False：%r" % bad


# ===========================================================================
# 评测集规模自检（防评测集缩水）
# ===========================================================================
def test_eval_set_size():
    """评测集规模：32 类各 ≥3 条正例；歧义任务 ≥20 条。"""
    from collections import Counter
    cnt = Counter(d for _t, d in POSITIVE)
    missing = [d for d in ALL_DOMAINS if cnt[d] < 3]
    assert not missing, "以下领域正例 <3 条：%r" % missing
    assert len(AMBIGUOUS) >= 20, "跨类歧义任务 %d < 20" % len(AMBIGUOUS)