"""server.py — Servidor web para painel de Jobs Fluxo Abastecimento People.

100% stdlib Python. Porta padrão: 8041.
"""
from __future__ import annotations

import argparse
import http.server
import json
import mimetypes
import socketserver
import threading
import time
import urllib.parse
import webbrowser
from pathlib import Path
from typing import Any

from config import APP_DIR, resolve_glpi_config, resolve_zabbix_config
from glpi_client import GLPIClient, GLPIError, make_client as make_glpi
from history_store import HistoryStore
from zabbix_client import ZabbixError, make_client as make_zabbix

WEB_DIR       = APP_DIR / "web"
DEFAULT_PORT  = 8041
MAX_BODY      = 128 * 1024
CSRF_HEADER   = "X-DPSP-Jobs"

# ── Cache de incidentes ───────────────────────────────────────────────────────
_CACHE_LOCK      = threading.Lock()
_CACHE_DATA: list[dict[str, Any]] = []
_CACHE_TS: float = 0.0
_CACHE_TTL       = 60.0   # segundos

# ── Registro de chamados abertos ──────────────────────────────────────────────
# Chave: "host_id:object_id" (estável — não usa event_id que muda a cada disparo)
# Valor: {"id": int, "url": str, "title": str, "opened_at": float}
_TICKETS_LOCK = threading.Lock()
_TICKETS: dict[str, dict[str, Any]] = {}

# Lock por chave de incidente: impede duas requisições simultâneas
# abrindo dois chamados para o mesmo host/trigger
_OPEN_LOCKS: dict[str, threading.Lock] = {}
_OPEN_LOCKS_LOCK = threading.Lock()

# ── Histórico persistente ─────────────────────────────────────────────────────
_HISTORY = HistoryStore()


def _incident_key(incident: dict[str, Any]) -> str:
    """Chave estável para identificar um incidente: host_id + object_id (trigger)."""
    host_id   = str(incident.get("host_id")   or "")
    object_id = str(incident.get("object_id") or "")
    # Fallback: se não vier host_id, usa o nome do host + nome do problema
    if not host_id:
        host_id = str(incident.get("host") or "")
    if not object_id:
        object_id = str(incident.get("name") or "")
    return f"{host_id}:{object_id}"


def _get_or_create_open_lock(key: str) -> threading.Lock:
    with _OPEN_LOCKS_LOCK:
        if key not in _OPEN_LOCKS:
            _OPEN_LOCKS[key] = threading.Lock()
        return _OPEN_LOCKS[key]


def _fetch_incidents(force: bool = False) -> dict[str, Any]:
    global _CACHE_DATA, _CACHE_TS
    with _CACHE_LOCK:
        if not force and (time.time() - _CACHE_TS) < _CACHE_TTL and _CACHE_DATA is not None:
            with _TICKETS_LOCK:
                tickets_snapshot = dict(_TICKETS)
            return {"ok": True, "cached": True, "incidents": _CACHE_DATA,
                    "total": len(_CACHE_DATA), "fetched_at": _format_ts(_CACHE_TS),
                    "tickets": tickets_snapshot}
        try:
            client    = make_zabbix()
            incidents = client.get_active_problems()
            # Injeta chave estável em cada incidente
            for inc in incidents:
                inc["incident_key"] = _incident_key(inc)
                # Grava no histórico cada incidente detectado
                try:
                    _HISTORY.record_incident(inc)
                except Exception:
                    pass
            _CACHE_DATA = incidents
            _CACHE_TS   = time.time()
            with _TICKETS_LOCK:
                tickets_snapshot = dict(_TICKETS)
            return {"ok": True, "cached": False, "incidents": incidents,
                    "total": len(incidents), "fetched_at": _format_ts(_CACHE_TS),
                    "tickets": tickets_snapshot}
        except ZabbixError as exc:
            with _TICKETS_LOCK:
                tickets_snapshot = dict(_TICKETS)
            return {"ok": False, "error": str(exc), "incidents": _CACHE_DATA,
                    "total": len(_CACHE_DATA), "fetched_at": _format_ts(_CACHE_TS),
                    "tickets": tickets_snapshot}


def _format_ts(ts: float) -> str:
    import datetime as dt
    if not ts:
        return ""
    return dt.datetime.fromtimestamp(ts).strftime("%d/%m/%Y %H:%M:%S")


def _safe_int(v: Any, default: int) -> int:
    try:
        return int(v) if v not in (None, "") else default
    except (TypeError, ValueError):
        return default


# ── Formatação WhatsApp ───────────────────────────────────────────────────────

