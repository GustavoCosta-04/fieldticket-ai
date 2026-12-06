"""Web UI (FastAPI + Jinja2). Run with:  python -m fieldticket.web

Every request that changes something calls FieldTicketService, which enforces roles,
approval gates, and auditing. The UI only decides what to show; it is not a security
boundary. The login screen is a demo identity picker for the synthetic accounts below,
not real authentication (see README, Known limitations).
"""

from __future__ import annotations

import argparse
import json
import threading
from pathlib import Path
from urllib.parse import quote

from fastapi import FastAPI, File, Form, Request, UploadFile
from fastapi.responses import FileResponse, HTMLResponse, JSONResponse, RedirectResponse
from fastapi.staticfiles import StaticFiles
from fastapi.templating import Jinja2Templates

from .config import SETTING_LABELS, AppConfig, load_config
from .db import connect
from .documents import DocumentRejected
from .errors import AccessDenied, CaseNotFound, FieldTicketError, NotReady
from .extraction import SAMPLE_DIR, make_extractor
from .identity import Actor, Role
from .reference import load_reference_data
from .service import FieldTicketService
from .ticket_schema import ALL_FIELDS, LABELS, REQUIRED_FIELDS
from .workflow import Status

HERE = Path(__file__).resolve().parent

# Synthetic demo accounts (docs/DATA_SOURCES.md, DS-01).
USERS: dict[str, tuple[str, Role]] = {
    "tech-01": ("Maria A.", Role.TECHNICIAN),
    "tech-02": ("Jon O.", Role.TECHNICIAN),
    "coord-01": ("Dana K.", Role.COORDINATOR),
    "om-01": ("Sam R.", Role.OPERATIONS_MANAGER),
    "client-ap-01": ("Bayview AP desk", Role.CLIENT_AP_VIEWER),
}
ROLE_LABELS = {
    Role.TECHNICIAN: "Field Technician", Role.COORDINATOR: "Dispatch Coordinator",
    Role.OPERATIONS_MANAGER: "Operations Manager", Role.CLIENT_AP_VIEWER: "Client AP",
}
STATUS_LABELS = {
    "AWAITING_COORDINATOR_REVIEW": "Needs review", "PENDING_CLARIFICATION": "Waiting on technician",
    "HELD_REFRIGERANT_DATA": "Held: refrigerant data", "AWAITING_PARTS_DISPOSITION": "Parts & warranty check",
    "WARRANTY_PENDING_OM": "Warranty decision", "EXCEPTION_HELD": "Exception review",
    "AWAITING_INVOICE_APPROVAL": "Invoice approval", "SENT_TO_CLIENT": "Sent to client",
    "PAID_CLOSED": "Paid", "DISPUTED": "Disputed",
}


def _actor(request: Request) -> Actor | None:
    uid = request.cookies.get("ft_user")
    if uid in USERS:
        return Actor(uid, USERS[uid][1])
    return None


def _back(case_id: str | None = None, *, msg: str = "", err: str = "", problems: list[str] | None = None):
    url = f"/cases/{case_id}" if case_id else "/"
    params = []
    if msg:
        params.append("msg=" + quote(msg))
    if err:
        params.append("err=" + quote(err))
    for p in problems or []:
        params.append("p=" + quote(p))
    return RedirectResponse(url + ("?" + "&".join(params) if params else ""), status_code=303)


def _money(cents: int | None) -> str:
    if cents is None:
        return "-"
    sign = "-" if cents < 0 else ""
    return f"{sign}${abs(cents) / 100:,.2f}"


