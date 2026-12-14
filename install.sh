#!/usr/bin/env bash
# XploClone — one-click install (Linux; macOS needs Docker Desktop first).
#
#   bash install.sh              # auto: GPU if nvidia-smi works, else CPU
#   bash install.sh --lan        # also open the web UI to your local network
#                                #   (e.g. a VM on ESXi, browsed from your PC)
#   bash install.sh --voice ~/my-voice-note.opus
#                                # convert a recording of YOUR OWN voice into
#                                #   the US-English reference clip
#   bash install.sh --cpu        # force CPU mode (Chatterbox Nano, file generation only)
#   bash install.sh --gpu        # force GPU mode (Chatterbox Turbo, CUDA 13.0)
#   bash install.sh --voice-gb FILE   # same as --voice, for the British-English voice
#   bash install.sh --urdu       # add the Urdu engine (OmniVoice, CPU; +4.5 GB RAM,
#                                #   +6 GB disk; weights are non-commercial only)
#   bash install.sh --no-urdu    # turn the Urdu engine off again
#   bash install.sh --engines qwen3-tts  # add Qwen3-TTS, an optional second
#                                #   English engine (Apache-2.0; ~9 GB RAM while
#                                #   in use, loaded only when a job asks for it)
#   bash install.sh --no-qwen    # turn Qwen3-TTS off again
#   bash install.sh --engine-en qwen3-tts-1.7b   # default English engine
#                                #   (chatterbox-nano / -turbo or qwen3-tts-1.7b);
#                                #   every job can still choose another one
#   bash install.sh --reset-password  # new web password (prints it once)
#   bash install.sh --yes        # never ask; answer yes (unattended installs)
#   bash install.sh --check-only # preflight checks only, changes nothing
#   bash install.sh --dry-run    # show what would run, change nothing
#   bash install.sh --help
#
# What it does:
#   1. Preflight: CPU cores, RAM, disk, AVX2, GPU — warns, never guesses.
#   2. Installs Docker Engine + the Compose plugin if missing (Linux, with
#      your OK; uses Docker's official install script, pinned + checksummed).
#   3. Creates .env (if missing) with REAL random secrets — API key + hash,
#      web password hash + session secret. The web password is printed ONCE
#      to the terminal; save it. It is never written to disk in plaintext.
#   4. Builds and starts the containers, waits for the API, and in CPU mode
#      waits until the voice model has downloaded and loaded.
#   5. Optionally converts your voice recording into a reference clip.
#
# Re-running is safe: .env secrets are kept, images are rebuilt from cache,
# the downloaded model is kept in a Docker volume.
#
# Tested end to end 2026-12-02 in a CPU-only Linux container with Docker
# 29.9 / Compose 5.6 (see docs/INSTALL.md "What was tested"). The Docker
# auto-install step itself could not be run there (Docker was preinstalled).
set -euo pipefail

REPO_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
cd "$REPO_DIR"

MODE="auto"          # auto | cpu | gpu
CHECK_ONLY=0
DRY_RUN=0
ASSUME_YES=0
LAN=0
RESET_PASSWORD=0
URDU=""             # "" = keep the current choice, 1 = on, 0 = off
QWEN=""             # same, for the optional Qwen3-TTS English engine
ENGINE_EN=""        # default English engine ("" = keep / Chatterbox)
VOICE_US=""
VOICE_GB=""
# Minimum Compose version: docker-compose.cpu.yml uses the `!reset` tag
# (Compose 2.24+) to drop the GPU reservation on CPU-only machines.
MIN_COMPOSE="2.24.0"
# Nano weights pinned to the snapshot tested with the pinned chatterbox
# code (api/config.py). An EMPTY value here would mean "unpinned".
NANO_REVISION="71ccd1d0081b430592cea481f4307e764e07bc64"
TURBO_REVISION="749d1c1a46eb10492095d68fbcf55691ccf137cd"
# docker/docker-install commit + SHA-256 of its install.sh (see install_docker).
DOCKER_INSTALL_COMMIT="8ad27bd3ac871feabe62f1d926c4067800c1732f"
DOCKER_INSTALL_SHA256="77f623a9f23857ebc45a50e37696fc406e3a60bda4ef17399444f792ecf8895d"

log() { printf '[xploclone] %s\n' "$*"; }
warn() { printf '[xploclone] WARNING: %s\n' "$*" >&2; }
die() { printf '[xploclone] ERROR: %s\n' "$*" >&2; exit 1; }

usage() {
  sed -n '2,43p' "$0" | sed 's/^# \{0,1\}//'
  exit 0
}

