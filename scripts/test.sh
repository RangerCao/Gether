#!/usr/bin/env bash
# Gether 分层测试运行器。
#
#   bash scripts/test.sh fast          静态检查 + 单元测试 + 离线评测门禁 + 前端构建（默认门禁）
#   bash scripts/test.sh integration   数据库集成测试（需要 Postgres）
#   bash scripts/test.sh java          治理层单元测试（需要 JDK + Maven）
#   bash scripts/test.sh e2e --input BV1xx411c7mD   单视频端到端（需要完整栈）
#   bash scripts/test.sh eval          评测指标门禁（纯标准库，无需服务/LLM）
#   bash scripts/test.sh changed       按改动范围自动选择层级（pre-push 使用）
#   bash scripts/test.sh all           fast + java + integration
#   bash scripts/test.sh changed       graph/eval 改动会附带跑离线评测门禁
#
# 选项：--base <ref>  --strict（跳过视为失败）  --input <BV/链接>
# 兼容被 sh / dash 调用：重新用 bash 执行，避免 pipefail 报错。
if [ -z "${BASH_VERSION:-}" ]; then
  exec bash "$0" "$@"
fi
set -uo pipefail

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
EXECUTOR="$ROOT/services/executor"
WEB="$ROOT/services/web"
GOVERNOR="$ROOT/services/governor"
LOG_DIR="$ROOT/.run/test"
mkdir -p "$LOG_DIR"

PASS=0
FAIL=0
SKIP=0
STRICT=0
BASE=""
E2E_INPUT="${GETHER_E2E_INPUT:-}"
TIER=""

while [[ $# -gt 0 ]]; do
  case "$1" in
    --base) BASE="${2:-}"; shift 2 ;;
    --input) E2E_INPUT="${2:-}"; shift 2 ;;
    --strict) STRICT=1; shift ;;
    fast|integration|java|e2e|eval|changed|all) TIER="$1"; shift ;;
    -h|--help) sed -n '2,14p' "$0"; exit 0 ;;
    *) echo "未知参数：$1" >&2; exit 2 ;;
  esac
done
TIER="${TIER:-fast}"

say() { printf '\n[%s]\n' "$1"; }
note() { printf '  %s\n' "$*"; }
skip() {
  printf '  skip  %s\n' "$*"
  if [[ "$STRICT" == "1" ]]; then FAIL=$((FAIL + 1)); else SKIP=$((SKIP + 1)); fi
}
run_step() {
  local name="$1"
  shift
  local log="$LOG_DIR/${name//[^A-Za-z0-9_.-]/_}.log"
  printf '  → %s\n' "$name"
  if "$@" >"$log" 2>&1; then
    printf '    ok\n'
    PASS=$((PASS + 1))
    return 0
  fi
  printf '    FAIL  日志：%s\n' "${log#$ROOT/}"
  tail -n 30 "$log" | sed 's/^/      /'
  FAIL=$((FAIL + 1))
  return 1
}

resolve_python() {
  PY=""
  if [[ -x "$EXECUTOR/.venv/Scripts/python.exe" ]]; then
    PY="$EXECUTOR/.venv/Scripts/python.exe"
  elif [[ -x "$EXECUTOR/.venv/bin/python" ]]; then
    PY="$EXECUTOR/.venv/bin/python"
  fi
}

tier_lint() {
  resolve_python
  if [[ -z "$PY" ]]; then
    skip "未找到 Python 虚拟环境：bash scripts/dev.sh install"
    return
  fi
  run_step "ruff" bash -c "cd \"$EXECUTOR\" && \"$PY\" -m ruff check app tests"
}

tier_unit() {
  resolve_python
  if [[ -z "$PY" ]]; then
    skip "未找到 Python 虚拟环境：bash scripts/dev.sh install"
    return
  fi
  run_step "pytest-unit" bash -c "cd \"$EXECUTOR\" && LLM_PROVIDER=mock APP_ENV=local \"$PY\" -m pytest -q -m 'not integration'"
}

tier_eval_conflicts() {
  resolve_python
  if [[ -z "$PY" ]]; then
    skip "未找到 Python 虚拟环境：bash scripts/dev.sh install"
    return
  fi
  # 纯离线确定性评测：不依赖 DB / LLM / 运行中服务，可随 fast 门禁一起跑。
  run_step "eval-conflicts" bash -c "cd \"$ROOT\" && \"$PY\" eval/scripts/eval_conflicts.py --no-write"
}

