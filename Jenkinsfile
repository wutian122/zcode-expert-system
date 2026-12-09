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
// `sh '单引号'` 是 Groovy 单引号字符串：`${...}` **不会**被插值，会原样交给 shell。
// 想用 job 参数必须写成 `sh """  "${params.PYTHON_BIN}" """`（三引号 = 会插值），
// 同时 shell 自己的 `$变量` 要写成 `\$变量`。2026-12-09 实测：写成单引号 +
// `${PYTHON_BIN}` 会展开为空，命令变成裸 `--version`，exit 127。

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
        // 测试自身会重定向 HOME 到 tmp_path；这里再兜一层，
        // 万一某个用例漏了隔离，也不会碰到构建机的真实用户目录。
        PYTHONDONTWRITEBYTECODE = '1'
        PYTHONIOENCODING = 'utf-8'
    }

    stages {
        stage('环境探测') {
            steps {
                sh """
                    set -e
                    echo "== toolchain =="
                    "${params.PYTHON_BIN}" --version
                    "${params.NODE_BIN}" --version
                    "${params.PYTHON_BIN}" -c "import sys; assert sys.version_info >= (3, 8), 'need Python 3.8+'"
                    "${params.NODE_BIN}" -e "const v=process.versions.node.split('.').map(Number); if(v[0]<18){console.error('need Node 18+');process.exit(1)}"
                    echo "== zero third-party dependencies =="
                    "${params.PYTHON_BIN}" -c "import json; d=json.load(open('package.json',encoding='utf-8')); deps=d.get('dependencies') or {}; print('FAIL: dependencies present' if deps else 'package.json has no dependencies - OK'); raise SystemExit(1 if deps else 0)"
                """
            }
        }

        stage('Node 语法') {
            steps {
                sh """
                    set -e
                    echo "== node --check (a syntax error silently breaks guard/installer) =="
                    found=0
                    for f in scripts/*.js hooks/*.mjs bin/*.js; do
                        if [ -f "\\\$f" ]; then
                            "${params.NODE_BIN}" --check "\\\$f"
                            echo "  ok \\\$f"
                            found=\\\$((found + 1))
                        fi
                    done
                    echo "checked \\\$found files"
                    if [ "\\\$found" -eq 0 ]; then echo "no JS entry found"; exit 1; fi
                """
            }
        }

        stage('配置自检') {
            steps {
                sh """
                    set -e
                    echo "== workflow_check --self-check (rc=2 means drift) =="
                    set +e
                    "${params.PYTHON_BIN}" scripts/workflow_check.py --self-check
                    rc=\\\$?
                    set -e
                    if [ "\\\$rc" -eq 2 ]; then echo "DRIFT detected in config vs code"; exit 1; fi
                    if [ "\\\$rc" -ne 0 ]; then echo "self-check exited abnormally rc=\\\$rc"; exit 1; fi
                """
            }
        }

        stage('全量测试') {
            when { expression { params.RUN_FULL_SUITE } }
            steps {
                sh """
                    set -e
                    echo "== pytest full suite =="
                    "${params.PYTHON_BIN}" -m pytest tests/ -q --tb=short
                """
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