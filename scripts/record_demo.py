"""Record the demonstration video (docs/demo/fieldticket-demo.mp4).

Plays the real app in a browser with on-screen captions: the normal path for sample T03
(flagged serial -> correction -> warranty -> invoice -> client dispute), then the EPA
refrigerant hold (T04), the AI-timeout fallback (T07), and the audit page.

Frames are browser screenshots taken on a steady clock during every pause, so captions and
pages always line up. ffmpeg (already on PATH) turns them into an MP4.

Needs: pip install -e ".[demo]"  and ffmpeg on PATH.
Run:   python scripts/record_demo.py
Uses the installed Microsoft Edge (set PLAYWRIGHT_CHANNEL to use another browser).
"""

from __future__ import annotations

import json
import os
import shutil
import subprocess
import sys
import tempfile
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))
sys.path.insert(0, str(ROOT / "src"))

from demo_walkthrough import start_server  # noqa: E402
from playwright.sync_api import Page, sync_playwright  # noqa: E402

from fieldticket.web import ROLE_LABELS, USERS  # noqa: E402

OUT = ROOT / "docs" / "demo" / "fieldticket-demo.mp4"
W, H = 1280, 720
FRAME_GAP = 0.12  # seconds between screenshots during pauses (~7 fps)
GITHUB = "https://github.com/GustavoCosta-04/fieldticket-ai"

CAPTION_JS = """
(text) => {
  let el = document.getElementById('__demo_caption');
  if (!el) {
    el = document.createElement('div');
    el.id = '__demo_caption';
    el.style.cssText = 'position:fixed;left:50%;bottom:28px;transform:translateX(-50%);z-index:99999;' +
      'max-width:82%;background:rgba(17,24,39,.88);color:#fff;font:600 20px/1.35 Segoe UI,Arial,sans-serif;' +
      'padding:12px 22px;border-radius:10px;box-shadow:0 6px 24px rgba(0,0,0,.25);text-align:center;' +
      'pointer-events:none';
    document.body.appendChild(el);
  }
  el.textContent = text;
  el.style.display = text ? 'block' : 'none';
}
"""

CARD = """<!doctype html><html><body style="margin:0;height:100vh;display:flex;align-items:center;
justify-content:center;background:#1f4e79;font-family:Segoe UI,Arial,sans-serif;color:#fff">
<div style="text-align:center;max-width:900px">{body}</div></body></html>"""


class Recorder:
    """Drives the page and keeps a list of (time, jpeg) frames."""

    def __init__(self, page: Page, base: str) -> None:
        self.page, self.base, self.text = page, base, ""
        self.frames: list[tuple[float, bytes]] = []

    # ---- frames --------------------------------------------------------------------------
    def snap(self) -> None:
        self.frames.append((time.perf_counter(), self.page.screenshot(type="jpeg", quality=85)))

    def wait(self, secs: float) -> None:
        end = time.perf_counter() + secs
        self.snap()
        while time.perf_counter() < end:
            time.sleep(max(0.0, FRAME_GAP - 0.05))
            self.snap()

    # ---- captions and pages ------------------------------------------------------------
    def say(self, text: str, secs: float = 3.0) -> None:
        self.text = text
        self.page.evaluate(CAPTION_JS, text)
        self.wait(secs)

    def _loaded(self) -> None:
        self.page.wait_for_load_state("domcontentloaded")
        self.page.evaluate(CAPTION_JS, self.text)
        self.snap()

    def go(self, path: str) -> None:
        self.page.goto(self.base + path)
        self._loaded()

    def mark(self, selector: str, secs: float = 0.9) -> None:
        loc = self.page.locator(selector).first
        loc.scroll_into_view_if_needed()
        loc.evaluate("e => { e.dataset.oldOutline = e.style.outline; e.style.outline = '4px solid #f5a524';"
                     " e.style.outlineOffset = '3px'; }")
        self.wait(secs)
        loc.evaluate("e => { e.style.outline = e.dataset.oldOutline || ''; }")

    def click(self, selector: str, secs: float = 0.9) -> None:
        self.mark(selector, secs)
        self.page.locator(selector).first.click()
        self._loaded()

    def type(self, selector: str, text: str) -> None:
        loc = self.page.locator(selector).first
        loc.scroll_into_view_if_needed()
        loc.click()
        for ch in text:
            loc.press_sequentially(ch)
            self.snap()
        self.wait(0.5)

    def scroll_to(self, selector: str, secs: float = 0.6) -> None:
        self.page.locator(selector).first.scroll_into_view_if_needed()
        self.wait(secs)

    def login(self, uid: str) -> None:
        name, role = USERS[uid]
        self.go("/login")
        self.say(f"Switching to {name} ({ROLE_LABELS[role]})", 1.2)
        self.click(f"button[value='{uid}']", 0.6)

    def case(self, uid: str, cid: str) -> None:
        self.login(uid)
        self.go(f"/cases/{cid}")

    def card(self, body: str, secs: float) -> None:
        self.text = ""
        self.page.set_content(CARD.format(body=body))
        self.wait(secs)

    def submit(self, sample: str, caption: str) -> str:
        self.login("tech-01")
        self.go("/submit")
        self.say(caption, 1.5)
        self.mark("select[name=sample]", 0.6)
        self.page.select_option("select[name=sample]", sample)
        self.wait(0.8)
        self.click("button.btn.primary")
        return self.page.url.split("/cases/")[1].split("?")[0]