tier_eval_citation_guard() {
  resolve_python
  if [[ -z "$PY" ]]; then
    skip "未找到 Python 虚拟环境：bash scripts/dev.sh install"
    return
  fi
  # 纯离线确定性评测：重放真实审计样本，验证非断言过滤与软硬降级行为。
  run_step "eval-citation-guard" bash -c "cd \"$ROOT\" && \"$PY\" eval/scripts/eval_citation_guard.py --no-write"
}

tier_web() {
  if ! command -v npm >/dev/null 2>&1; then
    skip "未找到 npm"
    return
  fi
  if [[ ! -d "$WEB/node_modules" ]]; then
    skip "前端依赖未安装：cd services/web && npm install"
    return
  fi
  run_step "web-build" bash -c "cd \"$WEB\" && npm run build"
  run_step "web-test" bash -c "cd \"$WEB\" && npm test"
}

env_get() {
  local key="$1" fallback="$2"
  local value
  value="$(grep -E "^${key}=" "$ROOT/.env" 2>/dev/null | tail -1 | cut -d= -f2- | tr -d '\r')"
  printf '%s' "${value:-$fallback}"
}

integration_dsn() {
  if [[ -n "${GETHER_TEST_DATABASE_URL:-}" ]]; then
    printf '%s' "$GETHER_TEST_DATABASE_URL"
    return
  fi
  local port user password db
  port="$(env_get POSTGRES_PORT 55525)"
  user="$(env_get POSTGRES_USER gether)"
  password="$(env_get POSTGRES_PASSWORD gether_local_pwd)"
  db="$(env_get POSTGRES_DB gether)"
  printf 'postgresql://%s:%s@127.0.0.1:%s/%s' "$user" "$password" "$port" "$db"
}

db_reachable() {
  local dsn="$1"
  [[ -n "$PY" ]] || return 1
  "$PY" - "$dsn" >/dev/null 2>&1 <<'PY'
import sys

import psycopg

try:
    psycopg.connect(sys.argv[1], connect_timeout=2).close()
except Exception:
    raise SystemExit(1)
PY
}

tier_integration() {
  resolve_python
  if [[ -z "$PY" ]]; then
    skip "未找到 Python 虚拟环境"
    return
  fi
  local dsn masked
  dsn="$(integration_dsn)"
  masked="$(printf '%s' "$dsn" | sed -E 's#(://[^:]+:)[^@]+@#\1***@#')"
  if ! db_reachable "$dsn"; then
    skip "数据库不可达：$masked（先执行 bash scripts/dev.sh up）"
    return
  fi
  run_step "pytest-integration" bash -c "cd \"$EXECUTOR\" && GETHER_TEST_DATABASE_URL=\"$dsn\" \"$PY\" -m pytest -q -m integration"
}

tier_java() {
  if ! command -v mvn >/dev/null 2>&1; then
    skip "未安装 Maven/JDK；CI 会执行 mvn test"
    return
  fi
  run_step "mvn-test" bash -c "cd \"$GOVERNOR\" && mvn -q -B test"
}

tier_e2e() {
  resolve_python
  if [[ -z "$PY" ]]; then
    skip "未找到 Python 虚拟环境"
    return
  fi
  if [[ -z "$E2E_INPUT" ]]; then
    skip "未指定视频：--input BV1xx411c7mD（或设置 GETHER_E2E_INPUT）"
    return
  fi
  run_step "e2e-single-video" bash -c "cd \"$ROOT\" && \"$PY\" scripts/e2e_single_video.py --input \"$E2E_INPUT\""
}

tier_eval_gate() {
  # 评测门禁只依赖标准库；用 venv 解释器保证本地/CI 行为一致。
  resolve_python
  if [[ -z "$PY" ]]; then
    skip "未找到 Python 虚拟环境：bash scripts/dev.sh install"
    return
  fi
  run_step "eval-gate" bash -c "cd \"$ROOT\" && \"$PY\" eval/scripts/eval_gate.py --no-write"
}

