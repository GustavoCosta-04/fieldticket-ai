"""Scripted end-to-end demo through the real web UI, saving screenshots as evidence.

Starts the app on a fresh temporary database (simulated extractor), then plays each role
through the normal path and the main exception paths with a real browser:

  1. T03  smudged serial: flagged field, coordinator corrects it from the nameplate photo,
          warranty match goes to the Operations Manager, credit applied, invoice released,
          client disputes, case returns to review
  2. T04  refrigerant quantity blank: case held until the technician enters it (EPA 608)
  3. T06  10.5 labor hours: invoice exception, only the Operations Manager can release it
  4. T07  provider timeout: falls back to manual entry
  5. T11  confident misread of a part number: not flagged by confidence, caught by the
          parts check because it does not match the catalog
  6. Forbidden requests sent straight to the server (bypassing the UI) are rejected and logged

Run:   pip install playwright      (uses the Microsoft Edge already installed; set
       PLAYWRIGHT_CHANNEL=chrome or run `playwright install chromium` to use another browser)
       python scripts/demo_walkthrough.py
Output: docs/screenshots/*.png and a pass/fail line per check.
"""

from __future__ import annotations

import json
import os
import socket
import sys
import tempfile
import threading
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

import uvicorn  # noqa: E402
from playwright.sync_api import Page, sync_playwright  # noqa: E402

from fieldticket.config import AppConfig  # noqa: E402
from fieldticket.web import create_app  # noqa: E402

SHOTS = ROOT / "docs" / "screenshots"
CHECKS: list[tuple[str, bool]] = []


def check(name: str, ok: bool) -> None:
    CHECKS.append((name, ok))
    print(("PASS " if ok else "FAIL ") + name)


def free_port() -> int:
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


def start_server(tmp: Path) -> str:
    cfg = AppConfig(db_path=str(tmp / "demo.db"), data_dir=tmp / "uploads", extractor="simulated",
                    claude_model="claude-opus-5-5", extraction_timeout_s=60)
    port = free_port()
    server = uvicorn.Server(uvicorn.Config(create_app(cfg), host="127.0.0.1", port=port, log_level="warning"))
    threading.Thread(target=server.run, daemon=True).start()
    for _ in range(100):
        if server.started:
            break
        time.sleep(0.05)
    return f"http://127.0.0.1:{port}"


class Demo:
    def __init__(self, page: Page, base: str) -> None:
        self.page, self.base = page, base

    def login(self, uid: str) -> None:
        self.page.goto(self.base + "/login")
        self.page.click(f"button[value='{uid}']")

    def submit(self, sample: str) -> str:
        self.login("tech-01")
        self.page.goto(self.base + "/submit")
        self.page.select_option("select[name=sample]", sample)
        self.page.click("text=Submit ticket >> nth=-1")
        self.page.wait_for_url("**/cases/**")
        return self.page.url.split("/cases/")[1].split("?")[0]

    def case(self, uid: str, case_id: str) -> None:
        self.login(uid)
        self.page.goto(f"{self.base}/cases/{case_id}")

    def status(self) -> str:
        return self.page.locator("h1 .status").inner_text().strip()

    def shot(self, name: str, selector: str | None = None) -> None:
        path = SHOTS / f"{name}.png"
        if selector:
            self.page.locator(selector).first.screenshot(path=str(path))
        else:
            self.page.screenshot(path=str(path), full_page=False)


