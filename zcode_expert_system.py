#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
ZCode Expert System v3 — 主入口：双层路由编排

架构：
  第一层：LLM 分类（32 个一级大类之一）
  第二层：总经理（32 个，负责任务分解与专家派发）
  第三层：专家（331 位，来自上游 dsh-agency-agents 的完整人格提示词）

入口：zcode_expert_system(task_description) -> result (dict)
"""

import io
import json
import math
import os
import re
import sys
from collections import Counter
from functools import lru_cache

SCRIPT_DIR = os.path.dirname(os.path.abspath(__file__))
CONFIG_DIR = os.path.join(SCRIPT_DIR, "config")
AGENTS_DIR = os.path.join(SCRIPT_DIR, "agents")
SCRIPTS_DIR = os.path.join(SCRIPT_DIR, "scripts")
CONTEXT_DIR = os.path.join(SCRIPT_DIR, "context")

if SCRIPTS_DIR not in sys.path:
    sys.path.insert(0, SCRIPTS_DIR)
if CONTEXT_DIR not in sys.path:
    sys.path.insert(0, CONTEXT_DIR)

from llm_client import classify_task_with_llm, select_expert_with_llm, load_experts


CLAUDE_REGISTRY_ENV = "ZES_CLAUDE_AGENTS_REGISTRY"
CLAUDE_REGISTRY_REL = os.path.join(".claude", "agents", ".zes-registry.json")


def _claude_installed_domains():
    """Claude Code 项目级部署注册表的已装领域集合（2026-12-09 融合适配）。

    来源：`<cwd>/.claude/agents/.zes-registry.json`，由
    `scripts/claude-agents.js install` 生成。

    返回语义：
      - 文件存在且可解析 → 注册表内的 category 集合（**可能为空集**：
        装了 0 位专家就应阻断派发，而不是回退全量）；
      - 文件不存在 / 不可读 / 损坏 → None（调用方回落到 ZCode 注册表语义）。

    **为什么优先于 ZCode 注册表**：该文件只由 Claude Code 适配层显式部署
    产生，是「本项目正在用 Claude Code 编排」的直接证据；而 ZCode 的
    `installed-domains.json` 在 Claude 会话里要么缺失（契约=全量兼容，
    会放行未部署的专家）要么为空（会把全部领域错误阻断），两种都会让
    路由与真实可派发集合脱节。

    测试隔离：环境变量 `ZES_CLAUDE_AGENTS_REGISTRY` 可指向专用路径；
    设为空字符串则**显式禁用**本分支（`tests/conftest.py` 的 autouse
    fixture 就用这种方式让测试与 cwd 里是否有部署文件无关）。
    """
    override = os.environ.get(CLAUDE_REGISTRY_ENV)
    if override is not None:
        if not override.strip():
            return None
        path = override
    else:
        path = os.path.join(os.getcwd(), CLAUDE_REGISTRY_REL)
    try:
        with io.open(path, encoding="utf-8") as f:
            data = json.load(f)
    except (OSError, ValueError):
        return None
    if not isinstance(data, dict):
        return None
    cats = set()
    for a in data.get("agents") or []:
        if isinstance(a, dict) and a.get("category"):
            cats.add(a["category"])
    return cats


def _installed_domains() -> set:
    """已装领域集合来源（供 T-3.x 路由阻断与分类重算使用）。

    优先级（2026-12-09）：
      1. Claude Code 项目级部署注册表（见 `_claude_installed_domains`）——
         存在即以其为准；
      2. ZCode 注册表（复用 `scripts/installed_domains.load_installed_domains`）
         ——注册表缺失/损坏按历史契约视为全量 32 类（向后兼容）。

    此函数可被测试 monkeypatch，避免触真实注册表。
    """
    claude = _claude_installed_domains()
    if claude is not None:
        return claude
    try:
        from installed_domains import load_installed_domains as _lid
    except ImportError:
        return set(CATEGORIES)
    try:
        return set(_lid())
    except Exception:
        return set(CATEGORIES)


def _force_utf8_stdout():
    """让 stdout/stderr 用 UTF-8 输出，避免非 UTF-8 控制台抛 UnicodeEncodeError。

    背景（缺陷 #3）：中文 Windows 默认代码页 CP936 无法编码 emoji，
    而 config/experts.json 每个专家都带 emoji 字段（⚙️ U+2699 等），
    它会经 top_candidates 透出到 `json.dumps(..., ensure_ascii=False)`，
    导致 `python zcode_expert_system.py "<任务>"` 在 CP936 终端 rc=1、stdout 全空。

    不改 ensure_ascii：它会把中文与 emoji 全转成 \\uXXXX，破坏可读性与下游断言。
    errors="replace" 仅作重配失败时的兜底；正常情况下 UTF-8 完整保留。
    与 zcode_dev_workflow.py / skill_entry.py 的同名函数保持一致。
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

# 32 个一级大类
CATEGORIES = [
    "frontend-client",
    "backend-architecture",
    "data-database",
    "devops-operations",
    "ai-llm",
    "embedded-iot",
    "network-engineering",
    "engineering-quality",
    "security-compliance",
    "data-testing",
    "design-creative",
    "marketing-growth",
    "paid-media",
    "sales-customer",
    "business-strategy",
    "healthcare",
    "supply-chain",
    "legal-compliance",
    "hr",
    "finance-tax",
    "academic-research",
    "government-public",
    "business-support",
    "data-knowledge",
    "game-dev",
    "spatial-computing",
    "gis",
    "project-management",
    "product-management",
    "customer-support",
    "language-translation",
    "agent-governance",
]

DEFAULT_CATEGORY = "business-support"


def self_check_category_copies():
    """校验手工副本 CATEGORIES/TASK_CATEGORIES 与 config/categories.json 一致（P2）。

    三处手工副本（本模块 CATEGORIES、scripts/llm_client.TASK_CATEGORIES、
    zcode_dev_workflow._pick_reviewer 的 alternates category）与配置漂移时
    不易发现；本函数覆盖前两处，reviewer 副本由
    tests/test_p4_consistency.py::test_reviewer_alternates_categories_subset_of_config
    钉住（category ⊆ config keys）。

    返回 errors 列表；空列表 = 一致。
    """
    cfg = os.path.join(CONFIG_DIR, "categories.json")
    try:
        with io.open(cfg, "r", encoding="utf-8-sig") as f:
            keys = set(json.load(f).keys())
    except (OSError, ValueError) as exc:
        return ["config/categories.json 读不出：%s" % exc]
    errors = []
    if set(CATEGORIES) != keys:
        errors.append(
            "zcode_expert_system.CATEGORIES 与 categories.json 不一致"
            "（缺 %s / 多 %s）"
            % (sorted(keys - set(CATEGORIES)), sorted(set(CATEGORIES) - keys))
        )
    try:
        from scripts.llm_client import TASK_CATEGORIES
        if set(TASK_CATEGORIES) != keys:
            errors.append(
                "llm_client.TASK_CATEGORIES 与 categories.json 不一致"
                "（缺 %s / 多 %s）"
                % (sorted(keys - set(TASK_CATEGORIES)),
                   sorted(set(TASK_CATEGORIES) - keys))
            )
    except ImportError:
        errors.append("llm_client 不可 import")
    return errors

