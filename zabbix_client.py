"""zabbix_client.py — Cliente Zabbix API (stdlib) para Jobs Fluxo Abastecimento.

Consulta incidentes ativos filtrados pelo grupo de hosts 'JOBS PEOPLE' ou
por prefixos de nome dos triggers, e retorna dados enriquecidos para o painel.
"""
from __future__ import annotations

import datetime as dt
import json
import ssl
import time
import urllib.error
import urllib.request
from typing import Any, Optional

from config import JOBS_HOST_GROUP, JOBS_NAME_FILTERS, resolve_zabbix_config

SEVERITY_MAP = {0: "Info", 1: "Info", 2: "Aviso", 3: "Médio", 4: "Alto", 5: "Desastre"}
SEVERITY_COLOR = {0: "gray", 1: "blue", 2: "yellow", 3: "orange", 4: "red", 5: "darkred"}


class ZabbixError(RuntimeError):
    pass


class ZabbixClient:
    def __init__(self, url: str, token: str, verify_ssl: bool = True, timeout: float = 30.0):
        self.url        = url
        self.token      = token
        self.verify_ssl = verify_ssl
        self.timeout    = timeout

    def _call(self, method: str, params: Any) -> Any:
        payload = json.dumps({
            "jsonrpc": "2.0", "method": method, "params": params, "id": 1
        }).encode("utf-8")
        ctx = ssl.create_default_context()
        if not self.verify_ssl:
            ctx.check_hostname = False
            ctx.verify_mode    = ssl.CERT_NONE
        req = urllib.request.Request(
            self.url,
            data=payload,
            headers={
                "Content-Type": "application/json-rpc",
                "Authorization": f"Bearer {self.token}",
            },
        )
        try:
            with urllib.request.urlopen(req, timeout=self.timeout, context=ctx) as resp:
                result = json.loads(resp.read().decode("utf-8"))
        except urllib.error.URLError as exc:
            raise ZabbixError(f"Erro de conexão com o Zabbix: {exc}") from exc
        if "error" in result:
            raise ZabbixError(f"Zabbix API error: {result['error']}")
        return result.get("result")

    def test_connection(self) -> dict[str, Any]:
        """Testa a conexão. apiinfo.version não aceita Authorization header."""
        payload = json.dumps({
            "jsonrpc": "2.0", "method": "apiinfo.version", "params": {}, "id": 1
        }).encode("utf-8")
        ctx = ssl.create_default_context()
        if not self.verify_ssl:
            ctx.check_hostname = False
            ctx.verify_mode = ssl.CERT_NONE
        req = urllib.request.Request(
            self.url, data=payload,
            headers={"Content-Type": "application/json-rpc"},  # sem Authorization
        )
        try:
            with urllib.request.urlopen(req, timeout=self.timeout, context=ctx) as resp:
                result = json.loads(resp.read().decode("utf-8"))
        except urllib.error.URLError as exc:
            raise ZabbixError(f"Erro de conexão: {exc}") from exc
        if "error" in result:
            raise ZabbixError(f"Zabbix API error: {result['error']}")
        version = result.get("result", "?")
        return {"version": version}

    # ── Busca de grupo de hosts ───────────────────────────────────────────────

    def _get_hostgroup_id(self, group_name: str) -> Optional[str]:
        result = self._call("hostgroup.get", {
            "output": ["groupid", "name"],
            "search": {"name": group_name},
            "searchWildcardsEnabled": True,
            "limit": 10,
        })
        for g in (result or []):
            if group_name.lower() in g["name"].lower():
                return str(g["groupid"])
        return None

    # ── Problemas ativos ─────────────────────────────────────────────────────

    def get_active_problems(self) -> list[dict[str, Any]]:
        """Retorna problemas ativos filtrados para jobs do fluxo de abastecimento."""
        params: dict[str, Any] = {
            "output": "extend",
            "selectHosts": ["hostid", "host", "name", "status"],
            "selectTags": "extend",
            "recent": False,
            "suppressed": False,
            "acknowledged": False,
            "severities": [2, 3, 4, 5],
            "limit": 200,
        }

        # Tenta filtrar pelo grupo de hosts
        group_id = self._get_hostgroup_id(JOBS_HOST_GROUP)
        if group_id:
            params["groupids"] = [group_id]

        raw = self._call("problem.get", params) or []

        # Se não encontrou grupo, filtra localmente pelo nome do objeto/host
        if not group_id:
            raw = [p for p in raw if _matches_jobs_filter(p)]

        # Enriquece e ordena localmente: maior severidade primeiro, depois clock desc
        enriched = [_enrich_problem(p) for p in raw]
        enriched.sort(key=lambda x: (-x["severity"], -x["clock"]))
        return enriched