def main() -> int:
    SHOTS.mkdir(parents=True, exist_ok=True)
    tmp = Path(tempfile.mkdtemp(prefix="fieldticket-demo-"))
    base = start_server(tmp)
    channel = os.environ.get("PLAYWRIGHT_CHANNEL", "msedge")
    with sync_playwright() as pw:
        browser = pw.chromium.launch(channel=channel or None)
        page = browser.new_page(viewport={"width": 1440, "height": 1000}, device_scale_factor=1.25)
        d = Demo(page, base)

        d.page.goto(base + "/login")
        d.shot("01_login")

        # ---- 1. T03: flagged serial -> correction -> warranty -> release -> dispute ---------
        cid = d.submit("T03")
        d.case("coord-01", cid)
        check("T03 arrives in coordinator review", d.status() == "Needs review")
        d.page.hover("tr[data-field=equipment_serial]")
        d.shot("02_review_flagged_serial")
        d.shot("02b_review_split", "#review")

        d.page.click("text=Mark ticket reviewed")
        check("review blocked while serial is unreadable", "open items" in d.page.content())
        d.shot("03_review_blocked", ".flash.err")

        d.page.click("text=Accept all unflagged fields")
        row = d.page.locator("tr[data-field=equipment_serial]")
        truth = json.loads((ROOT / "sample_data/tickets/T03.truth.json").read_text())
        row.locator("input[name=new_value]").fill(truth["fields"]["equipment_serial"])
        row.locator("button[value=correct]").click()
        d.page.click("text=Mark ticket reviewed")
        check("T03 moves to parts and warranty check", d.status() == "Parts & warranty check")
        d.shot("04_findings", "#findings")
        d.page.locator("button[value=bill]").first.click()
        d.page.click("text=Finish check")
        check("warranty match routed to Operations Manager", d.status() == "Warranty decision")

        # The coordinator tries to approve the warranty by posting directly to the server.
        r = d.page.request.post(f"{base}/cases/{cid}/warranty", form={"decision": "approve", "note": "x"})
        d.page.goto(f"{base}/cases/{cid}")
        check("coordinator's direct warranty approval is rejected",
              d.status() == "Warranty decision" and "rejected" in d.page.content())

        d.case("om-01", cid)
        d.shot("05_om_warranty_decision", "section.action")
        d.page.fill("section.action input[name=note]", "Unit in warranty window; file claim")
        d.page.click("button[value=approve]")
        check("after OM approval, invoice waits for approval", d.status() == "Invoice approval")
        d.case("coord-01", cid)
        d.shot("06_invoice_with_warranty_credit", "#invoice")
        d.page.click("section.action button.primary")
        check("approved invoice is sent to client", d.status() == "Sent to client")

        d.case("client-ap-01", cid)
        d.shot("07_client_view")
        d.page.fill("input[name=note]", "Capacitor quantity should be 1, not 2")
        d.page.click("text=Dispute invoice")
        d.case("coord-01", cid)
        check("dispute returns the case to coordinator review", d.status() == "Needs review")
        d.shot("08_audit_trail", "#audit")

        # ---- 2. T04: refrigerant hold ------------------------------------------------------
        cid4 = d.submit("T04")
        d.case("coord-01", cid4)
        d.page.click("text=Accept all unflagged fields")
        d.page.click("text=Mark ticket reviewed")
        check("T04 held for missing refrigerant quantity", d.status() == "Held: refrigerant data")
        d.case("tech-01", cid4)
        d.shot("09_refrigerant_hold", "section.action")
        d.page.fill("input[name=qty_lb]", "1.75")
        d.page.click("text=Confirm refrigerant data")
        check("hold released only after a person enters the quantity", d.status() == "Parts & warranty check")

        # ---- 3. T06: exception invoice ------------------------------------------------------
        cid6 = d.submit("T06")
        d.case("coord-01", cid6)
        d.page.click("text=Accept all unflagged fields")
        d.page.click("text=Mark ticket reviewed")
        for b in d.page.locator("button[value=bill]").all():
            d.page.locator("button[value=bill]").first.click()
        d.page.click("text=Finish check")
        check("T06 invoice held as an exception", d.status() == "Exception review")
        r = d.page.request.post(f"{base}/cases/{cid6}/approve-invoice")
        d.page.goto(f"{base}/cases/{cid6}")
        check("coordinator cannot release an exception invoice", d.status() == "Exception review")
        d.case("om-01", cid6)
        d.shot("10_exception_review", "section.action")
        d.page.fill("section.action input[name=note]", "Two-tech job approved by client in advance")
        d.page.click("text=Approve and release invoice")
        check("OM releases the exception invoice", d.status() == "Sent to client")

        # ---- 4. T07: provider timeout -> manual entry ---------------------------------------
        cid7 = d.submit("T07")
        d.case("coord-01", cid7)
        check("T07 timeout falls back to manual entry",
              d.status() == "Needs review" and "No AI draft" in d.page.content())
        d.shot("11_manual_entry", "#review")

        # ---- 5. T11: confident misread caught by the parts check -----------------------------
        cid11 = d.submit("T11")
        d.case("coord-01", cid11)
        d.page.click("text=Accept all unflagged fields")
        d.page.click("text=Mark ticket reviewed")
        check("T11 misread part shows up as not in catalog", "PART_NOT_IN_CATALOG" in d.page.content())
        d.shot("12_misread_part_unmatched", "#findings")

        # ---- 6. settings and audit ------------------------------------------------------------
        d.login("om-01")
        d.page.goto(base + "/admin")
        check("audit hash chain verifies", "Hash chain verified" in d.page.content())
        d.shot("13_admin_audit")
        d.shot("14_rejected_actions", "#rejected")
        browser.close()

    failed = [n for n, ok in CHECKS if not ok]
    print(f"\n{len(CHECKS) - len(failed)}/{len(CHECKS)} checks passed; screenshots in {SHOTS}")
    return 1 if failed else 0


if __name__ == "__main__":
    raise SystemExit(main())
