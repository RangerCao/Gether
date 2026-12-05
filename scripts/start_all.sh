#!/usr/bin/env bash
# Gether 一键启动：Docker → 基础设施 → 依赖检查 → 治理层/执行层/前端。
#
#   bash scripts/start_all.sh            # 启动（默认）
#   bash scripts/start_all.sh check      # 只检查环境，不启动
#   bash scripts/start_all.sh status     # 查看容器与健康状态
#   bash scripts/start_all.sh stop       # 停止应用与基础设施
#
# Windows 可直接双击项目根目录的 start.bat。
# 兼容被 sh / dash 调用：重新用 bash 执行，避免 pipefail 报错。
if [ -z "${BASH_VERSION:-}" ]; then
  exec bash "$0" "$@"
fi
set -uo pipefail

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
RUN_DIR="$ROOT/.run"
LOG_DIR="$RUN_DIR/logs"
mkdir -p "$RUN_DIR" "$LOG_DIR"

if [[ -f "$ROOT/.env" ]]; then
  set -a
  # shellcheck disable=SC1091
  source <(sed 's/\r$//' "$ROOT/.env")
  set +a
fi

POSTGRES_PORT="${POSTGRES_PORT:-55525}"
POSTGRES_DB="${POSTGRES_DB:-gether}"
POSTGRES_USER="${POSTGRES_USER:-gether}"
GOVERNOR_PORT="${GOVERNOR_PORT:-8081}"
EXECUTOR_PORT="${EXECUTOR_PORT:-8000}"
WEB_PORT="${WEB_PORT:-5173}"

log() { printf '[Gether] %s\n' "$*"; }
step() { printf '\n[Gether] ▶ %s\n' "$*"; }
ok() { printf '  ✓ %s\n' "$*"; }
warn() { printf '  ! %s\n' "$*"; }
fail() { printf '\n[Gether] ERROR: %s\n' "$*" >&2; exit 1; }

docker_ok() { docker info >/dev/null 2>&1; }

is_wsl() {
  [[ -n "${WSL_DISTRO_NAME:-}" ]] || grep -qi microsoft /proc/version 2>/dev/null
}

launch_docker() {
  case "$(uname -s)" in
    MINGW*|MSYS*|CYGWIN*)
      local exe
      for exe in \
        "$LOCALAPPDATA/Programs/DockerDesktop/Docker Desktop.exe" \
        "/c/Program Files/Docker/Docker/Docker Desktop.exe"; do
        if [[ -f "$exe" ]]; then
          local win_path
          win_path="$(cygpath -w "$exe" 2>/dev/null || printf '%s' "$exe")"
          powershell -NoProfile -Command "Start-Process '$win_path'" >/dev/null 2>&1 || true
          return 0
        fi
      done
      ;;
    Darwin)
      open -a Docker >/dev/null 2>&1 || true
      return 0
      ;;
    Linux)
      if is_wsl; then
        # WSL 里通常连的是 Windows Docker Desktop，不要用 sudo 启动 Linux docker
        local exe
        for exe in "/mnt/c/Program Files/Docker/Docker/Docker Desktop.exe"; do
          if [[ -f "$exe" ]]; then
            ("$exe" >/dev/null 2>&1 &) || true
            return 0
          fi
        done
        return 1
      fi
      if command -v systemctl >/dev/null 2>&1; then
        sudo -n systemctl start docker >/dev/null 2>&1 || true
      elif command -v service >/dev/null 2>&1; then
        sudo -n service docker start >/dev/null 2>&1 || true
      fi
      return 0
      ;;
  esac
  return 1
}

ensure_docker() {
  if docker_ok; then
    ok "Docker 已就绪"
    return
  fi
  step "Docker 未运行，尝试拉起 Docker Desktop"
  if ! launch_docker; then
    fail "找不到 Docker Desktop。请先安装并手动启动 Docker，然后重试。"
  fi
  local i limit=90
  is_wsl && limit=45
  for i in $(seq 1 "$limit"); do
    if docker_ok; then
      ok "Docker 已就绪"
      return
    fi
    if (( i % 5 == 0 )); then printf '  等待 Docker 启动… %ss\n' "$((i * 2))"; fi
    sleep 2
  done
  if is_wsl; then
    fail "WSL 连不上 Docker。请先在 Windows 打开 Docker Desktop，并在 Settings → Resources → WSL Integration 勾选当前发行版；或直接在 Windows 双击 start.bat。"
  fi
  fail "Docker 启动超时。请手动打开 Docker Desktop，确认 WSL2 后端正常后重试。"
}

