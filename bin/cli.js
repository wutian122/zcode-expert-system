#!/usr/bin/env node
/**
 * ZCode Expert System - CLI 入口
 *
 * 对外只保留两个命令：
 *   zcode-expert-system install
 *   zcode-expert-system uninstall
 *
 * 仅适配 ZCode 宿主。
 *
 * 首行 shebang **不可删**：npm 在 Windows 上生成 .cmd shim 时靠它判断
 * 「这是 node 脚本」→ 才会写 `node "cli.js" %*`。缺 shebang 时 shim 直接
 * 执行 cli.js，Windows 用 WSH 跑 ES5 → 本文件的模板字符串触发
 * 「800A03EA 语法错误」（v3.4.1 实测事故）。
 */

const HELP = `
ZCode 专家体系 - CLI 工具

用法:
  zcode-expert-system install      交互式选择 ZCode 安装
  zcode-expert-system uninstall    交互式选择 ZCode 卸载

选项:
  --dry-run                        预演，不改动磁盘
`;

function runInstaller(uninstall) {
  // install 与 uninstall 共用 scripts/install.js；只改 argv，不复制实现。
  if (uninstall) {
    process.argv = [
      process.argv[0], 'install.js', '--uninstall', ...process.argv.slice(3),
    ];
  }
  require('../scripts/install.js');
}

const command = process.argv[2];

switch (command) {
  case 'install':
    console.log('安装 ZCode 专家体系...');
    runInstaller(false);
    break;

  case 'uninstall':
    console.log('卸载 ZCode 专家体系...');
    runInstaller(true);
    break;

  case '--help':
  case '-h':
    console.log(HELP);
    break;

  default:
    console.log(`未知命令：${command === undefined ? '(未提供)' : command}`);
    console.log(HELP);
    process.exitCode = 1;
}