while [ $# -gt 0 ]; do
  case "$1" in
    --help|-h) usage ;;
    --cpu) MODE="cpu" ;;
    --gpu) MODE="gpu" ;;
    --lan) LAN=1 ;;
    --yes|-y) ASSUME_YES=1 ;;
    --check-only) CHECK_ONLY=1 ;;
    --dry-run) DRY_RUN=1 ;;
    --reset-password) RESET_PASSWORD=1 ;;
    --urdu) URDU=1 ;;
    --no-urdu) URDU=0 ;;
    --engines)
      [ $# -ge 2 ] || die "$1 needs a list, e.g. --engines qwen3-tts"
      for e in $(printf '%s' "$2" | tr ',' ' '); do
        case "$e" in
          qwen3-tts|qwen|qwen3-tts-1.7b) QWEN=1 ;;
          urdu|omnivoice) URDU=1 ;;
          chatterbox|chatterbox-nano|chatterbox-turbo) ;;  # always installed
          *) die "Unknown engine: $e (known: qwen3-tts, urdu)" ;;
        esac
      done
      shift ;;
    --no-qwen) QWEN=0 ;;
    --engine-en)
      [ $# -ge 2 ] || die "$1 needs an engine id"
      case "$2" in
        chatterbox-nano|chatterbox-turbo|qwen3-tts-1.7b) ENGINE_EN="$2" ;;
        default) ENGINE_EN="-" ;;
        *) die "Unknown English engine: $2 (chatterbox-nano, chatterbox-turbo, qwen3-tts-1.7b, default)" ;;
      esac
      shift ;;
    --voice|--voice-us)
      [ $# -ge 2 ] || die "$1 needs a file path"
      VOICE_US="$2"; shift ;;
    --voice-gb)
      [ $# -ge 2 ] || die "$1 needs a file path"
      VOICE_GB="$2"; shift ;;
    *) die "Unknown argument: $1 (try: bash install.sh --help)" ;;
  esac
  shift
done

# --- helpers ---------------------------------------------------------------
SUDO=""
if [ "$(id -u)" -ne 0 ]; then
  if command -v sudo >/dev/null 2>&1; then SUDO="sudo"; fi
fi

confirm() { # $1 = question; default yes
  if [ "$ASSUME_YES" -eq 1 ]; then return 0; fi
  if [ ! -t 0 ]; then
    die "$1 — no terminal to ask on. Re-run with --yes to answer yes."
  fi
  local answer
  read -r -p "[xploclone] $1 [Y/n] " answer
  case "${answer:-y}" in y|Y|yes|YES) return 0 ;; *) return 1 ;; esac
}

hex_secret() { # $1 = bytes
  if command -v python3 >/dev/null 2>&1; then
    python3 -c "import secrets; print(secrets.token_hex($1))"
  elif command -v openssl >/dev/null 2>&1; then
    openssl rand -hex "$1"
  else
    head -c "$1" /dev/urandom | od -An -tx1 | tr -d ' \n'
    echo
  fi
}

sha256_hex() { # $1 = plaintext (via printf to stdin, never on a command line)
  if command -v sha256sum >/dev/null 2>&1; then
    printf '%s' "$1" | sha256sum | cut -d' ' -f1
  else
    printf '%s' "$1" | shasum -a 256 | cut -d' ' -f1
  fi
}

version_ge() { # $1 >= $2 (dotted versions)
  [ "$(printf '%s\n%s\n' "$2" "$1" | sort -V | head -n1)" = "$2" ]
}

set_env_key() { # $1 = key, $2 = value — replace or append in .env (non-secrets only)
  if grep -q "^$1=" .env; then
    sed -i "s|^$1=.*|$1=$2|" .env
  else
    printf '%s=%s\n' "$1" "$2" >> .env
  fi
}

OS_NAME="$(uname -s)"
if [ -r /etc/os-release ]; then
  # shellcheck disable=SC1091
  . /etc/os-release
  OS_NAME="${PRETTY_NAME:-$OS_NAME}"
fi

pkg_install() { # best-effort host package install (curl etc.)
  if command -v apt-get >/dev/null 2>&1; then
    $SUDO apt-get update -qq && $SUDO apt-get install -y -qq "$@"
  elif command -v dnf >/dev/null 2>&1; then
    $SUDO dnf install -y -q "$@"
  elif command -v yum >/dev/null 2>&1; then
    $SUDO yum install -y -q "$@"
  else
    return 1
  fi
}

# --- preflight -------------------------------------------------------------
log "Preflight checks (repo: $REPO_DIR)"
log "OS: $OS_NAME"
if command -v systemd-detect-virt >/dev/null 2>&1; then
  VIRT="$(systemd-detect-virt 2>/dev/null || true)"
  [ -n "$VIRT" ] && [ "$VIRT" != "none" ] && log "Virtual machine: $VIRT"
fi
CPU_CORES="$(nproc 2>/dev/null || sysctl -n hw.ncpu 2>/dev/null || echo 0)"
log "CPU cores: $CPU_CORES"
[ "$CPU_CORES" -ge 4 ] 2>/dev/null || warn "Fewer than 4 CPU cores — CPU mode will be slow (docs/PC-REQUIREMENTS.md: 4 minimum, 8 recommended)."
if [ -r /proc/meminfo ]; then
  MEM_GB="$(awk '/^MemTotal:/ {printf "%d", ($2 + 524288) / 1048576}' /proc/meminfo)"
  log "RAM: ${MEM_GB} GB"
  [ "$MEM_GB" -ge 8 ] || warn "Less than 8 GB RAM — the model may fail to load (8 GB minimum, 16 GB recommended)."
