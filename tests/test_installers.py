"""install.sh and install.ps1 must agree (audit P1-3, 2026-12-03): same pinned
model revisions as api/config.py, the same .env keys, the same guards."""

from __future__ import annotations

import re
from pathlib import Path

from api.config import NANO_REVISION_PIN, TURBO_REVISION_PIN

ROOT = Path(__file__).resolve().parents[1]
SH = (ROOT / "install.sh").read_text()
PS1 = (ROOT / "install.ps1").read_text()


def test_both_installers_pin_the_same_model_revisions_as_the_api() -> None:
    assert f'NANO_REVISION="{NANO_REVISION_PIN}"' in SH
    assert f'TURBO_REVISION="{TURBO_REVISION_PIN}"' in SH
    assert f'$NanoRevision = "{NANO_REVISION_PIN}"' in PS1
    assert f'$TurboRevision = "{TURBO_REVISION_PIN}"' in PS1


def test_both_installers_write_the_same_env_keys() -> None:
    sh_block = SH[SH.index("cat > .env <<EOF") : SH.index("\nEOF\n", SH.index("cat > .env <<EOF"))]
    sh_keys = set(re.findall(r"^(XPLOCLONE_[A-Z_]+)=", sh_block, re.M))
    ps_block = PS1[PS1.index("Write-EnvFile @(") : PS1.index("Protect-EnvFile\n")]
    ps_keys = set(re.findall(r'"(XPLOCLONE_[A-Z_]+)=', ps_block))
    assert sh_keys == ps_keys
    assert "XPLOCLONE_CHATTERBOX_NANO_REVISION=$NanoRevision" in ps_block  # never empty


def test_both_installers_refuse_the_aud_recordings_and_restrict_env() -> None:
    assert "AUD-20261023" in SH and "AUD-20261023" in PS1
    assert "chmod 600 .env" in SH
    assert "icacls .env /inheritance:r" in PS1
    assert "UTF8Encoding $false" in PS1  # no BOM on Windows PowerShell 5.1


def test_docker_install_script_is_pinned_and_checksummed() -> None:
    # audit P2: get.docker.com was piped to `sh` as root, unverified.
    commit = re.search(r'^DOCKER_INSTALL_COMMIT="([0-9a-f]{40})"$', SH, re.M)
    sha = re.search(r'^DOCKER_INSTALL_SHA256="([0-9a-f]{64})"$', SH, re.M)
    assert commit and sha
    body = SH[SH.index("install_docker() {") :]
    body = body[: body.index("\n}\n")]
    assert "https://get.docker.com" not in body
    assert "docker/docker-install/$DOCKER_INSTALL_COMMIT/install.sh" in body
    assert body.index('!= "$DOCKER_INSTALL_SHA256"') < body.index('sh "$script"')


def test_https_front_has_a_certificate_for_bare_ip_visits() -> None:
    # Owner report 2026-12-07: "tlsv1 alert internal error" on
    # https://<lan-ip>:3443 — browsers send no server name for an IP, and
    # behind Docker's port mapping Caddy could not pick a certificate.
    caddyfile = (ROOT / "deploy" / "Caddyfile").read_text()
    assert "default_sni {$XPLOCLONE_HTTPS_DEFAULT_SNI:localhost}" in caddyfile
    compose = (ROOT / "docker-compose.yml").read_text()
    assert "XPLOCLONE_HTTPS_DEFAULT_SNI: ${XPLOCLONE_HTTPS_DEFAULT_SNI:-localhost}" in compose
    assert 'set_env_key XPLOCLONE_HTTPS_DEFAULT_SNI "${MAIN_IP:-localhost}"' in SH
    assert '"XPLOCLONE_HTTPS_DEFAULT_SNI"' in PS1