# ── Helpers ───────────────────────────────────────────────────────────────────

def _matches_jobs_filter(problem: dict[str, Any]) -> bool:
    name = (problem.get("name") or "").upper()
    hosts = problem.get("hosts") or []
    host_names = " ".join((h.get("host") or "") + " " + (h.get("name") or "") for h in hosts).upper()
    text = name + " " + host_names
    return any(f.upper() in text for f in JOBS_NAME_FILTERS)


def _format_duration(seconds: int) -> str:
    sec = max(0, int(seconds))
    if sec < 60:
        return "<1 min"
    mins = sec // 60
    if mins < 60:
        return f"{mins} min"
    hours = mins // 60
    rem_m = mins % 60
    if hours < 24:
        return f"{hours}h {rem_m:02d}m" if rem_m else f"{hours}h"
    days = hours // 24
    rem_h = hours % 24
    return f"{days}d {rem_h}h" if rem_h else f"{days}d"


def _format_ts(ts: int) -> str:
    if not ts:
        return ""
    try:
        return dt.datetime.fromtimestamp(int(ts)).strftime("%d/%m/%Y %H:%M")
    except Exception:
        return ""


def _enrich_problem(p: dict[str, Any]) -> dict[str, Any]:
    sev     = int(p.get("severity") or 0)
    clock   = int(p.get("clock") or 0)
    now_ts  = int(time.time())
    hosts   = p.get("hosts") or []
    host    = hosts[0] if hosts else {}
    tags    = {t["tag"]: t["value"] for t in (p.get("tags") or [])}

    # Detecta status pelo nome do problema
    name = str(p.get("name") or "")
    name_upper = name.upper()
    if any(k in name_upper for k in ("FALHA", "FAIL", "ERRO", "ERROR", "DOWN", "FORA", "PARADO")):
        status = "FALHA"
    elif any(k in name_upper for k in ("LENTO", "DEMORADO", "ACIMA DE", "ACIMA DO", "TEMPO")):
        status = "LENTO"
    elif any(k in name_upper for k in ("EXECUÇÃO", "EXECUCAO", "EXECUTANDO", "RUNNING")):
        status = "EM EXECUÇÃO"
    else:
        status = SEVERITY_MAP.get(sev, "Alerta")

    return {
        "event_id":    str(p.get("eventid") or ""),
        "object_id":   str(p.get("objectid") or ""),
        "name":        name,
        "host_id":     str(host.get("hostid") or ""),
        "host":        host.get("host") or host.get("name") or "—",
        "host_name":   host.get("name") or host.get("host") or "—",
        "severity":    sev,
        "severity_label": SEVERITY_MAP.get(sev, "?"),
        "severity_color": SEVERITY_COLOR.get(sev, "gray"),
        "clock":       clock,
        "started_at":  _format_ts(clock),
        "duration":    _format_duration(now_ts - clock) if clock else "",
        "duration_secs": max(0, now_ts - clock) if clock else 0,
        "status":      status,
        "tags":        tags,
        "acknowledged": bool(int(p.get("acknowledged") or 0)),
        "suppressed":   bool(int(p.get("suppressed") or 0)),
    }


# ── Factory ───────────────────────────────────────────────────────────────────

def make_client() -> ZabbixClient:
    cfg = resolve_zabbix_config()
    if not cfg["configured"]:
        raise ZabbixError("Zabbix não configurado. Acesse as configurações e informe URL e token.")
    return ZabbixClient(cfg["url"], cfg["token"], cfg["verify_ssl"])