detect_base() {
  if [[ -n "$BASE" ]]; then
    printf '%s' "$BASE"
    return
  fi
  local upstream
  upstream="$(git -C "$ROOT" rev-parse --abbrev-ref --symbolic-full-name '@{upstream}' 2>/dev/null || true)"
  if [[ -n "$upstream" ]] && git -C "$ROOT" rev-parse --verify "$upstream" >/dev/null 2>&1; then
    git -C "$ROOT" merge-base HEAD "$upstream"
    return
  fi
  local candidate
  for candidate in origin/master origin/main; do
    if git -C "$ROOT" rev-parse --verify "$candidate" >/dev/null 2>&1; then
      git -C "$ROOT" merge-base HEAD "$candidate"
      return
    fi
  done
  git -C "$ROOT" rev-parse 'HEAD^' 2>/dev/null || git -C "$ROOT" rev-parse HEAD
}

tier_changed() {
  local base files f
  base="$(detect_base)"
  # 同时覆盖已提交与工作区改动，手动执行 `changed` 也能验证未提交内容。
  files="$(
    {
      git -C "$ROOT" diff --name-only "$base" 2>/dev/null || true
      git -C "$ROOT" ls-files --others --exclude-standard 2>/dev/null || true
    } | sort -u
  )"
  if [[ -z "$files" ]]; then
    note "相对 ${base:0:8} 没有提交改动，跳过测试"
    SKIP=$((SKIP + 1))
    return
  fi

  local is_executor=0 is_web=0 is_java=0 is_main=0 is_eval=0
  while IFS= read -r f; do
    [[ -z "$f" ]] && continue
    case "$f" in
      eval/datasets/*|eval/scripts/*|eval/results/*) is_eval=1 ;;
      services/executor/app/graph/*|services/executor/app/ingest/*|services/executor/app/index/*|services/executor/app/api/*|services/executor/app/services/*|services/executor/app/single/*|services/executor/app/main.py|services/executor/app/repository.py|services/executor/app/contracts.py|infra/migrations/*|infra/initdb/*)
        is_executor=1; is_main=1 ;;
      services/executor/*) is_executor=1 ;;
      services/governor/src/main/java/com/gether/governor/api/*|services/governor/src/main/java/com/gether/governor/service/*|services/governor/src/main/java/com/gether/governor/repository/*|services/governor/src/main/java/com/gether/governor/executor/*)
        is_java=1; is_main=1 ;;
      services/governor/*) is_java=1 ;;
      services/web/src/*|services/web/package.json|services/web/vite.config.*|services/web/tsconfig*.json)
        is_web=1 ;;
      eval/*|scripts/test.sh|scripts/dev.sh|.github/workflows/*)
        is_eval=1 ;;
      *) ;;
    esac
  done <<<"$files"

  note "改动文件："
  printf '%s\n' "$files" | sed 's/^/    /'

  if [[ "$is_executor" == "0" && "$is_web" == "0" && "$is_java" == "0" && "$is_eval" == "0" ]]; then
    note "仅文档/配置变更，无需跑测试"
    SKIP=$((SKIP + 1))
    return
  fi

  if [[ "$is_executor" == "1" || "$is_eval" == "1" ]]; then
    tier_lint
    tier_unit
    tier_eval_conflicts
    tier_eval_citation_guard
  fi
  if [[ "$is_web" == "1" ]]; then
    tier_web
  fi
  if [[ "$is_java" == "1" ]]; then
    tier_java
  fi
  if [[ "$is_eval" == "1" ]]; then
    tier_eval_gate
  fi
  if [[ "$is_main" == "1" ]]; then
    tier_integration
  fi
}

say "Gether 测试 · $TIER"
case "$TIER" in
  fast) tier_lint; tier_unit; tier_eval_conflicts; tier_eval_citation_guard; tier_eval_gate; tier_web ;;
  integration) tier_integration ;;
  java) tier_java ;;
  e2e) tier_e2e ;;
  eval) tier_eval_gate ;;
  changed) tier_changed ;;
  all) tier_lint; tier_unit; tier_eval_conflicts; tier_eval_citation_guard; tier_eval_gate; tier_web; tier_java; tier_integration ;;
esac

say "结果"
printf '  通过 %d · 失败 %d · 跳过 %d\n' "$PASS" "$FAIL" "$SKIP"
if [[ "$FAIL" -gt 0 ]]; then
  printf '\n测试未通过，先修复再推送。\n' >&2
  exit 1
fi
printf '全部通过。\n'