# 关键词映射（LLM 不可用时的兜底）
# 顺序即优先级：越具体的领域越靠前，通用工程词靠后，避免被宽泛词抢先命中。
KEYWORD_MAP = {
    # ---- 高优先级：边界清晰的专业领域 ----
    "security-compliance": [
        "渗透", "漏洞", "安全审计", "威胁检测", "威胁情报", "加密", "防火墙策略",
        "安全架构", "secops", "密钥", "凭据", "安全评估", "红队", "合规审计",
        "soc2", "iso27001", "等保", "身份与访问", "越权", "csp",
        # R6：认证授权安全词元。jwt/oauth/token 同时声明在 backend-architecture（功能视角），
        # 此处补入安全视角，靠声明序（security 在前）让安全事件胜出。
        # 裸 jwt/oauth/token 与 backend 同长 → 触发同分决胜（security 在 :97 靠前），
        # 安全事件（如"JWT token 泄漏应急"）由此拉回 security-compliance。
        # 注意：裸 token 会让"实现 token 刷新"这类功能任务同分落 security，
        # 与裸 jwt 的边界取舍一致（方案预期内，业务边界模糊可接受）。
        # 另补 token泄漏/泄露 复合词，覆盖中文连写场景。
        "jwt", "oauth", "token", "应急响应", "安全事件", "安全事故",
        "token泄漏", "token泄露", "jwt泄漏", "jwt泄露",
        # R7：补入「安全审查」「代码审计」——带安全意图的审查正确路由到 security。
        "安全审查", "代码审计",
        # H1 修复：补入「sql注入」「注入漏洞」「渗透测试」等复合词（长度≥4），
        # 压过 data-database 的裸 sql（长度3）。否则「渗透测试发现 SQL 注入漏洞」
        # 会被 data-database 的 sql 劫持（短词被误当强证据），误路由到数据库领域。
        # 裸「渗透」「漏洞」保留（长度2），用于无 sql 语境的安全任务。
        "sql注入", "注入漏洞", "渗透测试", "注入攻击", "sql注入漏洞",
    ],
    "legal-compliance": [
        "合同审查", "合同起草", "合同条款", "法律", "合规", "诉讼", "知识产权",
        "专利", "商标", "法务", "法规", "制度文件", "隐私政策", "用户协议", "律所",
        # R7：「合规检查」从 engineering-quality 迁入——合规语义归法律合规。
        "合规检查",
    ],
    "finance-tax": [
        "财务", "会计", "预算", "发票", "报销", "账单", "理财", "税务", "纳税",
        "审计", "对账", "现金流", "融资", "投资", "cfo", "成本核算", "簿记",
    ],
    "hr": [
        "招聘", "人力资源", "简历", "入职", "离职", "薪酬", "绩效", "员工关系",
        "培训开发", "面试", "人才", "组织发展", "考勤",
        # 口语招聘表达：中国职场口语说「招一个」「招人」「招个」，不说「招聘」。
        # 只用完整词组，不用单字「招」——避免「招标」「招呼」「招牌」误落 hr。
        "招人", "招一个", "招个", "招一名", "招两位", "招几个",
    ],
    "healthcare": [
        "医疗", "健康", "护理", "医院", "医生", "临床", "患者", "药品", "诊疗",
        "循证", "病历", "手术", "康复", "养老", "照护",
        "医疗账单", "icd", "cpt", "病历编码", "医保结算",
    ],
    "game-dev": [
        "游戏", "unity", "unreal", "godot", "关卡设计", "游戏设计", "游戏引擎",
        "cocos", "roblox", "shader graph", "gameplay",
    ],
    "design-creative": [
        "ui设计", "ux", "视觉设计", "品牌设计", "品牌视觉", "logo", "图标设计",
        "配色", "用户体验", "界面设计", "视觉识别", "vi设计", "设计规范",
        "交互设计", "原型设计", "figma",
        "可用性测试", "用户研究", "ux研究", "用户访谈",
    ],
    "marketing-growth": [
        "营销", "seo", "推广", "品牌营销", "社交媒体", "增长黑客", "电商运营",
        "直播电商", "内容创作", "小红书", "抖音", "快手", "微博", "知乎", "b站",
        "bilibili", "公众号", "视频号", "私域", "种草", "带货", "kol", "内容运营",
        "选题", "aso", "品牌传播", "公关", "投放策略",
    ],
    "paid-media": [
        "付费广告", "facebook广告", "google广告", "google ads", "meta广告",
        "ppc", "sem", "广告投放", "投放优化", "程序化广告", "信息流广告", "rtb",
    ],
    "sales-customer": [
        "销售", "客户拓展", "商机", "报价", "crm", "销售线索", "成交", "外联",
        "赢单", "标书应答", "售前", "渠道管理", "客户成功", "续约",
    ],
    "supply-chain": [
        "供应链", "物流", "库存", "运输", "仓储", "采购", "配送", "供应商",
        "补货", "需求预测", "清关", "跨境电商物流",
    ],
    "project-management": [
        "项目管理", "项目计划", "项目进度", "进度管理", "里程碑", "甘特", "敏捷",
        "scrum", "看板", "项目跟进", "风险登记", "会议纪要", "jira",
    ],
    "customer-support": [
        "客服", "客户服务", "技术支持", "faq", "帮助文档", "售后", "工单",
        "客户支持", "客户咨询", "投诉处理", "客诉", "满意度",
        "客户成功", "客户成功流程", "客户健康度",
    ],
    "data-testing": [
        "测试", "qa", "自动化测试", "性能测试", "单元测试", "集成测试", "回归测试",
        "用户行为", "数据分析", "统计分析", "压测", "基准测试", "覆盖率",
        "用例",
        "断言",
        "缺陷",
        "埋点",
    ],
    "spatial-computing": [
        "ar开发", "vr开发", "xr", "spatial", "增强现实", "虚拟现实", "元宇宙",
        "visionos", "空间计算", "空间应用", "webxr", "头显",
    ],
    "gis": [
        "gis", "地图", "地理", "无人机", "bim", "gps", "遥感", "测绘",
        "地理信息", "空间数据", "制图", "点云",
    ],
    "academic-research": [
        "学术", "论文", "文献", "期刊", "学位", "导师", "研究方法", "研究方法论",
        "历史学", "历史研究", "人类学", "社会学", "心理学研究", "文献综述",
        "考据", "史料",
    ],
    "business-strategy": [
        "公司战略", "企业战略", "经营策略", "商业模式", "企业文化", "变革管理",
        "运营优化", "组织架构", "高管", "决策支持", "m&a", "并购",
    ],
    "government-public": [
        "政务", "政府", "tog", "标书", "投标", "高考", "志愿填报", "留学",
        "签证", "公共政策", "事业单位",
        "政务标书", "等保标书", "信创标书", "政务数字化", "等保合规标书", "等保合规",
    ],
    "product-management": [
        "产品规划", "产品设计", "产品经理", "需求分析", "需求优先级", "用户研究",
        "用户调研", "路线图", "产品路线", "prd", "竞品分析",
    ],
    "data-knowledge": [
        "知识库", "知识管理", "zk", "卡片盒", "笔记法", "模型qa", "模型审计",
        "文档生成", "研究综合", "证据综合",
    ],
    "agent-governance": [
        "智能体", "agent", "mcp", "工具调用", "编排", "身份图谱",
        "ai治理", "ai agent",
    ],
    "language-translation": [
        "翻译", "本地化", "多语言", "i18n", "技术翻译", "l10n", "术语",
    ],
    # ---- 中优先级：技术实现类 ----
    "data-database": [
        "数据库", "db", "sql", "数据仓库", "数据湖", "etl", "elt", "spark", "dbt",
        "索引优化", "慢查询", "主从", "分库分表", "数据建模", "gaussdb",
        # 检索/排序质量：这些是“搜索相关性工程师”的正向证据。
        # 只收复合词，不收裸“搜索/相关性/排序”，避免劫持普通检索需求。
        "搜索相关性", "检索相关性", "相关性评估", "召回率", "排序质量",
        "分词器", "评测集", "标注集", "误判率", "专家路由",
    ],
    "frontend-client": [
        "前端", "react", "vue", "angular", "svelte", "css", "html", "微信小程序",
        "wxml", "wxss", "electron", "tauri", "桌面应用", "移动应用", "ios",
        "android", "app开发", "响应式", "组件库",
        "页面",
        "登录页",
        "表单",
        "组件",
        # 「路由」不在此声明——它同时属 network-engineering（网络路由），
        # 声明序会让前端恒胜，导致「路由器怎么配置」被劫持。
        # 前端语境由「前端」「vue」「react」「vue-router」等覆盖。
        "渲染",
        "浏览器",
        "移动端",
        "小程序",
        "白屏",
        "首屏",
        # I-4：「博客」此前不在任何分类词表，「搭建一个博客系统」在退化二
        # 打分里仅靠泛化词「一个」（STOP_TOKEN）与 hr「招一个」词元重叠，
        # 以 0.0357×0.75=0.0268 的噪声分误路由 hr。补词后走精确关键词命中。
        # 子串碰撞裁决：「博客园」等站点名会连带命中——爬取类任务从
        # conf=0 兜底变为 frontend-client，属可接受轻度偏航（有测试守护
        # 不得落入 hr/healthcare/finance 等明显无关域）。
        "博客",
    ],
    "backend-architecture": [
        "后端", "api", "restful", "graphql", "grpc", "微服务", "服务端", "cms",
        "drupal", "wordpress", "接口设计", "网关", "限流", "分布式",
        "登录",
        "认证",
        "鉴权",
        "授权",
        "会话",
        "注册",
        "权限",
        "jwt",
        "oauth",
        "token",
        "接口",
        "模块",
        "中间件",
        "校验",
        "消费者",
        "定时任务",
        "消息队列",
        "kafka",
        "rabbitmq",
        "redis",
        "缓存",
        "架构",
        "飞书", "钉钉", "飞书审批流", "钉钉审批流", "webhook", "低代码",
    ],
    "ai-llm": [
        "ai", "llm", "rag", "大模型", "大语言模型", "语言模型", "人工智能",
        "机器学习", "深度学习", "神经网络", "transformer", "embedding", "微调",
        "prompt", "提示词", "文生图", "文生视频", "sora", "midjourney",
        "stable diffusion", "语音识别", "asr", "tts", "聊天机器人", "chatbot",
        "智能助手", "对话系统", "sft", "rlhf",
        "向量库",
        "向量检索",
        "训练数据",
        "多智能体",
    ],
    "devops-operations": [
        "devops", "ci/cd", "jenkins", "github actions", "gitlab ci", "docker",
        "kubernetes", "k8s", "terraform", "ansible", "sre", "监控", "告警",
        "可观测性", "发布部署", "灰度", "容器化",
        "日志",
        "报错",
        "异常",
        "崩溃",
        "故障",
        "线上",
        "排查",
        "调试",
        "上线",
        "发布",
        "部署",
        "回滚",
        "502",
        "超时",
        "nginx",
        # dockerfile 是独立词：加了 ASCII 词边界后 `docker` 不再命中它的前缀，
        # 必须显式声明，否则「写一个 Dockerfile」会落到兜底分类
        "dockerfile",
        "docker",
    ],
    "embedded-iot": [
        "嵌入式", "固件", "rtos", "freertos", "zephyr", "stm32", "esp32",
        "arduino", "raspberry pi", "fpga", "verilog", "vhdl", "vivado",
        "quartus", "iot", "mqtt", "lorawan", "ble", "zigbee", "单片机",
    ],
    "network-engineering": [
        "网络工程", "路由", "交换", "防火墙", "cisco", "juniper", "palo alto",
        "华为", "华三", "锐捷", "bgp", "ospf", "mpls", "vxlan", "sdn",
        "vlan", "acl",
    ],
    # ---- 低优先级：通用工程词（放最后，避免抢具体领域）----
    "engineering-quality": [
        "代码审查", "代码质量", "重构", "技术债务", "git工作流", "code review",
        "refactor", "编码规范", "静态分析",
        "代码异味",
        "异步",
        "技术债",
        # 元评估/诊断类关键词（P0 修复）：避免「梳理插件是否有冲突」「审查工作流」
        # 这类任务误落 business-support 兜底导致无专家可派。
        # 注意：不单独加「评估」——security-compliance 的「安全评估」已含词元
        # "评估"，单独加会制造跨类并列并破坏同分决胜的声明序契约；改用更具体的短语。
        "审查", "诊断", "梳理", "检查", "冲突", "问题排查", "代码检查",
        # 插件/CLI/工作流修复：安装注册与工作流修复的正向证据。
        # 只收复合词，避免裸“插件/安装/注册”劫持普通后端任务。
        "插件安装", "插件注册", "安装注册", "命令行工具", "cli工具",
        "工作流修复", "路由准确率", "分类准确率",
        # R7：移除「合规检查」——合规属 legal-compliance/security-compliance，
        # 放在通用工程词里是错位。合规语义由 legal-compliance 的「合规」承接。
    ],
    # ---- 兜底：极通用词 ----
    "business-support": [
        # 「客户服务」只归 customer-support——本类是兜底类，不该持有抢具体类的词
        # R8：移除「翻译服务」——它属 language-translation 的具体业务词，
        # 4 字最长命中会压过 language-translation 的「翻译」(2字)，导致
        # "提供翻译服务"被兜底类抢走。移除后「翻译」自然命中 language-translation。
        "酒店", "零售", "退货", "房地产", "旅行", "会议效率",
        "个人成长", "养殖",
    ],
}


def _keyword_weight(keyword):
    """分类精确关键词的证据权重：长度越长，证据越强。

    2 字 1.0 / 3 字 1.5 / 4 字 2.0 / 5+ 字按 0.2 递增（上限 3.0）。
    这样「客户成功流程」(6) 才能压过「客户成功」(4)，
    「等保合规标书」(6) 才能压过「等保」(2)。
    """
    n = len(keyword or "")
    if n <= 2:
        return 1.0
    if n == 3:
        return 1.5
    if n == 4:
        return 2.0
    return min(3.0, 2.0 + 0.2 * (n - 4))


DOMAIN_INTENT_WORDS = (
    "说明", "解释", "分析", "评估", "审查", "审计", "对比", "是什么",
    "区别", "只读", "讲解", "怎么理解",
)
# 讨论“路由/分类/专家选择”本身时，测试/评估/审计是宾语，不是领域证据。
ROUTER_META_TERMS = ("路由", "分类", "准确率", "误判", "专家", "词面", "词元")
META_DOMAIN_WORDS = ("测试", "评估", "审计", "审查", "分析", "操作")
# P2-2：路由**元语境短语**（讨论路由机制本身，而非配置网络路由）。
# 命中即压低置信度并强制主控语义精判；**不**从分类关键词里剔除「路由」，
# 否则「路由器怎么配置 / 配置静态路由」等真实网络任务会误伤（实测会掉到
# data-database / engineering-quality）。按短语匹配而非单字，避免过度拦截。
#
# 分两档（2026-12-01 网络工程师复核后修订）：
#  ① 强元语境词——语用上唯一指向本插件（自造词或仅插件讨论会这么讲），
#     命中即 cap，不需要共现证据。
#  ② 弱词——同时也是网络工程高频术语（route-policy/route-map/policy-statement、
#     路由机制、选路算法等）。**只有同句出现元语境词时才 cap**，否则不干预。
#     修前把「路由策略/路由分类/路由机制/路由算法」当无条件 cap，实测把
#     「BGP 路由策略调整」「静态路由策略」「BGP 路由算法选路原则」等真实任务
#     从 0.75~1.0 压到 0.45（假阳性 100%）。
ROUTER_META_PHRASES = (
    "两轴路由", "专家体系", "路由准确率", "路由误判", "词元路由",
)
ROUTER_META_WEAK_PHRASES = (
    "路由机制", "路由算法", "路由策略", "路由分类",
)
# 弱词共现门控：同句出现下列任一「讨论插件本身」的标记时，弱词才计入。
ROUTER_META_CONTEXT_WORDS = (
    "插件", "专家体系", "两轴", "词元", "分类器", "本系统", "本仓库", "这套",
    "准确率", "误判", "路由结果", "路由结论",
)