fi
DISK_GB="$(df -Pk "$REPO_DIR" 2>/dev/null | awk 'NR==2 {printf "%d", $4 / 1048576}')"
if [ -n "$DISK_GB" ]; then
  log "Disk free here: ${DISK_GB} GB"
  [ "$DISK_GB" -ge 10 ] || warn "Less than 10 GB free disk — the images + model need about 10 GB."
fi
HAS_AVX2=1
if [ -r /proc/cpuinfo ]; then
  if grep -qw avx2 /proc/cpuinfo; then
    log "CPU vector instructions: AVX2 available"
  else
    HAS_AVX2=0
    CPU_MODEL="$(grep -m1 'model name' /proc/cpuinfo | cut -d: -f2- | sed 's/^ *//')"
    warn "The CPU does not show AVX2 (${CPU_MODEL:-unknown CPU}). Measured (2 vCPUs, 2026-12-03): Urdu is 3.6-3.8x slower without it. If the HOST CPU is Haswell (2013) or newer, ESXi's EVC mode may be hiding it: raise the VM's EVC mode or turn EVC off for this VM, then reboot. If the host CPU is older (e.g. a Xeon W3680 / Westmere), it has no AVX at all and no setting can add it - only newer hardware (or a GPU) helps."
  fi
fi

HAS_GPU=0
if command -v nvidia-smi >/dev/null 2>&1 && nvidia-smi -L >/dev/null 2>&1; then
  HAS_GPU=1
  log "NVIDIA GPU detected:"
  nvidia-smi -L | sed 's/^/[xploclone]   /'
else
  log "No NVIDIA GPU detected."
fi
if [ "$MODE" = "auto" ]; then
  if [ "$HAS_GPU" -eq 1 ]; then MODE="gpu"; else MODE="cpu"; fi
  log "Mode auto-detected: $MODE"
else
  log "Mode: $MODE (explicit)"
fi
if [ "$MODE" = "gpu" ] && [ "$HAS_GPU" -eq 0 ]; then
  warn "You asked for --gpu but no NVIDIA GPU was detected; the API container will fail to start. Use --cpu."
fi
if [ "$MODE" = "cpu" ]; then
  log "CPU mode: Chatterbox Nano, file generation only, no live calls (docs/PC-REQUIREMENTS.md)."
fi
# Urdu stays on across re-runs once enabled (COMPOSE_PROFILES=urdu in .env).
if [ -z "$URDU" ]; then
  if [ -f .env ] && grep -q '^COMPOSE_PROFILES=.*urdu' .env; then URDU=1; else URDU=0; fi
fi
if [ "$URDU" -eq 1 ]; then
  log "Urdu engine: on (OmniVoice — weights are CC-BY-NC, non-commercial use only)."
  [ "${MEM_GB:-0}" -ge 12 ] 2>/dev/null \
    || warn "Urdu needs about 4.5 GB RAM on top of English (${MEM_GB:-?} GB here). 12 GB+ is comfortable; with 8 GB it may run out of memory."
  [ "${DISK_GB:-0}" -ge 10 ] 2>/dev/null \
    || warn "Urdu needs about 6 GB more disk (${DISK_GB:-?} GB free here)."
fi
# Qwen3-TTS: same rule — stays on once enabled.
if [ -z "$QWEN" ]; then
  if [ -f .env ] && grep -q '^COMPOSE_PROFILES=.*qwen' .env; then QWEN=1; else QWEN=0; fi
fi
if [ "$QWEN" -eq 1 ]; then
  log "Qwen3-TTS: on (optional English engine, Apache-2.0). Chosen per job; never a fallback."
  [ "${MEM_GB:-0}" -ge 16 ] 2>/dev/null \
    || warn "Qwen3-TTS needs ~9 GB free RAM while it works (${MEM_GB:-?} GB here). It refuses to load, with that reason, when memory is short — e.g. while the Urdu engine holds its memory. 16 GB+ is comfortable."
  [ "${DISK_GB:-0}" -ge 12 ] 2>/dev/null \
    || warn "Qwen3-TTS needs about 8 GB more disk (${DISK_GB:-?} GB free here)."
fi
if [ "$ENGINE_EN" = "qwen3-tts-1.7b" ] && [ "$QWEN" -ne 1 ]; then
  die "--engine-en qwen3-tts-1.7b needs the engine installed: add --engines qwen3-tts"
fi
if [ "$MODE" = "cpu" ]; then
  COMPOSE_FILES="-f docker-compose.yml -f docker-compose.cpu.yml"
else
  COMPOSE_FILES="-f docker-compose.yml"
fi

# Voice files are checked before anything is installed or started.
check_voice_file() { # $1 = path
  if [ ! -f "$1" ]; then
    die "Voice file not found on this machine: $1
  Copy it here first. From the PC that has the file:
      scp \"$(basename "$1")\" $(id -un)@$(hostname -I 2>/dev/null | awk '{print $1}'):~/
  then re-run this command. (Or install now without --voice and add the voice later.)"
  fi
  case "$(basename "$1")" in
    AUD-20261023*)
      die "Refusing $1: the AUD-20261023 recordings are other people (Fatma, Paul Vincent). Only clone the owner's own voice." ;;
  esac
}
[ -z "$VOICE_US" ] || check_voice_file "$VOICE_US"
[ -z "$VOICE_GB" ] || check_voice_file "$VOICE_GB"