def _format_whatsapp(incident: dict[str, Any], ticket_id: Optional[int] = None) -> str:
    sev   = incident.get("severity", 0)
    emoji = "🔴" if sev >= 4 else ("🟠" if sev == 3 else "🟡")
    name  = incident.get("name") or incident.get("host") or "Job desconhecido"
    # Remove prefixos técnicos comuns para ficar mais legível
    for prefix in ("JOB - ", "JOB DSP_", "JOB DPSP_", "JOB DFSP_"):
        if name.upper().startswith(prefix):
            name = name[len(prefix):]
            break
    status   = incident.get("status") or "FALHA"
    started  = incident.get("started_at") or "—"
    duration = incident.get("duration") or "—"
    ticket_line = f"Chamado GLPI: #{ticket_id}" if ticket_id else "Chamado GLPI: (não aberto)"
    lines = [
        f"{emoji} INCIDENTE - FLUXO ABASTECIMENTO",
        f"",
        f"Job: {name}",
        f"Status: {status}",
        f"Início: {started}",
        f"Duração: {duration}",
        f"{ticket_line}",
        f"Responsável: Wipro",
    ]
    return "\n".join(lines)


def _format_whatsapp_batch(incidents: list[dict[str, Any]]) -> str:
    if not incidents:
        return "✅ Nenhum incidente ativo no Fluxo de Abastecimento."
    total = len(incidents)
    header = f"🔴 INCIDENTES FLUXO ABASTECIMENTO ({total} ativo{'s' if total > 1 else ''})\n"
    lines  = [header]
    for i, inc in enumerate(incidents, 1):
        name    = inc.get("name") or inc.get("host") or "?"
        status  = inc.get("status") or "FALHA"
        started = inc.get("started_at") or "—"
        dur     = inc.get("duration") or "—"
        lines.append(f"{i}. *{name}*")
        lines.append(f"   Status: {status} | Início: {started} | Duração: {dur}")
    lines.append("\nResponsável: Wipro")
    return "\n".join(lines)


# necessário para Optional
from typing import Optional


# ── Handler HTTP ──────────────────────────────────────────────────────────────

