#!/usr/bin/env bash
# Gether MinIO 启动与镜像回退（供 start_all.sh / dev.sh 复用）。
#
#   bash scripts/minio.sh up       启动 MinIO，成功返回 0，失败返回 1（不阻塞主链路）
#   bash scripts/minio.sh status   查看 MinIO 与容器状态
#   bash scripts/minio.sh down     停止并移除容器（保留数据卷）
#
# 背景：国内网络常无法拉取 minio/minio 官方镜像（registry denied / 403 / 401）。
# 本机若已有 bitnamilegacy/minio 镜像，则回退到 docker run 以同等参数启动，
# 保证 OCR 关键帧 / 缩略图上传可用。后端选择缓存在 .run/minio-backend，
# 避免每次启动都重复尝试拉不到的镜像源。
if [ -z "${BASH_VERSION:-}" ]; then
  exec bash "$0" "$@"
fi
set -uo pipefail

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
ENV_FILE="$ROOT/.env"
CACHE_FILE="$ROOT/.run/minio-backend"
CONTAINER="gether-minio"
VOLUME="gether-miniodata"
API_PORT=9000
CONSOLE_PORT=9001
OFFICIAL_IMAGE="${MINIO_IMAGE:-minio/minio:RELEASE.2024-12-18T13-15-44Z}"
BITNAMI_IMAGE="${MINIO_BITNAMI_IMAGE:-bitnamilegacy/minio:latest}"

log() { printf '[MinIO] %s\n' "$*"; }
ok() { printf '  ✓ %s\n' "$*"; }
warn() { printf '  ! %s\n' "$*"; }

if [[ -f "$ENV_FILE" ]]; then
  set -a
  # shellcheck disable=SC1091
  source <(sed 's/\r$//' "$ENV_FILE")
  set +a
fi
ACCESS_KEY="${MINIO_ACCESS_KEY:-gether}"
SECRET_KEY="${MINIO_SECRET_KEY:-gether_local_pwd}"
BUCKET="${MINIO_BUCKET:-gether-media}"

compose_cmd() {
  if docker compose version >/dev/null 2>&1; then
    COMPOSE=(docker compose --env-file "$ENV_FILE" -f "$ROOT/infra/docker-compose.yml")
  elif command -v docker-compose >/dev/null 2>&1; then
    COMPOSE=(docker-compose --env-file "$ENV_FILE" -f "$ROOT/infra/docker-compose.yml")
  else
    return 1
  fi
  return 0
}

pull_image() {
  local image="$1"
  docker image inspect "$image" >/dev/null 2>&1 && return 0
  if command -v timeout >/dev/null 2>&1; then
    timeout 20 docker pull "$image" >/dev/null 2>&1 || return 1
  else
    docker pull "$image" >/dev/null 2>&1 || return 1
  fi
  docker image inspect "$image" >/dev/null 2>&1
}

minio_healthy() {
  curl -fsS --noproxy '*' --max-time 2 \
    "http://127.0.0.1:${API_PORT}/minio/health/live" >/dev/null 2>&1
}

wait_health() {
  local i
  for i in $(seq 1 30); do
    if minio_healthy; then return 0; fi
    sleep 1
  done
  return 1
}

# 真实 S3 冒烟：建桶 / 上传 / 读回 / 清理，验证 OCR 上传链路确实可用。
smoke_s3() {
  local py=""
  local candidate
  for candidate in \
    "$ROOT/services/executor/.venv/Scripts/python.exe" \
    "$ROOT/services/executor/.venv/bin/python"; do
    if [[ -x "$candidate" ]]; then py="$candidate"; break; fi
  done
  if [[ -z "$py" ]]; then
    warn "未找到执行层 venv，跳过 S3 读写冒烟"
    return 0
  fi
  if ! "$py" - "$ACCESS_KEY" "$SECRET_KEY" "$BUCKET" <<'PY'
import sys

try:
    import io

    from minio import Minio

    access_key, secret_key, bucket = sys.argv[1], sys.argv[2], sys.argv[3]
    client = Minio("127.0.0.1:9000", access_key=access_key, secret_key=secret_key, secure=False)
    if not client.bucket_exists(bucket):
        client.make_bucket(bucket)
    key = "probe/minio-healthcheck.txt"
    payload = b"gether-minio-ok"
    client.put_object(bucket, key, io.BytesIO(payload), len(payload))
    response = client.get_object(bucket, key)
    try:
        received = response.read()
    finally:
        response.close()
        response.release_conn()
    client.remove_object(bucket, key)
    assert received == payload, "S3 读写内容不一致"
    print("  ✓ S3 冒烟通过：建桶 / 上传 / 读回 / 清理")
except Exception as exc:
    print(f"  ! S3 冒烟失败：{type(exc).__name__}: {exc}")
    sys.exit(1)
PY
  then
    warn "S3 冒烟未通过（不影响主链路），请检查 .env 中 MINIO_ACCESS_KEY / MINIO_SECRET_KEY"
  fi
}

record_backend() {
  mkdir -p "$ROOT/.run" 2>/dev/null || true
  printf '%s\n' "$1" > "$CACHE_FILE" 2>/dev/null || true
}