# --- Docker ----------------------------------------------------------------
DOCKER=""
find_docker() {
  DOCKER=""
  command -v docker >/dev/null 2>&1 || return 1
  if docker info >/dev/null 2>&1; then
    DOCKER="docker"
  elif [ -n "$SUDO" ] && $SUDO docker info >/dev/null 2>&1; then
    DOCKER="$SUDO docker"   # this user is not in the docker group (yet)
  else
    return 1
  fi
}

install_docker() {
  case "$OS_NAME" in Darwin*)
    die "On macOS install Docker Desktop first (https://docs.docker.com/desktop/), start it, then re-run." ;;
  esac
  if [ "$(id -u)" -ne 0 ] && [ -z "$SUDO" ]; then
    die "Docker is missing and sudo is not available. Install Docker as root (https://docs.docker.com/engine/install/), then re-run."
  fi
  local script got
  script="$(mktemp)"
  # Docker's official install script (the one get.docker.com serves), PINNED
  # to a commit of docker/docker-install and checked against its SHA-256
  # (audit P2, 2026-12-03): get.docker.com changes without notice and was
  # run unverified as root. Pinned 2026-12-03; supports Debian 13 (trixie).
  log "Downloading Docker's official install script (docker-install @ ${DOCKER_INSTALL_COMMIT:0:7})..."
  curl -fsSL "https://raw.githubusercontent.com/docker/docker-install/$DOCKER_INSTALL_COMMIT/install.sh" -o "$script" \
    || die "Could not download Docker's install script (check the VM's internet access / proxy)."
  if command -v sha256sum >/dev/null 2>&1; then got="$(sha256sum "$script" | cut -d' ' -f1)"
  else got="$(shasum -a 256 "$script" | cut -d' ' -f1)"; fi
  if [ "$got" != "$DOCKER_INSTALL_SHA256" ]; then
    rm -f "$script"
    die "Docker's install script did not match its pinned checksum — not running it. Install Docker manually: https://docs.docker.com/engine/install/"
  fi
  log "Installing Docker Engine + Compose plugin (this takes a few minutes)..."
  $SUDO sh "$script" || die "Docker install failed. See the output above, or install manually: https://docs.docker.com/engine/install/"
  rm -f "$script"
  if command -v systemctl >/dev/null 2>&1; then
    $SUDO systemctl enable --now docker >/dev/null 2>&1 || true
  fi
  if [ "$(id -u)" -ne 0 ]; then
    $SUDO usermod -aG docker "$(id -un)" 2>/dev/null \
      && log "Added $(id -un) to the docker group (takes effect at your next login; this run uses sudo)."
  fi
}

if [ "$CHECK_ONLY" -eq 0 ] && [ "$DRY_RUN" -eq 0 ]; then
  # curl is needed for the health checks and the Docker install script.
  if ! command -v curl >/dev/null 2>&1; then
    log "Installing curl..."
    pkg_install curl ca-certificates || die "curl is missing and could not be installed. Install curl, then re-run."
  fi
  if ! find_docker; then
    if command -v docker >/dev/null 2>&1; then
      # Installed but not reachable: the daemon may simply be stopped.
      if command -v systemctl >/dev/null 2>&1; then
        $SUDO systemctl start docker >/dev/null 2>&1 || true
      fi
      find_docker || die "Docker is installed but not running or not accessible. Try: sudo systemctl start docker"
    else
      warn "Docker is not installed."
      confirm "Install Docker now?" || die "Docker is required. Install it (https://docs.docker.com/engine/install/), then re-run."
      install_docker
      find_docker || die "Docker was installed but is not reachable. Reboot the VM, then re-run: bash install.sh"
    fi
  fi
  log "Docker: $($DOCKER --version)"
  if ! $DOCKER compose version >/dev/null 2>&1; then
    warn "The Docker Compose plugin is missing."
    if confirm "Install the Compose plugin now?"; then
      pkg_install docker-compose-plugin || pkg_install docker-compose-v2 \
        || die "Could not install the Compose plugin. See https://docs.docker.com/compose/install/linux/"
    else
      die "Docker Compose is required."
    fi
  fi
  COMPOSE_VERSION="$($DOCKER compose version --short 2>/dev/null | sed 's/^v//')"
  log "Compose: $COMPOSE_VERSION"
  version_ge "$COMPOSE_VERSION" "$MIN_COMPOSE" \
    || die "Docker Compose $COMPOSE_VERSION is too old (need $MIN_COMPOSE+). Update Docker: https://docs.docker.com/engine/install/"
  COMPOSE="$DOCKER compose $COMPOSE_FILES"
else
  if command -v docker >/dev/null 2>&1; then
    log "Docker: $(docker --version 2>/dev/null || echo installed)"
  else
    log "Docker: not installed (a real run would offer to install it)."
  fi
  COMPOSE="docker compose $COMPOSE_FILES"
