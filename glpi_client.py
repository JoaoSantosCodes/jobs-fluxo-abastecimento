"""glpi_client.py — Cliente GLPI REST para abertura de chamados de jobs.

Baseado no glpi_client.py do zabbix-automacao, adaptado para stdlib (sem requests).
"""
from __future__ import annotations

import json
import ssl
import threading
import time
import urllib.error
import urllib.request
from typing import Any, Optional

from config import (
    GLPI_GROUP_ID, GLPI_GROUP_NAME, GLPI_ITILCATEGORY_ID, GLPI_RESPONSIBLE,
    resolve_glpi_config,
)


class GLPIError(RuntimeError):
    pass


class GLPIClient:
    STATUS_MAP = {
        1: "Novo", 2: "Em atendimento (atribuído)", 3: "Em atendimento (planejado)",
        4: "Pendente", 5: "Solucionado", 6: "Fechado",
    }

    def __init__(self, url: Optional[str] = None, user_token: Optional[str] = None,
                 app_token: Optional[str] = None, verify_ssl: bool = False) -> None:
        cfg = resolve_glpi_config()
        self.base_url   = (url or cfg["url"]).rstrip("/") + "/"
        self.user_token = user_token or cfg["user_token"]
        self.app_token  = app_token  or cfg["app_token"]
        self.verify_ssl = verify_ssl
        self.session_token: Optional[str] = None
        self._last_auth   = 0.0
        self._lock        = threading.Lock()

    # ── HTTP util ─────────────────────────────────────────────────────────────

    def _api_url(self, endpoint: str) -> str:
        ep = endpoint.lstrip("/")
        if not ep.startswith("apirest.php/"):
            ep = f"apirest.php/{ep}"
        return f"{self.base_url}{ep}"

    def _ctx(self) -> ssl.SSLContext:
        ctx = ssl.create_default_context()
        if not self.verify_ssl:
            ctx.check_hostname = False
            ctx.verify_mode    = ssl.CERT_NONE
        return ctx

    def _request(self, method: str, endpoint: str, headers: dict[str, str],
                 body: Optional[dict] = None, timeout: float = 20.0) -> Any:
        url     = self._api_url(endpoint)
        data    = json.dumps(body).encode("utf-8") if body else None
        hdrs    = {"Content-Type": "application/json", **headers}
        req     = urllib.request.Request(url, data=data, headers=hdrs, method=method)
        try:
            with urllib.request.urlopen(req, timeout=timeout, context=self._ctx()) as resp:
                raw = resp.read().decode("utf-8")
                return json.loads(raw) if raw.strip() else {}
        except urllib.error.HTTPError as exc:
            body_txt = exc.read().decode("utf-8", errors="replace")[:300]
            raise GLPIError(f"GLPI HTTP {exc.code} em {endpoint}: {body_txt}") from exc
        except urllib.error.URLError as exc:
            raise GLPIError(f"Erro de conexão com GLPI: {exc}") from exc

    # ── Sessão ────────────────────────────────────────────────────────────────

    def _init_session(self, force: bool = False) -> str:
        pedido = time.time()
        with self._lock:
            if (self.session_token
                    and not force
                    and (time.time() - self._last_auth) < 600
                    and self._last_auth >= pedido - 0.1):
                return self.session_token
            hdrs = {"Authorization": f"user_token {self.user_token}"}
            if self.app_token:
                hdrs["App-Token"] = self.app_token
            resp = self._request("GET", "initSession", hdrs)
            tok  = resp.get("session_token")
            if not tok:
                raise GLPIError(f"Session token não retornado: {resp}")
            self.session_token = tok
            self._last_auth    = time.time()
            return tok

    def _session_headers(self) -> dict[str, str]:
        hdrs = {"Session-Token": self.session_token or ""}
        if self.app_token:
            hdrs["App-Token"] = self.app_token
        return hdrs

    def kill_session(self) -> None:
        if not self.session_token:
            return
        try:
            self._request("GET", "killSession", self._session_headers(), timeout=10)
        except Exception:
            pass
        finally:
            self.session_token = None

    # ── Abertura de chamado ───────────────────────────────────────────────────

    def open_ticket(self, incident: dict[str, Any]) -> dict[str, Any]:
        """Abre chamado no GLPI para um incidente de job de abastecimento.

        Args:
            incident: dict com chaves: name, host, started_at, duration,
                      severity_label, status, event_id (do Zabbix)
        Returns:
            dict com id, url, number do chamado criado.
        """
        self._init_session()
        hdrs = self._session_headers()

        job_name   = incident.get("name") or incident.get("host") or "Job desconhecido"
        status_lbl = incident.get("status") or "FALHA"
        started    = incident.get("started_at") or ""
        duration   = incident.get("duration") or ""
        severity   = incident.get("severity_label") or ""
        event_id   = incident.get("event_id") or ""
        host       = incident.get("host") or ""

        title = f"[JOBS ABASTECIMENTO] {job_name} — {status_lbl}"

        content = (
            f"Incidente detectado no monitoramento de Jobs do Fluxo de Abastecimento People.\n\n"
            f"Job/Host: {job_name}\n"
            f"Hostname Zabbix: {host}\n"
            f"Status: {status_lbl}\n"
            f"Severidade: {severity}\n"
            f"Início: {started}\n"
            f"Duração: {duration}\n"
            f"Event ID Zabbix: {event_id}\n\n"
            f"Responsável: {GLPI_RESPONSIBLE}\n"
            f"Abertura automática via DPSP Jobs Monitor."
        )

        ticket_data: dict[str, Any] = {
            "name":    title,
            "content": content,
            "type":    1,       # 1=Incidente
            "urgency": 4,       # 4=Alta
            "impact":  4,
            "priority": 4,
        }
        if GLPI_ITILCATEGORY_ID:
            ticket_data["itilcategories_id"] = GLPI_ITILCATEGORY_ID

        resp = self._request("POST", "Ticket", hdrs, body={"input": ticket_data})
        ticket_id = resp.get("id")
        if not ticket_id:
            raise GLPIError(f"Chamado não criado — resposta inesperada: {resp}")

        # Atribui ao grupo C-DPSP-INFRA-CC
        try:
            self._request("POST", f"Ticket/{ticket_id}/Ticket_Group", hdrs, body={
                "input": {"tickets_id": ticket_id, "groups_id": GLPI_GROUP_ID, "type": 2}
            })
        except Exception:
            pass

        ticket_url = f"{self.base_url}front/ticket.form.php?id={ticket_id}"
        return {
            "ok":     True,
            "id":     ticket_id,
            "title":  title,
            "url":    ticket_url,
            "group":  GLPI_GROUP_NAME,
        }

    def get_ticket(self, ticket_id: int) -> Optional[dict[str, Any]]:
        """Consulta chamado pelo ID."""
        self._init_session()
        try:
            resp = self._request("GET", f"Ticket/{ticket_id}", self._session_headers())
            return {
                "id":          resp.get("id"),
                "name":        resp.get("name"),
                "status_code": resp.get("status"),
                "status_name": self.STATUS_MAP.get(int(resp.get("status") or 1), "Outro"),
                "url":         f"{self.base_url}front/ticket.form.php?id={resp.get('id')}",
            }
        except GLPIError:
            return None

    def validate_connection(self) -> dict[str, Any]:
        try:
            self._init_session(force=True)
            return {"ok": True, "url": self.base_url, "message": "GLPI conectado com sucesso."}
        except Exception as exc:
            return {"ok": False, "url": self.base_url, "error": str(exc)}


# ── Factory ───────────────────────────────────────────────────────────────────

def make_client() -> GLPIClient:
    cfg = resolve_glpi_config()
    if not cfg["configured"]:
        raise GLPIError("GLPI não configurado. Informe GLPI_URL e GLPI_USER_TOKEN no .env.")
    return GLPIClient(cfg["url"], cfg["user_token"], cfg["app_token"])