ensure_env() {
  if [[ ! -f "$ROOT/.env" ]]; then
    step "未找到 .env，从模板创建"
    bash "$ROOT/scripts/dev.sh" init || fail "创建 .env 失败"
    warn "默认可能没有 LLM Key；离线演示可把 .env 里的 LLM_PROVIDER 改为 mock"
  else
    ok ".env 已存在"
    if grep -q $'\r' "$ROOT/.env"; then
      sed -i 's/\r$//' "$ROOT/.env"
      warn "已修正 .env 的 Windows 换行（CRLF → LF）"
    fi
  fi
  set -a
  # shellcheck disable=SC1091
  source <(sed 's/\r$//' "$ROOT/.env")
  set +a
}

sync_web_env() {
  local env_file="$ROOT/services/web/.env.local"
  local expected="VITE_API_BASE_URL=http://localhost:${GOVERNOR_PORT}"
  if [[ -f "$env_file" ]] && grep -q '^VITE_API_BASE_URL=' "$env_file"; then
    if ! grep -qx "$expected" "$env_file"; then
      sed -i "s|^VITE_API_BASE_URL=.*|$expected|" "$env_file"
      ok "前端 API 指向 localhost:${GOVERNOR_PORT}"
    fi
  else
    printf '%s\n' "$expected" >> "$env_file"
    ok "前端 API 指向 localhost:${GOVERNOR_PORT}"
  fi
}

ensure_infra() {
  step "启动 Postgres / MinIO"
  # Gether 运行时不依赖 Redis；MinIO 只用于 OCR 截图上传，失败不阻塞主链路。
  local -a compose
  if docker compose version >/dev/null 2>&1; then
    compose=(docker compose --env-file "$ROOT/.env" -f "$ROOT/infra/docker-compose.yml")
  else
    compose=(docker-compose --env-file "$ROOT/.env" -f "$ROOT/infra/docker-compose.yml")
  fi
  "${compose[@]}" up -d postgres >/dev/null \
    || fail "Postgres 启动失败，请查看 docker ps / .run/logs"
  # 官方镜像源不可用时自动回退到本地 bitnami 镜像，详见 scripts/minio.sh。
  bash "$ROOT/scripts/minio.sh" up || true
  local i
  for i in $(seq 1 60); do
    if docker exec gether-postgres pg_isready -U "$POSTGRES_USER" -d "$POSTGRES_DB" >/dev/null 2>&1; then
      ok "PostgreSQL 已就绪（localhost:${POSTGRES_PORT}）"
      break
    fi
    sleep 1
    if [[ "$i" == "60" ]]; then
      fail "PostgreSQL 启动超时，查看：docker logs gether-postgres"
    fi
  done
  apply_migrations_if_needed
}