def _router_meta_hit(text):
    """返回命中的元语境短语列表（强词直接算；弱词需与上下文词共现）。"""
    t = text or ""
    hits = [p for p in ROUTER_META_PHRASES if p in t]
    weak = [p for p in ROUTER_META_WEAK_PHRASES if p in t]
    if weak and any(c in t for c in ROUTER_META_CONTEXT_WORDS):
        hits.extend(weak)
    return hits


# ---- weak_single 精化（2026-12-01 网络工程师复核；B2 不推翻，只提纯）--------
# 「路由/交换」2 字权重 1.0，必然落入 weak_single（top_score<=1.0）；但它们在本域
# 是高密度术语。判据从「长度」升级为「强词白名单 × 域内语境共现」：
#   ① 白名单：本域哪些 2 字词有资格成为单独强证据（不含跨域同形词）；
#   ② 语境：句子出现本域对象/协议/动作词，才把该强词升格（解决「路由」与
#      前端路由 / 模型路由同形的问题）。
# 未列入白名单的 2 字词（接口/权限/调试/组件…）与未开表的域，行为完全不变。
# 注意：本豁免**只解除硬阻断**，confidence 仍封顶 0.5，B2 初衷（弱证据不得冒充
# 高分）完整保留；主控仍必须做语义精判。
SINGLE_KEYWORD_STRONG_TERMS = {
    "network-engineering": ("路由", "交换"),
    # 2026-12-09：MCP 是 3 字符 ASCII 缩写，此前不受 weak_single 封顶
    # （top_score<=1.0 只覆盖 2 字词），单命中一个 "mcp" 就给 0.75 置信度，
    # 导致「重启后 MCP 全没、恢复配置」也被自信派给 MCP 构建器。
    # 白名单 + 开发类语境（搭建/开发/构建…）才允许单独作强证据；
    # 「配置/接入/恢复」不算——那通常属于运维而非 MCP 开发。
    "agent-governance": ("mcp",),
    "security-compliance": ("渗透", "漏洞", "密钥", "凭据", "红队", "等保", "越权"),
    "legal-compliance": ("法律", "诉讼", "专利", "商标", "法务", "法规", "律所"),
    "finance-tax": ("财务", "会计", "发票", "报销", "税务", "纳税", "对账", "融资", "簿记"),
    "healthcare": ("医疗", "护理", "临床", "患者", "病历", "诊疗", "康复", "照护",
                   "药品", "手术", "医院", "医生"),
    "game-dev": ("游戏",),
    "design-creative": ("ux", "配色"),
    "marketing-growth": ("抖音", "快手", "微博", "知乎", "b站", "私域", "种草", "带货"),
    "sales-customer": ("商机", "赢单", "售前", "续约", "成交", "外联"),
    "supply-chain": ("物流", "运输", "仓储", "配送", "补货", "清关", "库存"),
    "project-management": ("甘特", "敏捷", "看板"),
    "customer-support": ("客服", "售后", "工单", "客诉"),
    "data-testing": ("压测", "用例", "断言", "埋点", "缺陷", "qa"),
    "spatial-computing": ("xr", "头显"),
    "gis": ("地理", "遥感", "测绘", "制图", "点云"),
    "academic-research": ("学术", "论文", "文献", "期刊", "学位", "考据", "史料"),
    "business-strategy": ("高管", "并购"),
    "government-public": ("政务", "政府", "投标", "高考", "留学", "签证"),
    "language-translation": ("翻译",),
    "data-database": ("db", "主从"),
    "frontend-client": ("白屏", "首屏", "前端", "博客"),
    "backend-architecture": ("后端", "限流", "鉴权", "会话", "登录", "网关"),
    "ai-llm": ("ai", "微调"),
    "devops-operations": ("告警", "灰度", "部署", "回滚", "超时", "崩溃", "故障"),
    "embedded-iot": ("固件",),
    "engineering-quality": ("重构", "异步"),
    "business-support": ("酒店", "零售", "养殖"),
}
SINGLE_KEYWORD_CONTEXT = {
    # MCP 单独作强证据的语境：**开发类**动词。刻意不含「配置/接入/恢复」——
    # 那些语境里 MCP 只是被操作的对象，任务实质是运维/配置管理。
    "agent-governance": (
        "搭建", "开发", "构建", "实现", "编写", "创建", "自建",
        "服务端", "server", "工具调用", "智能体", "agent",
    ),
    "network-engineering": (
        "静态", "动态", "策略", "协议", "汇总", "重分发", "重分布", "选路",
        "掩码", "子网", "网关", "端口", "设备", "交换机", "路由器", "路由表",
        "网络", "拓扑", "acl", "nat", "配置", "反射", "邻居", "直连", "互联",
        "割接", "排障",
    ),
    "security-compliance": (
        "攻击", "利用", "修复", "补丁", "扫描", "cve", "0day", "等保", "红队",
        "渗透", "威胁", "情报", "应急", "响应", "演练", "加固", "基线", "合规",
        "审计", "泄露", "注入", "提权", "越权", "漏洞", "密钥", "凭据", "证书",
        "安全", "攻防", "src", "复盘", "通报", "测评", "内网",
    ),
    "legal-compliance": (
        "合同", "条款", "协议", "审查", "起草", "律师", "法院", "判决", "仲裁",
        "侵权", "知识产权", "专利", "商标", "版权", "监管", "备案", "违约",
        "赔偿", "保密", "nda", "法条", "司法解释", "风险", "尽调", "驳回", "无效",
    ),
    "finance-tax": (
        "报表", "差异", "月末", "账实", "余额", "流水", "账务", "记账", "做账",
        "报税", "纳税", "发票", "报销", "税务", "会计", "科目", "凭证", "折旧",
        "摊销", "成本", "利润", "营收", "现金流", "财务", "对账", "汇算", "清缴",
        "个税", "增值税", "报销单", "差旅", "银行", "贷款", "融资", "利率",
        "审计", "冲销",
    ),
    "healthcare": (
        "病人", "患者", "诊断", "治疗", "处方", "用药", "剂量", "病历", "门诊",
        "住院", "手术", "护理", "临床", "医疗", "医院", "医生", "护士", "科室",
        "医嘱", "医保", "症状", "疾病", "随访", "康复", "体检", "指南", "病理",
    ),
    "game-dev": (
        "关卡", "引擎", "玩家", "角色", "数值", "策划", "战斗", "副本", "玩法",
        "竞技", "抽卡", "氪金", "帧率", "材质", "动画", "联网", "匹配", "主机",
        "手游", "unity", "unreal", "godot", "cocos", "boss", "npc", "剧情",
    ),
    "design-creative": (
        "方案", "色板", "色值", "对比度", "无障碍", "界面", "视觉", "品牌",
        "logo", "版式", "字体", "排版", "图标", "交互", "原型", "线框", "设计稿",
        "figma", "sketch", "组件", "栅格", "留白", "色彩", "风格", "扁平", "插画",
        "主题", "样式", "美化", "审美",
    ),
    "marketing-growth": (
        "账号", "粉丝", "流量", "曝光", "转化", "内容", "种草", "投放", "达人",
        "kol", "直播", "短视频", "笔记", "涨粉", "私域", "社群", "增长", "品牌",
        "活动", "运营", "复盘", "爆款", "标题", "封面", "评论区", "引流", "带货",
        "投流",
    ),
    "sales-customer": (
        "crm", "客户", "售前方案", "线索", "漏斗", "转化", "签约", "回款",
        "拜访", "跟进", "报价", "折扣", "竞品", "赢单", "输单", "续约", "渠道",
        "经销商", "大客户", "商机", "阶段", "销售", "售前", "回款率",
    ),
    "supply-chain": (
        "供应商", "仓库", "库存", "周转", "缺货", "断货", "补货", "采购单",
        "订单", "发货", "收货", "承运", "运单", "干线", "冷链", "清关", "报关",
        "保税", "海外仓", "履约", "交付", "需求预测", "安全库存", "sku", "入库",
        "出库", "盘点",
    ),
    "project-management": (
        "迭代", "冲刺", "里程碑", "排期", "进度", "任务", "分工", "复盘", "站会",
        "燃尽", "用户故事", "backlog", "项目管理", "计划", "交付", "风险", "依赖",
        "资源", "甘特图", "看板", "敏捷", "scrum", "jira", "需求池", "验收",
    ),
    "customer-support": (
        "客户", "用户", "投诉", "客诉", "售后", "退换", "退款", "咨询", "响应",
        "满意度", "工单", "客服", "话术", "知识库", "坐席", "服务台", "升级",
        "时限", "回访", "评价", "差评", "排班", "解决方案",
    ),
    "data-testing": (
        "用例", "覆盖率", "断言", "回归", "自动化", "性能", "压测", "并发", "tps",
        "qps", "缺陷", "复现", "埋点", "上报", "校验", "单测", "集成", "冒烟",
        "用例集", "通过率", "预期", "步骤", "阻塞", "严重级别",
    ),
    "spatial-computing": (
        "头显", "虚拟现实", "增强现实", "空间", "三维", "手柄", "追踪", "视场角",
        "沉浸式", "visionos", "webxr", "手势", "眼动", "场景", "漫游", "空间计算",
    ),
    "gis": (
        "坐标系", "投影", "图层", "栅格", "矢量", "高程", "影像", "卫星", "航拍",
        "无人机", "空间", "拓扑", "缓冲区", "叠加分析", "经纬度", "gis", "瓦片",
        "切片", "shp", "geojson", "坐标", "点云", "建模",
    ),
    "academic-research": (
        "综述", "引用", "参考文献", "检索", "投稿", "审稿", "影响因子", "学位",
        "论文", "答辩", "学术", "研究", "实证", "方法论", "假设", "样本", "文献",
        "考据", "史料", "版本", "校勘", "历史", "档案", "田野", "访谈", "定量",
        "定性", "摘要", "开题", "查重",
    ),
    "business-strategy": (
        "战略", "商业模式", "组织", "架构", "变革", "转型", "生态", "竞争",
        "护城河", "增长", "第二曲线", "决策", "董事会", "投资人", "估值", "资本",
        "整合", "协同", "集团", "事业部", "经营", "m&a",
    ),
    "government-public": (
        "政务", "政府", "部门", "事业单位", "招投标", "投标", "中标", "采购",
        "政策", "公文", "审批", "许可", "资质", "招标", "评标", "专家", "评分",
        "招标文件", "高考", "志愿", "院校", "录取", "留学", "签证", "移民",
        "公证", "公共政策", "信创",
    ),
    "language-translation": (
        "中英", "英译", "笔译", "口译", "本地化", "字幕", "译文", "润色", "语种",
        "多语言", "术语", "对照", "i18n", "l10n", "校对", "清样", "风格", "原文",
        "译名", "机器翻译", "英文",
    ),
    "data-database": (
        "数据库", "索引", "慢查询", "主从", "复制", "binlog", "分库分表", "sql",
        "事务", "死锁", "执行计划", "explain", "连接池", "存储引擎", "备份",
        "迁移", "数据仓库", "etl", "字段", "主键", "外键",
    ),
    "frontend-client": (
        "浏览器", "react", "vue", "html", "css", "样式", "布局", "打包",
        "webpack", "vite", "兼容", "移动端", "小程序", "骨架屏", "加载", "动画",
        "dom", "前端", "联调", "组件", "页面", "跨域", "白屏", "首屏", "博客",
        "网站",
    ),
    "backend-architecture": (
        "失效", "过期", "登录态", "接口", "服务端", "微服务", "网关", "限流",
        "熔断", "鉴权", "认证", "登录", "会话", "token", "jwt", "中间件",
        "数据库", "并发", "幂等", "分布式", "消息队列", "事务", "高可用", "服务",
        "restful", "rpc", "控制器", "拦截器", "跨域", "阈值",
    ),
    "ai-llm": (
        "大模型", "llm", "rag", "训练", "微调", "提示词", "prompt", "推理",
        "向量", "检索", "语料", "标注", "embedding", "对话", "智能体", "模型",
        "参数", "lora", "sft", "rlhf", "蒸馏", "幻觉", "评测", "上下文", "数据集",
        "显存",
    ),
    "devops-operations": (
        "kubernetes", "k8s", "docker", "容器", "服务", "集群", "节点", "pod",
        "日志", "报错", "异常", "堆栈", "链路", "指标", "监控", "告警", "发布",
        "回滚", "灰度", "线上", "故障", "演练", "预案", "扩容", "负载", "内存",
        "磁盘", "nginx", "502", "超时", "流水线", "副本", "探针", "收敛", "流量",
    ),
    "embedded-iot": (
        "单片机", "嵌入式", "芯片", "mcu", "传感器", "驱动", "烧录", "固件",
        "板卡", "串口", "i2c", "spi", "uart", "中断", "寄存器", "rtos",
        "freertos", "stm32", "esp32", "物联网", "模组", "功耗", "唤醒", "mqtt",
        "刷机", "ota",
    ),
    "engineering-quality": (
        "代码", "函数", "类", "方法", "模块", "接口", "服务", "单元测试",
        "覆盖率", "设计模式", "重构", "异步", "并发", "回调", "promise", "async",
        "死锁", "竞态", "依赖", "耦合", "命名", "规范", "代码异味", "静态分析",
        "技术债", "提取", "内联",
    ),
    "business-support": (
        "门店", "客房", "入住", "退房", "民宿", "预订", "会员", "收银", "零售",
        "sku", "陈列", "促销", "盘点", "供应链", "养殖", "饲料", "生猪", "水产",
        "种植", "农业", "酒店", "住宿", "景区", "门票", "导游", "行程", "差旅",
    ),
}


