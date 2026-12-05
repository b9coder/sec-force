"""Email abstraction: SMTP delivery or development outbox (DB + .eml files) with in-app preview."""
from __future__ import annotations

import logging
import smtplib
import ssl
from email.message import EmailMessage as MIMEMessage
from email.utils import make_msgid
from pathlib import Path
from typing import Any

from jinja2 import Environment, FileSystemLoader, select_autoescape
from sqlalchemy.orm import Session

from secforce_shared.core.config import get_settings
from secforce_shared.models import EmailMessage
from secforce_shared import settings_service

log = logging.getLogger(__name__)
_env = Environment(loader=FileSystemLoader(str(Path(__file__).parent / "templates")), autoescape=select_autoescape(["html"]))

SEV_COLORS = {"critical": "#b91c1c", "high": "#c2410c", "medium": "#a16207", "low": "#15803d"}


def _fmt(v: Any, fmt: str | None) -> str:
    if v is None:
        return "n/a"
    try:
        f = float(v)
    except (TypeError, ValueError):
        return str(v)
    if fmt == "pct":
        return f"{f:.0%}"
    if fmt == "pct_change":
        return f"{f:+.0%}"
    if fmt in ("int", "currency"):
        return f"{f:,.0f}"
    if fmt == "days":
        return f"{f:,.1f} d"
    return f"{f:,.2f}".rstrip("0").rstrip(".")


def render_report(*, title: str, job: dict[str, Any] | None, result: dict[str, Any], base_url: str) -> tuple[str, str]:
    insights = result.get("insights", [])
    for s in insights:
        t = s.get("trend") or {}
        pts = [p.get("value") for p in t.get("points", []) if p.get("value") is not None][-16:]
        if pts:
            mx = max(pts) or 1
            s["_bars"] = [max(2, int(40 * (p / mx))) for p in pts]
        s["_metrics"] = [(m["label"], _fmt(m.get("value"), m.get("format"))) for m in (s.get("metrics") or [])[:4]]
        s["_color"] = SEV_COLORS.get(s.get("severity"), "#334155")
        s["_entities"] = ", ".join(e.get("name") or e.get("id") or "" for e in (s.get("affected_entities") or [])[:5])
    counts = {k: sum(1 for i in insights if i.get("severity") == k) for k in ("critical", "high", "medium", "low")}
    worsening = [i for i in insights if (i.get("trend") or {}).get("deterioration_pct", 0) and (i.get("trend") or {}).get("deterioration_pct", 0) > 0.05]
    ctx = dict(title=title, job=job or {}, narrative_html=_md_to_html(result.get("narrative", "")), insights=insights,
               counts=counts, total=len(insights), worsening=worsening[:5],
               top_entities=_top_entities(insights), link=f"{base_url.rstrip('/')}/investigations/{result.get('investigation_id')}",
               as_of=(insights[0].get("as_of") if insights else None), investigation_id=result.get("investigation_id"),
               recommended=[i.get("recommended_action") for i in insights[:5] if i.get("recommended_action")])
    html = _env.get_template("report.html").render(**ctx)
    text = _env.get_template("report.txt").render(**ctx)
    return html, text


def _top_entities(insights: list[dict[str, Any]]) -> list[dict[str, Any]]:
    seen: dict[str, dict[str, Any]] = {}
    for s in insights:
        if s.get("classification") == "hypothesis":
            continue
        for e in (s.get("affected_entities") or [])[:3]:
            key = f"{e.get('type')}:{e.get('id')}"
            if key not in seen:
                seen[key] = {"name": e.get("name"), "type": (e.get("type") or "").replace("_", " "), "signals": 0}
            seen[key]["signals"] += 1
    return sorted(seen.values(), key=lambda x: -x["signals"])[:8]


def _md_to_html(md: str) -> str:
    import html as h
    import re

    out = []
    in_list = False
    for line in (md or "").splitlines():
        esc = h.escape(line)
        esc = re.sub(r"\*\*(.+?)\*\*", r"<strong>\1</strong>", esc)
        if line.strip().startswith(("- ", "* ")):
            if not in_list:
                out.append('<ul style="padding-left:18px;margin:8px 0">')
                in_list = True
            out.append(f'<li style="margin:4px 0">{esc.strip()[2:]}</li>')
        else:
            if in_list:
                out.append("</ul>")
                in_list = False
            if line.strip():
                out.append(f'<p style="margin:8px 0">{esc}</p>')
    if in_list:
        out.append("</ul>")
    return "\n".join(out)


class EmailService:
    def __init__(self, db: Session) -> None:
        self.db = db
        self.cfg = settings_service.get_section(db, "email")
        self.env = get_settings()

    @property
    def mode(self) -> str:
        return self.cfg.get("mode") or self.env.email_mode

    def send(self, *, subject: str, recipients: list[str], html: str, text: str = "", job_id: int | None = None,
             run_id: int | None = None, investigation_id: str | None = None, is_test: bool = False) -> EmailMessage:
        recipients = [r.strip() for r in recipients if r and r.strip()]
        if not recipients:
            raise ValueError("No recipients configured")
        msg = EmailMessage(subject=subject, recipients=recipients, html_body=html, text_body=text, mode=self.mode, job_id=job_id,
                           run_id=run_id, investigation_id=investigation_id, is_test=is_test, status="logged")
        self.db.add(msg)
        self.db.flush()
        mime = self._mime(subject, recipients, html, text)
        if self.mode == "smtp":
            try:
                self._smtp_send(mime)
                msg.status = "sent"
            except Exception as e:
                msg.status, msg.error = "failed", f"{type(e).__name__}: {str(e)[:300]}"
                log.warning("SMTP send failed: %s", msg.error)
        else:
            try:
                out = Path(self.env.email_outbox_dir)
                out.mkdir(parents=True, exist_ok=True)
                (out / f"{msg.id:06d}.eml").write_bytes(bytes(mime))
            except OSError as e:  # outbox file is a convenience; DB copy is authoritative
                log.warning("Could not write .eml: %s", e)
            log.info("[dev email] %s -> %s", subject, ", ".join(recipients))
        self.db.commit()
        return msg

    def _mime(self, subject: str, recipients: list[str], html: str, text: str) -> MIMEMessage:
        m = MIMEMessage()
        m["Subject"] = subject
        m["From"] = self.cfg.get("from_address") or self.env.email_from
        m["To"] = ", ".join(recipients)
        m["Message-ID"] = make_msgid(domain="secforce.local")
        m.set_content(text or "This report requires an HTML-capable email client.")
        m.add_alternative(html, subtype="html")
        return m

    def _smtp_send(self, mime: MIMEMessage) -> None:
        host = self.cfg.get("smtp_host") or self.env.smtp_host
        port = int(self.cfg.get("smtp_port") or self.env.smtp_port)
        use_tls = bool(self.cfg.get("smtp_use_tls", self.env.smtp_use_tls))
        user = self.cfg.get("smtp_username") or self.env.smtp_username
        with smtplib.SMTP(host, port, timeout=20) as s:
            if use_tls:
                s.starttls(context=ssl.create_default_context())
            if user and self.env.smtp_password:
                s.login(user, self.env.smtp_password)
            s.send_message(mime)
