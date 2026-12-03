"""history_store.py — Histórico persistente de incidentes e chamados (SQLite).

Grava toda detecção de incidente e toda abertura de chamado GLPI.
Exporta relatórios em WhatsApp, HTML e CSV.
"""
from __future__ import annotations

import csv
import datetime as dt
import html as html_mod
import io
import json
import sqlite3
import threading
import time
from pathlib import Path
from typing import Any

from config import APP_DIR

DEFAULT_DB_PATH = APP_DIR / "data" / "historico_jobs.db"

_SCHEMA = """
CREATE TABLE IF NOT EXISTS incidents (
    id              INTEGER PRIMARY KEY AUTOINCREMENT,
    recorded_ts     INTEGER NOT NULL,
    recorded_at     TEXT    NOT NULL,
    event_id        TEXT    NOT NULL DEFAULT '',
    incident_key    TEXT    NOT NULL DEFAULT '',
    job_name        TEXT    NOT NULL DEFAULT '',
    host            TEXT    NOT NULL DEFAULT '',
    severity        INTEGER NOT NULL DEFAULT 0,
    severity_label  TEXT    NOT NULL DEFAULT '',
    status          TEXT    NOT NULL DEFAULT '',
    started_at      TEXT    NOT NULL DEFAULT '',
    duration        TEXT    NOT NULL DEFAULT '',
    duration_secs   INTEGER NOT NULL DEFAULT 0,
    ticket_id       INTEGER NOT NULL DEFAULT 0,
    ticket_url      TEXT    NOT NULL DEFAULT '',
    snapshot_json   TEXT    NOT NULL DEFAULT '{}'
);
CREATE INDEX IF NOT EXISTS idx_inc_ts  ON incidents(recorded_ts DESC);
CREATE INDEX IF NOT EXISTS idx_inc_key ON incidents(incident_key);
CREATE INDEX IF NOT EXISTS idx_inc_job ON incidents(job_name);

CREATE TABLE IF NOT EXISTS tickets (
    id              INTEGER PRIMARY KEY AUTOINCREMENT,
    recorded_ts     INTEGER NOT NULL,
    recorded_at     TEXT    NOT NULL,
    incident_key    TEXT    NOT NULL DEFAULT '',
    job_name        TEXT    NOT NULL DEFAULT '',
    host            TEXT    NOT NULL DEFAULT '',
    glpi_id         INTEGER NOT NULL DEFAULT 0,
    glpi_url        TEXT    NOT NULL DEFAULT '',
    glpi_title      TEXT    NOT NULL DEFAULT '',
    duplicate       INTEGER NOT NULL DEFAULT 0,
    whatsapp_msg    TEXT    NOT NULL DEFAULT ''
);
CREATE INDEX IF NOT EXISTS idx_tkt_ts  ON tickets(recorded_ts DESC);
CREATE INDEX IF NOT EXISTS idx_tkt_key ON tickets(incident_key);
"""

PERIOD_MAP = {
    "today": "Hoje",
    "24h":   "Últimas 24h",
    "7d":    "Últimos 7 dias",
    "30d":   "Últimos 30 dias",
    "all":   "Todo o histórico",
}


def _period_cutoff(period: str) -> int:
    now = int(time.time())
    if period == "today":
        t = dt.date.today()
        return int(dt.datetime(t.year, t.month, t.day).timestamp())
    if period == "24h":  return now - 86400
    if period == "7d":   return now - 7 * 86400
    if period == "30d":  return now - 30 * 86400
    return 0


