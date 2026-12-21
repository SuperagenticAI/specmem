#!/bin/sh
#
# SpecMem one-line installer for macOS, Linux, and WSL:
#
#   curl -fsSL https://super-agentic.ai/specmem/install.sh | sh
#
# Installs uv when missing, then installs SpecMem (specmem + specmem-mcp) from
# PyPI into an isolated tool environment. Never uses sudo.
#
# Optional environment variables:
#   SPECMEM_VERSION=1.0.0             Pin a specific version (default: latest)
#   SPECMEM_EXTRAS=embeddings,lancedb Install optional vector extras
#   SPECMEM_INSTALL_VERBOSE=1         Stream package manager output

set -eu

UV_INSTALLER_URL="${SPECMEM_UV_INSTALLER_URL:-https://astral.sh/uv/install.sh}"
SPECMEM_VERSION_VALUE="${SPECMEM_VERSION:-}"
SPECMEM_EXTRAS_VALUE="${SPECMEM_EXTRAS:-}"
SPECMEM_VERBOSE="${SPECMEM_INSTALL_VERBOSE:-0}"

while [ $# -gt 0 ]; do
    case "$1" in
        --version)
            shift
            SPECMEM_VERSION_VALUE="${1:-}"
            ;;
        --extras)
            shift
            SPECMEM_EXTRAS_VALUE="${1:-}"
            ;;
        --verbose|-v)
            SPECMEM_VERBOSE=1
            ;;
    esac
    [ $# -gt 0 ] && shift
done

ESC=$(printf '\033')
FANCY=0
if [ -t 1 ] && [ "$SPECMEM_VERBOSE" = "0" ] && [ -z "${NO_COLOR:-}" ]; then
    case "${TERM:-dumb}" in
        dumb|"") ;;
        *) FANCY=1 ;;
    esac
fi

if [ "$FANCY" = "1" ]; then
    C_RESET="${ESC}[0m"
    C_BOLD="${ESC}[1m"
    C_DIM="${ESC}[2m"
    C_PURPLE="${ESC}[38;5;135m"
    C_PINK="${ESC}[38;5;205m"
    C_ORANGE="${ESC}[38;5;208m"
    C_GREEN="${ESC}[38;5;42m"
    C_RED="${ESC}[38;5;196m"
else
    C_RESET=""
    C_BOLD=""
    C_DIM=""
    C_PURPLE=""
    C_PINK=""
    C_ORANGE=""
    C_GREEN=""
    C_RED=""
fi

LOG_FILE=$(mktemp "${TMPDIR:-/tmp}/specmem-install.XXXXXX.log")
cleanup() {
    rm -f "$LOG_FILE"
}
trap cleanup EXIT

say() {
    printf '%s\n' "$1"
}

step() {
    printf '%s▸%s %s\n' "$C_PURPLE" "$C_RESET" "$1"
}

ok() {
    printf '%s✓%s %s\n' "$C_GREEN" "$C_RESET" "$1"
}

fail() {
    printf '%s✗ %s%s\n' "$C_RED" "$1" "$C_RESET" >&2
    if [ -s "$LOG_FILE" ]; then
        printf '\n--- Installer log ---\n' >&2
        tail -n 40 "$LOG_FILE" >&2
    fi
    exit 1
}

run_cmd() {
    if [ "$SPECMEM_VERBOSE" = "1" ]; then
        "$@"
    else
        "$@" >>"$LOG_FILE" 2>&1
    fi
}

say ""
printf '%s%sSpecMem%s %s· Git-aware local memory for coding agents%s\n' "$C_BOLD" "$C_PURPLE" "$C_RESET" "$C_DIM" "$C_RESET"
printf '%s%s──────────────────────────────────────────────────────%s\n' "$C_PINK" "$C_DIM" "$C_RESET"

# 1. Ensure uv is available
export PATH="$HOME/.local/bin:$HOME/.cargo/bin:$PATH"
if ! command -v uv >/dev/null 2>&1; then
    step "Installing uv (fast Python tool manager, no sudo)..."
    if command -v curl >/dev/null 2>&1; then
        if [ "$SPECMEM_VERBOSE" = "1" ]; then
            curl -LsSf "$UV_INSTALLER_URL" | sh
        else
            curl -LsSf "$UV_INSTALLER_URL" | sh >>"$LOG_FILE" 2>&1
        fi
    elif command -v wget >/dev/null 2>&1; then
        if [ "$SPECMEM_VERBOSE" = "1" ]; then
            wget -qO- "$UV_INSTALLER_URL" | sh
        else
            wget -qO- "$UV_INSTALLER_URL" | sh >>"$LOG_FILE" 2>&1
        fi
    else
        fail "Neither curl nor wget found. Please install curl or uv first."
    fi
    export PATH="$HOME/.local/bin:$HOME/.cargo/bin:$PATH"
    command -v uv >/dev/null 2>&1 || fail "uv installed but not found on PATH ($HOME/.local/bin)."
    ok "uv ready ($(uv --version))"
else
    ok "Using existing uv ($(uv --version))"
fi

# 2. Construct package spec
PKG_SPEC="specmem"
if [ -n "$SPECMEM_EXTRAS_VALUE" ]; then
    PKG_SPEC="${PKG_SPEC}[${SPECMEM_EXTRAS_VALUE}]"
fi
if [ -n "$SPECMEM_VERSION_VALUE" ]; then
    PKG_SPEC="${PKG_SPEC}==${SPECMEM_VERSION_VALUE}"
fi

step "Installing ${PKG_SPEC} in an isolated Python 3.11+ tool environment..."
if ! run_cmd uv tool install --upgrade --python ">=3.11" "$PKG_SPEC"; then
    fail "Failed to install ${PKG_SPEC}."
fi

# 3. Verify binaries
export PATH="$HOME/.local/bin:$PATH"
if command -v specmem >/dev/null 2>&1; then
    VER=$(specmem --version 2>/dev/null || printf 'installed')
    ok "SpecMem installed (${VER})"
else
    ok "SpecMem installed to $HOME/.local/bin"
    say ""
    printf '%sAdd ~/.local/bin to your PATH if specmem is not found:%s\n' "$C_ORANGE" "$C_RESET"
    say '  export PATH="$HOME/.local/bin:$PATH"'
fi

say ""
printf '%sNext steps:%s\n' "$C_BOLD" "$C_RESET"
say "  specmem --agent my-agent install-hooks --apply"
say "  specmem --agent my-agent remember \"Use cents for parseInvoice\" --file src/parser.py"
say "  specmem --agent my-agent recall parseInvoice --expand-graph"
say ""
printf '%sDocs:%s https://superagenticai.github.io/specmem/\n' "$C_DIM" "$C_RESET"
printf '%sBenchmarks:%s https://super-agentic.ai/benchmarks/specmem\n' "$C_DIM" "$C_RESET"
say ""