def script(r: Recorder, base: str) -> None:
    page = r.page
    r.card('<div style="font-size:54px;font-weight:700">FieldTicket AI</div>'
           '<div style="font-size:26px;margin-top:10px">AI-assisted field ticket extraction and warranty '
           'reconciliation for commercial HVAC contractors</div>'
           '<div style="font-size:20px;margin-top:34px;opacity:.85">CEN 4010 Final Project demo &middot; '
           'Gustavo Costa</div><div style="font-size:16px;margin-top:22px;opacity:.7">'
           'Synthetic data only &middot; offline (simulated) AI extractor</div>', 5)

    # 1. Technician submits T03
    r.go("/login")
    r.say("Each role has a demo user. The server checks every action against the user's role.", 4)
    cid = r.submit("T03", "Maria, a field technician, submits a photo of her paper service ticket (sample T03).")
    r.say("The AI reads the ticket right away. The case goes to the dispatch coordinator.", 3.5)

    # 2. Coordinator review
    r.case("coord-01", cid)
    r.say("Dana, the coordinator, sees the ticket image next to every field the AI extracted.", 4)
    r.scroll_to("#review")
    r.say("Each field has a confidence score. Pointing at a row shows where it came from on the image.", 1.0)
    for name in ("client_name", "labor_hours", "refrigerant_type", "equipment_serial"):
        page.hover(f"tr[data-field={name}]")
        r.wait(1.4)
    r.say("The serial number is smudged, so the AI marked it unreadable instead of guessing.", 3.5)
    page.mouse.move(5, 5)
    r.scroll_to("section.action")
    r.say("Dana tries to finish the review...", 1.5)
    r.click("text=Mark ticket reviewed")
    r.say("...and the system refuses: required and flagged fields still need a decision.", 4)
    r.click("text=Accept all unflagged fields")
    r.say("She accepts the confident fields in one logged action. Flagged fields still need their own decision.", 4)
    r.scroll_to("figure.docfig >> nth=1", 0.3)
    r.say("The nameplate photo shows the real serial number.", 3)
    serial = json.loads((ROOT / "sample_data/tickets/T03.truth.json").read_text())["fields"]["equipment_serial"]
    r.scroll_to("tr[data-field=equipment_serial]", 0.2)
    r.say("Dana types the serial from the nameplate. The AI's original reading is kept in the history.", 0.8)
    r.type("tr[data-field=equipment_serial] input[name=new_value]", serial)
    r.click("tr[data-field=equipment_serial] button[value=correct]", 0.6)
    r.click("text=Mark ticket reviewed")
    r.say("Review done. The system now checks the parts and warranty against reference data.", 3)

    # 3. Reconciliation
    r.scroll_to("#findings")
    r.mark("#findings", 1.0)
    r.say("The capacitor matches the parts catalog. The unit is in its warranty window, but only the "
          "Operations Manager may approve a warranty.", 5)
    r.click("button[value=bill]")
    r.click("text=Finish check")
    r.say("The warranty match goes to the Operations Manager's queue.", 3)
    # A coordinator's direct request to the server is refused and logged (shown at the end).
    page.request.post(f"{base}/cases/{cid}/warranty", form={"decision": "approve", "note": "direct request"})

    # 4. OM decision
    r.case("om-01", cid)
    r.say("Sam, the Operations Manager, sees the unit, the warranty window, and the service date.", 4)
    r.type("section.action input[name=note]", "Unit in warranty window; file the claim")
    r.click("button[value=approve]")
    r.say("He approves the credit. That approval is a record tied to Sam, usable once.", 3.5)

    # 5. Invoice
    r.case("coord-01", cid)
    r.scroll_to("#invoice")
    r.mark("#invoice", 0.8)
    r.say("The invoice is computed with exact arithmetic, never by the AI. Each line says where it came from.", 5)
    r.scroll_to("section.action")
    r.say("Nothing reaches the client without a named approval.", 2.5)
    r.click("section.action button.primary")
    r.say("Approved: a one-time release token posts it to the (mock) ERP, and the client can see it.", 4)

    # 6. Client dispute
    r.case("client-ap-01", cid)
    r.say("The client's accounts payable desk receives the invoice and disputes a line.", 2.5)
    r.type("input[name=note]", "Capacitor quantity should be 1, not 2")
    r.click("text=Dispute invoice")
    r.say("The case goes back to the coordinator and must pass the same gates again.", 3.5)

    # 7. Exceptions
    r.card('<div style="font-size:40px;font-weight:700">Exception paths</div>'
           '<div style="font-size:22px;margin-top:14px">EPA refrigerant hold &middot; AI outage</div>', 2.5)
    cid4 = r.submit("T04", "Sample T04: refrigerant work is marked, but the quantity is blank.")
    r.case("coord-01", cid4)
    r.click("text=Accept all unflagged fields", 0.5)
    r.click("text=Mark ticket reviewed")
    r.mark("section.action", 1.0)
    r.say("EPA Section 608: the case is held until a person enters the refrigerant quantity.", 4.5)
    r.case("tech-01", cid4)
    r.say("Maria enters the quantity, and the hold is released with her name on it.", 0.8)
    r.type("input[name=qty_lb]", "1.75")
    r.click("text=Confirm refrigerant data")
    r.say("Released. The case continues to the parts and warranty check.", 3)

    cid7 = r.submit("T07", "Sample T07: the AI provider times out.")
    r.case("coord-01", cid7)
    r.scroll_to("#review")
    r.mark("#review .flash.err", 0.8)
    r.say("No ticket is lost: the case falls back to manual entry from the image.", 4)

    # 8. Audit
    r.login("om-01")
    r.go("/admin")
    r.scroll_to("#rejected", 0.3)
    r.say("The audit log is hash-chained, so changes are detectable. Every refused action is recorded, "
          "including the coordinator's direct attempt to approve a warranty.", 6.5)

    r.card('<div style="font-size:44px;font-weight:700">FieldTicket AI</div>'
           '<div style="font-size:24px;margin-top:18px">The AI proposes. Rules and named people decide.</div>'
           f'<div style="font-size:20px;margin-top:30px;opacity:.9">{GITHUB}</div>'
           '<div style="font-size:17px;margin-top:14px;opacity:.75">550 automated tests &middot; '
           '16 browser checks &middot; synthetic data only</div>', 5)