class JobsHandler(http.server.BaseHTTPRequestHandler):

    def log_message(self, fmt: str, *args: Any) -> None:
        pass  # silencia log de acesso no console

    def _send_json(self, status: int, data: Any) -> None:
        payload = json.dumps(data, ensure_ascii=False, default=str).encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(payload)))
        self.send_header("Cache-Control", "no-store")
        self.send_header("X-Content-Type-Options", "nosniff")
        self.end_headers()
        self.wfile.write(payload)

    def _read_json(self) -> dict[str, Any]:
        length = _safe_int(self.headers.get("Content-Length"), 0)
        if length <= 0 or length > MAX_BODY:
            return {}
        raw = self.rfile.read(length)
        return json.loads(raw.decode("utf-8"))

    # ── GET ───────────────────────────────────────────────────────────────────

    def do_GET(self) -> None:
        path = urllib.parse.urlsplit(self.path).path
        qs   = urllib.parse.parse_qs(urllib.parse.urlsplit(self.path).query)

        # Página principal
        if path in {"", "/"}:
            f = WEB_DIR / "index.html"
            if not f.is_file():
                self.send_response(404); self.end_headers(); return
            content = f.read_bytes()
            self.send_response(200)
            self.send_header("Content-Type", "text/html; charset=utf-8")
            self.send_header("Content-Length", str(len(content)))
            self.send_header("Cache-Control", "no-store")
            self.end_headers()
            self.wfile.write(content)
            return

        # Arquivos estáticos
        if path.startswith("/static/"):
            rel    = path[len("/static/"):]
            target = (WEB_DIR / rel).resolve()
            if not target.is_relative_to(WEB_DIR.resolve()) or not target.is_file():
                self.send_response(404); self.end_headers(); return
            mime, _ = mimetypes.guess_type(str(target))
            content = target.read_bytes()
            self.send_response(200)
            self.send_header("Content-Type", mime or "application/octet-stream")
            self.send_header("Content-Length", str(len(content)))
            self.send_header("Cache-Control", "no-cache")
            self.end_headers()
            self.wfile.write(content)
            return

        if path == "/api/health":
            self._send_json(200, {"ok": True, "service": "jobs-fluxo-abastecimento"})
            return

        if path == "/api/config":
            zbx  = resolve_zabbix_config()
            glpi = resolve_glpi_config()
            self._send_json(200, {
                "ok": True,
                "zabbix": {"configured": zbx["configured"], "url": zbx["url"], "source": zbx["source"]},
                "glpi":   {"configured": glpi["configured"], "url": glpi["url"], "source": glpi["source"]},
            })
            return

        if path == "/api/incidents":
            force = (qs.get("force") or ["0"])[0] == "1"
            self._send_json(200, _fetch_incidents(force=force))
            return

        if path == "/api/whatsapp/batch":
            with _CACHE_LOCK:
                incidents = list(_CACHE_DATA)
            msg = _format_whatsapp_batch(incidents)
            self._send_json(200, {"ok": True, "message": msg})
            return

        # ── Histórico ─────────────────────────────────────────────────────
        if path == "/api/history":
            period = (qs.get("period") or ["7d"])[0]
            job    = (qs.get("job")    or [""])[0]
            status = (qs.get("status") or [""])[0]
            limit  = _safe_int((qs.get("limit") or ["200"])[0], 200)
            incidents_hist = _HISTORY.query_incidents(period, job, status, limit)
            tickets_hist   = _HISTORY.query_tickets(period, limit)
            stats          = _HISTORY.stats(period)
            self._send_json(200, {
                "ok": True,
                "stats": stats,
                "incidents": incidents_hist,
                "tickets": tickets_hist,
            })
            return

        # ── Relatório exportado ────────────────────────────────────────────
        if path == "/api/report":
            period = (qs.get("period") or ["7d"])[0]
            fmt    = (qs.get("format") or ["html"])[0].lower()
            dl     = (qs.get("download") or ["0"])[0] == "1"
            ts     = time.strftime("%Y%m%d_%H%M%S")

            if fmt == "whatsapp":
                content = _HISTORY.export_whatsapp(period).encode("utf-8")
                ctype    = "text/plain; charset=utf-8"
                filename = f"relatorio_jobs_{ts}.txt"
            elif fmt == "csv":
                content  = _HISTORY.export_csv(period).encode("utf-8-sig")
                ctype    = "text/csv; charset=utf-8"
                filename = f"relatorio_jobs_{ts}.csv"
            else:  # html
                content  = _HISTORY.export_html(period).encode("utf-8")
                ctype    = "text/html; charset=utf-8"
                filename = f"relatorio_jobs_{ts}.html"

            self.send_response(200)
            self.send_header("Content-Type", ctype)
            self.send_header("Content-Length", str(len(content)))
            self.send_header("Cache-Control", "no-store")
            if dl:
                self.send_header("Content-Disposition",
                                 f'attachment; filename="{filename}"')
            self.end_headers()
            self.wfile.write(content)
            return

        self.send_response(404); self.end_headers()

    # ── POST ──────────────────────────────────────────────────────────────────

    def do_POST(self) -> None:
        # Anti-CSRF
        if self.headers.get(CSRF_HEADER, "") != "1":
            try:
                length = _safe_int(self.headers.get("Content-Length"), 0)
                if 0 < length <= MAX_BODY:
                    self.rfile.read(length)
            except Exception:
                pass
            self._send_json(403, {"ok": False, "error": "Cabeçalho de segurança ausente."})
            return

        path = urllib.parse.urlsplit(self.path).path
        try:
            body = self._read_json()
        except Exception as exc:
            self._send_json(400, {"ok": False, "error": f"JSON inválido: {exc}"}); return

        # ── Abrir chamado GLPI ────────────────────────────────────────────────
        if path == "/api/ticket/open":
            incident = body.get("incident")
            if not incident:
                self._send_json(400, {"ok": False, "error": "Dados do incidente não informados."}); return

            key = _incident_key(incident)

            # Pega ou cria o lock específico para esta chave de incidente
            inc_lock = _get_or_create_open_lock(key)

            # Tenta adquirir o lock sem bloquear:
            # Se outro thread já está abrindo o mesmo chamado, retorna erro imediato
            if not inc_lock.acquire(blocking=False):
                self._send_json(409, {
                    "ok": False,
                    "error": "Abertura já em andamento para este incidente. Aguarde.",
                    "duplicate": True,
                })
                return

            try:
                # Verifica se já existe chamado aberto para este host/trigger
                with _TICKETS_LOCK:
                    existing = _TICKETS.get(key)

                if existing:
                    # Já foi aberto — retorna o existente sem criar novo
                    msg = _format_whatsapp(incident, existing["id"])
                    self._send_json(200, {
                        "ok": True,
                        "duplicate": True,
                        "id":       existing["id"],
                        "url":      existing["url"],
                        "title":    existing["title"],
                        "whatsapp": msg,
                        "message":  f"Chamado #{ existing['id']} já estava aberto para este incidente.",
                    })
                    return

                # Abre de fato
                try:
                    client = make_glpi()
                    result = client.open_ticket(incident)
                except GLPIError as exc:
                    self._send_json(500, {"ok": False, "error": str(exc)}); return

                # Registra para evitar duplicatas futuras
                ticket_record = {
                    "id":        result["id"],
                    "url":       result["url"],
                    "title":     result["title"],
                    "opened_at": time.time(),
                }
                with _TICKETS_LOCK:
                    _TICKETS[key] = ticket_record

                # Grava chamado no histórico
                try:
                    _HISTORY.record_ticket(
                        incident, result["id"], result["url"], result["title"],
                        duplicate=False, whatsapp_msg=result.get("whatsapp", ""),
                    )
                    _HISTORY.record_incident(incident, ticket_id=result["id"],
                                             ticket_url=result["url"])
                except Exception:
                    pass

                result["whatsapp"]  = _format_whatsapp(incident, result["id"])
                result["duplicate"] = False
                self._send_json(200, result)

            finally:
                inc_lock.release()
            return

        # ── Apenas formatar WhatsApp (sem abrir chamado) ───────────────────
        if path == "/api/whatsapp/format":
            incident  = body.get("incident")
            ticket_id = _safe_int(body.get("ticket_id"), 0) or None
            if not incident:
                self._send_json(400, {"ok": False, "error": "Dados do incidente não informados."}); return
            msg = _format_whatsapp(incident, ticket_id)
            self._send_json(200, {"ok": True, "message": msg})
            return

        # ── Testar conexão Zabbix ─────────────────────────────────────────
        if path == "/api/config/test-zabbix":
            try:
                client = make_zabbix()
                info   = client.test_connection()
                self._send_json(200, {"ok": True, "message": f"Zabbix {info['version']} conectado!", **info})
            except ZabbixError as exc:
                self._send_json(200, {"ok": False, "error": str(exc)})
            return

        # ── Testar conexão GLPI ───────────────────────────────────────────
        if path == "/api/config/test-glpi":
            try:
                client = make_glpi()
                result = client.validate_connection()
                self._send_json(200, result)
            except GLPIError as exc:
                self._send_json(200, {"ok": False, "error": str(exc)})
            return

        # ── Forçar atualização do cache ───────────────────────────────────
        if path == "/api/incidents/refresh":
            self._send_json(200, _fetch_incidents(force=True))
            return

        # ── Limpar chamado do registro (incidente resolvido) ──────────────
        if path == "/api/ticket/clear":
            key = str(body.get("incident_key") or "").strip()
            if not key:
                self._send_json(400, {"ok": False, "error": "incident_key não informado."}); return
            with _TICKETS_LOCK:
                removed = _TICKETS.pop(key, None)
            self._send_json(200, {"ok": True, "cleared": removed is not None})
            return

        self.send_response(404); self.end_headers()


