# -*- coding: utf-8 -*-
"""规模轴行为回归探针（只读）。

对比两个代码根的 classify_scale 行为，回答「这次改动有没有改变判定」——
这是 pytest 全绿无法回答的问题（参见 docs/audit-2026-12/README.md）。

用法：
  # ① 语料对比（从 tests/*.py 抽所有含中文字符串当语料）
  python -I driver.py <当前代码根> <基线代码根> [起始行] [条数上限]

  # ② 手工语料对比（内置 HUMAN 列表，覆盖否定/现象词/排查动作等易错面）
  python -I driver.py <当前代码根> <基线代码根> extra

  # ③ 逐条列出（不做变化过滤）
  python -I driver.py <当前代码根> <基线代码根> 0 200 all

基线代码根的建法：
  git worktree add /tmp/base <某个提交>     # 或在仓库外 git archive 解出
结果只打到 stdout，不写任何文件。
"""
import ast
import json
import os
import re
import subprocess
import sys
from collections import Counter

CJK = re.compile(r"[\u4e00-\u9fff]")
HERE = os.path.dirname(os.path.abspath(__file__))
OUT = sys.stdout.buffer

# 手工语料：真实任务句，覆盖历史上出过错的三类改动面——
#   否定句（P1-4）、现象词逐词判定（P1-5）、排查/定位/根因从强故障词表移出（P1-6）。
# 每一条都对应一次真实回归或一次真实修复，改动判定逻辑后应当先跑它。
HUMAN = [
    # --- 排查/定位 + 故障宾语（P1-6，曾整批从 bug 掉 light） ---
    "排查华为交换机 VLAN 故障", "排查线上接口超时问题",
    "定位登录偶发失败的原因", "排查支付回调偶发丢失",
    "定位内存泄漏的根因", "排查 502 错误", "定位首页白屏问题",
    "排查数据库连接池耗尽", "根因是连接池耗尽，请修复",
    "排查为什么接口总是超时", "定位并修复上传失败的根因",
    # --- 这四句不该判 bug（P1-6 的修复目标） ---
    "排查方案的风险", "根因分析方法论",
    "写一份故障排查手册", "整理一下排查思路",
    # --- 强故障词/现象词 ---
    "线上一直 502 不恢复", "内存一直涨", "用户登录不工作", "登录报错了",
    "页面崩溃了", "接口返回 500", "生产数据库挂了", "服务老是重启",
    "接口总是超时", "挂了自动重启策略", "无法登录", "登录失败", "页面白屏了",
    # --- 否定句 + 只读意图（P1-4，曾判 light；四轮尝试后回退，仍为已知缺口） ---
    "不要修改任何文件，只做只读分析", "不要改代码，告诉我原因",
    "别改配置，只看看哪里有问题", "无需修改，解释一下这段逻辑",
    # --- 双重否定（不得被当否定） ---
    "不要忘记修改，分析一下", "别忘记把配置改回来，说明一下",
    # --- 「别」的构词（识别/鉴别/别人/别处，不得被当否定词） ---
    "分析为什么识别不到配置项", "鉴别配置是否正确的分析",
    "别人改的配置有问题，分析一下", "别处的配置有问题，分析一下",
    # --- 真实写任务（不得因任何改动被判 readonly） ---
    "改一下登录页标题", "改登录逻辑，支持手机号", "加一个导出按钮",
    "写一个单元测试覆盖退款流程", "给订单列表加分页", "写接口文档",
    "修改登录逻辑，并解释原因", "调整配置，并说明影响",
    "分析代码并写文档", "重写说明文档", "修改登录逻辑并说明",
    # --- 只读语境（应保持 readonly） ---
    "分析一下这个模块的架构", "评审这个模块的设计",
    "metrics/errors 两个指标为什么对不上", "库存补货怎么算",
    # --- 现象词作名词（不得判 bug） ---
    "统计失败率报表", "超时重试机制", "白屏日志采集模块",
    "闪退率统计报表加个筛选", "增加无法登录时的提示",
    # --- 混合（现象词 + 真故障） ---
    "线上白屏了，同时统计失败率",
]


def emit(text):
    OUT.write((text + "\n").encode("utf-8"))