fi

if [ "$CHECK_ONLY" -eq 1 ]; then
  log "check-only: all checks above are the result. Nothing was changed."
  exit 0
fi
if [ "$DRY_RUN" -eq 1 ]; then
  log "[dry-run] would create .env with fresh secrets (if missing), then run: $COMPOSE up --build -d"
  [ "$LAN" -eq 1 ] && log "[dry-run] --lan: the web UI would listen on all interfaces, port 3000"
  [ -n "$VOICE_US" ] && log "[dry-run] would convert $VOICE_US -> api/reference/mubashir-en-us.wav"
  [ -n "$VOICE_GB" ] && log "[dry-run] would convert $VOICE_GB -> api/reference/mubashir-en-gb.wav"
  log "[dry-run] nothing was changed."
  exit 0
fi

# --- .env ------------------------------------------------------------------
WEB_PASSWORD=""
if [ ! -f .env ]; then
  log "Creating .env with fresh random secrets (never shipped in the repo)..."
  API_KEY="$(hex_secret 32)"
  API_KEY_HASH="$(sha256_hex "$API_KEY")"
  WEB_PASSWORD="$(hex_secret 8)"
  WEB_PASSWORD_HASH="$(sha256_hex "$WEB_PASSWORD")"
  SESSION_SECRET="$(hex_secret 32)"
  if [ "$MODE" = "cpu" ]; then
    ENGINE="nano"; DEVICE="cpu"; THREADS="$CPU_CORES"
  else
    ENGINE="turbo"; DEVICE="cuda"; THREADS="0"
  fi
  ( umask 077; cat > .env <<EOF
# XploClone — generated by install.sh on $(date -u +%Y-%m-%d). NEVER commit .env.
# API key (plaintext, server-side proxy only) — keep this file private.
XPLOCLONE_API_KEY=$API_KEY
XPLOCLONE_API_KEY_HASH=$API_KEY_HASH
XPLOCLONE_DEVICE=$DEVICE
XPLOCLONE_ENGINE=$ENGINE
XPLOCLONE_TORCH_THREADS=$THREADS
XPLOCLONE_REF_DIR=api/reference
XPLOCLONE_CHATTERBOX_REVISION=$TURBO_REVISION
XPLOCLONE_CHATTERBOX_NANO_REVISION=$NANO_REVISION
XPLOCLONE_RATE_LIMIT_PER_MIN=60
XPLOCLONE_QUEUE_MAX=10
XPLOCLONE_MAX_CHARS=5000
XPLOCLONE_API_URL=http://localhost:8000
XPLOCLONE_WEB_PASSWORD_HASH=$WEB_PASSWORD_HASH
XPLOCLONE_WEB_SESSION_SECRET=$SESSION_SECRET
XPLOCLONE_WEB_BIND=127.0.0.1
XPLOCLONE_WEB_COOKIE_SECURE=1
EOF
  )
  chmod 600 .env
  log ".env created (mode 600)."
else
  log ".env already exists — keeping its secrets."
  # Older installers wrote an EMPTY Nano pin, which silently unpins the
  # model download. Fill it in (not a secret).
  if grep -q '^XPLOCLONE_CHATTERBOX_NANO_REVISION=$' .env; then
    set_env_key XPLOCLONE_CHATTERBOX_NANO_REVISION "$NANO_REVISION"
    log "Filled in the pinned Nano model revision in .env."
  fi
  # CPU mode: follow the VM's current core count, so adding vCPUs later
  # takes effect on the next re-run (it was frozen at first install).
  if [ "$MODE" = "cpu" ] && [ "$CPU_CORES" -gt 0 ] 2>/dev/null; then
    set_env_key XPLOCLONE_TORCH_THREADS "$CPU_CORES"
  fi
fi
if [ "$RESET_PASSWORD" -eq 1 ] && [ -z "$WEB_PASSWORD" ]; then
  WEB_PASSWORD="$(hex_secret 8)"
  set_env_key XPLOCLONE_WEB_PASSWORD_HASH "$(sha256_hex "$WEB_PASSWORD")"
  log "Web password reset."
fi
# Compose profiles: one per optional engine container.
PROFILES=""
[ "$URDU" -eq 1 ] && PROFILES="urdu"
[ "$QWEN" -eq 1 ] && PROFILES="${PROFILES:+$PROFILES,}qwen"
if [ -n "$PROFILES" ] || { [ -f .env ] && grep -q '^COMPOSE_PROFILES=.' .env; }; then
  set_env_key COMPOSE_PROFILES "$PROFILES"