class ThreadedHTTPServer(socketserver.ThreadingMixIn, http.server.HTTPServer):
    daemon_threads    = True
    allow_reuse_address = True


# ── Auto-refresh periódico ────────────────────────────────────────────────────

def _start_auto_refresh(interval: int = 60) -> None:
    """Atualiza o cache de incidentes em background a cada `interval` segundos."""
    def _loop() -> None:
        while True:
            time.sleep(interval)
            try:
                _fetch_incidents(force=True)
            except Exception:
                pass
    t = threading.Thread(target=_loop, daemon=True, name="auto-refresh")
    t.start()


# ── Main ──────────────────────────────────────────────────────────────────────

def main() -> int:
    parser = argparse.ArgumentParser(description="Jobs Fluxo Abastecimento People - DPSP")
    parser.add_argument("--host",       default="127.0.0.1")
    parser.add_argument("--port",       type=int, default=DEFAULT_PORT)
    parser.add_argument("--no-browser", action="store_true")
    parser.add_argument("--refresh",    type=int, default=60,
                        help="Intervalo de auto-refresh em segundos (padrão: 60)")
    args = parser.parse_args()

    server = ThreadedHTTPServer((args.host, args.port), JobsHandler)
    url    = f"http://{args.host}:{args.port}"

    print("=" * 64)
    print("  DPSP - JOBS FLUXO ABASTECIMENTO PEOPLE")
    print(f"  URL: {url}")
    print(f"  Auto-refresh: {args.refresh}s")
    print("=" * 64)

    # Pré-carrega incidentes ao iniciar
    threading.Thread(target=lambda: _fetch_incidents(force=True), daemon=True).start()
    _start_auto_refresh(args.refresh)

    if not args.no_browser:
        threading.Timer(0.8, lambda: webbrowser.open(url)).start()

    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        server.server_close()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
