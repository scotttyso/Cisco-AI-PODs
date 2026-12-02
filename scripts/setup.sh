#!/usr/bin/env bash
set -euo pipefail

# Complete setup for Cisco AI PODs environment and iServer.
# This script prepares the development environment and downloads iServer for OpenShift assisted installer.

VENV_DIR_DEFAULT=".venv"
ISERVER_OUTPUT_DEFAULT="assisted-installer"

VENV_DIR="${VENV_DIR:-$VENV_DIR_DEFAULT}"
ISERVER_OUTPUT="${ISERVER_OUTPUT:-$ISERVER_OUTPUT_DEFAULT}"
# Empty means auto-detect: python3 when it is 3.12+ (Ubuntu 24.04/26.04,
# EL 10), otherwise python3.12 (EL 9).
PYTHON_BIN="${PYTHON_BIN:-}"
GIT_USER_NAME="${GIT_USER_NAME:-}"
GIT_USER_EMAIL="${GIT_USER_EMAIL:-}"
SKIP_APT="${SKIP_APT:-0}"
SKIP_ENV_SETUP="${SKIP_ENV_SETUP:-0}"
SKIP_ISERVER="${SKIP_ISERVER:-0}"
SKIP_CLI_TOOLS="${SKIP_CLI_TOOLS:-0}"
BIN_DIR="${BIN_DIR:-/usr/local/bin}"
OCP_CLIENT_CHANNEL="${OCP_CLIENT_CHANNEL:-stable}"
VIRTCTL_VERSION="${VIRTCTL_VERSION:-latest}"

GITHUB_API="https://api.github.com/repos/datacenter/iserver/releases/latest"

usage() {
    cat <<EOF
Usage: $0 [options]

This script performs a complete setup for Cisco AI PODs development environment
and downloads the latest iServer release.

Options:
  --git-name <name>         Configure git user.name
  --git-email <email>       Configure git user.email
  --venv-dir <path>         Virtual environment path (default: ${VENV_DIR_DEFAULT})
  --iserver-dir <path>      iServer output directory (default: ${ISERVER_OUTPUT_DEFAULT})
  --skip-apt                Skip apt-based package installation
  --skip-env-setup          Skip environment preparation (venv, ansible, dependencies)
  --skip-iserver            Skip iServer download
  --skip-cli-tools          Skip installing oc, kubectl, virtctl and isctl
  --bin-dir <path>          Install directory for CLI tools (default: ${BIN_DIR})
  -h, --help                Show this help

Environment variable equivalents:
  GIT_USER_NAME, GIT_USER_EMAIL, VENV_DIR, ISERVER_OUTPUT, BIN_DIR,
    PYTHON_BIN=python3.14, SKIP_APT=1, SKIP_ENV_SETUP=1, SKIP_ISERVER=1,
    SKIP_CLI_TOOLS=1, OCP_CLIENT_CHANNEL=stable-4.21, VIRTCTL_VERSION=v1.7.4

Optional GitHub authentication (to avoid rate limiting):
  GITHUB_TOKEN=<your-pat>   Personal Access Token for higher GitHub API rate limits
                            Generate at: https://github.com/settings/tokens
EOF
}

log() {
    printf "\n[INFO] %s\n" "$*"
}

warn() {
    printf "\n[WARN] %s\n" "$*"
}

die() {
    printf "\n[ERROR] %s\n" "$*" >&2
    exit 1
}

create_virtual_environment() {
    if "$PYTHON_BIN" -m venv "$VENV_DIR"; then
        return 0
    fi

    warn "${PYTHON_BIN} venv support is unavailable; installing the virtualenv fallback"
    rm -rf "$VENV_DIR"
    "$PYTHON_BIN" -m pip install --user virtualenv || "$PYTHON_BIN" -m pip install virtualenv
    "$PYTHON_BIN" -m virtualenv "$VENV_DIR"
}