# 标准路径：compose 中的官方 MinIO 镜像（固定版本，避免 latest 漂移）。
start_official() {
  compose_cmd || return 1
  pull_image "$OFFICIAL_IMAGE" || return 1
  MINIO_IMAGE="$OFFICIAL_IMAGE" "${COMPOSE[@]}" up -d minio >/dev/null 2>&1 || return 1
  wait_health
}

# 离线回退：本地（或可拉取的）bitnami MinIO 镜像，用 docker run 显式指定参数，
# 避开 compose v1/v2 对 command/volumes 合并语义的差异。
start_bitnami() {
  pull_image "$BITNAMI_IMAGE" || return 1
  if docker container inspect "$CONTAINER" >/dev/null 2>&1; then
    docker rm -f "$CONTAINER" >/dev/null 2>&1 || return 1
  fi
  docker volume create "$VOLUME" >/dev/null 2>&1 || return 1
  docker run -d --name "$CONTAINER" \
    -p "${API_PORT}:9000" -p "${CONSOLE_PORT}:9001" \
    -e "MINIO_ROOT_USER=${ACCESS_KEY}" \
    -e "MINIO_ROOT_PASSWORD=${SECRET_KEY}" \
    -e "MINIO_DEFAULT_BUCKETS=${BUCKET}" \
    -v "${VOLUME}:/bitnami/minio/data" \
    --health-cmd "curl -fsS --noproxy '*' http://localhost:9000/minio/health/live >/dev/null 2>&1 || exit 1" \
    --health-interval 5s --health-timeout 3s --health-retries 20 \
    --restart unless-stopped \
    "$BITNAMI_IMAGE" >/dev/null 2>&1 || return 1
  wait_health
}

finish() {
  local backend="$1" label="$2"
  record_backend "$backend"
  ok "MinIO 已就绪（localhost:${API_PORT}，${label}）"
  smoke_s3
  return 0
}

cmd_up() {
  if minio_healthy; then
    ok "MinIO 已就绪（localhost:${API_PORT}）"
    return 0
  fi

  # daemon 断连时所有 docker 命令都会失败，单独提示，避免误报成「镜像不存在」。
  if ! docker info >/dev/null 2>&1; then
    warn "Docker 引擎未就绪，无法启动 MinIO（请先启动 Docker Desktop 后重试）"
    return 1
  fi

  log "启动 MinIO…"
  local backend=""
  if [[ -f "$CACHE_FILE" ]]; then backend="$(cat "$CACHE_FILE" 2>/dev/null || true)"; fi

  # 1) 优先复用上次成功的后端，避免每次启动都重试不可达的镜像源。
  if [[ "$backend" == "bitnami" ]] && start_bitnami; then
    finish bitnami "本地 bitnami 镜像回退"
    return 0
  fi
  if [[ "$backend" == "official" ]] && start_official; then
    finish official "官方镜像"
    return 0
  fi

  # 2) 本地已有镜像直接启动，跳过被拒的 registry（离线冷启动的主要耗时来源）。
  if [[ "$backend" != "official" ]] \
      && docker image inspect "$BITNAMI_IMAGE" >/dev/null 2>&1 \
      && start_bitnami; then
    finish bitnami "本地 bitnami 镜像回退"
    return 0
  fi
  if docker image inspect "$OFFICIAL_IMAGE" >/dev/null 2>&1 && start_official; then
    finish official "官方镜像"
    return 0
  fi

  # 3) 网络兜底：依次尝试拉取官方与 bitnami 镜像。
  if start_official; then
    finish official "官方镜像"
    return 0
  fi
  if start_bitnami; then
    finish bitnami "本地 bitnami 镜像回退"
    return 0
  fi

  warn "MinIO 未能启动：官方镜像拉取被拒，且本地没有 ${BITNAMI_IMAGE} 镜像。"
  warn "OCR 关键帧上传不可用，其余功能正常。可手动执行：docker pull ${BITNAMI_IMAGE}"
  return 1
}

cmd_status() {
  if ! docker info >/dev/null 2>&1; then
    warn "Docker 引擎未就绪，无法查询 MinIO 容器"
    return 0
  fi
  if minio_healthy; then
    ok "MinIO 健康（http://localhost:${API_PORT}）"
  else
    warn "MinIO 未就绪（http://localhost:${API_PORT}）"
  fi
  if [[ -f "$CACHE_FILE" ]]; then log "缓存后端：$(cat "$CACHE_FILE")"; fi
  docker ps -a --filter "name=${CONTAINER}" \
    --format 'table {{.Names}}\t{{.Status}}\t{{.Ports}}' 2>/dev/null || true
}

cmd_down() {
  if ! docker info >/dev/null 2>&1; then
    warn "Docker 引擎未就绪，跳过 MinIO 停止"
    return 0
  fi
  if docker container inspect "$CONTAINER" >/dev/null 2>&1; then
    docker rm -f "$CONTAINER" >/dev/null 2>&1 || true
    ok "已移除 ${CONTAINER}（数据卷 ${VOLUME} 保留）"
  else
    ok "${CONTAINER} 未运行"
  fi
}

case "${1:-up}" in
  up) cmd_up ;;
  status) cmd_status; exit 0 ;;
  down) cmd_down; exit 0 ;;
  *) printf '用法: bash scripts/minio.sh up|status|down\n' >&2; exit 2 ;;
esac