apply_migrations_if_needed() {
  local count
  count="$(docker exec gether-postgres psql -U "$POSTGRES_USER" -d "$POSTGRES_DB" -tAc \
    "SELECT count(*) FROM information_schema.tables WHERE table_name IN ('chunks','discovery_sessions','task_callbacks','audit_events')" 2>/dev/null | tr -d '[:space:]')"
  if [[ "$count" == "4" ]]; then
    ok "数据库 schema 完整"
    return
  fi
  warn "检测到旧数据库 schema，按顺序补迁移"
  local file
  for file in "$ROOT"/infra/migrations/*.sql; do
    [[ -f "$file" ]] || continue
    if docker exec -i gether-postgres psql -U "$POSTGRES_USER" -d "$POSTGRES_DB" \
      -v ON_ERROR_STOP=1 < "$file" >/dev/null 2>&1; then
      ok "$(basename "$file")"
    else
      warn "$(basename "$file") 跳过（可能已存在）"
    fi
  done
  count="$(docker exec gether-postgres psql -U "$POSTGRES_USER" -d "$POSTGRES_DB" -tAc \
    "SELECT count(*) FROM information_schema.tables WHERE table_name IN ('chunks','discovery_sessions','task_callbacks','audit_events')" 2>/dev/null | tr -d '[:space:]')"
  [[ "$count" == "4" ]] || fail "数据库 schema 仍不完整，请检查 .run/logs 或手动执行 infra/migrations。"
}

ensure_deps() {
  step "检查本地依赖"
  local py="$ROOT/services/executor/.venv/Scripts/python.exe"
  [[ -x "$py" ]] || py="$ROOT/services/executor/.venv/bin/python"
  if [[ -x "$py" ]]; then
    ok "Python 虚拟环境"
  else
    warn "缺少 Python 虚拟环境，开始安装（首次较慢）"
    bash "$ROOT/scripts/dev.sh" install || fail "Python 依赖安装失败"
    py="$ROOT/services/executor/.venv/Scripts/python.exe"
    [[ -x "$py" ]] || py="$ROOT/services/executor/.venv/bin/python"
    [[ -x "$py" ]] || fail "Python 依赖安装失败"
  fi

  if [[ -d "$ROOT/services/web/node_modules" ]]; then
    ok "前端依赖"
  else
    warn "缺少 node_modules，开始安装"
    bash "$ROOT/scripts/dev.sh" web-install || fail "前端依赖安装失败"
  fi

  local jar="$ROOT/services/governor/target/gether-governor-0.1.0.jar"
  if [[ -f "$jar" ]]; then
    ok "治理层 jar"
  elif command -v mvn >/dev/null 2>&1; then
    warn "缺少治理层 jar，使用 Maven 构建"
    (cd "$ROOT/services/governor" && mvn -q -B -DskipTests package) || fail "Maven 构建失败"
    [[ -f "$jar" ]] || fail "构建完成但未找到 $jar"
  else
    fail "缺少 $jar，且本机没有 Maven。请安装 JDK21+Maven，或先构建镜像。"
  fi
}

start_apps() {
  step "启动治理层 / 执行层 / 前端"
  bash "$ROOT/scripts/start_demo.sh" start || fail "应用启动失败，请查看 .run/logs 与 docker logs gether-gov-test"
}

print_summary() {
  cat <<EOF

────────────────────────────────────────
 Gether 已启动
   前端      http://localhost:${WEB_PORT}
   治理层    http://localhost:${GOVERNOR_PORT}/api/health
   执行层    http://localhost:${EXECUTOR_PORT}/health
   接口文档  http://localhost:${EXECUTOR_PORT}/docs

 日志
   ${LOG_DIR}/executor.log
   ${LOG_DIR}/web.log
   docker logs gether-gov-test

 停止
   bash scripts/start_all.sh stop
────────────────────────────────────────
EOF
}

cmd="${1:-start}"
case "$cmd" in
  start)
    ensure_env
    ensure_docker
    ensure_infra
    ensure_deps
    sync_web_env
    start_apps
    print_summary
    ;;
  check)
    step "环境检查"
    if docker_ok; then ok "Docker"; else warn "Docker 未运行"; fi
    [[ -f "$ROOT/.env" ]] && ok ".env" || warn ".env 缺失"
    if [[ -x "$ROOT/services/executor/.venv/Scripts/python.exe" || -x "$ROOT/services/executor/.venv/bin/python" ]]; then
      ok "Python venv"
    else
      warn "Python venv 缺失"
    fi
    [[ -d "$ROOT/services/web/node_modules" ]] && ok "node_modules" || warn "node_modules 缺失"
    [[ -f "$ROOT/services/governor/target/gether-governor-0.1.0.jar" ]] && ok "governor jar" || warn "governor jar 缺失"
    ;;
  status)
    if docker_ok; then
      docker ps --filter name=gether --format "table {{.Names}}\t{{.Status}}\t{{.Ports}}"
    else
      warn "Docker 未运行"
    fi
    printf '\n治理层：'; curl -s -o /dev/null -w '%{http_code}\n' "http://localhost:${GOVERNOR_PORT}/api/health" || true
    printf '执行层：'; curl -s -o /dev/null -w '%{http_code}\n' "http://localhost:${EXECUTOR_PORT}/health" || true
    printf '前端：'; curl -s -o /dev/null -w '%{http_code}\n' "http://localhost:${WEB_PORT}" || true
    ;;
  stop)
    step "停止应用与基础设施"
    bash "$ROOT/scripts/start_demo.sh" stop || true
    bash "$ROOT/scripts/dev.sh" down || true
    bash "$ROOT/scripts/minio.sh" down || true
    ok "已停止"
    ;;
  -h|--help|help)
    sed -n '2,10p' "$0"
    ;;
  *)
    fail "未知命令：$cmd（可用：start / check / status / stop）"
    ;;
esac