install_binary() {
    local source="$1" name="$2" runner=()
    mkdir -p "$BIN_DIR" 2>/dev/null || sudo mkdir -p "$BIN_DIR"
    [[ -w "$BIN_DIR" ]] || runner=(sudo)
    "${runner[@]}" install -m 0755 "$source" "${BIN_DIR}/${name}"
    log "Installed ${name} to ${BIN_DIR}/${name}"
}

github_latest_tag() {
    local headers=(-H "Accept: application/vnd.github+json")
    if [[ -n "${GITHUB_TOKEN:-}" ]]; then
        headers+=(-H "Authorization: token ${GITHUB_TOKEN}")
    fi
    curl -fsSL "${headers[@]}" "https://api.github.com/repos/$1/releases/latest" \
        | python3 -c 'import json, sys; print(json.load(sys.stdin)["tag_name"])'
}

while [[ $# -gt 0 ]]; do
    case "$1" in
        --git-name)
            GIT_USER_NAME="$2"
            shift 2
            ;;
        --git-email)
            GIT_USER_EMAIL="$2"
            shift 2
            ;;
        --venv-dir)
            VENV_DIR="$2"
            shift 2
            ;;
        --iserver-dir)
            ISERVER_OUTPUT="$2"
            shift 2
            ;;
        --skip-apt)
            SKIP_APT=1
            shift
            ;;
        --skip-env-setup)
            SKIP_ENV_SETUP=1
            shift
            ;;
        --skip-iserver)
            SKIP_ISERVER=1
            shift
            ;;
        --skip-cli-tools)
            SKIP_CLI_TOOLS=1
            shift
            ;;
        --bin-dir)
            BIN_DIR="$2"
            shift 2
            ;;
        -h|--help)
            usage
            exit 0
            ;;
        *)
            die "Unknown option: $1"
            ;;
    esac
done

# ============================================================================
# ENVIRONMENT SETUP
# ============================================================================