fi
if [ "$URDU" -eq 1 ]; then
  set_env_key XPLOCLONE_URDU_URL http://urdu:8001
  set_env_key XPLOCLONE_URDU_THREADS "$CPU_CORES"
  # Decoding steps: 8 halves the time on a small CPU for a small loss in
  # similarity (measured 2026-12-03, 2 vCPUs without AVX2: 358 s -> 173 s
  # for a 3.6 s sentence; similarity 0.78 -> 0.74; Whisper still exact).
  if [ "${CPU_CORES:-0}" -le 2 ] || [ "$HAS_AVX2" -eq 0 ]; then
    set_env_key XPLOCLONE_URDU_STEPS 8
    log "Urdu: small CPU or no AVX2 — using 8 decoding steps (about 2x faster)."
  else
    set_env_key XPLOCLONE_URDU_STEPS 16
  fi
  # Shared secret API <-> Urdu container (audit P2); kept if already set.
  # Appended with the printf builtin, never via sed on a command line.
  if ! grep -q '^XPLOCLONE_URDU_TOKEN=..' .env; then
    sed -i '/^XPLOCLONE_URDU_TOKEN=/d' .env
    printf 'XPLOCLONE_URDU_TOKEN=%s\n' "$(hex_secret 32)" >> .env
  fi
elif [ -f .env ] && grep -q '^XPLOCLONE_URDU_URL=.' .env; then
  set_env_key XPLOCLONE_URDU_URL ""
  log "Urdu engine turned off."
  $COMPOSE --profile urdu stop urdu >/dev/null 2>&1 || true
  $COMPOSE --profile urdu rm -f urdu >/dev/null 2>&1 || true
fi
if [ "$QWEN" -eq 1 ]; then
  set_env_key XPLOCLONE_QWEN_URL http://qwen:8002
  set_env_key XPLOCLONE_QWEN_THREADS "$CPU_CORES"
  if ! grep -q '^XPLOCLONE_QWEN_TOKEN=..' .env; then
    sed -i '/^XPLOCLONE_QWEN_TOKEN=/d' .env
    printf 'XPLOCLONE_QWEN_TOKEN=%s\n' "$(hex_secret 32)" >> .env
  fi
elif [ -f .env ] && grep -q '^XPLOCLONE_QWEN_URL=.' .env; then
  set_env_key XPLOCLONE_QWEN_URL ""
  log "Qwen3-TTS turned off."
  $COMPOSE --profile qwen stop qwen >/dev/null 2>&1 || true
  $COMPOSE --profile qwen rm -f qwen >/dev/null 2>&1 || true
  if grep -q '^XPLOCLONE_ENGINE_EN=qwen' .env; then
    set_env_key XPLOCLONE_ENGINE_EN ""
    log "Default English engine is Chatterbox again."
  fi
fi
case "$ENGINE_EN" in
  "") ;;
  -) set_env_key XPLOCLONE_ENGINE_EN "" ;;
  *) set_env_key XPLOCLONE_ENGINE_EN "$ENGINE_EN"; log "Default English engine: $ENGINE_EN" ;;
esac
if [ "$LAN" -eq 1 ]; then
  set_env_key XPLOCLONE_WEB_BIND 0.0.0.0
  # Plain http on the LAN: browsers drop Secure cookies there (login loop).
  set_env_key XPLOCLONE_WEB_COOKIE_SECURE 0
  # HTTPS on port 3443 for the Record page (browsers allow the microphone
  # only over https): one site per IPv4 address of this machine.
  # LAN addresses only: Docker's own bridges (docker0, br-*) are skipped.
  LAN_IPS=""
  if command -v ip >/dev/null 2>&1; then
    LAN_IPS="$(ip -4 -o addr show scope global 2>/dev/null \
      | awk '$2 !~ /^(docker|br-|veth|virbr)/ {split($4, a, "/"); print a[1]}')"
  fi
  [ -n "$LAN_IPS" ] || LAN_IPS="$(hostname -I 2>/dev/null)"
  HTTPS_SITES="https://localhost:3443"
  for ip in $LAN_IPS; do
    case "$ip" in *:*|127.*) ;; *) HTTPS_SITES="$HTTPS_SITES, https://$ip:3443" ;; esac
  done
  set_env_key XPLOCLONE_HTTPS_SITES "$HTTPS_SITES"
  # Browsers send no server name for a bare IP: Caddy then uses this one
  # (owner report 2026-12-07: "tlsv1 alert internal error" without it).
  # The address of the default route = the IP other PCs use.
  MAIN_IP="$(ip -4 route get 1.1.1.1 2>/dev/null | awk '{for (i = 1; i < NF; i++) if ($i == "src") print $(i + 1)}')"
  [ -n "$MAIN_IP" ] || MAIN_IP="$(echo "$LAN_IPS" | awk '{print $1}')"
  set_env_key XPLOCLONE_HTTPS_DEFAULT_SNI "${MAIN_IP:-localhost}"
  log "--lan: the web UI will listen on all network interfaces (http :3000, https :3443). The API stays on 127.0.0.1."
fi

mkdir -p api/reference
touch api/reference/.gitkeep 2>/dev/null || true
# The API container runs as its own user (uid 10001) and writes this
# folder when you upload a recording in the web UI (Voices page). Only
# that user (and root) can read your recordings.
$SUDO chown -R 10001:10001 api/reference
$SUDO chmod 0770 api/reference

