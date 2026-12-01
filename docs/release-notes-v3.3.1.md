# v3.3.1 发布说明（2026-12-01）

> **这是一个紧急修复版本。v3.3.0 的 npm 包无法执行 `install` / `uninstall`。**
> 3.3.0 不可覆盖（npm 不允许重发同版本），请直接升级 3.3.1。
> 3.3.0 将在 3.3.1 发布后立即执行 `npm deprecate`（见文末发版步骤）。

## 🔴 修复：npm 包缺失 `scripts/guard-mode.js`（P0）

### 症状

通过 npm 全局安装 3.3.0 后，安装与卸载命令**双双崩溃**：

```
C:\Users\...>zcode-expert-system install
安装 ZCode 专家体系...
Error: Cannot find module './guard-mode'
Require stack:
- ...\npm\node_modules\zcode-expert-system\scripts\install.js
```

`uninstall` 同样报错。**3.3.0 对任何 npm 新用户完全不可用。**

### 根因

`scripts/guard-mode.js` 于 v3.2.8 随守卫加固引入（commit `5f07a3e`），
被三处 `require('./guard-mode')` 引用：

| 文件 | 行 |
|---|---|
| `scripts/install.js` | 53 |
| `scripts/install-claude-code.js` | 28 |
| `scripts/install-qoder.js` | 32 |

而 `package.json` 的 `files` 是**手工逐个枚举**的白名单，新增文件未同步。
`files` 是白名单语义——没列的文件不进包。

已发布 tarball 实测：**463 个文件，`grep -c guard-mode` = 0**。

### 为什么测试没拦住

本地 `node bin/cli.js install` 走仓库目录，`guard-mode.js` 在；构建、测试、
本地运行全绿。**唯独 npm 产物是残的。**

而当时的打包守卫 `tests/test_p12_npm_pack_completeness.py` 用的是手写的
`REQUIRED_PACKED` 清单——**犯的是同一个错**（手工列表必然漏），因此没报红。

同类漏项历史上已发生 **5 次**：`.claude-plugin/`、`install-claude-code.js`、
`cc-uninstall.js`、`target-menu.js`，以及本次的 `guard-mode.js`。

### 修复

**`package.json` 的 `files` 从逐文件枚举改为一级 glob：**

```json
"scripts/*.js",
"scripts/*.py",
"scripts/sdd/",
```

- npm 的 `*` **不跨目录**，所以 `scripts/__pycache__/`、`scripts/.mimosa/`
  不会被匹配（实测垃圾条目 = 0）
- 以后新增 `scripts/foo.js` **自动进包**，不再依赖人记得改两处
- `scripts/sdd/` 三个无扩展名 bash 脚本单独保留目录条目

打包结果：463 → **464 文件**，`scripts/` 由 13 → 14 条。

## 🛡️ 新增复发防护（机制性，非清单）

新增 `tests/test_p12_npm_require_chain.py`（5 条测试），**不写清单**：

| 测试 | 作用 |
|---|---|
| `test_entry_points_all_exist` | 入口自动发现（bin 声明 + hooks 清单 + 孤立脚本），不硬编码 |
| `test_local_require_chain_is_resolvable` | 从入口递归解析 `require`，验证链完整 |
| `test_npm_pack_contains_whole_require_chain` | **闭包 ⊆ npm 产物**：漏一个即红 |
| `test_files_whitelist_covers_require_chain` | 同上的快速版（不跑 npm pack） |
| `test_npm_pack_has_no_local_state_junk` | **反向差集**：防 `__pycache__`/`.mimosa` 混入 |

**变异验证**：把 `files` 回退成事故前的逐文件枚举，两条测试立刻变红并精确
点名 `['scripts/guard-mode.js']`。

**第二轮加固**（独立审查发现的两处假绿通道，已修）：

| 缺陷 | 危害 | 修法 |
|---|---|---|
| `_resolve_local` 对解析失败静默返回 `None` | `require('./guard_mode')` 这类拼写错误测试照绿——正是本次事故的同族失效 | 三分语义：裸包名→`None`；解析成功→路径；**本地解析失败→`!UNRESOLVED!`** 并入 missing |
| `fnmatch` 判 glob 会跨目录 | `scripts/sdd/x.js` 误匹 `scripts/*.js`，子目录模块漏包被过度放行 | 改按段对齐正则 `[^/]*`，与 npm 语义一致 |