def _single_keyword_strong(category, keyword, text):
    """单个 2 字关键词是否构成强领域证据（白名单 + 域内语境共现）。

    语境匹配走 `_keyword_hits`（与分类关键词同一套边界规则）：
    中文按子串、ASCII 按整词边界。修前用裸 `c in t` 会让 `src`/`k8s`/`sql`
    这类短 ASCII 语境词命中 `special`/`demand`/`compose` 等无关英文单词。
    """
    if keyword not in SINGLE_KEYWORD_STRONG_TERMS.get(category, ()):
        return False
    t = text or ""
    return any(c and c != keyword and _keyword_hits(c, t)
               for c in SINGLE_KEYWORD_CONTEXT.get(category, ()))


# 跨领域歧义的短 ASCII 缩写：单命中时不足以确定领域，必须走 weak_single。
# 刻意**不用**「所有 ≤3 字符 ASCII」的规则——BGP/OSPF 这类网络专用缩写
# 单独命中就是强证据（既有回归测试钉住 BGP=0.75 / OSPF=1.0），
# 收窄为显式名单，避免误伤无歧义的专业术语。
# mcp: 既是「MCP 开发」（agent-governance），也是「MCP 配置/接入/恢复」（运维）
# sre/cli/db/api/ops: 跨前后端/运维/数据多域
AMBIGUOUS_SHORT_ASCII = frozenset({"mcp", "sre", "cli", "db", "api", "ops"})

# ---- MCP 语境分派（2026-12-09 老板裁定）-----------------------------------
# 老板原话：「MCP 配置/接入/恢复这类任务，我们只路由到 DevOps 自动化师」。
# MCP 只是被操作的技术对象，不决定领域：
#   · 开发类语境（搭建/开发/构建…）→ agent-governance（MCP 构建器）
#   · 配置/接入/恢复类语境        → devops-operations（DevOps 自动化师）
# 无任何语境（裸 "MCP"）→ 走原路径，单缩写仍是弱证据，阻断澄清。
MCP_DEV_CONTEXT = (
    "搭建", "开发", "构建", "实现", "编写", "创建", "自建",
    "服务端", "智能体", "工具调用",
)
MCP_OPS_CONTEXT = (
    "配置", "接入", "恢复", "迁移", "部署", "安装", "重启",
    "本地", "服务器", "环境", "stdio", "集成", "数据目录", "配置文件",
)


def _mcp_ops_reroute(text):
    """MCP 的配置/接入/恢复类语境 → devops-operations。

    返回 None 表示不触发（无 MCP 信号，或开发类语境优先，或没有运维语境）。
    命中 `@modelcontextprotocol/*` 也算 MCP 信号——这是 MCP server 的标准
    包名，: 其中的 "mcp" 不是独立词，_keyword_hits 不会命中。
    """
    t = (text or "").lower()
    mcp_like = _keyword_hits("mcp", t) or "modelcontextprotocol" in t
    if not mcp_like:
        return None
    if any(w in t for w in MCP_DEV_CONTEXT):
        return None
    if any(w in t for w in MCP_OPS_CONTEXT):
        return "devops-operations"
    return None


def _domain_intent(text):
    return any(w in (text or "") for w in DOMAIN_INTENT_WORDS)


def _router_meta_task(text):
    return any(w in (text or "") for w in ROUTER_META_TERMS)


def _confidence_from_scores(top, second, evidence, tied):
    """把 top1/top2 变成可解释置信度：绝对分 × margin。"""
    if top <= 0:
        return 0.0, 0.0, 0.0
    margin = max(0.0, (top - second) / float(top))
    abs_score = min(1.0, top / 2.0)
    conf = abs_score * (0.5 + 0.5 * margin)
    # 并列或间隔过小：胜者只靠声明序/微小分差，不能给高置信。
    if tied or margin < 0.15:
        conf = min(conf, 0.45)
    return round(conf, 4), round(margin, 4), round(abs_score, 4)


# token_overlap 兜底的最低绝对分。低于此值 → 视为无信号（默认域 + 0 置信）。
# 依据：2026-12-09 实测 6 个真实任务，所有 token_overlap 噪声分都在
# 0.007~0.111 区间（「文件系统服务」误落法务 0.111 为最高值；「文件」
# 已加入 STOP_TOKENS 后该例降至 0.028）。阈值取 0.08 以保住
# 「合同/风险」这类真实但走 token_overlap 的 0.083 命中；
# 正常 exact_keyword 命中不经过这条分支，不受影响。
TOKEN_OVERLAP_MIN_SCORE = 0.08


def classify_task_with_evidence(task_description):
    """分类并返回 (category, confidence, alternatives, confidence_detail)。

    confidence 不再只表示“词面强度”，而是 **绝对证据 × top1-top2 margin**：
      - 单 2 字关键词：最高 0.5；
      - 真并列：最高 0.45；
      - 4 字以上复合词/多关键词：可到 1.0。
    调用方据此决定是否必须语义复核/阻断派发。
    """
    if not task_description:
        return DEFAULT_CATEGORY, 0.0, [], {"evidence": "none", "top_score": 0.0,
                                          "second_score": 0.0, "margin": 0.0}

    # 尝试 LLM 分类（生产环境 _call_llm 恒返回 None，此层为将来留下接口）
    category = classify_task_with_llm(task_description)
    if category and category in CATEGORIES:
        return category, 1.0, [], {"evidence": "semantic", "top_score": 2.0,
                                   "second_score": 0.0, "margin": 1.0}

    text = task_description.lower()
    domain_intent = _domain_intent(text)
    router_meta = _router_meta_task(text)

    # MCP 配置/接入/恢复类任务 → devops-operations（老板裁定，2026-12-09）。
    # 置信度 0.75：MCP 对象 + 运维语境两类证据，高于单弱词封顶 0.5，
    # 允许直接派发 DevOps 自动化师，不阻断。
    mcp_route = _mcp_ops_reroute(text)
    if mcp_route:
        return mcp_route, 0.75, [], {
            "evidence": "mcp_ops_context",
            "top_score": 1.5,
            "second_score": 0.0,
            "margin": 1.0,
            "matched_keywords": ["mcp"],
            "weak_single": False,
            "single_strong": False,
            "ambiguous_ascii_single": False,
            "tied": False,
            "intent": "explain" if domain_intent else "other",
            "intent_downgraded": False,
        }

    # 退化一：精确关键词命中，按关键词长度加权，取最高证据分类。
    # ASCII 关键词必须整词匹配：中文用子串包含是对的（中文无词边界），
    # 但英文/数字关键词用裸 `in` 会被别的单词碎片劫持——
    # `ai` 命中 em[ai]l / det[ai]l / m[ai]n，`db` 命中 g[db]。
    cat_scores = {}
    cat_keywords = {}
    for cat, keywords in KEYWORD_MAP.items():
        for kw in keywords:
            k = kw.lower()
            if not k:
                continue
            if _keyword_hits(k, text):
                w = _keyword_weight(k)
                if w > cat_scores.get(cat, 0.0):
                    cat_scores[cat] = w
                cat_keywords.setdefault(cat, []).append(k)
    if cat_scores:
        declared_order = list(KEYWORD_MAP)
        top_score = max(cat_scores.values())
        winners = sorted(
            (cat for cat, score in cat_scores.items() if score == top_score),
            key=declared_order.index,
        )
        winner = winners[0]
        alternatives = winners[1:]
        second_score = max(
            (score for cat, score in cat_scores.items() if cat != winner),
            default=0.0,
        )
        tied = bool(alternatives)
        confidence, margin, abs_score = _confidence_from_scores(
            top_score, second_score, "exact_keyword", tied)
        # 单弱词（单个 2 字关键词，或单个 ≤3 字符 ASCII 缩写）不得冒充高置信。
        # 例外：白名单强词 + 域内语境共现（见 SINGLE_KEYWORD_STRONG_TERMS）。
        matched_kws = cat_keywords.get(winner, [])
        single_strong = (
            len(matched_kws) == 1
            and _single_keyword_strong(winner, matched_kws[0], text)
        )
        # 2026-12-09（老板实测反馈）：单命中一个**跨领域歧义的短 ASCII 缩写**
        # （mcp/sre/cli/db/api/ops）同样是弱证据，但它的 `_keyword_weight` 是
        # 1.5（3 字符），旧判据 `top_score<=1.0` 放它过去 → 单一个 "MCP" 就给
        # 0.75 置信度，「重启后 MCP 全没、恢复配置」被自信派给 MCP 构建器。
        # 只收窄歧义名单：BGP/OSPF 等无歧义专业缩写行为不变（有回归测试钉住）。
        single_kw = len(matched_kws) == 1
        ambiguous_ascii_single = bool(
            single_kw and matched_kws[0] in AMBIGUOUS_SHORT_ASCII)
        weak_single = (
            not tied and single_kw and not single_strong
            and (top_score <= 1.0 or ambiguous_ascii_single)
        )
        if weak_single:
            confidence = min(confidence, 0.5)
        # 讨论“路由/分类/专家选择”本身时，测试/评估/审计只是宾语。
        # 不改变分类（缺少复合词时硬改会错到别的域），只把置信度压到阻断区，
        # 让主控澄清，而不是自信地派错专家。
        meta_only = bool(
            domain_intent and router_meta
            and cat_keywords.get(winner)
            and all(k in META_DOMAIN_WORDS for k in cat_keywords[winner])
        )
        if meta_only:
            confidence = min(confidence, 0.45)
        detail = {
            "evidence": "exact_keyword",
            "top_score": round(top_score, 4),
            "second_score": round(second_score, 4),
            "margin": margin,
            "abs_score": abs_score,
            "matched_keywords": sorted(cat_keywords.get(winner, [])),
            "weak_single": weak_single,
            "single_strong": single_strong,
            "ambiguous_ascii_single": ambiguous_ascii_single,
            "tied": tied,
            "intent": "explain" if domain_intent else "other",
            "intent_downgraded": meta_only,
        }
        return winner, confidence, alternatives, detail

    # 退化二：词元加权重叠打分，取最高分分类
    task_tokens = _tokenize(task_description)
    if task_tokens:
        scored = []
        descriptions = _category_descriptions()
        for cat, keywords in KEYWORD_MAP.items():
            score = _category_affinity_score(
                task_tokens, keywords, description=descriptions.get(cat, ""))
            if score > 0:
                scored.append((score, cat))

        if scored:
            top_score = max(s for s, _ in scored)
            # 2026-12-09（老板实测反馈）：token_overlap 的绝对分极低时，
            # 胜者只是「描述里恰好有同一个常用词」，不是领域证据。
            # 实测噪声全 <0.12：「接入 filesystem 服务」→法务（描述里有"文件"）、
            # 「设计一个推荐算法」→HR、「修复上传头像 bug」→法务。
            # 低于阈值一律回落默认域 + 0 置信度（fail-closed，必须澄清），
            # 而不是带着一个无关领域名进阻断流程。
            if top_score < TOKEN_OVERLAP_MIN_SCORE:
                return DEFAULT_CATEGORY, 0.0, [], {
                    "evidence": "none",
                    "top_score": round(top_score, 4),
                    "second_score": 0.0,
                    "margin": 0.0,
                    "matched_keywords": [],
                    "below_threshold": True,
                    "weak_single": False,
                    "single_strong": False,
                    "tied": False,
                    "intent": "explain" if domain_intent else "other",
                    "intent_downgraded": False,
                }
            declared_order = list(KEYWORD_MAP)
            winners = sorted(
                (cat for s, cat in scored if s == top_score),
                key=declared_order.index,
            )
            alternatives = winners[1:]
            second_score = max(
                (s for s, cat in scored if cat != winners[0]),
                default=0.0,
            )
            confidence, margin, abs_score = _confidence_from_scores(
                top_score, second_score, "token_overlap", bool(alternatives))
            detail = {
                "evidence": "token_overlap",
                "top_score": round(top_score, 4),
                "second_score": round(second_score, 4),
                "margin": margin,
                "abs_score": abs_score,
                "matched_keywords": [],
                "weak_single": False,
                "tied": bool(alternatives),
                "intent": "explain" if domain_intent else "other",
                "intent_downgraded": False,
            }
            return winners[0], confidence, alternatives, detail

    # 完全无信号：显式标记 0 置信度，不伪装成正常分类
    return DEFAULT_CATEGORY, 0.0, [], {"evidence": "none", "top_score": 0.0,
                                      "second_score": 0.0, "margin": 0.0}