class HistoryStore:
    def __init__(self, db_path: Path | None = None) -> None:
        self.db_path = Path(db_path) if db_path else DEFAULT_DB_PATH
        self._lock   = threading.Lock()
        self._ensure_schema()

    def _connect(self) -> sqlite3.Connection:
        self.db_path.parent.mkdir(parents=True, exist_ok=True)
        con = sqlite3.connect(self.db_path, timeout=20)
        con.row_factory = sqlite3.Row
        con.execute("PRAGMA foreign_keys=ON")
        con.execute("PRAGMA journal_mode=WAL")
        return con

    def _ensure_schema(self) -> None:
        with self._lock:
            con = self._connect()
            try:
                con.executescript(_SCHEMA)
                con.commit()
            finally:
                con.close()

    # ── Gravação ──────────────────────────────────────────────────────────────

    def record_incident(self, incident: dict[str, Any], ticket_id: int = 0,
                        ticket_url: str = "") -> int:
        """Grava detecção de incidente. Retorna o ID inserido."""
        now_ts = int(time.time())
        now_at = dt.datetime.now().strftime("%d/%m/%Y %H:%M:%S")
        with self._lock:
            con = self._connect()
            try:
                cur = con.execute(
                    """INSERT INTO incidents
                       (recorded_ts, recorded_at, event_id, incident_key, job_name, host,
                        severity, severity_label, status, started_at, duration, duration_secs,
                        ticket_id, ticket_url, snapshot_json)
                       VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)""",
                    (
                        now_ts, now_at,
                        str(incident.get("event_id") or ""),
                        str(incident.get("incident_key") or ""),
                        str(incident.get("name") or incident.get("host") or ""),
                        str(incident.get("host") or ""),
                        int(incident.get("severity") or 0),
                        str(incident.get("severity_label") or ""),
                        str(incident.get("status") or ""),
                        str(incident.get("started_at") or ""),
                        str(incident.get("duration") or ""),
                        int(incident.get("duration_secs") or 0),
                        ticket_id,
                        ticket_url,
                        json.dumps(incident, ensure_ascii=False, default=str),
                    ),
                )
                con.commit()
                return cur.lastrowid or 0
            finally:
                con.close()

    def record_ticket(self, incident: dict[str, Any], glpi_id: int, glpi_url: str,
                      glpi_title: str, duplicate: bool = False,
                      whatsapp_msg: str = "") -> int:
        """Grava abertura de chamado GLPI. Retorna o ID inserido."""
        now_ts = int(time.time())
        now_at = dt.datetime.now().strftime("%d/%m/%Y %H:%M:%S")
        with self._lock:
            con = self._connect()
            try:
                cur = con.execute(
                    """INSERT INTO tickets
                       (recorded_ts, recorded_at, incident_key, job_name, host,
                        glpi_id, glpi_url, glpi_title, duplicate, whatsapp_msg)
                       VALUES (?,?,?,?,?,?,?,?,?,?)""",
                    (
                        now_ts, now_at,
                        str(incident.get("incident_key") or ""),
                        str(incident.get("name") or incident.get("host") or ""),
                        str(incident.get("host") or ""),
                        glpi_id, glpi_url, glpi_title,
                        1 if duplicate else 0,
                        whatsapp_msg,
                    ),
                )
                con.commit()
                return cur.lastrowid or 0
            finally:
                con.close()

    # ── Consultas ─────────────────────────────────────────────────────────────

    def query_incidents(self, period: str = "7d", job: str = "",
                        status: str = "", limit: int = 200) -> list[dict[str, Any]]:
        cutoff = _period_cutoff(period)
        with self._lock:
            con = self._connect()
            try:
                sql = "SELECT * FROM incidents WHERE recorded_ts >= ?"
                params: list[Any] = [cutoff]
                if job:
                    sql += " AND job_name LIKE ?"
                    params.append(f"%{job}%")
                if status:
                    sql += " AND status LIKE ?"
                    params.append(f"%{status}%")
                sql += " ORDER BY recorded_ts DESC LIMIT ?"
                params.append(limit)
                rows = con.execute(sql, params).fetchall()
                return [dict(r) for r in rows]
            finally:
                con.close()

    def query_tickets(self, period: str = "7d", limit: int = 200) -> list[dict[str, Any]]:
        cutoff = _period_cutoff(period)
        with self._lock:
            con = self._connect()
            try:
                rows = con.execute(
                    "SELECT * FROM tickets WHERE recorded_ts >= ? ORDER BY recorded_ts DESC LIMIT ?",
                    (cutoff, limit),
                ).fetchall()
                return [dict(r) for r in rows]
            finally:
                con.close()

    def stats(self, period: str = "7d") -> dict[str, Any]:
        """KPIs agregados para o período."""
        cutoff = _period_cutoff(period)
        with self._lock:
            con = self._connect()
            try:
                inc = con.execute(
                    "SELECT COUNT(*) n, COUNT(DISTINCT incident_key) distinct_jobs,"
                    " SUM(CASE WHEN severity>=4 THEN 1 ELSE 0 END) criticos,"
                    " AVG(duration_secs) avg_secs"
                    " FROM incidents WHERE recorded_ts >= ?", (cutoff,)
                ).fetchone()
                tkt = con.execute(
                    "SELECT COUNT(*) n, COUNT(DISTINCT incident_key) distinct_jobs,"
                    " SUM(CASE WHEN duplicate=0 THEN 1 ELSE 0 END) novos"
                    " FROM tickets WHERE recorded_ts >= ?", (cutoff,)
                ).fetchone()
                top = con.execute(
                    "SELECT job_name, COUNT(*) n FROM incidents"
                    " WHERE recorded_ts >= ? GROUP BY job_name ORDER BY n DESC LIMIT 5",
                    (cutoff,)
                ).fetchall()
                return {
                    "period":           period,
                    "period_label":     PERIOD_MAP.get(period, period),
                    "total_incidents":  inc["n"] or 0,
                    "distinct_jobs":    inc["distinct_jobs"] or 0,
                    "criticos":         inc["criticos"] or 0,
                    "avg_duration_secs":int(inc["avg_secs"] or 0),
                    "total_tickets":    tkt["n"] or 0,
                    "new_tickets":      tkt["novos"] or 0,
                    "top_jobs":         [{"job": r["job_name"], "count": r["n"]} for r in top],
                }
            finally:
                con.close()

    # ── Exportação ────────────────────────────────────────────────────────────

    def export_whatsapp(self, period: str = "7d") -> str:
        s   = self.stats(period)
        inc = self.query_incidents(period, limit=50)
        label = s["period_label"]
        lines = [
            f"📊 RELATÓRIO JOBS FLUXO ABASTECIMENTO",
            f"Período: {label}",
            f"",
            f"📌 Resumo",
            f"• Incidentes registrados: {s['total_incidents']}",
            f"• Jobs afetados:          {s['distinct_jobs']}",
            f"• Críticos (Alto/Desastre): {s['criticos']}",
            f"• Chamados GLPI abertos:  {s['new_tickets']}",
        ]
        if s["top_jobs"]:
            lines += ["", "🔝 Top Jobs com mais incidentes"]
            for i, j in enumerate(s["top_jobs"], 1):
                lines.append(f"  {i}. {j['job']} ({j['count']}x)")
        if inc:
            lines += ["", "📋 Últimos incidentes"]
            for r in inc[:10]:
                tkt = f" · GLPI #{r['ticket_id']}" if r["ticket_id"] else ""
                lines.append(f"• {r['recorded_at']} | {r['job_name']} | {r['status']}{tkt}")
        lines += ["", "Responsável: Wipro"]
        return "\n".join(lines)

    def export_csv(self, period: str = "7d") -> str:
        inc = self.query_incidents(period, limit=5000)
        buf = io.StringIO()
        w   = csv.writer(buf)
        w.writerow(["Data/Hora", "Job", "Host", "Severidade", "Status",
                    "Início Incidente", "Duração", "Chamado GLPI", "URL GLPI"])
        for r in inc:
            w.writerow([
                r["recorded_at"], r["job_name"], r["host"],
                r["severity_label"], r["status"],
                r["started_at"], r["duration"],
                f"#{r['ticket_id']}" if r["ticket_id"] else "",
                r["ticket_url"],
            ])
        return buf.getvalue()

    def export_html(self, period: str = "7d") -> str:
        s     = self.stats(period)
        inc   = self.query_incidents(period, limit=500)
        tkts  = self.query_tickets(period, limit=500)
        label = s["period_label"]

        def td(v: Any, cls: str = "") -> str:
            attr = f' class="{cls}"' if cls else ""
            return f"<td{attr}>{html_mod.escape(str(v or ''))}</td>"

        rows_inc = ""
        for r in inc:
            sev_cls = "sev-crit" if r["severity"] >= 4 else ("sev-warn" if r["severity"] == 3 else "")
            tkt_cell = (f'<a href="{html_mod.escape(r["ticket_url"])}" target="_blank">#{r["ticket_id"]}</a>'
                        if r["ticket_id"] else "—")
            rows_inc += (f"<tr class='{sev_cls}'>"
                         + td(r["recorded_at"])
                         + td(r["job_name"])
                         + td(r["host"])
                         + td(r["severity_label"])
                         + td(r["status"])
                         + td(r["started_at"])
                         + td(r["duration"])
                         + f"<td>{tkt_cell}</td>"
                         + "</tr>\n")

        rows_tkt = ""
        for r in tkts:
            dup = "Sim" if r["duplicate"] else "Não"
            rows_tkt += (f"<tr>"
                         + td(r["recorded_at"])
                         + td(r["job_name"])
                         + td(r["host"])
                         + f'<td><a href="{html_mod.escape(r["glpi_url"])}" target="_blank">#{r["glpi_id"]}</a></td>'
                         + td(r["glpi_title"])
                         + td(dup)
                         + "</tr>\n")

        top_rows = "".join(
            f"<tr><td>{html_mod.escape(j['job'])}</td><td>{j['count']}</td></tr>\n"
            for j in s["top_jobs"]
        )

        avg_dur = _fmt_secs(s["avg_duration_secs"])

        return f"""<!DOCTYPE html>
<html lang="pt-BR">
<head>
<meta charset="utf-8">
<title>Relatório Jobs Abastecimento – {html_mod.escape(label)}</title>
<style>
  body {{ font-family: Segoe UI, sans-serif; background: #0F172A; color: #E2E8F0; margin: 0; padding: 20px; }}
  h1 {{ color: #F97316; margin-bottom: 4px; }}
  h2 {{ color: #94A3B8; font-size: 14px; font-weight: 600; margin: 24px 0 8px; text-transform: uppercase; letter-spacing: .5px; }}
  .kpis {{ display: flex; gap: 16px; flex-wrap: wrap; margin: 16px 0; }}
  .kpi {{ background: #1E293B; border: 1px solid #334155; border-radius: 8px; padding: 14px 20px; min-width: 140px; text-align: center; }}
  .kpi-val {{ font-size: 28px; font-weight: 800; color: #3B82F6; }}
  .kpi-lbl {{ font-size: 11px; color: #64748B; text-transform: uppercase; margin-top: 4px; }}
  table {{ width: 100%; border-collapse: collapse; font-size: 12px; margin-bottom: 24px; }}
  th {{ background: #263348; color: #94A3B8; padding: 8px 10px; text-align: left; font-size: 11px; text-transform: uppercase; }}
  td {{ padding: 8px 10px; border-bottom: 1px solid #1E293B; }}
  tr:hover td {{ background: #1E293B; }}
  .sev-crit td {{ border-left: 3px solid #EF4444; }}
  .sev-warn td {{ border-left: 3px solid #F97316; }}
  a {{ color: #93C5FD; text-decoration: none; }}
  a:hover {{ text-decoration: underline; }}
  .footer {{ font-size: 11px; color: #475569; margin-top: 32px; }}
</style>
</head>
<body>
<h1>📊 Relatório Jobs Fluxo Abastecimento</h1>
<p style="color:#64748B">Período: <strong style="color:#E2E8F0">{html_mod.escape(label)}</strong>
   &nbsp;·&nbsp; Gerado em: {dt.datetime.now().strftime('%d/%m/%Y %H:%M:%S')}</p>

<div class="kpis">
  <div class="kpi"><div class="kpi-val">{s['total_incidents']}</div><div class="kpi-lbl">Incidentes</div></div>
  <div class="kpi"><div class="kpi-val">{s['distinct_jobs']}</div><div class="kpi-lbl">Jobs afetados</div></div>
  <div class="kpi"><div class="kpi-val" style="color:#EF4444">{s['criticos']}</div><div class="kpi-lbl">Críticos</div></div>
  <div class="kpi"><div class="kpi-val" style="color:#22C55E">{s['new_tickets']}</div><div class="kpi-lbl">Chamados GLPI</div></div>
  <div class="kpi"><div class="kpi-val" style="color:#EAB308">{avg_dur}</div><div class="kpi-lbl">Duração média</div></div>
</div>

<h2>🔝 Top Jobs Reincidentes</h2>
<table><thead><tr><th>Job</th><th>Ocorrências</th></tr></thead><tbody>{top_rows or '<tr><td colspan="2">Nenhum dado</td></tr>'}</tbody></table>

<h2>📋 Histórico de Incidentes ({len(inc)})</h2>
<table>
  <thead><tr><th>Data/Hora</th><th>Job</th><th>Host</th><th>Sev.</th><th>Status</th><th>Início</th><th>Duração</th><th>GLPI</th></tr></thead>
  <tbody>{rows_inc or '<tr><td colspan="8">Nenhum registro</td></tr>'}</tbody>
</table>

<h2>🎫 Chamados GLPI Abertos ({len(tkts)})</h2>
<table>
  <thead><tr><th>Data/Hora</th><th>Job</th><th>Host</th><th>Chamado</th><th>Título</th><th>Duplicado</th></tr></thead>
  <tbody>{rows_tkt or '<tr><td colspan="6">Nenhum chamado</td></tr>'}</tbody>
</table>

<div class="footer">Gerado pelo DPSP Jobs Monitor · Responsável: Wipro</div>
</body>
</html>"""


def _fmt_secs(secs: int) -> str:
    secs = max(0, int(secs))
    if secs < 60:    return f"{secs}s"
    if secs < 3600:  return f"{secs//60}min"
    h = secs // 3600; m = (secs % 3600) // 60
    return f"{h}h {m:02d}m" if m else f"{h}h"