# --- build + start -----------------------------------------------------------
log "Building and starting ($MODE mode). The first build downloads ~3 GB and can take 10-20 minutes..."
[ "$URDU" -eq 1 ] && log "  + Urdu engine image (another ~3 GB to download and build)."
[ "$QWEN" -eq 1 ] && log "  + Qwen3-TTS image (~3 GB); its 4.3 GB of weights download at the first Qwen job."
$COMPOSE up --build -d
# Old build layers pile up with every rebuild; free them when disk is low.
FREE_GB="$(df -Pk "$REPO_DIR" 2>/dev/null | awk 'NR==2 {printf "%d", $4 / 1048576}')"
if [ -n "$FREE_GB" ] && [ "$FREE_GB" -lt 5 ]; then
  log "Low disk (${FREE_GB} GB free): removing Docker build cache (images are kept)..."
  $DOCKER builder prune -af >/dev/null 2>&1 || true
fi

log "Waiting for the API at http://127.0.0.1:8000/health ..."
API_UP=0
for _ in $(seq 1 60); do
  if curl -fsS http://127.0.0.1:8000/health >/dev/null 2>&1; then API_UP=1; break; fi
  sleep 3
done
[ "$API_UP" -eq 1 ] || die "The API did not answer within 3 minutes. Check: $COMPOSE logs api"
log "API is up."

engine_state() {
  curl -fsS http://127.0.0.1:8000/health 2>/dev/null \
    | grep -o '"engine_state":"[a-z_]*"' | cut -d'"' -f4
}
if [ "$MODE" = "cpu" ]; then
  log "Downloading + loading the voice model in the background (first run: ~1 GB; up to 20 minutes)..."
  STATE=""; FAILED_AT=0
  for i in $(seq 1 240); do
    STATE="$(engine_state || true)"
    [ "$STATE" = "loaded" ] && break
    if [ "$STATE" = "failed" ]; then
      if [ "$FAILED_AT" -eq 0 ]; then
        FAILED_AT=$i
        warn "Loading the voice model failed. Errors from the API log:"
        $COMPOSE logs --no-log-prefix api 2>/dev/null | grep '"level": "ERROR"' | tail -3 >&2 || true
        log "The API retries automatically for about 8 minutes — waiting..."
      elif [ $(( (i - FAILED_AT) * 5 )) -ge 480 ]; then
        break  # retries exhausted
      fi
    fi
    [ $((i % 6)) -eq 0 ] && log "  still ${STATE:-starting} ($((i * 5)) s)..."
    sleep 5
  done
  case "$STATE" in
    loaded) log "Voice model loaded." ;;
    failed)
      warn "The voice model could not be loaded. A network error means the VM cannot reach huggingface.co. After fixing the cause: $COMPOSE restart api" ;;
    *) warn "The model is still loading — it will be ready shortly. Check: curl -s http://127.0.0.1:8000/health" ;;
  esac
fi

if [ "$URDU" -eq 1 ]; then
  log "Downloading + loading the Urdu engine (first run: ~2.5 GB; can take 30 minutes)..."
  USTATE=""
  for i in $(seq 1 360); do
    USTATE="$(curl -fsS http://127.0.0.1:8000/health 2>/dev/null | grep -o '"ur":"[a-z_]*"' | cut -d'"' -f4 || true)"
    [ "$USTATE" = "loaded" ] && break
    [ $((i % 12)) -eq 0 ] && log "  Urdu engine still ${USTATE:-starting} ($((i * 5)) s)..."
    sleep 5
  done
  if [ "$USTATE" = "loaded" ]; then
    log "Urdu engine loaded. Add your voice for Urdu: web UI → Voices → Urdu card (5-20 s clip + what you say in it)."
  else
    warn "The Urdu engine is not ready yet (state: ${USTATE:-unknown}). It keeps loading in the background; check the Health page. Logs: $COMPOSE logs urdu"
    $COMPOSE logs --no-log-prefix --tail 5 urdu 2>/dev/null | grep -iE "error|failed" >&2 || true
  fi
fi