def encode(frames: list[tuple[float, bytes]], work: Path) -> None:
    work.mkdir(parents=True, exist_ok=True)
    lines = ["ffconcat version 1.0"]
    for i, (t, data) in enumerate(frames):
        name = f"f{i:05d}.jpg"
        (work / name).write_bytes(data)
        nxt = frames[i + 1][0] if i + 1 < len(frames) else t + 1.0
        lines += [f"file {name}", f"duration {max(nxt - t, 0.01):.3f}"]
    lines.append(f"file f{len(frames) - 1:05d}.jpg")  # the concat demuxer needs the last file twice
    (work / "frames.txt").write_text("\n".join(lines) + "\n", encoding="utf-8")
    OUT.parent.mkdir(parents=True, exist_ok=True)
    subprocess.run(["ffmpeg", "-y", "-loglevel", "error", "-f", "concat", "-safe", "0", "-i", str(work / "frames.txt"),
                    "-vf", "fps=30", "-c:v", "libx264", "-preset", "slow", "-crf", "26", "-pix_fmt", "yuv420p",
                    "-movflags", "+faststart", "-an", str(OUT)], check=True)
    print(f"{len(frames)} frames over {frames[-1][0] - frames[0][0]:.0f} s -> {OUT} "
          f"({OUT.stat().st_size / 1e6:.1f} MB)")


def main() -> int:
    if shutil.which("ffmpeg") is None:
        print("ffmpeg not found on PATH")
        return 1
    tmp = Path(tempfile.mkdtemp(prefix="fieldticket-video-"))
    base = start_server(tmp)
    with sync_playwright() as pw:
        browser = pw.chromium.launch(channel=os.environ.get("PLAYWRIGHT_CHANNEL", "msedge") or None)
        page = browser.new_page(viewport={"width": W, "height": H})
        r = Recorder(page, base)
        script(r, base)
        browser.close()
    encode(r.frames, tmp / "frames")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
