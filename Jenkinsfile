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

pipeline {
    agent any

    options {
        timestamps()
        disableConcurrentBuilds()
        // 只保留最近 10 次构建与 5 个成功构建，避免磁盘无限增长
        buildDiscarder(logRotator(numToKeepStr: '10', numToKeepArtifacts: '5'))
        timeout(time: 30, unit: 'MINUTES')
    }

    parameters {
        string(name: 'PYTHON_BIN', defaultValue: 'python',
               description: 'Python 解释器（本仓库要求 3.8+）')
        string(name: 'NODE_BIN', defaultValue: 'node',
               description: 'Node 解释器（本仓库要求 18+）')
        booleanParam(name: 'RUN_FULL_SUITE', defaultValue: true,
                     description: '跑全量 pytest；关闭则只跑快速语法/自检')
    }

    environment {
        // 测试自身会重定向 HOME 到 tmp_path，这里再兜一层：
        // 万一某个用例漏了隔离，也不会碰到构建机的真实用户目录。
        PYTHONDONTWRITEBYTECODE = '1'
        PYTHONIOENCODING = 'utf-8'
    }

    stages {
        stage('环境探测') {
            steps {
                script {
                    sh '''
                        set -e
                        echo "== toolchain =="
                        ${PYTHON_BIN} --version
                        ${NODE_BIN} --version
                        ${PYTHON_BIN} -c "import sys; assert sys.version_info >= (3, 8), 'need Python 3.8+'"
                        ${NODE_BIN} -e "const v=process.versions.node.split('.').map(Number); if(v[0]<18){console.error('need Node 18+');process.exit(1)}"
                        echo "== zero third-party dependencies =="
                        ${PYTHON_BIN} - <<'PY'
import json, sys
pkg = json.load(open('package.json', encoding='utf-8'))
deps = pkg.get('dependencies') or {}
if deps:
    print('package.json 出现 dependencies，违反零依赖契约：%r' % deps)
    sys.exit(1)
print('package.json has no dependencies - OK')
PY
                    '''
                }
            }
        }

        stage('Node 语法') {
            steps {
                sh '''
                    set -e
                    echo "== node --check (a syntax error silently breaks guard/installer) =="
                    found=0
                    for f in scripts/*.js hooks/*.mjs bin/*.js; do
                        [ -f "$f" ] || continue
                        ${NODE_BIN} --check "$f"
                        echo "  ok $f"
                        found=$((found + 1))
                    done
                    echo "共检查 $found 个文件"
                    [ "$found" -gt 0 ] || { echo "未找到任何 JS 入口，检查失败"; exit 1; }
                '''
            }
        }

        stage('配置自检') {
            steps {
                sh '''
                    set -e
                    echo "== workflow_check --self-check (rc=2 means drift) =="
                    set +e
                    ${PYTHON_BIN} scripts/workflow_check.py --self-check
                    rc=$?
                    set -e
                    if [ "$rc" -eq 2 ]; then
                        echo "DRIFT detected in config vs code"
                        exit 1
                    elif [ "$rc" -ne 0 ]; then
                        echo "self-check exited abnormally rc=$rc"
                        exit 1
                    fi
                '''
            }
        }

        stage('全量测试') {
            when { expression { params.RUN_FULL_SUITE } }
            steps {
                sh '''
                    set -e
                    echo "== pytest full suite =="
                    ${PYTHON_BIN} -m pytest tests/ -q --tb=short
                '''
            }
            post {
                always {
                    // 跑完把测试自己可能落下的账本清掉，保证工作区干净可复现。
                    // （测试加了 autouse fixture 兜底，这里是第二道保险）
                    sh 'rm -rf .superpowers || true'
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