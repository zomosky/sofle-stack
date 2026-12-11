#!/usr/bin/env bash
# ==============================================================================
# Sofle RGB v2.1 Improved - 本地 Docker 一键编译 ZMK 固件
# 用法：
#   ./build_local.sh             # 编译左手(含ZMK Studio)、右手、重置固件全部 3 个 .uf2
#   ./build_local.sh left        # 仅增量编译左手（几秒完成）
#   ./build_local.sh right       # 仅增量编译右手
#   ./build_local.sh reset       # 仅编译 settings_reset.uf2
#   ./build_local.sh update      # 拉取/更新 ZMK 与 Zephyr 源码依赖
#   ./build_local.sh clean       # 清空编译缓存（保留源码缓存）
# ==============================================================================
set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
WS_DIR="${SCRIPT_DIR}/.west-workspace"
CFG_DIR="${SCRIPT_DIR}/config"
MOD_DIR="${SCRIPT_DIR}/module"
OUT_DIR="${SCRIPT_DIR}/out"

IMAGE="${ZMK_DOCKER_IMAGE:-zmkfirmware/zmk-build-arm:stable}"
BOARD="${ZMK_BOARD:-nice_nano@2.0.0//zmk}"
PROXY_URL="${ZMK_DOCKER_PROXY:-http://host.docker.internal:7890}"

mkdir -p "${WS_DIR}" "${OUT_DIR}"

run_in_docker() {
    local use_proxy="$1"
    shift
    local proxy_args=()
    if [[ "${use_proxy}" == "1" && -n "${PROXY_URL}" ]]; then
        proxy_args=(
            -e "HTTP_PROXY=${PROXY_URL}"
            -e "HTTPS_PROXY=${PROXY_URL}"
            -e "http_proxy=${PROXY_URL}"
            -e "https_proxy=${PROXY_URL}"
        )
    fi

    docker run --rm \
        ${proxy_args[@]+"${proxy_args[@]}"} \
        -v "${WS_DIR}:/workspace" \
        -v "${CFG_DIR}:/workspace/config" \
        -v "${MOD_DIR}:/workspace/module:ro" \
        -v "${OUT_DIR}:/workspace/out" \
        -w /workspace \
        "${IMAGE}" \
        bash -lc "$*"
}

ensure_workspace() {
    if [[ ! -d "${WS_DIR}/.west" || ! -d "${WS_DIR}/zmk" || ! -d "${WS_DIR}/zephyr" ]]; then
        echo "[Sofle ZMK] 首次运行：正在初始化并拉取 ZMK / Zephyr 源码..."
        do_update
    fi
}

do_update() {
    run_in_docker 1 "
        set -e
        if [ ! -d /workspace/.west ]; then
            west init -l /workspace/config
        fi
        west update --narrow -o=--depth=1
        west zephyr-export
    "
}

build_left() {
    echo "[Sofle ZMK] 编译左手主手固件 (Central + ZMK Studio + Power-Safe RGB + 6-Mode OLED)..."
    run_in_docker 0 "
        set -e
        west zephyr-export >/dev/null
        west build -s /workspace/zmk/app -d /workspace/build/left -b '${BOARD}' -S studio-rpc-usb-uart -- \
            -DSHIELD=sofle_left \
            -DZMK_CONFIG=/workspace/config \
            -DZMK_EXTRA_MODULES=/workspace/module \
            -DCONFIG_ZMK_STUDIO=y
        cp /workspace/build/left/zephyr/zmk.uf2 /workspace/out/sofle_v21_left_studio.uf2
    "
    echo "[Sofle ZMK] 已输出: ${OUT_DIR}/sofle_v21_left_studio.uf2"
}

build_right() {
    echo "[Sofle ZMK] 编译右手副手固件 (Peripheral + Power-Safe RGB + 6-Mode OLED)..."
    run_in_docker 0 "
        set -e
        west zephyr-export >/dev/null
        west build -s /workspace/zmk/app -d /workspace/build/right -b '${BOARD}' -- \
            -DSHIELD=sofle_right \
            -DZMK_CONFIG=/workspace/config \
            -DZMK_EXTRA_MODULES=/workspace/module
        cp /workspace/build/right/zephyr/zmk.uf2 /workspace/out/sofle_v21_right.uf2
    "
    echo "[Sofle ZMK] 已输出: ${OUT_DIR}/sofle_v21_right.uf2"
}

build_reset() {
    echo "[Sofle ZMK] 编译重置配对固件 (settings_reset)..."
    run_in_docker 0 "
        set -e
        west zephyr-export >/dev/null
        west build -s /workspace/zmk/app -d /workspace/build/reset -b '${BOARD}' -- \
            -DSHIELD=settings_reset
        cp /workspace/build/reset/zephyr/zmk.uf2 /workspace/out/sofle_v21_settings_reset.uf2
    "
    echo "[Sofle ZMK] 已输出: ${OUT_DIR}/sofle_v21_settings_reset.uf2"
}

CMD="${1:-all}"
case "${CMD}" in
    update)
        do_update
        ;;
    clean)
        rm -rf "${WS_DIR}/build"
        echo "[Sofle ZMK] 已清空编译缓存 ${WS_DIR}/build"
        ;;
    left)
        ensure_workspace
        build_left
        ;;
    right)
        ensure_workspace
        build_right
        ;;
    reset)
        ensure_workspace
        build_reset
        ;;
    all)
        ensure_workspace
        build_left
        build_right
        build_reset
        echo ""
        echo "=============================================================="
        echo "全部 3 个固件已编译完成，位于: ${OUT_DIR}"
        ls -lh "${OUT_DIR}"/*.uf2
        echo "=============================================================="
        ;;
    *)
        echo "用法: $0 [all|left|right|reset|update|clean]" >&2
        exit 1
        ;;
esac