if [[ "$SKIP_ENV_SETUP" != "1" ]]; then
    log "=== ENVIRONMENT SETUP ==="

    if [[ "$SKIP_APT" != "1" ]]; then
        if command -v apt >/dev/null 2>&1; then
            log "Installing Git, Python, and tmux system packages with apt"
            sudo apt update
            # python3 is 3.12 on Ubuntu 24.04 and 3.14 on Ubuntu 26.04.
            sudo apt install -y git python3 python3-venv tmux
        elif command -v dnf >/dev/null 2>&1; then
            log "Installing Git, Python, and tmux system packages with dnf"
            sudo dnf install -y git python3.12 python3.12-pip tmux
        elif command -v yum >/dev/null 2>&1; then
            log "Installing Git, Python, and tmux system packages with yum"
            sudo yum install -y git python3.12 python3.12-pip tmux
        else
            warn "No supported package manager found (apt, dnf, or yum); skipping OS package install"
        fi
    else
        log "Skipping package manager installation"
    fi

    log "Validating Git, tmux, and Python availability"
    command -v git >/dev/null 2>&1 || die "git is not installed or not in PATH"
    command -v tmux >/dev/null 2>&1 || die "tmux is not installed or not in PATH"
    if [[ -z "$PYTHON_BIN" ]]; then
        if command -v python3 >/dev/null 2>&1 && python3 -c 'import sys; sys.exit(sys.version_info < (3, 12))'; then
            PYTHON_BIN=python3
        else
            PYTHON_BIN=python3.12
        fi
    fi
    command -v "$PYTHON_BIN" >/dev/null 2>&1 || die "${PYTHON_BIN} is required for the pinned Ansible tooling; install Python 3.12 or set PYTHON_BIN to a compatible interpreter"
    "$PYTHON_BIN" -c 'import sys; sys.exit(sys.version_info < (3, 12))' || die "${PYTHON_BIN} must be Python 3.12 or newer for the pinned Ansible tooling"

    git --version
    "$PYTHON_BIN" --version

    if [[ -n "$GIT_USER_NAME" ]]; then
        log "Configuring git user.name"
        git config --global user.name "$GIT_USER_NAME"
    fi

    if [[ -n "$GIT_USER_EMAIL" ]]; then
        log "Configuring git user.email"
        git config --global user.email "$GIT_USER_EMAIL"
    fi

    if [[ -d "$PWD/.git" && -f "$PWD/requirements.txt" && -f "$PWD/requirements.yaml" ]]; then
        # Canonicalize: console script shebangs are baked in literally, so a
        # symlinked or wrong-case cwd produces a venv that cannot be executed.
        WORKDIR="$(realpath "$PWD")"
    else
        die "Run this script from the Cisco-AI-PODs repository root (where requirements.txt and requirements.yaml exist)"
    fi

    log "Using repository directory: ${WORKDIR}"

    if [[ -r /etc/os-release ]] && . /etc/os-release && [[ "${ID:-}" == "rhel" ]]; then
        ca_bundle_export="export REQUESTS_CA_BUNDLE='/usr/share/pki/ca-trust-source/ca-bundle.trust.p11-kit'"
        if ! grep -Fqx "$ca_bundle_export" "$HOME/.bashrc" 2>/dev/null; then
            printf '\n%s\n' "$ca_bundle_export" >> "$HOME/.bashrc"
            log "Configured REQUESTS_CA_BUNDLE in ${HOME}/.bashrc"
        fi
        export REQUESTS_CA_BUNDLE='/usr/share/pki/ca-trust-source/ca-bundle.trust.p11-kit'
    fi

    # Resolve venv path relative to repository root when a relative path is provided.
    if [[ "$VENV_DIR" != /* ]]; then
        VENV_DIR="${WORKDIR}/${VENV_DIR}"
    fi

    # Normalize possible trailing slash for safe path comparisons.
    WORKDIR_NORMALIZED="${WORKDIR%/}"
    VENV_DIR_NORMALIZED="${VENV_DIR%/}"
    if [[ "$VENV_DIR_NORMALIZED" == "$WORKDIR_NORMALIZED" ]]; then
        warn "--venv-dir points to repository root; using ${WORKDIR}/.venv instead"
        VENV_DIR="${WORKDIR}/.venv"
    fi

    TOOLING_CONSTRAINTS_FILE="${WORKDIR}/constraints/python-tooling.txt"

    # Detect a pre-existing venv whose console scripts point at a path that no
    # longer resolves (renamed/moved/case-changed repo directory). Re-running
    # `python3 -m venv` does not rewrite shebangs of installed scripts, so the
    # only reliable repair is a full rebuild.
    if [[ -d "$VENV_DIR" ]]; then
        venv_stale=0
        if [[ ! -x "${VENV_DIR}/bin/python3" ]] || ! "${VENV_DIR}/bin/python3" -c 'pass' >/dev/null 2>&1; then
            venv_stale=1
        elif [[ "$("${VENV_DIR}/bin/python3" -c 'import sys; print(sys.version_info[:2])')" != "$("$PYTHON_BIN" -c 'import sys; print(sys.version_info[:2])')" ]]; then
            warn "Existing virtual environment uses a different Python version"
            venv_stale=1
        else
            for script in "${VENV_DIR}"/bin/*; do
                [[ -f "$script" ]] || continue
                interp="$(sed -n '1s|^#!\([^ ]*\).*|\1|p' "$script" 2>/dev/null)"
                if [[ -n "$interp" && "$interp" == /* && ! -e "$interp" ]]; then
                    warn "Script ${script##*/} references a stale interpreter: ${interp}"
                    venv_stale=1
                    break
                fi
            done
        fi

        if [[ "$venv_stale" == "1" ]]; then
            warn "Existing virtual environment at ${VENV_DIR} is stale; recreating it"
            rm -rf "$VENV_DIR"
        fi
    fi

    log "Creating virtual environment at ${VENV_DIR}"
    create_virtual_environment

    # shellcheck disable=SC1090
    source "${VENV_DIR}/bin/activate"

    log "Upgrading pip tooling"
    python3 -m pip install --upgrade pip setuptools wheel

    # Remove meta-package ansible if present to avoid ansible-core pin conflicts on Python 3.14.
    if python3 -m pip show ansible >/dev/null 2>&1; then
        log "Removing ansible meta-package to prevent ansible-core version conflicts"
        python3 -m pip uninstall -y ansible
    fi

    if [[ -f "$TOOLING_CONSTRAINTS_FILE" ]]; then
        log "Installing Ansible tooling with constraints from ${TOOLING_CONSTRAINTS_FILE}"
        python3 -m pip install -c "$TOOLING_CONSTRAINTS_FILE" ansible-core ansible-lint pycodestyle pylint tox
    else
        warn "Constraints file not found at ${TOOLING_CONSTRAINTS_FILE}; using fallback ranges"
        python3 -m pip install "ansible-core>=2.20,<2.21" "ansible-lint>=26,<27" "pycodestyle>=2.11,<3" "pylint>=3.3,<5" tox
    fi

    log "Installing Python dependencies"
    python3 -m pip install -r "${WORKDIR}/requirements.txt"

    log "Verifying key Python dependencies"
    python3 -m pip show purestorage py-pure-client kubernetes openshift >/dev/null
    python3 -m pip show purestorage py-pure-client kubernetes openshift | awk '/^Name:|^Version:/{print}'

    log "Installing Ansible collections"
    ansible-galaxy collection install -r "${WORKDIR}/requirements.yaml"

    log "Verifying installed collections"
    ansible-galaxy collection list | grep -E "kubernetes.core|purestorage.flasharray|purestorage.flashblade|ansible.posix" || true

    log "Ansible version"
    ansible --version
    
    cat <<EOF

================================
Environment setup complete
================================
To reactivate this virtual environment later:
source "${VENV_DIR}/bin/activate"

EOF

fi

# ============================================================================
# CISCO.AIPOD COLLECTION TREE
# ============================================================================
# The playbooks resolve cisco.aipod roles, filters and playbooks from build/collection. Roles there are symlinks, but
# filters, module_utils and playbooks are copies, so the tree is rebuilt on every setup and update; without this a new
# role or filter is "not found" until build_collection.sh is run by hand.
log "Assembling the cisco.aipod collection tree"
bash "$(dirname "${BASH_SOURCE[0]}")/build_collection.sh" >/dev/null || die "scripts/build_collection.sh failed"

# ============================================================================
# iSERVER DOWNLOAD AND SETUP
# ============================================================================

if [[ "$SKIP_ISERVER" != "1" ]]; then
    log "=== iSERVER DOWNLOAD AND SETUP ==="

    # Ensure output directory exists
    if [[ ! -d "$ISERVER_OUTPUT" ]]; then
        log "Creating iServer output directory: ${ISERVER_OUTPUT}"
        mkdir -p "$ISERVER_OUTPUT"
    fi

    log "Checking for existing iServer Linux archive in ${ISERVER_OUTPUT}"
    existing_archive=""
    if [[ -d "$ISERVER_OUTPUT" ]]; then
        for archive in "$ISERVER_OUTPUT"/*.tar.gz; do
            if [[ -f "$archive" ]]; then
                archive_lower=$(echo "$archive" | tr '[:upper:]' '[:lower:]')
                if [[ "$archive_lower" == *"iserver"* ]] && [[ "$archive_lower" == *"linux"* ]]; then
                    existing_archive="$archive"
                    break
                fi
            fi
        done
    fi

    if [[ -n "$existing_archive" ]]; then
        log "Using existing iServer Linux archive: ${existing_archive}"
        archive_path="$existing_archive"
    else
        log "Fetching latest iServer release metadata from GitHub"

        curl_headers=(
            -H "Accept: application/vnd.github+json"
            -H "User-Agent: iserver-installer-downloader"
        )
        if [[ -n "${GITHUB_TOKEN:-}" ]]; then
            curl_headers+=( -H "Authorization: token ${GITHUB_TOKEN}" )
        fi

        release_data="$(curl -sS "${curl_headers[@]}" "$GITHUB_API" 2>&1 || true)"
        [[ -n "$release_data" ]] || die "Failed to fetch latest release metadata from ${GITHUB_API}"

        # Debug output
        resp_length=${#release_data}
        resp_first_50="${release_data:0:50}"
        resp_last_50="${release_data:$((resp_length-50)):50}"
        log "DEBUG: Response length=$resp_length | First 50: $resp_first_50 | Last 50: $resp_last_50"

        # Debug: check if response looks like JSON
        if [[ ! "$release_data" =~ ^\{ ]]; then
            response_preview="${release_data:0:300}"
            die "GitHub API response is not JSON. First 300 chars: ${response_preview}"
        fi

        # Use temp file for Python script to avoid stdin issues with heredoc in command substitution
        python_script=$(mktemp)
        cat > "$python_script" <<'PYSCRIPT'
import json, sys
try:
    raw = sys.stdin.read()
    if not raw.strip():
        print("json-error:empty stdin")
        sys.exit(0)
    payload = json.loads(raw)
except json.JSONDecodeError as e:
    print(f"json-error:JSONDecodeError at {e.pos}: {str(e)}")
    sys.exit(0)
except Exception as e:
    print(f"json-error:{str(e)}")
    sys.exit(0)
msg = payload.get("message", "") if isinstance(payload, dict) else ""
print(msg)
PYSCRIPT

        api_error_message="$(printf '%s' "$release_data" | python3 "$python_script")"
        rm -f "$python_script"

        if [[ "$api_error_message" == json-error:* ]]; then
            error_detail="${api_error_message#json-error:}"
            response_preview="${release_data:0:500}"
            die "GitHub API JSON parse error: ${error_detail}. Full response: ${response_preview}"
        fi

        if [[ -n "$api_error_message" ]]; then
            if [[ "$api_error_message" == *"API rate limit exceeded"* ]]; then
                die "GitHub API rate limit exceeded. Export GITHUB_TOKEN with a GitHub PAT and re-run setup.sh"
            fi
            die "Failed to fetch latest release metadata: ${api_error_message}"
        fi

        # Use temp file for Python script to extract asset URL from release data
        python_script=$(mktemp)
        cat > "$python_script" <<'PYSCRIPT'
import json, sys
try:
    payload = json.load(sys.stdin)
    assets = payload.get("assets", []) if isinstance(payload, dict) else []
    preferred = []
    fallback = []
    for asset in assets:
        name = str(asset.get("name", ""))
        url = str(asset.get("browser_download_url", ""))
        low = name.lower()
        if not url or not low.endswith(".tar.gz"):
            continue
        if "linux" in low:
            preferred.append((url, name))
        elif all(token not in low for token in ("windows", "darwin", "mac", "osx")):
            fallback.append((url, name))
    selected = preferred[0] if preferred else (fallback[0] if fallback else None)
    if not selected:
        sys.exit(1)
    print(f"{selected[0]}\t{selected[1]}")
except Exception as e:
    print(f"Asset extraction failed: {str(e)}", file=sys.stderr)
    sys.exit(1)
PYSCRIPT

        release_asset="$(printf '%s' "$release_data" | python3 "$python_script")" || die "No suitable .tar.gz asset found in latest datacenter/iserver release"
        rm -f "$python_script"

        IFS=$'\t' read -r download_url asset_name <<< "$release_asset"
        [[ -n "$download_url" && -n "$asset_name" ]] || die "Failed to parse iServer release asset metadata"

        archive_path="${ISERVER_OUTPUT}/${asset_name}"
        log "Downloading iServer release from: ${download_url}"

        if ! curl -fL -sS "${curl_headers[@]}" -o "$archive_path" "$download_url"; then
            die "Failed to download ${asset_name}"
        fi

        log "Downloaded: ${archive_path}"
    fi

    log "Extracting iServer archive to: ${ISERVER_OUTPUT}"
    if ! tar -xzf "$archive_path" -C "$ISERVER_OUTPUT"; then
        die "Failed to extract ${archive_path}"
    fi

    if [[ -f "${ISERVER_OUTPUT}/iserver" ]]; then
        install_binary "${ISERVER_OUTPUT}/iserver" iserver
    fi

    log "iServer setup complete!"
    log "Output directory: ${ISERVER_OUTPUT}"
    log ""
    log "Next steps:"
    log "1. Review the iServer documentation: https://github.com/datacenter/iserver/blob/main/doc/ocp/Console.md"
    log "2. Configure iServer for OpenShift assisted installer deployment"

fi

# ============================================================================
# CLI TOOLS: oc, kubectl, virtctl, isctl
# ============================================================================

if [[ "$SKIP_CLI_TOOLS" != "1" ]]; then
    log "=== CLI TOOLS ==="
    tool_dir="$(mktemp -d)"
    trap 'rm -rf "$tool_dir"' EXIT

    if command -v oc >/dev/null 2>&1 && command -v kubectl >/dev/null 2>&1; then
        log "oc and kubectl already installed: $(command -v oc), $(command -v kubectl)"
    else
        oc_url="https://mirror.openshift.com/pub/openshift-v4/x86_64/clients/ocp/${OCP_CLIENT_CHANNEL}/openshift-client-linux.tar.gz"
        log "Downloading OpenShift client from ${oc_url}"
        curl -fsSL -o "${tool_dir}/oc.tar.gz" "$oc_url" || die "Failed to download the OpenShift client"
        # The archive stores kubectl as a hard link to oc.
        tar -xzf "${tool_dir}/oc.tar.gz" -C "$tool_dir" oc
        install_binary "${tool_dir}/oc" oc
        install_binary "${tool_dir}/oc" kubectl
    fi

    if command -v virtctl >/dev/null 2>&1; then
        log "virtctl already installed: $(command -v virtctl)"
    else
        version="$VIRTCTL_VERSION"
        [[ "$version" != "latest" ]] || version="$(github_latest_tag kubevirt/kubevirt)"
        log "Downloading virtctl ${version}"
        curl -fsSL -o "${tool_dir}/virtctl" \
            "https://github.com/kubevirt/kubevirt/releases/download/${version}/virtctl-${version}-linux-amd64" \
            || die "Failed to download virtctl ${version}"
        install_binary "${tool_dir}/virtctl" virtctl
    fi

    if command -v isctl >/dev/null 2>&1; then
        log "isctl already installed: $(command -v isctl)"
    else
        version="$(github_latest_tag cgascoig/isctl)"
        log "Downloading isctl ${version} (required by iServer Intersight commands)"
        curl -fsSL "https://github.com/cgascoig/isctl/releases/download/${version}/isctl_${version#v}_Linux_x86_64.tar.gz" \
            | tar -xz -C "$tool_dir" isctl || die "Failed to download isctl ${version}"
        install_binary "${tool_dir}/isctl" isctl
    fi

    for tool in oc kubectl virtctl isctl iserver; do
        command -v "$tool" >/dev/null 2>&1 || warn "${tool} is not on PATH; add ${BIN_DIR} to PATH"
    done
fi

# ============================================================================
# SUMMARY
# ============================================================================

cat <<EOF

================================
Setup Complete
================================

Virtual environment (if enabled):
  source "${VENV_DIR}/bin/activate"

iServer directory (if enabled):
  ${ISERVER_OUTPUT}/

CLI tools (if enabled) in ${BIN_DIR}:
  iserver, isctl, oc, kubectl, virtctl

Environment preparation is complete.

Manual steps from the guide that remain:
1. iServer Setup:
    - After setup completes, follow the iServer Console configuration guide:
      https://github.com/datacenter/iserver/blob/main/doc/ocp/Console.md
2. Install Visual Studio Code (if not installed): https://code.visualstudio.com/Download
3. Install VS Code extensions:
   - GitHub Pull Requests and Issues (GitHub)
   - Pylance (Microsoft)
   - Python (Microsoft)
   - YAML (Red Hat)
4. Add YAML schema mapping in VS Code settings.json:
   "yaml.schemas": {
     "https://raw.githubusercontent.com/scotttyso/Cisco-AI-PODs/main/schema/cisco-ai-pods.json": "*.ezai.yaml"
   }

EOF