def classify_task_detailed(task_description):
    """兼容入口：返回 (category, confidence, alternatives)。

    confidence 语义见 classify_task_with_evidence：绝对证据 × margin，
    不再是“最长关键词唯一命中即 1.0”。
    """
    category, confidence, alternatives, _detail = classify_task_with_evidence(
        task_description)
    return category, confidence, alternatives


def classify_task(task_description):
    """
    第一层：LLM 分类
    返回：category (str)，32 个一级大类之一

    这是 `classify_task_detailed` 的简化包装，保持既有调用方的 str 契约。
    需要置信度或备选分类时请直接用 `classify_task_detailed`。

    降级链：LLM 分类 → 关键词加权命中 → 词元加权重叠打分 → 默认分类。
    「关键词加权命中」用长度权重避免短词（如 "api"）抢先命中宽泛分类；
    同分一律按 KEYWORD_MAP 的声明优先级决胜（声明序即优先级）。
    """
    category, _confidence, _alternatives = classify_task_detailed(task_description)
    return category


def get_manager(category):
    """
    根据分类获取对应的领域总经理
    返回：manager_id (str)
    """
    return f"manager-{category}"


def get_experts_by_category(category):
    """
    获取指定分类的所有专家
    返回：experts (list[dict])
    """
    all_experts = load_experts()
    return [e for e in all_experts if e.get("category") == category]


def _keyword_hits(keyword, text):
    """判断一个关键词是否命中文本，按字符类型区别对待。

    中文：子串包含即可（中文没有空格词边界，二元组本来就是子串）。
    ASCII：必须整词匹配。判定标准是前后字符不能是「标识符字符」
           （a-z0-9_），否则 `ai` 会命中 `em[ai]l`、`det[ai]l`、`m[ai]n`，
           `db` 会命中 `g[db]`，`ui` 会命中 `b[ui]ld`。

    注意：允许 `-` `.` `+` `#` 作为边界——`vue-router` 里 `router` 是独立词，
    `c++`/`c#` 这类关键词自身就含符号，交由关键词侧决定含不含。
    """
    kw = (keyword or "").lower()
    if not kw:
        return False
    # 纯 ASCII 关键词走整词匹配；含中文的走子串
    if not re.search(r"[a-z0-9]", kw) or re.search(r"[\u4e00-\u9fff]", kw):
        return kw in text

    start = 0
    while True:
        i = text.find(kw, start)
        if i < 0:
            return False
        before_ok = (i == 0) or not re.match(r"[a-z0-9_]", text[i - 1])
        end = i + len(kw)
        after_ok = (end >= len(text)) or not re.match(r"[a-z0-9_]", text[end])
        if before_ok and after_ok:
            return True
        start = i + 1


def _tokenize(text):
    """切分中英词元，用于无模型时的相似度打分。

    英文/数字按词切；中文切成二元组（相邻两字），避免依赖分词库。
    """
    text = (text or "").lower()
    tokens = set()
    for w in re.findall(r"[a-z0-9_+#.]{2,}", text):
        tokens.add(w)
    for seg in re.findall(r"[\u4e00-\u9fff]+", text):
        if len(seg) == 1:
            tokens.add(seg)
        else:
            for i in range(len(seg) - 1):
                tokens.add(seg[i:i + 2])
    return tokens


# 泛化动作词：几乎出现在任何任务描述里，不具区分度，
# 打分时剔除，避免"设计/开发/系统"这类词把宽泛专家抬到最高分。
STOP_TOKENS = {
    "设计", "开发", "优化", "管理", "分析", "系统", "方案", "制定", "实现",
    "搭建", "建设", "处理", "支持", "服务", "工作", "流程", "方法", "问题",
    "需求", "相关", "进行", "一个", "如何", "怎么", "帮我", "需要", "以及",
    "作流",  # 「工作流」的 bigram 残片：高频泛化词，不应决定专家排序
    "我们", "你们", "可以", "这个", "那个", "什么",
    # 「文件」「用户」跨域泛化：2026-12-09 实测
    # 「文件」把「接入 filesystem 服务」拉进法务（描述有"制度文件"），
    # 「用户」把「修复用户上传头像失败的 bug」拉进法务（描述有"用户协议"）。
    "文件", "用户",
    # 「工作流修复」的 bigram 残片：任何「修复 X」任务都会命中 engineering 描述。
    "修复",
}

# 泛化动作词的降权系数：在分类退化打分中，命中泛化词只按 1/4 计分。
# 用「降权」而非「剔除」——剔除会让纯泛化词输入（如"处理一下这个需求"）
# 连候选都产不出，直接掉进默认兜底，比错误分类更难排查。
GENERIC_TOKEN_WEIGHT = 0.25

# 置信度低于此值时，调用方（SKILL.md / 工作流）应提示澄清或升级判断，
# 而不是把分类结果当定论使用。
LOW_CONFIDENCE_THRESHOLD = 0.5


def is_low_confidence(confidence, detail=None):
    """低置信判定（B2 / D7=(a)+(b)）：低于阈值，或命中单弱词（weak_single）。

    抓的破坏：weak_single 时置信度恒被封顶到 0.5（_confidence_from_scores
    的 abs_score 封顶 × margin），而阻断判据是「< 0.5」——恰不触发，
    `min(confidence, 0.5)` 恒等无效；单个 2 字关键词命中即被静默采信。

    D7=(b) 的字面形态是「< 0.5 改 <= 0.5」，但实测 conf==0.5 是**合法分档**：
    单个充分命中的关键词 abs_score 封顶 0.5、margin=1.0，「实现用户登录接口」
    「分析一下这个模块的架构」「修复用户登录接口的鉴权 bug」全在此值——
    一刀切 `<=` 会把大量正常短任务一并阻断。因此采用等效处理：
    阈值判据不动 + weak_single 显式识别，恰好封堵「把 conf 封顶到 0.5」
    这条路径（也正是唯一会产出 0.5 的弱证据路径）。
    """
    try:
        conf = float(confidence or 0.0)
    except (TypeError, ValueError):
        conf = 0.0
    if conf < LOW_CONFIDENCE_THRESHOLD:
        return True
    detail = detail or {}
    if detail.get("weak_single"):
        return True
    # 2026-12-10（验收 X4）：未装领域回退重算（installed_fallback /
    # fallback_from）的结论必须阻断——回退选出的「已装备选」是机器猜测，
    # 不是领域判断。当前实现还对该结果把 confidence 封顶 0.45；本判据是
    # 防御层：即使将来移除封顶，回退结论也不得越过低置信闸门。
    if detail.get("fallback_from"):
        return True
    return False


@lru_cache(maxsize=1)
def _category_descriptions():
    """读取 config/categories.json 的 description 作为类目语义画像。

    当前只有部分类目有 description；缺失时返回空串，不报错。
    以后补齐 32 类后，无需改代码即可参与词元层打分。
    """
    path = os.path.join(CONFIG_DIR, "categories.json")
    try:
        with open(path, "r", encoding="utf-8") as f:
            data = json.load(f)
    except (OSError, ValueError):
        return {}
    return {
        key: (value or {}).get("description", "")
        for key, value in data.items()
        if isinstance(value, dict)
    }


@lru_cache(maxsize=1)
def _category_cn_names():
    """读取 config/categories.json 的 name 字段（slug → 中文名）。

    T-3.3 路由告警文案用；动态取名，禁止硬编码（§1.1.3）。
    读取失败返回空 dict，调用方回退 slug。
    """
    path = os.path.join(CONFIG_DIR, "categories.json")
    try:
        with open(path, "r", encoding="utf-8") as f:
            data = json.load(f)
    except (OSError, ValueError):
        return {}
    return {
        key: (value or {}).get("name", "")
        for key, value in data.items()
        if isinstance(value, dict)
    }


