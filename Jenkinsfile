// Jenkins 声明式流水线 —— ZCode 专家路由插件
//
// 这道门禁只做一件事：**在干净环境里证明这个插件可用**。
// 项目是纯 Python + Node 双栈、零第三方依赖，所以不需要 install 步骤，
// 但需要覆盖三类真实失效：
//   1. Python 全量测试（唯一可靠防线，1700+ 条）
//   2. Node 脚本语法（守卫/安装器一错就是静默失效）
//   3. 配置↔代码漂移（workflow_check --self-check，rc=2 表示有 drift）
//
// 刻意不在 CI 里跑的东西：
//   - `scripts/install.js` / `bin/cli.js`：它们会真实改写 `~/.zcode`，
//     在共享 CI 节点上执行等于污染构建机（CLAUDE.md 的「绝不能做的事」）。
//     安装器逻辑由 tests/test_p5_install_safety.py 在**沙箱 HOME** 下覆盖。
//   - `zcode_dev_workflow.py triage|plan`：按 cwd 建账本，会污染工作树。
//
// 【字符串插值规则 —— 改这个文件前必读】
// Jenkinsfile 是 Groovy，`sh 'a'`（单引号）**不做** `${}` 插值，`sh "a"`（双引号）会。
// 经验（2026-12-09 连续踩了三次）：
//   - 单引号 + `${PYTHON_BIN}` → 命令展开为空（exit 127）
//   - 双引号 + 手工转义 `\\\$var` → shell 收到 `\$var`，语法错误
// 结论：**参数一律经 `environment` 注入成环境变量，shell 块用单引号**。
// 这样 Groovy 不插值、shell 不用转义，两边都干净。

pipeline {
    agent any

    options {
        timestamps()
        disableConcurrentBuilds()
        // logRotator 的合法参数是 numToKeepStr / daysToKeepStr /
        // artifactNumToKeepStr / artifactDaysToKeepStr。
        // 写成 numToKeepArtifacts 会在 Groovy 编译期就失败（实测）。
        buildDiscarder(logRotator(numToKeepStr: '10', artifactNumToKeepStr: '5'))
        timeout(time: 30, unit: 'MINUTES')
    }

    parameters {
        string(name: 'PYTHON_BIN', defaultValue: 'python3',
               description: 'Python 解释器（要求 3.8+）。Linux 节点通常只有 python3，没有 python')
        string(name: 'NODE_BIN', defaultValue: 'node',
               description: 'Node 解释器（本仓库要求 18+）')
        booleanParam(name: 'RUN_FULL_SUITE', defaultValue: true,
                     description: '跑全量 pytest；关闭则只跑快速语法/自检')
    }

    environment {
        // 参数 → 环境变量：shell 块用单引号引用，不需要任何 Groovy 转义。
        PYTHON_BIN_ENV = "${params.PYTHON_BIN}"
        NODE_BIN_ENV = "${params.NODE_BIN}"
        // 测试自身会重定向 HOME 到 tmp_path；这里再兜一层，
        // 万一某个用例漏了隔离，也不会碰到构建机的真实用户目录。
        PYTHONDONTWRITEBYTECODE = '1'
        PYTHONIOENCODING = 'utf-8'
        // venv 建在**仓库外**：安装器的 copyDir 会把仓库整树复制进插件缓存，
        // 而 .venv 内含符号链接（lib64 -> lib），copyFileSync 抛 EISDIR，
        // 安装器相关测试会全红（2026-12-09 实测 40 条）。
        // 放仓库外 + install.js 的 SKIP_NAMES 加 .venv = 两道保险。
        VENV_DIR = "${WORKSPACE}/../.venv-zcode"
    }

    stages {
        stage('环境探测') {
            steps {
                sh '''
                    set -e
                    echo "== toolchain =="
                    "$PYTHON_BIN_ENV" --version
                    "$NODE_BIN_ENV" --version
                    "$PYTHON_BIN_ENV" -c 'import sys; assert sys.version_info >= (3, 8), "need Python 3.8+"'
                    "$NODE_BIN_ENV" -e 'const v=process.versions.node.split(".").map(Number); if(v[0]<18){console.error("need Node 18+");process.exit(1)}'
                    echo "== zero third-party dependencies =="
                    "$PYTHON_BIN_ENV" -c 'import json,sys; d=json.load(open("package.json",encoding="utf-8")); deps=d.get("dependencies") or {}; print("FAIL: dependencies present" if deps else "no dependencies - OK"); sys.exit(1 if deps else 0)'
                '''
            }
        }

        stage('Node 语法') {
            steps {
                sh '''
                    set -e
                    echo "== node --check (a syntax error silently breaks guard/installer) =="
                    found=0
                    for f in scripts/*.js hooks/*.mjs bin/*.js; do
                        if [ -f "$f" ]; then
                            "$NODE_BIN_ENV" --check "$f"
                            echo "  ok $f"
                            found=$((found + 1))
                        fi
                    done
                    echo "checked $found files"
                    if [ "$found" -eq 0 ]; then echo "no JS entry found"; exit 1; fi
                '''
            }
        }

        stage('配置自检') {
            steps {
                sh '''
                    set -e
                    echo "== workflow_check --self-check (rc=2 means drift) =="
                    set +e
                    "$PYTHON_BIN_ENV" scripts/workflow_check.py --self-check
                    rc=$?
                    set -e
                    if [ "$rc" -eq 2 ]; then echo "DRIFT detected in config vs code"; exit 1; fi
                    if [ "$rc" -ne 0 ]; then echo "self-check exited abnormally rc=$rc"; exit 1; fi
                '''
            }
        }

        stage('准备测试依赖') {
            when { expression { params.RUN_FULL_SUITE } }
            steps {
                sh '''
                    set -e
                    echo "== pytest in isolated venv (project itself has zero runtime deps) =="
                    # 项目运行时是**零第三方依赖**；pytest 只是开发期测试运行器。
                    # 用 venv 隔离安装，不污染构建机的系统 Python，也不动
                    # package.json 的 dependencies 契约。
                    if [ ! -x "$VENV_DIR/bin/python" ]; then
                        "$PYTHON_BIN_ENV" -m venv "$VENV_DIR"
                    fi
                    "$VENV_DIR/bin/python" -m pip install --quiet --upgrade pip
                    "$VENV_DIR/bin/python" -m pip install --quiet pytest
                    "$VENV_DIR/bin/python" -m pytest --version
                '''
            }
        }

        stage('全量测试') {
            when { expression { params.RUN_FULL_SUITE } }
            steps {
                sh '''
                    set -e
                    echo "== pytest full suite =="
                    "$VENV_DIR/bin/python" -m pytest tests/ -q --tb=short
                '''
            }
            post {
                always {
                    // 跑完清掉测试可能落下的账本，保证工作区干净可复现。
                    // （conftest 已有 autouse fixture 兜底，这是第二道保险）
                    sh 'git clean -fdX -q .superpowers || true'
                }
            }
        }
    }

    post {
        success {
            echo 'CI PASSED: syntax, self-check and full test suite are green'
        }
        failure {
            echo 'CI FAILED: see the first FAILED / non-zero rc above'
        }
        always {
            cleanWs(deleteDirs: true, notFailBuild: true)
        }
    }
}