def collect_corpus(repo_root):
    """从 tests/*.py 抽含中文的字符串常量；返回 (列表, 元素→出处)。"""
    seen = {}
    tests_dir = os.path.join(repo_root, "tests")
    if not os.path.isdir(tests_dir):
        return [], {}
    for name in sorted(os.listdir(tests_dir)):
        if not name.endswith(".py"):
            continue
        with open(os.path.join(tests_dir, name), "r", encoding="utf-8") as handle:
            try:
                tree = ast.parse(handle.read())
            except SyntaxError:
                continue
        for node in ast.walk(tree):
            if isinstance(node, ast.Constant) and isinstance(node.value, str):
                value = node.value.strip()
                if 4 <= len(value) <= 80 and CJK.search(value) and "\n" not in value:
                    seen.setdefault(value, name)
    return list(seen), seen


def run(root, tasks):
    proc = subprocess.run(
        [sys.executable, "-I", os.path.join(HERE, "child.py"), root],
        input=json.dumps(tasks, ensure_ascii=False).encode("utf-8"),
        stdout=subprocess.PIPE, stderr=subprocess.PIPE, timeout=900)
    if proc.returncode != 0:
        sys.stderr.buffer.write(proc.stderr[:2000])
        raise SystemExit("child failed: rc=%s root=%s" % (proc.returncode, root))
    return json.loads(proc.stdout.decode("utf-8"))


def main():
    if len(sys.argv) < 3:
        emit(__doc__)
        raise SystemExit(2)
    cur_root, base_root = sys.argv[1], sys.argv[2]
    mode = sys.argv[5] if len(sys.argv) > 5 else ""
    offset = int(sys.argv[3]) if len(sys.argv) > 3 and sys.argv[3].isdigit() else 0
    limit = int(sys.argv[4]) if len(sys.argv) > 4 and sys.argv[4].isdigit() else 160

    if mode in ("extra", "all"):
        tasks, origin = list(HUMAN), {}
    else:
        tasks, origin = collect_corpus(cur_root)

    base = run(base_root, tasks)
    cur = run(cur_root, tasks)

    if mode == "all":
        emit("语料条数: %d（all：逐条列出，* 标记规模变化）" % len(tasks))
        for text, b, c in list(zip(tasks, base, cur))[offset:offset + limit]:
            mark = "*" if b["scale"] != c["scale"] else " "
            reason = (c["reasons"] or [""])[0]
            emit("%s %-9s -> %-9s | %s | %s"
                 % (mark, b["scale"], c["scale"], text, reason[:60]))
        return

    scale_changed, branch_changed, same = [], [], 0
    for text, b, c in zip(tasks, base, cur):
        if b["scale"] != c["scale"]:
            scale_changed.append((text, b, c))
        elif b["fallback"] != c["fallback"]:
            branch_changed.append((text, b, c))
        else:
            same += 1
    exc = sum(1 for r in base + cur if r["scale"] == "EXC")

    emit("语料条数: %d | 完全一致: %d | 规模变化: %d | 分支变化: %d | 探针异常: %d"
         % (len(tasks), same, len(scale_changed), len(branch_changed), exc))
    groups = Counter((b["scale"], c["scale"]) for _, b, c in scale_changed)
    emit("--- 规模变化方向（基线 -> 当前 : 条数）---")
    for (b, c), n in sorted(groups.items(), key=lambda kv: -kv[1]):
        emit("  %-10s -> %-10s : %d" % (b, c, n))
    emit("--- 逐条（第 %d 起，最多 %d / 共 %d 条）---"
         % (offset, limit, len(scale_changed)))
    for text, b, c in scale_changed[offset:offset + limit]:
        reason = (c["reasons"] or [""])[0]
        emit("%s | %s -> %s | %s | %s"
             % (text, b["scale"], c["scale"], reason[:80],
                origin.get(text, "手工语料")))
    if branch_changed:
        emit("--- 分支变化（前 %d 条）---" % min(limit, 40))
        for text, b, c in branch_changed[:min(limit, 40)]:
            emit("%s | %s -> %s | %s"
                 % (text, b["fallback"], c["fallback"], origin.get(text, "手工语料")))


if __name__ == "__main__":
    main()