def _category_cn_name(category):
    """取某领域 slug 的中文名；缺失返回空串。"""
    return _category_cn_names().get(category, "")


def _category_affinity_score(task_tokens, keywords, stop_weight=None, description=""):
    """单分类的亲和度打分（0~1）。泛化词按 stop_weight 降权计分。

    与 `_keyword_score` 的区别：本函数只服务**分类**（task_tokens 对分类
    关键词表），`_keyword_score` 服务**专家选型**（对专家名称/描述/提示词）。
    两者的分词与降权口径保持一致，避免同一份词在不同的路由层得到相反结论。
    """
    if stop_weight is None:
        stop_weight = GENERIC_TOKEN_WEIGHT
    if not task_tokens:
        return 0.0

    kw_tokens = _tokenize(" ".join(keywords) + " " + (description or ""))
    if not kw_tokens:
        return 0.0

    hits = task_tokens & kw_tokens
    if not hits:
        return 0.0

    # 命中泛化词的按降权系数计，命中领域词的按 1.0 计
    weighted = sum(
        stop_weight if token in STOP_TOKENS else 1.0 for token in hits
    )
    return weighted / float(len(task_tokens))


def _load_prompt_head(expert, limit=800):
    """读取专家提示词文件开头部分，用于在无模型时提供更丰富的领域词。

    800 字上限是刻意的：旧实现读 3000 字，prompt_hits 事实上压过 name，
    导致“描述写得长”的专家占绝对便宜。
    """
    filename = expert.get("file")
    if not filename:
        return ""
    path = os.path.join(AGENTS_DIR, filename)
    try:
        with open(path, "r", encoding="utf-8") as f:
            return f.read(limit)
    except (OSError, UnicodeDecodeError):
        return ""


@lru_cache(maxsize=1)
def _expert_token_stats():
    """331 位专家语料的 token 文档频率（df）与总数。

    只读一次并缓存；df 用来过滤“专家/测试/评估”这类高 df 噪声，
    避免它们靠 name 的 3 倍权重或长 prompt 决定专家排序。
    """
    df = Counter()
    experts = load_experts() or []
    for expert in experts:
        tokens = (
            _tokenize(expert.get("name", ""))
            | _tokenize(expert.get("description", ""))
            | _tokenize(_load_prompt_head(expert))
        )
        df.update(tokens)
    return df, len(experts)


LOW_INFO_TOKENS = {"专家"}
ROUTER_META_LOW_INFO = {"专家", "测试", "评估", "审计", "审查", "分析", "操作"}
ROUTER_META_TOKEN_HINTS = ("路由", "分类", "误判", "专家", "准确", "词面", "词元")
INSTALL_META_HINTS = ("安装", "注册", "插件")


def _is_low_information(token, task_tokens):
    """低区分度 token：不参与专家排序，避免“专家/测试/评估”噪声决胜。"""
    if token in LOW_INFO_TOKENS:
        return True
    if token in ROUTER_META_LOW_INFO and any(
            h in task_tokens for h in ROUTER_META_TOKEN_HINTS):
        return True
    # 安装/注册语境下，「审计/操作」是顺带动作，不是财务/安全域证据。
    if token in {"审计", "操作"} and any(
            h in task_tokens for h in INSTALL_META_HINTS):
        return True
    return False


def _filtered_hits(effective, field_tokens, task_tokens):
    return {
        t for t in effective & field_tokens
        if not _is_low_information(t, task_tokens)
    }


def _token_idf(token):
    df, total = _expert_token_stats()
    if total <= 0:
        return 0.0
    return math.log(1.0 + total / float(1 + df.get(token, 0)))


def _keyword_score_raw(task_tokens, expert):
    """任务词元与专家名称/描述/提示词的重叠原始分（可 > 1.0）。

    **仅用于排序与决胜**：raw 分保留了「命中几个字段」的区分度，
    name/desc/prompt 三项全中时理论值可达 1.667。

    为什么需要它：如果排序也用截顶后的值，raw=1.667 与 raw=1.333 会双双
    变成 1.0 被判为并列，稳定排序退回候选声明序——实测「翻译」会因此
    选中 raw 更低的「语言翻译专家」而不是「技术翻译专家」。
    """
    effective = {t for t in task_tokens if t not in STOP_TOKENS}
    if not effective:
        effective = task_tokens
    if not effective:
        return 0.0
    total = len(effective)
    name_hits = _filtered_hits(
        effective, _tokenize(expert.get("name", "")), task_tokens)
    desc_hits = _filtered_hits(
        effective, _tokenize(expert.get("description", "")), task_tokens)
    prompt_hits = _filtered_hits(
        effective, _tokenize(_load_prompt_head(expert)), task_tokens)
    return (
        3.0 * len(name_hits) + 1.0 * len(desc_hits) + 1.0 * len(prompt_hits)
    ) / float(3.0 * total)


def _keyword_score(task_tokens, expert):
    """任务词元与专家名称/描述/提示词的重叠打分（0~1，对外契约）。

    权重设计：名称命中 3 倍、描述与提示词命中各 1 倍。
    名称是专家身份的浓缩；描述与提示词提供领域词覆盖，
    但不该让"描述写得长"的专家占绝对便宜，故低于名称权重。

    归一化说明：raw 上限是 (3+1+1)/3 ≈ 1.667，会突破文档声称的 0~1 值域。
    对外用 min(1.0, ...) 截顶保证分数可比、可供阈值判断；
    **排序与决胜必须用 `_keyword_score_raw`**，否则会抹掉区分度。
    """
    return min(1.0, _keyword_score_raw(task_tokens, expert))


def embedding_coarse_screen(task_description, candidates, top_n=5):
    """
    第二层：Embedding 粗筛
    返回：top_n 个候选专家

    优先使用 Embedding 向量相似度；服务不可用时退化为词元重叠打分
    （而非直接截取前 N 个）。若打分全为 0 且分类内专家数 <= top_n，全部返回。
    """
    if not candidates:
        return []

    try:
        from embedding_client import get_embedding, compute_similarity
        task_emb = get_embedding(task_description)
        if task_emb:
            scored = []
            for expert in candidates:
                expert_text = f"{expert.get('name', '')} {expert.get('description', '')} {expert.get('category', '')}"
                emb = get_embedding(expert_text)
                if emb:
                    score = compute_similarity(task_emb, emb)
                    scored.append((score, expert))
            if scored:
                scored.sort(key=lambda x: x[0], reverse=True)
                return [e for _, e in scored[:top_n]]
    except Exception:
        pass

    # 退化：词元重叠打分排序（用 raw 分，保留区分度；截顶会把不同档压成并列）
    task_tokens = _tokenize(task_description)
    scored = sorted(
        candidates,
        key=lambda e: _keyword_score_raw(task_tokens, e),
        reverse=True,
    )
    return scored[:top_n]


def llm_verdict(task_description, top_candidates, return_basis=False):
    """
    第三层：语义精判

    参数:
        return_basis (bool): 为 True 时返回 (expert, basis)，
            basis 取 "semantic"（LLM 真的判过）或 "heuristic"（词元计数兜底）。

    返回：
        默认 —— selected_expert (dict) 或 None
        return_basis=True —— (selected_expert, basis)

    **关于 basis 的设计意图（重要）**：
    `_call_llm` 恒返回 None 是刻意设计——本插件依赖宿主会话正在使用的模型，
    不额外配置 LLM 服务。但 SKILL.md 承诺的「LLM 精判」在无模型时**并没有
    真正发生**：这里的兜底只是「描述里出现过哪两个字」的词元计数，不是语义
    判断。实测「实现用户登录接口」会选中「飞书集成开发工程师」，仅因其
    描述含「登录」二字，而「后端架构师」描述写的是「API 开发」——词不同不命中。

    因此 basis="heuristic" 时，调用方（主控 AI）**必须自己重新做语义判断**，
    不能把本函数的返回值当作已完成的精判结果。
    """
    if not top_candidates:
        return (None, "heuristic") if return_basis else None

    try:
        selected_id = select_expert_with_llm(task_description, top_candidates)
        if selected_id:
            for expert in top_candidates:
                if expert.get("id") == selected_id:
                    return (expert, "semantic") if return_basis else expert
    except Exception:
        pass

    # 退化：按词元重叠打分选最优（用 raw 分决胜，避免截顶把不同档压成并列）
    task_tokens = _tokenize(task_description)
    scored = [(_keyword_score_raw(task_tokens, e), idx, e) for idx, e in enumerate(top_candidates)]
    best_score = max(s for s, _, _ in scored)

    # 全无相关性：不盲选
    if best_score <= 0.0:
        return (None, "heuristic") if return_basis else None

    # 退化为精确相等比较：得分是浮点数，ratio 归一后才比较。
    # 判平标记（P4，2026-11-23）：`best_score` 若只由一个候选独占，主控可以信
    # 「分最高」；若多个候选并列，最终选择退化为「取候选顺序最靠前者」，
    # 那一票没有任何语义依据。旧实现不暴露这个区别——主控看到 0.1667
    # 无法判断是「唯一最高」还是「并列取首」。
    # 实测：任务「审查并验证…插件…」两候选都是 0.1667，name_hits 分别为 1 和 2，
    # 按顺序取了 name_hits=1 的那个。这里在候选上打 tied 标记，并在
    # score_breakdown 里带出 tied_count，让复核者一眼看出该不该改判。
    tied = [e for score, _idx, e in scored if score == best_score]
    tied_count = len(tied)
    for score, _idx, expert in scored:
        expert["tied"] = (score == best_score and tied_count > 1)

    # 同分时取候选顺序最靠前者（稳定决胜，结果与输入顺序一致而非随机）
    for score, _idx, expert in scored:
        if score == best_score:
            return (expert, "heuristic") if return_basis else expert
    return (None, "heuristic") if return_basis else None


def score_breakdown(task_description, expert):
    """专家打分明细：名称/描述/提示词各自命中多少个任务词元。

    主控做语义精判时靠这个明细判断 Python 的排序是否可信——
    例如「飞书集成开发工程师 desc_hits=1 命中『登录』」一眼就能看出是词面巧合。

    tied（P4）：该候选是否与首名**并列最高分**。True 时最终选择退化为
    「取候选顺序最靠前者」，那一票没有语义依据——必须按业务语义改判，
    不能因为「它在第一位」就采信。
    """
    task_tokens = _tokenize(task_description)
    effective = {t for t in task_tokens if t not in STOP_TOKENS} or task_tokens
    name_hits = _filtered_hits(
        effective, _tokenize(expert.get("name", "")), task_tokens)
    desc_hits = _filtered_hits(
        effective, _tokenize(expert.get("description", "")), task_tokens)
    prompt_hits = _filtered_hits(
        effective, _tokenize(_load_prompt_head(expert)), task_tokens)
    return {
        "name_hits": len(name_hits),
        "desc_hits": len(desc_hits),
        "prompt_hits": len(prompt_hits),
        "name_idf": round(sum(_token_idf(t) for t in name_hits), 4),
        "desc_idf": round(sum(_token_idf(t) for t in desc_hits), 4),
        "prompt_idf": round(sum(_token_idf(t) for t in prompt_hits), 4),
        "filtered_low_info": sorted(
            (effective & (
                _tokenize(expert.get("name", ""))
                | _tokenize(expert.get("description", ""))
                | _tokenize(_load_prompt_head(expert))
            )) - (name_hits | desc_hits | prompt_hits)
        ),
        "matched_in_name": sorted(name_hits),
        "matched_in_desc": sorted(desc_hits),
        "raw_score": round(_keyword_score_raw(task_tokens, expert), 4),
        "tied": bool(expert.get("tied", False)),
    }


