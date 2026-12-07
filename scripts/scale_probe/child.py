# -*- coding: utf-8 -*-
"""只读探针：在指定代码根下对一组任务串跑 classify_scale，结果以 JSON 打到 stdout。

用法：python -I child.py <代码根>   （任务列表 JSON 从 stdin 读入）
只调用被测函数、不写任何文件；异常不吞，记成 EXC 交给 driver 汇总。

归属：来自 2026-12 审计的行为复核工具（见 docs/audit-2026-12/README.md）。
放这里是为了让「修复是否改变了判定行为」可以被重复验证——
只用 pytest 全绿不能证明行为没回归（见 audit-2026-12/45-... 的教训）。
"""
import json
import sys


def main():
    root = sys.argv[1]
    tasks = json.loads(sys.stdin.buffer.read().decode("utf-8"))
    sys.path.insert(0, root)
    sys.path.insert(0, root + "/scripts")
    import zcode_dev_workflow as wf  # noqa: E402  被测对象

    out = []
    for text in tasks:
        try:
            result = wf.classify_scale(text, None)
            out.append({"scale": result.get("scale"),
                        "fallback": result.get("fallback"),
                        "reasons": list(result.get("reasons") or [])[:3]})
        except Exception as exc:  # 探针不中断，记录异常类型
            out.append({"scale": "EXC", "fallback": type(exc).__name__, "reasons": []})
    sys.stdout.buffer.write(json.dumps(out, ensure_ascii=False).encode("utf-8"))


if __name__ == "__main__":
    main()
