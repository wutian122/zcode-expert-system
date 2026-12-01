# v3.3.0 发布说明（2026-12-01）

> 本版本是 **v3.2.7 → v3.2.8 → 本次修复轮** 的累积发布。npm 上一版为 `3.2.6`，中间版本未单独发布。

## 一、守卫与部署

- **宿主判定修复（P0）**：`HOST_ENV_SIGNALS` 顺序改为 `zcode > qoder > claude-code`，zcode 侧补
  `ZCODE_SESSION_ID` / `ZCODE_RUNTIME_ENV` / `ZCODE_APP_VERSION`。
  修前 ZCode 会话（注入 `CLAUDE_PROJECT_DIR` 但无 `ZCODE_PLUGIN_ROOT`）被系统性误判为
  `claude-code`：审计写入 `~/.claude`、默认 `doctor` 报 `MOUNTED=false`。
  修后实测 `HOST=zcode`、`MOUNTED=true`、审计落 `~/.zcode`。
- **锚点签名 v3 + 降级授权（P1-2 / BP-18）**：`degrade_scope=general-purpose` 进入 HMAC canonical 尾部。
  `general-purpose` 降级只认「v3 + 该字段 + light/readonly + plan_id 双链 + project_hash」；
  旧 v2 锚点仍可验签（专家派发不受影响），但不再为降级背书，拒绝码 `degrade_scope_missing`。
  **升级后需重跑 `plan` 生成 v3 锚点。**
- **`doctor --strict`**：新增可选参数，输出 `STRICT=pass/fail` 并在失败时 `rc=2`；默认行为完全不变。

## 二、路由与规模

- **元语境短语两档化**：强元语境词（两轴路由 / 专家体系 / 路由准确率 / 路由误判 / 词元路由）
  命中即降置信；弱词（路由机制 / 路由算法 / 路由策略 / 路由分类）需与插件语境词共现才降。
  修前会把「BGP 路由策略调整」「分析 OSPF 的路由机制」等真实网络任务从 0.75~1.0 压到 0.45。
- **`weak_single` 27 域白名单（124 强词）**：判据从「只命中单个 2 字词即阻断」改为
  「强词白名单 × 域内语境共现」。修前「静态路由」「等保」「发票」「微调」「固件」等真实任务全部
  被硬阻断。豁免**只解除硬阻断**：置信度仍封顶 0.5、仍强制语义精判（B2 初衷保留）；
  语境匹配走 `_keyword_hits`（ASCII 整词边界），避免 `src`/`k8s`/`sql` 误命中英文单词内部。
- **文本可见性**：`triage` 文本输出在候选判平或存在路由告警时打印候选与告警（修前 conf=1.0 +
  并列候选只显示 top1）；`reasons` 补「观测到写信号（…），意图未确认」，使判定可回溯。
- **低置信只读指引修正**：原文案「改判后重跑 plan」经实测无效（`plan` 无专家覆盖入参）；
  改为「按白名单直派（`build_dispatch_for_expert` 取 `subagent_type`，无锚点）」并明示该限制。

## 三、Qoder 智能体记录层

- **卸载语义改为直接删除**：Qoder 的智能体列表读 `%APPDATA%/<app>/main.sqlite` 的 `agent_profiles`，
  只删 `~/.qoder*/agents/*.md` 会留下「定义文件已在外部删除」的幽灵条目。
  现在卸载 `[0/4]` 先删记录（`DELETE FROM agent_profiles`，失败即中止），安装侧同步恢复/清理。
- 修复 Python 回退路径漏传 `remove` 导致的 `python_failed`。
- 存量幽灵记录可用同模块一次性清理（本次已清理本机 363 条）。

## 四、CLI 公开面收敛

- 只保留 `install` / `uninstall` 两个命令（本地 `node bin/cli.js` 与 npm `zcode-expert-system`）；
  平台选择在交互菜单内完成。
- `--targets` 等脚本化参数仅保留在内部脚本用于脚本间委托，不再对外文档化。

## 五、其他

- `openspec_engine.py` 归档备份清理失败不再误报归档失败（输出 `warnings`，`rc=0`）。
- 测试包 `docs/fulltest-prompt-pack-v3.2.8.md` 修正 6 处文档漂移，并新增 `add-on` 行为锁定测试。

## 六、验证

| 批次 | 结果 |
|---|---|
| 全量测试（54 文件） | 1417 passed, 1 skipped |
| 版本一致性（6 处清单 + GUARD_VERSION + SKILL） | 全部 3.3.0 |
| 实机 doctor | `HOST=zcode` / `MOUNTED=true` / 审计落 `~/.zcode` |

## 七、升级指引

```bash
# 1. 重跑安装器（覆盖运行副本）
node bin/cli.js install

# 2. 重启 ZCode 会话（钩子仅在会话启动时加载）

# 3. 如使用 general-purpose 降级：重跑 plan 生成 v3 锚点
python zcode_dev_workflow.py plan "<任务>" --root <项目根>
```

## 八、破坏性说明

- **旧 v2 锚点不再支持 `general-purpose` 降级**（专家派发不受影响）。重跑 `plan` 即恢复。
- Qoder 卸载从现在起会**删除**记录而非归档；如需保留可先自行导出 `main.sqlite`。