def build_dispatch_for_expert(expert_name, task_description, context_summary="", role_prefix=""):
    """按主控指定的专家名生成派发单（语义判断权在主控）。

    主控做语义精判后，用本函数直接按自己的判断生成派发单，
    不再受 Python 启发式排序的约束。

    role_prefix（I3，enforce-domain-routing）：主控改判派发时拼在
    dispatch.prompt **首段**的角色契约前缀（如 _role_contract_prefix("analyst")
    的产物）——改判路径不丢角色契约；默认空串保持既有行为（prompt=任务
    原文，一字不差）。

    专家名不存在时抛 ValueError——静默降级会让主控误以为派发成功。
    """
    all_experts = load_experts()
    target = None
    for e in all_experts:
        if e.get("name") == expert_name:
            target = e
            break
    if target is None:
        # N-04：给出近似专家名建议，降低主控排查成本（如「后端架构市」→「后端架构师」）。
        # 仍抛 ValueError 不静默降级——建议只是错误信息的一部分。
        import difflib
        names = [e.get("name") for e in all_experts if e.get("name")]
        close = difflib.get_close_matches(expert_name or "", names, n=3, cutoff=0.5)
        hint = ("；最接近的是：%s" % "、".join(close)) if close else ""
        raise ValueError(
            "未找到专家：%r%s。可用 zcode_expert_system.load_experts() 查看全部 %d 位专家名。"
            % (expert_name, hint, len(names)))

    # T-3.4（§3.4.1）：专家存在但所属领域未安装 → 抛 ValueError，不静默降级。
    installed = _installed_domains()
    target_category = target.get("category")
    if target_category not in installed:
        import difflib
        installed_names = [
            e.get("name") for e in all_experts
            if e.get("name") and e.get("category") in installed]
        close = difflib.get_close_matches(expert_name or "", installed_names,
                                          n=3, cutoff=0.5)
        hint = ("；最接近的是：%s" % "、".join(close)) if close else ""
        raise ValueError(
            "专家「%s」所属领域「%s」未安装（domain_not_installed）：不得派发。"
            "请先安装该领域（node scripts/install.js），或改用已装领域专家。%s"
            % (expert_name, target_category, hint))
    return dispatch_expert(target, task_description, context_summary,
                           role_prefix=role_prefix)


def dispatch_manager(category, task_description, selected_expert, top_candidates):
    """
    派发领域总经理
    返回：manager_result (dict)
    """
    from datetime import datetime

    manager_id = get_manager(category)
    category_experts = get_experts_by_category(category)

    manager_result = {
        "agent": manager_id,
        "display_name": manager_id,
        "display_label": f"经理：{manager_id}",
        "category": category,
        # L1 修复：无专家时 status 为 no_expert（与 expert_result.skipped 对齐），
        # 有专家时才为 dispatched/plan_ready。避免消费方误判总经理派发成功。
        "status": "dispatched" if selected_expert else "no_expert",
        "plan": [],
        "assigned_expert": selected_expert,
        "candidates": top_candidates,
        "dispatched_at": datetime.now().isoformat(),
        "available_experts_count": len(category_experts),
    }

    if selected_expert:
        manager_result["plan"] = [
            {
                "step": 1,
                "description": task_description,
                "expert_id": selected_expert.get("id"),
                "expert_name": selected_expert.get("name"),
                "expert_file": selected_expert.get("file"),
                "target": f"使用 {selected_expert.get('name')} 的专业能力完成任务",
            }
        ]
        manager_result["status"] = "plan_ready"

    return manager_result


def _qualified_subagent_type(expert_name):
    """子代理派发名（仅 ZCode 宿主）：专家中文裸名。"""
    return expert_name


def dispatch_expert(selected_expert, task_description, context_summary="", role_prefix=""):
    """
    生成专家派发指令（本模块不直接调用 Agent 工具）。

    Python 进程无法直接调用 ZCode 的 Agent 工具，因此这里返回一份
    **可执行的派发单**：调用方（主控 AI）按 `dispatch.subagent_type`
    用 Agent 工具真正派发。status 明确为 "pending_dispatch"，避免
    消费方误以为已经派发完成。

    331 位专家均已注册为 ZCode 子代理，subagent_type 即专家中文名。

    role_prefix（I3，enforce-domain-routing）：非空时拼在 prompt 首段
    （契约文本自带结尾换行）——主控改判路径不丢角色契约；默认空串
    保持既有行为。
    """
    from datetime import datetime

    if not selected_expert:
        return {
            "agent": "expert-unknown",
            "status": "skipped",
            "reason": "no expert selected",
        }

    expert_name = selected_expert.get("name")
    prompt = task_description
    if context_summary:
        prompt = f"{task_description}\n\n【前序上下文】\n{context_summary}"
    if role_prefix:
        prompt = f"{role_prefix}{prompt}"

    display_label = f"专家：{expert_name}"
    return {
        "agent": selected_expert.get("id", "expert-unknown"),
        "expert_name": expert_name,
        # 宿主 UI 直接用这个字段展示专家身份；不要只显示 "Agent"。
        "display_name": expert_name,
        "display_label": display_label,
        "expert_category": selected_expert.get("category"),
        "expert_file": selected_expert.get("file"),
        # pending_dispatch：等待主控用 Agent 工具实际派发
        "status": "pending_dispatch",
        "dispatch": {
            "tool": "Agent",
            "subagent_type": _qualified_subagent_type(expert_name),
            # Agent/Task 的可见标题优先显示专家名。
            "description": display_label,
            "prompt": prompt,
        },
        "fallback": (
            f"若子代理清单中无「{expert_name}」，"
            f"则读取 agents/{selected_expert.get('file')} 的提示词，代入该专家人格直接执行"
        ),
        "task_description": task_description,
        "context_summary": context_summary,
        "dispatched_at": datetime.now().isoformat(),
    }


def build_context(task_id, category, manager_id, top_candidates, selected_expert, manager_result, expert_result, persist=True):
    """
    构建上下文
    返回：context (dict)

    persist（I2，enforce-domain-routing）：True（默认）保持既有行为——
    尝试把 context 落盘 result-*.json；False 跳过持久化（readonly 分析
    不写上下文），context 结构照常返回（调用方返回结构不变）。
    """
    from datetime import datetime

    context = {
        # N-06：task_id 精度由秒级提升到微秒级（%f），与 context-manager.py
        # 的 result 文件名口径（%Y%m%d-%H%M%S%f）一致。秒级下同一秒内两次
        # 独立调用生成相同 task_id，导致 _load_context_summary 按 task_id
        # 回填时，第二个任务读到第一个任务的历史摘要并注入派发单。
        "task_id": task_id or f"task-{datetime.now().strftime('%Y%m%d-%H%M%S%f')}",
        "category": category,
        "manager_id": manager_id,
        "top_candidates": top_candidates,
        "selected_expert": selected_expert,
        "manager_result": manager_result,
        "expert_result": expert_result,
        "created_at": datetime.now().isoformat(),
    }

    # 尝试持久化（I2：persist=False 时整体跳过——readonly 不写 result-*.json）
    if persist:
        try:
            import importlib.util
            context_module_path = os.path.join(CONTEXT_DIR, "context-manager.py")
            if os.path.isfile(context_module_path):
                spec = importlib.util.spec_from_file_location("context_manager", context_module_path)
                context_manager_module = importlib.util.module_from_spec(spec)
                spec.loader.exec_module(context_manager_module)
                ExpertContext = context_manager_module.ExpertContext
                ctx = ExpertContext()
                ctx.save_context(context["task_id"], selected_expert.get("id", "none") if selected_expert else "none", context)
        except Exception as exc:
            context["context_persist_warning"] = str(exc)

    return context


def _load_context_summary(task_id):
    """取某任务的历史摘要，供派发时注入【前序上下文】。

    上下文存储是可选组件：context-manager.py 缺失或加载失败时返回空串，
    路由照常工作（不能因为历史摘要读不到就让整条路由失败）。
    """
    if not task_id:
        return ""
    try:
        import importlib.util
        cm_path = os.path.join(CONTEXT_DIR, "context-manager.py")
        if not os.path.isfile(cm_path):
            return ""
        spec = importlib.util.spec_from_file_location("context_manager", cm_path)
        module = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(module)
        ctx = module.ExpertContext()
        return ctx.get_context_summary(task_id) or ""
    except Exception:
        return ""


