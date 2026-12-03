"""config.py — Leitura de credenciais para o Jobs Fluxo Abastecimento.

Ordem de prioridade (mesma convenção dos outros projetos DPSP):
  1. Windows Credential Manager (targets DPSP_Jobs*)
  2. .env local (jobs-fluxo-abastecimento/.env)
  3. .env dos projetos irmãos (zabbix-automacao/.env, portal-command/backend/.env)
  4. Fallback: tokens salvos pelos robôs Claro/Vivo
"""
from __future__ import annotations

import ctypes
import ctypes.wintypes as wintypes
import json
import os
from pathlib import Path
from typing import Any, Optional

APP_DIR = Path(__file__).resolve().parent

# ── Credential Manager targets ────────────────────────────────────────────────
CRED_TARGET_ZABBIX_PRIMARY = "DPSP_JobsAbastecimento_ZabbixAPI"
CRED_TARGET_ZABBIX_ROBOTS  = ("DPSP_RoboClaro_ZabbixAPI", "DPSP_RoboVivo_ZabbixAPI")
CRED_TARGET_GLPI           = "DPSP_JobsAbastecimento_GLPIAPI"

DEFAULT_ZABBIX_URL = "https://zabbix.dpsp.io/api_jsonrpc.php"
DEFAULT_GLPI_URL   = "https://integracoes-suporte.dpsp.io/"

# ── Filtro de jobs do Fluxo de Abastecimento People ───────────────────────────
# Prefixos/nomes dos hosts/triggers monitorados neste painel.
# Ajuste conforme o grupo de hosts configurado no Zabbix.
JOBS_HOST_GROUP   = "JOBS PEOPLE"           # grupo de hosts no Zabbix (tentativa primária)
JOBS_NAME_FILTERS = (                        # fallback: triggers cujo nome contém estes termos
    "DSP_", "DFSP_", "DPSP_", "INLOTSS_",
    "JOB ", "JOBS ", "ABASTECIMENTO", "PEOPLE",
    "WMS", "OMS", "NF_", "RFC_", "ESTQ",
    "VFCAGT", "DSPCRIDIA", "CONNINTE", "ATUNIFE",
)

# ── Configuração GLPI ─────────────────────────────────────────────────────────
# Categoria e grupo padrão para chamados de jobs de abastecimento
GLPI_ITILCATEGORY_ID: Optional[int] = None   # None = não força categoria; preencha com o ID real
GLPI_GROUP_ID: int = 517                      # C-DPSP-INFRA-CC (padrão do projeto)
GLPI_GROUP_NAME: str = "TECNOLOGIA > N2 > C-DPSP-INFRA-CC"
GLPI_RESPONSIBLE: str = "Wipro"


# ── Windows Credential Manager ────────────────────────────────────────────────

class _CREDENTIALW(ctypes.Structure):
    _fields_ = [
        ("Flags",              wintypes.DWORD),
        ("Type",               wintypes.DWORD),
        ("TargetName",         wintypes.LPWSTR),
        ("Comment",            wintypes.LPWSTR),
        ("LastWritten",        wintypes.FILETIME),
        ("CredentialBlobSize", wintypes.DWORD),
        ("CredentialBlob",     ctypes.POINTER(ctypes.c_ubyte)),
        ("Persist",            wintypes.DWORD),
        ("AttributeCount",     wintypes.DWORD),
        ("Attributes",         ctypes.c_void_p),
        ("TargetAlias",        wintypes.LPWSTR),
        ("UserName",           wintypes.LPWSTR),
    ]


def _advapi32():
    api = ctypes.WinDLL("advapi32", use_last_error=True)
    api.CredReadW.argtypes  = [wintypes.LPCWSTR, wintypes.DWORD, wintypes.DWORD,
                                ctypes.POINTER(ctypes.POINTER(_CREDENTIALW))]
    api.CredReadW.restype   = wintypes.BOOL
    api.CredWriteW.argtypes = [ctypes.POINTER(_CREDENTIALW), wintypes.DWORD]
    api.CredWriteW.restype  = wintypes.BOOL
    api.CredFree.argtypes   = [ctypes.c_void_p]
    api.CredFree.restype    = None
    return api


def read_credman(target: str) -> Optional[tuple[str, str]]:
    """Lê (meta_url, secret) do Windows Credential Manager. Retorna None se não encontrar."""
    if os.name != "nt":
        return None
    try:
        api = _advapi32()
        ptr = ctypes.POINTER(_CREDENTIALW)()
        if not api.CredReadW(target, 1, 0, ctypes.byref(ptr)):
            return None
        try:
            cred = ptr.contents
            raw_user = cred.UserName or ""
            meta_url = ""
            try:
                meta = json.loads(raw_user)
                if isinstance(meta, dict):
                    meta_url = str(meta.get("api_url") or meta.get("url") or "").strip()
            except Exception:
                meta_url = raw_user.strip()
            secret = ""
            if cred.CredentialBlob and cred.CredentialBlobSize > 0:
                blob = ctypes.string_at(cred.CredentialBlob, cred.CredentialBlobSize)
                try:
                    secret = blob.decode("utf-16-le").strip()
                except UnicodeDecodeError:
                    secret = blob.decode("utf-8", errors="replace").strip()
            return (meta_url, secret) if secret else None
        finally:
            api.CredFree(ptr)
    except Exception:
        return None


