# CI 与发版规范

> 本文记录本仓库的**持续集成**与**发版**口径。改动 CI 或发版流程时同步本文。

## 一、CI（Jenkins）

### 事实

| 项 | 值 |
|---|---|
| Jenkins | `http://10.129.30.123:8080` |
| Job | `zcode-expert-system` |
| 流水线定义 | 仓库根 `Jenkinsfile`（声明式，SCM 拉取） |
| 监听分支 | `*/main` |
| 触发 | 目前**手动**（未配置 webhook / 轮询） |
| 构建节点 | Linux，`python3` 3.11.6 / `node` v20.18.2 / `git` 2.43（**没有 `python` 别名**） |
| 最近一次 | #10 SUCCESS，1770 passed / 5 skipped |

### 流水线做什么

| 阶段 | 判据 | 为什么必须有 |
|---|---|---|
| 环境探测 | Python ≥ 3.8、Node ≥ 18、`package.json` 无 `dependencies` | 本项目契约是**零第三方依赖**，这条一旦破了，安装与运行假设全变 |
| Node 语法 | `node --check` 每个 `.js`/`.mjs` | 守卫与安装器是**静默失效**型组件：一个语法错就让防护形同虚设，且不报错 |
| 配置自检 | `workflow_check.py --self-check` rc=0 | 配置与代码漂移只有它能机械发现（rc=2 = drift） |
| 全量测试 | `pytest tests/ -q` | 1700+ 条，是唯一可靠防线 |

### 刻意不做的

- **不跑 `scripts/install.js` / `bin/cli.js`**：它们真实改写 `~/.zcode`，在共享构建节点上等于污染机器。安装器逻辑由 `tests/test_p5_install_safety.py` 在沙箱 HOME 下覆盖。
- **不跑 `triage` / `plan`**：按 cwd 建账本，会污染工作树。
- **不设失败即阻断合流**：本仓库没有 PR 门禁策略，CI 目前是**信号**而非**闸门**。要变成闸门需在 Jenkins 侧配置分支保护。

### 接入时踩过的坑（都已在代码里修掉，留档避免重犯）

| 现象 | 根因 | 修法 |
|---|---|---|
| `No valid crumb was included` | CSRF crumb 与 session cookie 绑定，不能跨请求复用 | 同一会话内取 cookie + crumb |
| `SSL: no alternative certificate subject name` | 仓库地址写成了 GitHub 的 IP（`140.82.112.3`），证书是给域名签的 | URL 用 `https://github.com/...` |
| `--version: 未找到命令`（exit 127） | `sh '''...'''` 是 Groovy **单引号**字符串，`${PARAM}` 不插值 | 参数经 `environment` 注入，`sh` 块用单引号 |
| `未预期的记号 "("` | 双引号里手写 `\$((...))` 转义，shell 收到非法语法 | 同上——不再手写转义 |
| `No module named pytest` | 构建节点系统 Python 没装 pytest | venv 隔离安装（项目本身零运行时依赖） |
| **40 条安装器测试红** | `.venv` 建在仓库根，安装器 `copyDir` 整树复制时撞上 `lib64` 符号链接（`EISDIR`） | venv 移到仓库外 + `install.js` 的 `SKIP_NAMES` 加 `.venv` |
| 2 条测试红 | 用例用「打开的文件句柄挡住 rename/unlink」模拟故障，**该语义仅 Windows 成立** | `skipif(sys.platform != "win32")` |

### 仍需手动做的一步

配自动触发：在仓库侧配 webhook 指向 `http://10.129.30.123:8080/github-webhook/`，
或给 job 加 SCM 轮询。目前只能手动点「Build Now」或用 API 触发。

## 二、发版

### 版本号唯一真值

`package.json` 的 `version`。`tests/test_version_sync.py` 钉住这些位置必须与它一致：

`package-lock.json`（顶层 + `packages.''`）、`config/workflow.json`、`config/experts.json`、`.zcode-plugin/plugin.json`、`.claude-plugin/plugin.json`、`.claude-plugin/marketplace.json`、`SKILL.md`（frontmatter + 标题）、`README.md`、`README_CN.md`、`hooks/guard-dispatch.mjs` 的 `GUARD_VERSION`、`scripts/installed_domains.py` / `installed-domains.js` 的注册表默认版本。

漏一处就有测试红——这是设计，不是负担。

### semver 判定

| 变更 | 版本位 |
|---|---|
| 只修 bug、改文档、加测试 | patch（x.y.**z+1**） |
| 新增能力（新子命令、新字段、新可选参数） | minor（x.**y+1**.0） |
| 破坏既有契约（删字段、改格式、改默认行为） | major（**x+1**.0.0） |

### tag 规范

- **必须是 annotated tag**：`git tag -a vX.Y.Z -m "vX.Y.Z — <一句话摘要>"`。
- **必须指向发版提交**：tag 的提交内容要与 `package.json` 一致。历史上出现过 tag 指向旧提交、之后又有同版本内容提交的情况（v3.4.3），导致「按 tag 重建 ≠ 已发布产物」——**tag 打完就不能再往该版本追加提交**，有追加就升版本。
- 核对命令：

```bash
git tag -l "v*" --format='%(refname:short) -> %(objectname:short) %(contents:subject)'
git describe --tags --exact-match HEAD   # 当前 HEAD 是否正好是某个 tag
```

## 三、许可

| 组件 | 许可 | 全文位置 |
|---|---|---|
| 本仓库主体 | MIT | `LICENSE` |
| `agents/*.md` 专家提示词 | 同本仓库 MIT（作者自有项目 dsh-agency-agents） | `LICENSE` 第三方声明第 1 条 |
| `vendor/skills/zes-*`（15 个） | MIT（Superpowers / OpenSpec） | `vendor/skills/LICENSE`、`vendor/skills/LICENSE-openspec` |

`tests/test_version_sync.py::test_license_declarations_are_consistent` 会拦住「LICENSE 与 README 声明互相矛盾」以及「上游许可全文缺失」。