def zcode_expert_system(task_description, task_id=None, persist=True):
    """
    主入口：执行完整路由流程

    参数:
        task_description (str): 待执行的任务描述
        task_id (str, optional): 会话内任务标识。传入时会在派发专家前
            从上下文存储取回该任务的历史摘要，作为 context_summary 注入
            派发单；不传则退化为一次性路由（无前序上下文）。
        persist (bool, optional): True（默认）保持既有行为——路由结果
            落盘 result-*.json；False 跳过持久化（I2，enforce-domain-routing：
            readonly 分析不写上下文），其余返回结构不变。

    返回:
        dict: 包含 category, confidence, confidence_detail, alternatives,
              manager_id, selected_expert, manager_result, expert_result, context

    confidence < LOW_CONFIDENCE_THRESHOLD 时，调用方（SKILL.md 路由层）
    应先向老板澄清任务领域，而不是直接采信分类结果派专家。
    """
    if not task_description:
        task_description = ""

    # 第一层：任务分类（带置信度、备选与证据明细）
    category, confidence, alternatives, confidence_detail = (
        classify_task_with_evidence(task_description)
    )

    # T-3.1（§3.1.2）：分类 winner 是否属于已安装领域。
    # 分类层（KEYWORD_MAP / 打分）不动——仍按 32 类全量计算；
    # 仅在此处汇总层标记「领域存在但未装」。
    installed = _installed_domains()
    domain_not_installed = category not in installed
    not_installed_category = category if domain_not_installed else None
    _fallback_from = category

    # T-3.2（§3.2.1）：未装领域 → 在已装类内重算 winner。
    # 对 alternatives 过滤已装类（alternatives 已按 KEYWORD_MAP 声明优先级
    # 排序，同分按声明序；取第一个已装即「已装备选中得分最高者」）。
    _no_installed_fallback = False
    if domain_not_installed:
        installed_alts = [a for a in alternatives if a in installed]
        if installed_alts:
            category = installed_alts[0]
            if confidence_detail is None:
                confidence_detail = {}
            confidence_detail["installed_fallback"] = True
            confidence_detail["fallback_from"] = _fallback_from
        else:
            # §3.2.3：无已装备选 → 不挑专家，selected_expert=None、no_expert=True。
            _no_installed_fallback = True
        # T-3.2.2（T7）：无论是否重算成功，未装领域 confidence 硬封顶 0.45，
        # 确保 is_low_confidence（阈值 0.5）必触发。
        confidence = min(confidence, 0.45)

    # 获取对应的领域总经理
    manager_id = get_manager(category)

    # 获取该分类下的所有专家
    candidates = get_experts_by_category(category)

    # 分类完全无信号时，不再往下挑专家。
    # 理由：conf=0 说明任务描述与 32 个分类毫无匹配，此时在 DEFAULT_CATEGORY
    # 里挑专家只能靠泛化词的微小词元重叠（实测「写个季度汇报」会选中
    # 旅行规划师，score=0.067），属于纯粹的数字巧合，不是相关性判断。
    # 此时返回 selected_expert=None，由调用方按 routing_warning 去澄清。
    if confidence <= 0.0:
        top_candidates = []
        selected_expert = None
        selection_basis = "none"
    elif _no_installed_fallback:
        # §3.2.3：未装领域且无已装备选——不挑专家，保留 confidence 封顶 0.45
        #（不被 no_expert 清零），由 routing_warning 去澄清建议安装。
        top_candidates = []
        selected_expert = None
        selection_basis = "none"
    else:
        # 第二层：粗筛（Embedding 可用则用向量，否则词元重叠）
        top_candidates = embedding_coarse_screen(task_description, candidates, top_n=5)
        # 第三层：语义精判 —— basis 告诉我们精判是否真的发生
        selected_expert, selection_basis = llm_verdict(
            task_description, top_candidates, return_basis=True)

        # 老板裁定（2026-12-09）：MCP 配置/接入/恢复类任务只派 DevOps 自动化师。
        # 粗筛按词元打分时 SRE 常因提示词里出现「恢复/可靠性」胜出，与老板
        # 明确的专家要求不符。命中 mcp_ops_context 时钉住该专家（仍在
        # devops-operations 域内），selection_basis 记录规则来源，主控可复核。
        if (confidence_detail or {}).get("evidence") == "mcp_ops_context":
            _pinned = next(
                (e for e in top_candidates if e.get("name") == "DevOps 自动化师"),
                None)
            if _pinned is None:
                _pinned = next(
                    (e for e in candidates if e.get("name") == "DevOps 自动化师"),
                    None)
                if _pinned is not None:
                    top_candidates = [_pinned] + top_candidates[:4]
            if _pinned is not None:
                selected_expert = _pinned
                selection_basis = "rule:mcp_ops_context"

        # 给每个候选补上评分明细，供主控审核 Python 的选择是否可信
        _task_tokens_for_score = _tokenize(task_description)
        for e in top_candidates:
            e["score"] = round(_keyword_score(_task_tokens_for_score, e), 4)
            e["score_detail"] = score_breakdown(task_description, e)

    # H2 修复：分类置信度 >0 但无匹配专家时，显式暴露矛盾，避免满分置信度误导消费方。
    # 仅当 confidence>0 且 selected_expert is None 时置 no_expert=True，并把 confidence
    # 降为 0.0（与 conf=0 的「无信号」语义对齐），同时 semantic_selection_required
    # 仍为 True（LLM 不可用时精判仍待主控）。这样消费方按 conf 判断不会误判满分。
    # T-3.2.3：domain_not_installed 且无已装备选时，confidence 保持封顶 0.45
    #（不清零）——未装领域的低置信语义由 domain_not_installed 字段承载，
    # 清零会丢失「已封顶 0.45」的证据强度信息。
    no_expert = False
    if confidence > 0.0 and selected_expert is None:
        no_expert = True
        if not domain_not_installed:
            confidence = 0.0

    # 语义精判是否仍待主控完成：LLM 不可用时 Python 的挑选只是词元计数，
    # 不是语义判断。必须显式暴露，否则主控会直接采信错误结果。
    # P2-2：路由元语境（讨论路由机制本身）即使词元命中「路由」也不可直接采信，
    # 压到阈值以下并强制精判；真实网络任务（配置路由/静态路由）不含这些短语。
    router_meta_hits = _router_meta_hit(task_description)
    router_meta_phrase = bool(router_meta_hits)
    if router_meta_phrase:
        confidence = min(confidence, 0.45)
    semantic_selection_required = (
        (selection_basis != "semantic" and bool(top_candidates))
        or router_meta_phrase
    )

    # 派发领域总经理
    manager_result = dispatch_manager(
        category=category,
        task_description=task_description,
        selected_expert=selected_expert,
        top_candidates=top_candidates,
    )

    # 派发专家执行
    #
    # context_summary 唯一来源是上下文存储（_load_context_summary → 磁盘
    # result-*.json 回填，见 context-manager.py get_context_summary）。
    # dispatch_manager 从不写 context_summary 键——旧实现这里的
    # manager_result.get(...) 兜底恒空串，属死代码，随接线复活一并删除
    # （P8 批次四 Task 14）：保留它会让读者误以为存在第二数据源。
    context_summary = _load_context_summary(task_id)
    expert_result = dispatch_expert(
        selected_expert=selected_expert,
        task_description=task_description,
        context_summary=context_summary,
    )

    # 构建上下文（带上 task_id，使历史摘要可按任务归属存储）
    context = build_context(
        task_id=task_id,
        category=category,
        manager_id=manager_id,
        top_candidates=top_candidates,
        selected_expert=selected_expert,
        manager_result=manager_result,
        expert_result=expert_result,
        persist=persist,
    )

    # 路由告警：两个独立触发条件，不可只判置信度
    #
    # ① selected_expert 为 None —— 无论 confidence 多高都必须告警。
    #    实测「编译报错」返回较高 confidence（关键词「报错」命中 devops）但
    #    该分类下没有匹配专家 → selected_expert=None。若只按 conf<0.5 判，
    #    调用方看到 1.0 会直接按 selected_expert 派发，拿到 None 后无规则可依，
    #    属静默失效。
    # ② confidence 低于阈值 —— 分类本身可能错，建议先澄清领域。
    routing_warning = None
    warnings = []
    # B2：单弱词标记必须提到告警层——它不能只停在 confidence_detail 里，
    # 否则主控看到的仍是一个「0.5 分、看似达标」的分类结论。
    weak_single = bool((confidence_detail or {}).get("weak_single"))
    if semantic_selection_required:
        warnings.append(
            "语义精判待完成：本插件不额外配置 LLM 服务（依赖会话模型），"
            "Python 侧的专家挑选只是「描述里出现过哪两个字」的词元计数，"
            "不是语义判断。主控必须自己复核 top_candidates 的 score_detail，"
            "按业务语义定夺，或用 build_dispatch_for_expert(专家名) 覆盖此建议。"
        )
    if selected_expert is None:
        warnings.append(
            "无可用专家：分类「%s」下未能选出匹配专家"
            "（置信度 %.3f）。请向老板澄清任务领域，或指定专家类别后重试。"
            % (category, confidence)
        )
    # P2-2（修复轮 2）：低置信判据只有一处定义——`is_low_confidence`。
    # 修前这里内联了 `confidence < LOW_CONFIDENCE_THRESHOLD or weak_single`，
    # 与函数定义各写一份；两份判据必然漂移（改一处不改另一处，告警与阻断
    # 结论互相矛盾）。调用方传 confidence_detail 以便 weak_single 生效。
    if is_low_confidence(confidence, confidence_detail):
        warnings.append(
            "分类置信度 %.3f 低于阈值 %s%s；分类「%s」可能有误%s。"
            "建议先向老板澄清任务领域，再派发专家。"
            % (confidence, LOW_CONFIDENCE_THRESHOLD,
               "（weak_single：只命中单个 2 字关键词，置信度封顶 0.5）"
               if weak_single else "",
               category,
               ("，备选：" + "、".join(alternatives)) if alternatives else "")
        )
    # P4：判平必须说出口——同分时 selected_expert 只是「候选顺序靠前者」，
    # 那一票没有语义依据。不说出来，主控会把并列当唯一最高直接采信。
    tied_names = [e.get("name") for e in top_candidates if e.get("tied")]
    if len(tied_names) > 1:
        warnings.append(
            "判平：最高分 %.4f 由 %d 位候选并列（%s），selected_expert 只是"
            "「候选顺序最靠前者」——这一票没有语义依据，必须按业务语义改判，"
            "不得因它在第一位而采信。"
            % (max([e.get("score") or 0 for e in top_candidates] or [0]),
               len(tied_names), "、".join(n for n in tied_names if n))
        )
    # T-3.3（§3.3.1）：未安装领域 warning 文案。
    # 中文名从 categories.json 动态取（§1.1.3），禁止硬编码。
    if domain_not_installed:
        _cn_name = _category_cn_name(not_installed_category)
        warnings.append(
            "领域「%s」未安装（domain_not_installed）：已按已装领域重算/阻断。"
            "建议运行 node scripts/install.js 补装该领域，"
            "或用 build_dispatch_for_expert 指定已装专家。"
            % (_cn_name if _cn_name else not_installed_category)
        )
        # §3.3.1：无已装备选时追加低置信兜底提示。
        if not (confidence_detail or {}).get("installed_fallback"):
            warnings.append(
                "低置信兜底：confidence 已封顶 0.45，不得直接派发。"
            )
    if warnings:
        routing_warning = " ".join(warnings)

    return {
        "category": category,
        "confidence": confidence,
        "confidence_detail": confidence_detail,
        "alternatives": alternatives,
        "routing_warning": routing_warning,
        # H2 修复标记：分类置信度>0 但无匹配专家时置 True，消费方据此不得按 conf 直接派发
        "no_expert": no_expert,
        # T-3.1（§3.1.2）：分类 winner 的领域未安装标记。
        # 与 no_expert 语义不同：前者「领域存在但未装」，后者「领域装了但挑不出专家」。
        "domain_not_installed": domain_not_installed,
        "not_installed_category": not_installed_category,
        # 判平标记（P4）：最高分是否由多个候选并列——True 时 selected_expert
        # 的取胜依据是「候选顺序」而非分值，主控必须改判或明示采信理由。
        # 的取胜依据是「候选顺序」而非分值，主控必须改判或明示采信理由。
        "score_tied": len([e for e in top_candidates if e.get("tied")]) > 1,
        # 语义精判是否仍待主控完成（True 时不得直接采信 selected_expert）
        "semantic_selection_required": semantic_selection_required,
        # 本次选择的依据：semantic=模型判过 / heuristic=词元计数 / none=无候选
        "selection_basis": selection_basis,
        "manager_id": manager_id,
        "top_candidates": top_candidates,
        "selected_expert": selected_expert,
        "manager_result": manager_result,
        "expert_result": expert_result,
        "context": context,
    }


if __name__ == "__main__":
    # 缺陷 #3：CP936 终端下 emoji（config/experts.json 的 emoji 字段）会经
    # top_candidates 透出到 ensure_ascii=False 的 JSON，触发 UnicodeEncodeError。
    # 必须先重配 stdout 再做任何输出。逻辑与 zcode_dev_workflow.py 同名函数一致。
    _force_utf8_stdout()
    if len(sys.argv) > 1 and sys.argv[1] in ("--help", "-h"):
        print("用法：python zcode_expert_system.py [\"<任务描述>\"]")
        print("       python zcode_expert_system.py --self-check")
        sys.exit(0)
    if len(sys.argv) > 1 and sys.argv[1] == "--self-check":
        errors = self_check_category_copies()
        if errors:
            for e in errors:
                print("  [DRIFT] %s" % e)
            print("\n结论：发现 %d 处副本漂移。" % len(errors))
            sys.exit(2)
        print("  [ OK ] CATEGORIES / TASK_CATEGORIES 与 categories.json 一致")
        print("\n结论：无漂移。")
        sys.exit(0)
    task = sys.argv[1] if len(sys.argv) > 1 else "设计一个支持高并发的后端 API 接口"
    result = zcode_expert_system(task)
    print(json.dumps(result, ensure_ascii=False, indent=2))