def save_credman(target: str, url: str, secret: str, comment: str = "DPSP Jobs Abastecimento") -> None:
    """Salva (url, secret) no Windows Credential Manager."""
    if os.name != "nt":
        raise RuntimeError("Credential Manager disponível apenas no Windows.")
    blob_bytes = secret.encode("utf-16-le")
    buf = (ctypes.c_ubyte * len(blob_bytes))(*blob_bytes)
    cred = _CREDENTIALW()
    cred.Flags = 0
    cred.Type  = 1   # CRED_TYPE_GENERIC
    cred.TargetName         = target
    cred.Comment            = comment
    cred.CredentialBlobSize = len(blob_bytes)
    cred.CredentialBlob     = buf
    cred.Persist            = 2  # CRED_PERSIST_LOCAL_MACHINE
    cred.UserName           = json.dumps({"api_url": url}, ensure_ascii=False)
    api = _advapi32()
    if not api.CredWriteW(ctypes.byref(cred), 0):
        err = ctypes.get_last_error()
        raise RuntimeError(f"Falha ao salvar credencial (código {err}).")


# ── Parser de .env ────────────────────────────────────────────────────────────

def _parse_dotenv(path: Path) -> dict[str, str]:
    out: dict[str, str] = {}
    if not path.is_file():
        return out
    try:
        for raw in path.read_text(encoding="utf-8", errors="replace").splitlines():
            line = raw.strip()
            if not line or line.startswith("#") or "=" not in line:
                continue
            k, _, v = line.partition("=")
            out[k.strip()] = v.strip().strip('"').strip("'")
    except OSError:
        pass
    return out


def _env_candidates() -> list[Path]:
    """Retorna caminhos .env a pesquisar (projeto próprio + irmãos)."""
    candidates = [APP_DIR / ".env"]
    # Projetos irmãos: sobe até 3 níveis e procura pasta launcher
    for levels_up in range(1, 4):
        base = APP_DIR
        for _ in range(levels_up):
            base = base.parent
        candidates.append(base / "zabbix-automacao" / ".env")
        candidates.append(base / "portal-command" / "backend" / ".env")
        for sub in ("apps", "automacoes", "integracoes"):
            candidates.append(base / sub / "zabbix-automacao" / ".env")
            candidates.append(base / sub / "portal-command" / "backend" / ".env")
    return candidates


# ── resolve_zabbix_config ─────────────────────────────────────────────────────

def resolve_zabbix_config() -> dict[str, Any]:
    """Resolve URL+token do Zabbix (CredMan > .env local > .env irmãos > robôs)."""
    url        = os.environ.get("ZABBIX_URL", "").strip()
    token      = os.environ.get("ZABBIX_TOKEN", "").strip()
    verify_ssl = os.environ.get("ZABBIX_VERIFY_SSL", "true").lower() not in {"0", "false", "no"}
    source     = "env" if token else ""

    # 1) CredMan próprio
    cred = read_credman(CRED_TARGET_ZABBIX_PRIMARY)
    if cred and cred[1]:
        url, token, source = cred[0] or url, cred[1], f"CredMan ({CRED_TARGET_ZABBIX_PRIMARY})"

    # 2) .env locais
    if not token:
        for env_path in _env_candidates():
            vals = _parse_dotenv(env_path)
            if not url:   url   = vals.get("ZABBIX_URL", "")
            if not token: token = vals.get("ZABBIX_TOKEN", "")
            if token:
                source = f".env ({env_path.parent.name})"
                break
            if "ZABBIX_VERIFY_SSL" in vals:
                verify_ssl = vals["ZABBIX_VERIFY_SSL"].lower() not in {"0", "false", "no"}

    # 3) Fallback robôs
    if not token:
        for target in CRED_TARGET_ZABBIX_ROBOTS:
            cred = read_credman(target)
            if cred and cred[1]:
                url   = url or cred[0]
                token = cred[1]
                source = f"CredMan ({target})"
                break

    url = url or DEFAULT_ZABBIX_URL
    return {"url": url, "token": token, "verify_ssl": verify_ssl,
            "configured": bool(url and token), "source": source or "não configurado"}


# ── resolve_glpi_config ───────────────────────────────────────────────────────

def resolve_glpi_config() -> dict[str, Any]:
    """Resolve URL+tokens do GLPI (CredMan > .env local > .env irmãos)."""
    url        = os.environ.get("GLPI_URL", "").strip()
    user_token = os.environ.get("GLPI_USER_TOKEN", "").strip()
    app_token  = os.environ.get("GLPI_APP_TOKEN", "").strip()
    source     = "env" if user_token else ""

    # 1) CredMan próprio (armazena user_token no blob, url no UserName)
    cred = read_credman(CRED_TARGET_GLPI)
    if cred and cred[1]:
        url, user_token, source = cred[0] or url, cred[1], f"CredMan ({CRED_TARGET_GLPI})"

    # 2) .env locais
    if not user_token:
        for env_path in _env_candidates():
            vals = _parse_dotenv(env_path)
            if not url:        url        = vals.get("GLPI_URL", "")
            if not user_token: user_token = vals.get("GLPI_USER_TOKEN") or vals.get("GLPI", "")
            if not app_token:  app_token  = vals.get("GLPI_APP_TOKEN", "")
            if user_token:
                source = f".env ({env_path.parent.name})"
                break

    url = url or DEFAULT_GLPI_URL
    return {"url": url, "user_token": user_token, "app_token": app_token,
            "configured": bool(url and user_token), "source": source or "não configurado"}