# --- reference clips ---------------------------------------------------------
add_voice() { # $1 = source file, $2 = voice id
  # Uploaded through the API, exactly like the Voices page: the recording is
  # added to the voice's recordings and the best one is used automatically
  # (writing the reference file directly would bypass that and be
  # overwritten by the next upload in the web UI).
  local key resp code
  key="$(grep '^XPLOCLONE_API_KEY=' .env | cut -d= -f2-)"
  log "Adding $(basename "$1") as a recording for $2..."
  resp="$(curl -sS -w '\n%{http_code}' -X PUT --max-time 300 \
    -H "Authorization: Bearer $key" -H "X-Own-Voice-Confirmed: true" \
    -H "X-Upload-Filename: $(basename "$1")" -H "Content-Type: application/octet-stream" \
    --data-binary @"$1" "http://127.0.0.1:8000/v1/voices/$2/reference" 2>/dev/null || true)"
  code="${resp##*$'\n'}"
  if [ "$code" = "200" ]; then
    log "Added ($(printf '%s' "$resp" | grep -o '"duration_s": *[0-9.]*' | head -1 | grep -o '[0-9.]*$') s, quality $(printf '%s' "$resp" | grep -o '"quality": *[0-9.]*' | head -1 | grep -o '[0-9.]*$')/100). See and manage it on the Voices page."
  else
    warn "Could not add $1 (HTTP ${code:-?}): $(printf '%s' "$resp" | grep -o '"message": *"[^"]*"' | head -1)"
  fi
}
[ -z "$VOICE_US" ] || add_voice "$VOICE_US" mubashir-en-us
[ -z "$VOICE_GB" ] || add_voice "$VOICE_GB" mubashir-en-gb

# --- self-test ---------------------------------------------------------------
# One real synthesis through POST /v1/tts (the same queue as every other
# request): proves the voice works, and absorbs the one-time warm-up of the
# first generation after a start (~20 s measured on 4 CPU cores), so the
# first click in the web UI is not the slow one.
self_test() { # $1 = voice id
  local key out stats code seconds bytes
  key="$(grep '^XPLOCLONE_API_KEY=' .env | cut -d= -f2-)"
  out="$(mktemp)"
  log "Self-test: synthesising one sentence with $1 (first one after a start is slow)..."
  stats="$(curl -sS -o "$out" -w '%{http_code} %{time_total}' --max-time 600 \
    -H "Authorization: Bearer $key" -H "Content-Type: application/json" \
    -d "{\"voice_id\":\"$1\",\"text\":\"Hello. This is a quick test of the voice.\",\"format\":\"wav\"}" \
    http://127.0.0.1:8000/v1/tts 2>/dev/null || echo "000 0")"
  code="${stats%% *}"; seconds="${stats##* }"
  bytes="$(wc -c < "$out" | tr -d ' ')"
  rm -f "$out"
  if [ "$code" = "200" ] && [ "$bytes" -gt 44 ]; then
    # 24 kHz, 16-bit mono WAV: 48,000 bytes per second after the 44-byte header.
    log "Self-test passed: $(awk -v b="$bytes" 'BEGIN {printf "%.1f", (b - 44) / 48000}') s of audio in ${seconds%.*} s."
  else
    warn "Self-test failed (HTTP $code). Check: $COMPOSE logs api"
  fi
}
SELF_TESTED=0
for v in mubashir-en-us mubashir-en-gb; do
  if [ "$SELF_TESTED" -eq 0 ] && curl -fsS http://127.0.0.1:8000/v1/voices 2>/dev/null \
      | grep -q "\"voice_id\":\"$v\"[^}]*\"status\":\"loaded\""; then
    self_test "$v"; SELF_TESTED=1
  fi
done

# --- summary -----------------------------------------------------------------
echo
log "Done. Mode: $MODE"
curl -fsS http://127.0.0.1:8000/v1/voices 2>/dev/null \
  | grep -o '"voice_id":"[a-z-]*"[^}]*"status":"[a-z]*"' \
  | sed 's/"voice_id":"\([a-z-]*\)".*"status":"\([a-z]*\)"/[xploclone]   voice \1: \2/' || true
VM_IP="$(hostname -I 2>/dev/null | awk '{print $1}')"
if [ "$LAN" -eq 1 ] || grep -q '^XPLOCLONE_WEB_BIND=0.0.0.0' .env; then
  log "Web UI (from any PC on your network): https://${VM_IP:-<this-vm-ip>}:3443/login"
  log "  (or http://${VM_IP:-<this-vm-ip>}:3000/login — but the Record page needs the https address for the microphone)"
  # Caddy's local CA root: install it on your PCs/phones to remove the
  # browser warning (docs/INSTALL.md, "HTTPS on your network").
  mkdir -p data
  for _ in 1 2 3 4 5 6 7 8 9 10; do
    if $COMPOSE cp https:/data/caddy/pki/authorities/local/root.crt data/xploclone-local-ca.crt >/dev/null 2>&1; then
      log "  Browser warning \"not trusted\" is expected the first time. To remove it, install data/xploclone-local-ca.crt on each device."
      break
    fi
    sleep 2
  done
else
  log "Web UI on this machine: http://localhost:3000/login"
  log "From another PC, either re-run with --lan, or tunnel over SSH:"
  log "    ssh -L 3000:127.0.0.1:3000 $(id -un)@${VM_IP:-<this-vm-ip>}   then open http://localhost:3000/login"
fi
log "API (this machine only): http://127.0.0.1:8000/health"
if [ -n "$WEB_PASSWORD" ]; then
  echo
  echo "  *** SAVE THIS — it is printed once and never stored in plaintext ***"
  echo "  Web UI password: $WEB_PASSWORD"
  echo
else
  log "Web password: the one printed by your first install (forgot it? bash install.sh --reset-password)."
fi
if [ -z "$VOICE_US$VOICE_GB" ] && ! curl -fsS http://127.0.0.1:8000/v1/voices 2>/dev/null | grep -q '"status":"loaded"'; then
  log "Next: add your voice — web UI → Voices → Upload your recording (or: bash install.sh --voice FILE)"
fi
log "Docs: docs/INSTALL.md, docs/USER-GUIDE.md, docs/TROUBLESHOOTING.md"
