# v3.4.1 — 审计缺陷修复与安全加固

**发布日期**：2026-12-07
**上一版本**：v3.4.0
**变更类型**：PATCH（缺陷修复 + 安全加固 + 清理，无破坏性变更）

---

## 主要变更

### 一、审计缺陷修复（34 条）

2026-12 全量代码审计（24 条原始结论 → 对抗性复核 → 18 条成立），最终修复：

**P0（4 条）**
- 安装器只复制 `hooks.json`，`.mjs` 守卫脚本不落地
- 安装时删除 `~/.zcode/agents/` 下所有「未知归属」`.md`
- `openspec_engine.change_dir` 无变更名校验（路径穿越）
- 官方模板示例值被 S3/S6 当真实证据（门禁假绿）

**P1（14 条）**
- S0.DOMAIN 空值模板即通过 / S4 身份行只校验前缀
- 现象词全局判定连带清掉同句真故障
- STRONG_BUG 混入非完成态词
- 插件前缀只在类型检查归一
- checkbox 口径不一致（Markdown 链接被当未完成任务）
- 注册表损坏被当「无需保留」
- 宿主配置非原子写入
- 账本目录名未消毒（提示注入）
- 备份/回滚不对称
- 安装只清当前版本目录（旧版残留致 MOUNTED 失真）
- S5/S6 产物只要求「至少一份」（改为按已完成任务数核对）
- 多 capability 变更只同步第一个
- 守卫降级门禁依赖可写账本（增加终态判定）

**P2（16 条）**
- `MODE_RANK` 原型链穿透 / `decide` 字段口径不一致
- `anchorCanonical` 裸拼无白名单
- `ledgerHead` 读整文件（改前 4096 字节 + StringDecoder）
- `installed-domains.js` 不可 require 时白名单不收窄
- vendored 技能死代码 / `--purge + --domains` 删整份注册表
- `enabledPlugins` 双键并存覆盖用户新键
- `self_check` 对畸形 `internal` 抛 IndexError
- S8 PARKED 正则扫全文（改为逐行 + 表格单元格判定）
- `purpose_mode` 兜底值（确认为设计内）
- `archive-change --dry-run` 在判断前创建目录
- `HARD_WRITE` 裸子串 / 64-hex 密钥语义 / unknown 兜底
- 手工副本无 self_check 覆盖

### 二、复核阶段发现的回归修复（4 项）

对已修复项做「基线 vs 当前」行为探针后发现的真回归：
- 注册表解析失败时以空表覆盖宿主注册（**数据丢失级**）
- S8 PARKED 判定漏判 Tasks 表（**门禁放行级**）
- `排查/定位/根因` 移出强故障词表导致 6 类排查任务降级为 light
- `cleanOldVersionDirs` 在部署前删光旧版本（失败无回退）

### 三、安全加固（3 项，应用安全工程师独立审计建议）

- **`normalizeVersion`**：版本号必须 `x.y.z`，非法则 fail-closed 中止 —— 防 `3.4.0/../..` 导致 recursive 删除越界
- **`isSafeAgentFileName`**：安装清单的 agent 文件名必须是无路径成分的 basename
- **`isWithinDir`**：确认目标路径在预期目录内（防 `..` 逃逸）

三项均有对应测试覆盖（新增 5 条）。

### 四、清理（10 个废弃文件）

随「仅适配 ZCode」迁移完成，删除：
- `hooks/claude-hooks.json`、`hooks/qoder-hooks.json`
- `scripts/install-claude-code.js`、`install-qoder.js`、`cc-uninstall.js`、`qoder-agent-records.js`、`target-menu.js`
- `tests/test_qoder_install.py`、`test_review_round17_qoder_agent_records.py`
- `.claude-plugin/plugin.json`（保留 `marketplace.json`，图标注入需要）

### 五、新增归档与工具

- `docs/audit-2026-12/`：6 份审计记录 + README 索引（含决策依据、未修项理由、过程事故记录）
- `scripts/scale_probe/`：`classify_scale` 行为回归探针（对比两个代码根的判定差异，回答「这次改动有没有改变行为」——这是 pytest 全绿无法回答的问题）

---

## 验证结果

| 项 | 结果 |
|---|---|
| 全量测试 | `10 failed, 1647 passed, 3 skipped` |
| 失败项 | 全部为 v3.4.0 既存（路由准确率 + 本机仅装 13 域），已在 HEAD 快照逐条对照确认 |
| 新增失败 | **0** |
| 行为探针 | 回归清零（6 类排查任务恢复 bug，P1-6 目标句保持非 bug） |
| 版本一致性 | `test_version_sync.py` 全绿（13 处版本号 3.4.1） |

---

## 已知未修项

| 项 | 原因 |
|---|---|
| P1-4 否定句被判 light | 四轮尝试（v1→v4）均未收敛——中文否定/构词/祈使是开放集合，正则方案不可收敛；且风险方向不对称（原问题代价只是多走一趟门禁，修坏会让真实只读判成写）。已回退，保留为已知缺口 |
| P1-17 安装失败自动回滚 | 回滚本身可能失败、掩盖现场；维持「失败保留 `.bak` + 手工恢复」 |

---

## 升级方式

```bash
npm install -g zcode-expert-system@3.4.1
# 或本地
node bin/cli.js install
```

已装用户直接重装即可，配置与密钥保持不变。