def create_app(config: AppConfig | None = None, service: FieldTicketService | None = None) -> FastAPI:
    config = config or load_config()
    if service is None:
        Path(config.db_path).parent.mkdir(parents=True, exist_ok=True)
        config.data_dir.mkdir(parents=True, exist_ok=True)
        conn = connect(config.db_path)
        if conn.execute("SELECT COUNT(*) FROM parts_catalog").fetchone()[0] == 0:
            load_reference_data(conn)
        extractor = make_extractor(config.extractor, model=config.claude_model,
                                   timeout_s=config.extraction_timeout_s)
        service = FieldTicketService(conn, config.data_dir, extractor)
    svc = service
    lock = threading.Lock()  # one shared SQLite connection; serialize access

    app = FastAPI(title="FieldTicket AI")
    app.mount("/static", StaticFiles(directory=HERE / "static"), name="static")
    templates = Jinja2Templates(directory=HERE / "templates")
    templates.env.add_extension("jinja2.ext.loopcontrols")
    templates.env.filters["num"] = lambda x: f"{float(x):g}"
    templates.env.globals.update(
        money=_money, LABELS=LABELS, ROLE_LABELS=ROLE_LABELS, STATUS_LABELS=STATUS_LABELS, USERS=USERS,
        Role=Role, Status=Status, REQUIRED=set(REQUIRED_FIELDS), ALL_FIELDS=ALL_FIELDS,
        extractor_name=svc.extractor.name,
    )

    def page(request: Request, name: str, actor: Actor | None, **ctx):
        return templates.TemplateResponse(request, name, {
            "actor": actor, "user_name": USERS[actor.actor_id][0] if actor else "",
            "msg": request.query_params.get("msg", ""), "err": request.query_params.get("err", ""),
            "problems": request.query_params.getlist("p"), **ctx})

    def run(case_id: str | None, fn, ok: str):
        """Call the service; turn domain errors into a message on the page."""
        try:
            with lock:
                fn()
        except NotReady as exc:
            return _back(case_id, err=str(exc), problems=exc.problems)
        except (FieldTicketError, DocumentRejected) as exc:
            return _back(case_id, err=f"{type(exc).__name__}: {exc}")
        return _back(case_id, msg=ok)

    # ---- login ----------------------------------------------------------------------------

    @app.get("/login", response_class=HTMLResponse)
    def login_page(request: Request):
        return page(request, "login.html", None)

    @app.post("/login")
    def login(user_id: str = Form(...)):
        resp = RedirectResponse("/", status_code=303)
        if user_id in USERS:
            resp.set_cookie("ft_user", user_id, httponly=True, samesite="lax")
        return resp

    @app.post("/logout")
    def logout():
        resp = RedirectResponse("/login", status_code=303)
        resp.delete_cookie("ft_user")
        return resp

    # ---- home and intake ------------------------------------------------------------------

    @app.get("/", response_class=HTMLResponse)
    def home(request: Request):
        actor = _actor(request)
        if actor is None:
            return RedirectResponse("/login", status_code=303)
        with lock:
            queue = svc.queue(actor)
            cases = svc.all_cases(actor)
        return page(request, "home.html", actor, queue=queue, cases=cases)

    @app.get("/submit", response_class=HTMLResponse)
    def submit_page(request: Request):
        actor = _actor(request)
        if actor is None:
            return RedirectResponse("/login", status_code=303)
        samples = []
        for truth in sorted(SAMPLE_DIR.glob("T*.truth.json")):
            t = json.loads(truth.read_text(encoding="utf-8"))
            samples.append({"id": t["ticket"], "scenario": t["scenario"].replace("_", " ")})
        return page(request, "submit.html", actor, samples=samples)

    @app.post("/submit")
    async def submit(request: Request, work_order_no: str = Form(""), client_site_id: str = Form(""),
                     sample: str = Form(""), ticket: UploadFile | None = File(None),
                     nameplate: UploadFile | None = File(None)):
        actor = _actor(request)
        if actor is None:
            return RedirectResponse("/login", status_code=303)
        ticket_bytes = await ticket.read() if ticket and ticket.filename else b""
        plate_bytes = await nameplate.read() if nameplate and nameplate.filename else b""
        if sample and not ticket_bytes:
            if not (len(sample) == 3 and sample[0] == "T" and sample[1:].isdigit()):
                return _back(err="unknown sample")
            ticket_bytes = (SAMPLE_DIR / f"{sample}.png").read_bytes()
            plate = SAMPLE_DIR / f"{sample}_nameplate.png"
            if plate.exists() and not plate_bytes:
                plate_bytes = plate.read_bytes()
            work_order_no = work_order_no or f"WO-{sample}-{len(svc.all_cases(actor)) + 1:03d}"
            client_site_id = client_site_id or "site-synthetic"
        if not ticket_bytes:
            return RedirectResponse("/submit?err=" + quote("choose a sample or upload a ticket photo"), status_code=303)
        try:
            with lock:
                case_id = svc.submit_ticket(actor, work_order_no=work_order_no, client_site_id=client_site_id,
                                            ticket_image=ticket_bytes, nameplate_image=plate_bytes or None)
        except (FieldTicketError, DocumentRejected) as exc:
            return RedirectResponse("/submit?err=" + quote(str(exc)), status_code=303)
        return _back(case_id, msg="Ticket submitted. Extraction finished; the case is with the coordinator.")

    # ---- case page ------------------------------------------------------------------------

    @app.get("/cases/{case_id}", response_class=HTMLResponse)
    def case_page(request: Request, case_id: str):
        actor = _actor(request)
        if actor is None:
            return RedirectResponse("/login", status_code=303)
        try:
            with lock:
                view = svc.case_view(actor, case_id)
        except CaseNotFound:
            return _back(err="no such case")
        except AccessDenied as exc:
            return _back(err=str(exc))
        fields = {f.field_name: f for f in view["fields"]}
        return page(request, "case.html", actor, v=view, fields=fields)

    @app.get("/docs/{doc_id}")
    def document(request: Request, doc_id: str):
        actor = _actor(request)
        with lock:
            doc = svc.docs.get(doc_id)
            if actor is None or doc is None or not svc.can_view(actor, doc.case_id):
                return JSONResponse({"error": "not found"}, status_code=404)
            return FileResponse(svc.docs.path(doc), media_type=doc.mime_type)

    @app.get("/cases/{case_id}/audit.json")
    def audit_export(request: Request, case_id: str):
        actor = _actor(request)
        if actor is None:
            return JSONResponse({"error": "login required"}, status_code=401)
        try:
            with lock:
                data = svc.export_audit(actor, case_id)
        except FieldTicketError as exc:
            return JSONResponse({"error": str(exc)}, status_code=403)
        return JSONResponse(data, headers={"Content-Disposition": f'attachment; filename="{case_id}-audit.json"'})

    # ---- actions --------------------------------------------------------------------------

    def need(request: Request) -> Actor:
        actor = _actor(request)
        if actor is None:
            raise AccessDenied("log in first")
        return actor

    @app.post("/cases/{case_id}/review")
    def review(request: Request, case_id: str, field_name: str = Form(...), action: str = Form(...),
               new_value: str = Form(""), reason: str = Form("")):
        return run(case_id, lambda: svc.review_field(need(request), case_id, field_name, action,
                                                     new_value or None, reason), f"{LABELS.get(field_name, field_name)}: {action}ed")

    @app.post("/cases/{case_id}/accept-confident")
    def accept_confident(request: Request, case_id: str):
        return run(case_id, lambda: svc.accept_confident_fields(need(request), case_id),
                   "High-confidence fields accepted. Flagged fields still need a decision each.")

    @app.post("/cases/{case_id}/mark-reviewed")
    def mark_reviewed(request: Request, case_id: str):
        return run(case_id, lambda: svc.mark_reviewed(need(request), case_id), "Ticket reviewed.")

    @app.post("/cases/{case_id}/clarify")
    def clarify(request: Request, case_id: str, note: str = Form("")):
        return run(case_id, lambda: svc.request_clarification(need(request), case_id, note),
                   "Sent back to the technician.")

    @app.post("/cases/{case_id}/reply")
    async def reply(request: Request, case_id: str, note: str = Form(""), photo: UploadFile | None = File(None)):
        data = await photo.read() if photo and photo.filename else None
        return run(case_id, lambda: svc.reply_clarification(need(request), case_id, note, data),
                   "Reply sent to the coordinator.")

    @app.post("/cases/{case_id}/refrigerant")
    def refrigerant(request: Request, case_id: str, qty_lb: str = Form(""), refrigerant_type: str = Form("")):
        return run(case_id, lambda: svc.confirm_refrigerant(need(request), case_id, qty_lb, refrigerant_type),
                   "Refrigerant data confirmed.")

    @app.post("/cases/{case_id}/findings/{finding_id}")
    def finding(request: Request, case_id: str, finding_id: str, disposition: str = Form(...),
                note: str = Form(""), unit_price: str = Form(""), qty: str = Form("")):
        def go():
            price = int(round(float(unit_price) * 100)) if unit_price.strip() else None
            q = float(qty) if qty.strip() else None
            svc.dispose_finding(need(request), case_id, finding_id, disposition, note=note,
                                unit_price_cents=price, qty=q)
        try:
            return run(case_id, go, "Finding recorded.")
        except ValueError:
            return _back(case_id, err="price and quantity must be numbers")

    @app.post("/cases/{case_id}/finish-disposition")
    def finish(request: Request, case_id: str):
        return run(case_id, lambda: svc.finish_disposition(need(request), case_id), "Parts and warranty check done.")

    @app.post("/cases/{case_id}/warranty")
    def warranty(request: Request, case_id: str, decision: str = Form(...), note: str = Form("")):
        return run(case_id, lambda: svc.decide_warranty(need(request), case_id, decision, note),
                   f"Warranty {decision}d.")

    @app.post("/cases/{case_id}/approve-exception")
    def approve_exception(request: Request, case_id: str, note: str = Form("")):
        return run(case_id, lambda: svc.approve_exception(need(request), case_id, note),
                   "Exception approved and invoice released.")

    @app.post("/cases/{case_id}/approve-invoice")
    def approve_invoice(request: Request, case_id: str):
        return run(case_id, lambda: svc.approve_invoice(need(request), case_id),
                   "Invoice approved and posted to the mock ERP.")

    @app.post("/cases/{case_id}/dispute")
    def dispute(request: Request, case_id: str, note: str = Form("")):
        # The client cannot see the case once it is back in review, so return to the home page.
        resp = run(case_id, lambda: svc.dispute(need(request), case_id, note),
                   "Dispute sent. The invoice is back with the coordinator.")
        if "msg=" in resp.headers["location"]:
            return _back(None, msg="Dispute sent. The invoice is back with the contractor's office.")
        return resp

    @app.post("/cases/{case_id}/simulate-payment")
    def pay(request: Request, case_id: str):
        return run(case_id, lambda: svc.simulate_payment(need(request), case_id), "Payment recorded (simulated).")

    # ---- Operations Manager settings and audit ------------------------------------------

    @app.get("/admin", response_class=HTMLResponse)
    def admin(request: Request):
        actor = _actor(request)
        if actor is None or actor.role is not Role.OPERATIONS_MANAGER:
            return _back(err="Operations Manager only")
        with lock:
            settings = svc.settings()
            problems = svc.wf.audit.verify()
            count = svc.conn.execute("SELECT COUNT(*) FROM audit_events").fetchone()[0]
            head = svc.conn.execute("SELECT seq, hash FROM audit_events ORDER BY seq DESC LIMIT 1").fetchone()
            rejected = [dict(r) for r in svc.conn.execute(
                "SELECT * FROM audit_events WHERE type = 'action_rejected' ORDER BY seq DESC LIMIT 15")]
        for r in rejected:
            r["payload"] = json.loads(r["payload"])
        return page(request, "admin.html", actor, settings=settings, labels=SETTING_LABELS,
                    problems=problems or [], chain_count=count, head=head, rejected=rejected,
                    chain_problems=problems)

    @app.post("/admin/settings")
    def save_setting(request: Request, key: str = Form(...), value: str = Form(...)):
        try:
            with lock:
                svc.set_setting(need(request), key, value)
        except FieldTicketError as exc:
            return RedirectResponse("/admin?err=" + quote(str(exc)), status_code=303)
        return RedirectResponse("/admin?msg=" + quote(f"{SETTING_LABELS[key]} set to {value}"), status_code=303)

    return app


def main() -> None:
    import uvicorn

    parser = argparse.ArgumentParser(description="Run the FieldTicket AI prototype")
    parser.add_argument("--host", default="127.0.0.1")
    parser.add_argument("--port", type=int, default=8000)
    parser.add_argument("--reset", action="store_true", help="delete the local database and uploads first")
    args = parser.parse_args()
    config = load_config()
    if args.reset:
        import shutil
        Path(config.db_path).unlink(missing_ok=True)
        if config.data_dir.exists() and config.data_dir.name == "uploads":
            shutil.rmtree(config.data_dir)
    print(f"FieldTicket AI  |  extractor: {config.extractor}  |  database: {config.db_path}")
    uvicorn.run(create_app(config), host=args.host, port=args.port)


if __name__ == "__main__":
    main()