变异验证（拼错 require）：注入 `require('./guard_mode_TYPO')` → 测试红并点名
`["scripts/target-menu.js 中引用 './guard_mode_TYPO' 无法解析"]`。

**Python 侧同形状守卫**（审查建议 B）：新增 `tests/test_p12_npm_py_import_chain.py`（3 条）。
JS 侧的 `require` 链守住了，但 Python 侧同样存在「模块被 import 却没进包」：

```
zcode_expert_system.py:33   from llm_client import ...
zcode_expert_system.py:1092 from embedding_client import get_embedding
scripts/workflow_check.py   from openspec_engine import ...
```

这些本地模块位于 `scripts/`（不在 sys.path 默认位置，靠运行时插入），漏包即
`ModuleNotFoundError`。用 `ast` 解析全部 .py 的顶层 import，自动推导本项目模块，
与 npm 产物双向核对。变异验证：把 `scripts/*.py` 换回漏项的单文件清单 →
测试红并点名 `['scripts/llm_client.py', 'scripts/openspec_engine.py']`。

## 🐛 其他修复

- 三个插件清单（`.claude-plugin/plugin.json`、`.claude-plugin/marketplace.json`、
  `.zcode-plugin/plugin.json`）的 `description` 仍写 `v3.2`，已同步 `v3.3`（5 处）

## ✅ 验证

| 项 | 结果 |
|---|---|
| 全量回归 | **1403 passed, 1 skipped**（`pytest tests/ -q --ignore=tests/test_installer.py`，689s） |
| `npm pack` 产物文件数 | 463 → **464**（+guard-mode.js） |
| 产物内 `scripts/` | 14 条，`sdd/` 三脚本在 |
| 垃圾文件（`__pycache__`/`.mimosa`/`.pyc`） | **0** |
| 解包产物跑 `install --dry-run` | **EXIT 0** |
| 解包产物跑 `uninstall --dry-run` | **EXIT 0** |
| 解包产物 `require('./scripts/guard-mode')` | **成功** |
| 变异测试（回退后应红） | **红，精确点名缺失文件** |

## 升级指引

```bash
npm install -g zcode-expert-system@3.3.1
zcode-expert-system install
```

## 发版步骤（发布顺序）

1. `npm publish`（3.3.1 进入 registry，通常需数分钟完成扫描/传播）
2. `npm view zcode-expert-system dist-tags --prefer-online` 确认 `latest: 3.3.1`
3. **3.3.1 确认可见后**，立即 deprecate 3.3.0：

```bash
npm deprecate zcode-expert-system@3.3.0 \
  "install/uninstall 报 Cannot find module './guard-mode'，请升级 3.3.1"
```

> deprecate 必须在 3.3.1 已可安装后再做，避免把用户指向一个还下载不到的版本。
> 执行后用 `npm view zcode-expert-system@3.3.0 deprecated` 核实返回值非空。

## 破坏性变更

无。对外接口（`install` / `uninstall` / `--dry-run`）零变更，纯打包缺陷修复，
按 SemVer 走 patch 号。

## 已知遗留（本次未处理，已记录）

以下为诊断中发现、但**不属于本次故障**的问题，单独记录待决策：

1. **`scripts/sdd/` 可执行位丢失** — npm 包内 mode=644，源码 mode=755。
   当前所有调用点都是 `bash <path>` 显式调用，未受影响；若将来有直接
   `./task-brief` 执行，在类 Unix 下会 `Permission denied`。
2. **`AGENTS.md` 源码装 ≠ npm 装** — `install.js` 的 `copyDir` 整树复制会把
   `AGENTS.md` 带进技能目录（源码路径装），npm 包不含它。这是开发者自己的
   全局规则，不收进分发是正确的，但两种安装方式行为不一致。
3. **`guard-mode.js` 与 `guard-dispatch.mjs` 口径同源仅靠注释约定** —
   两者各自实现 mode 排序逻辑，无共享代码、无交叉测试。
