"""Generate the diagrams used in the README and the Solution Design Report.

  docs/diagrams/workflow.svg       how one ticket moves, by role, with the human gates
  docs/diagrams/architecture.svg   components C1-C15 in the two canonical pipelines
  docs/diagrams/state_machine.svg  drawn from workflow.EDGES, so it always matches the code

PNG copies (for the Word report) are rendered with Playwright + the installed Edge:
  python scripts/make_diagrams.py            # SVG + PNG
  python scripts/make_diagrams.py --svg-only
"""

from __future__ import annotations

import argparse
import math
import sys
from html import escape
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from fieldticket.identity import PERMISSIONS, Role  # noqa: E402
from fieldticket.workflow import EDGES, SYSTEM, Status  # noqa: E402

OUT = ROOT / "docs" / "diagrams"
FONT = "Segoe UI, Arial, Helvetica, sans-serif"

C = {  # palette
    "ink": "#1d2433", "muted": "#667085", "line": "#98a2b3", "bg": "#ffffff",
    "human": "#e7f5ee", "human_b": "#1e7f4f",
    "ai": "#efe9fb", "ai_b": "#6941c6",
    "rule": "#fff4e0", "rule_b": "#b54708",
    "store": "#eef2f6", "store_b": "#475467",
    "ext": "#f2f4f7", "gate": "#d92d20", "brand": "#1f4e79",
}


def svg(w: int, h: int, body: str, title: str) -> str:
    return (f'<svg xmlns="http://www.w3.org/2000/svg" width="{w}" height="{h}" viewBox="0 0 {w} {h}" '
            f'font-family="{FONT}" role="img" aria-label="{escape(title)}">\n'
            f'<title>{escape(title)}</title>\n'
            '<defs>'
            f'<marker id="arr" viewBox="0 0 10 10" refX="9" refY="5" markerWidth="7" markerHeight="7" orient="auto-start-reverse"><path d="M0,0 L10,5 L0,10 z" fill="{C["muted"]}"/></marker>'
            f'<marker id="arr-gate" viewBox="0 0 10 10" refX="9" refY="5" markerWidth="7" markerHeight="7" orient="auto-start-reverse"><path d="M0,0 L10,5 L0,10 z" fill="{C["rule_b"]}"/></marker>'
            '</defs>\n'
            f'<rect width="{w}" height="{h}" fill="{C["bg"]}"/>\n{body}</svg>\n')


def text_lines(x, y, lines, size=13, weight="400", color=None, anchor="middle", lh=None):
    lh = lh or size * 1.25
    color = color or C["ink"]
    out = []
    for i, line in enumerate(lines):
        out.append(f'<text x="{x}" y="{y + i * lh:.1f}" font-size="{size}" font-weight="{weight}" '
                   f'fill="{color}" text-anchor="{anchor}">{escape(line)}</text>')
    return "".join(out)


def box(x, y, w, h, lines, kind="human", size=13, title=None):
    fill, stroke = C[kind], C[kind + "_b"]
    out = f'<rect x="{x}" y="{y}" width="{w}" height="{h}" rx="9" fill="{fill}" stroke="{stroke}" stroke-width="1.6"/>'
    n = len(lines) + (1 if title else 0)
    ty = y + h / 2 - (n - 1) * size * 0.62 + size * 0.35
    if title:
        out += text_lines(x + w / 2, ty, [title], size=size, weight="700", color=stroke)
        ty += size * 1.25
    out += text_lines(x + w / 2, ty, lines, size=size)
    return out


def arrow(points, gate=False, dashed=False, label=None, label_at=0.5, label_dy=-6, label_dx=0, anchor="middle"):
    color = C["rule_b"] if gate else C["muted"]
    d = "M" + " L".join(f"{px:.1f},{py:.1f}" for px, py in points)
    dash = ' stroke-dasharray="6 5"' if dashed else ""
    out = (f'<path d="{d}" fill="none" stroke="{color}" stroke-width="{2.2 if gate else 1.6}"{dash} '
           f'marker-end="url(#{"arr-gate" if gate else "arr"})"/>')
    if label:
        (x1, y1), (x2, y2) = points[0], points[-1]
        if len(points) > 2:
            (x1, y1), (x2, y2) = points[len(points) // 2 - 1], points[len(points) // 2]
        lx, ly = x1 + (x2 - x1) * label_at + label_dx, y1 + (y2 - y1) * label_at + label_dy
        out += (f'<text x="{lx:.1f}" y="{ly:.1f}" font-size="11.5" fill="{color}" text-anchor="{anchor}" '
                f'font-weight="{600 if gate else 400}" paint-order="stroke" stroke="#fff" stroke-width="4">{escape(label)}</text>')
    return out


# ---- 1. workflow -------------------------------------------------------------------------

def workflow() -> str:
    W, H = 1710, 700
    lanes = [("Field Technician", 70, 160), ("AI + rules (system)", 160, 330), ("Dispatch Coordinator", 330, 450),
             ("Operations Manager", 450, 560), ("ERP / Client", 560, 660)]
    b = []
    b.append(text_lines(24, 40, ["How one service ticket moves through FieldTicket AI"], size=20, weight="700", anchor="start"))
    for i, (name, y0, y1) in enumerate(lanes):
        b.append(f'<rect x="20" y="{y0}" width="{W - 40}" height="{y1 - y0}" fill="{"#fafbfc" if i % 2 else "#ffffff"}" stroke="#e4e7ec"/>')
        b.append(text_lines(34, (y0 + y1) / 2 + 5, [name], size=13.5, weight="700", color=C["brand"], anchor="start"))

    def bx(x, y, w, h, lines, kind, title, size=12.5):
        b.append(box(x, y, w, h, lines, kind, size=size, title=title))

    bx(190, 83, 170, 64, ["Photographs ticket", "+ nameplate"], "human", "1  Submit", 13)
    bx(390, 180, 210, 84, ["Claude vision reads ticket:", "value, confidence, source box", "per field (schema-checked)"], "ai", "2  AI extraction")
    bx(390, 272, 210, 44, ["timeout / bad output -> manual entry"], "rule", None, 11.5)
    bx(640, 83, 175, 64, ["Answers question or", "sends a new photo"], "human", "3a Clarify")
    bx(640, 355, 175, 80, ["Checks each field vs image;", "flagged (< 80% or", "unreadable) need a decision"], "human", "3  Review")
    bx(860, 180, 180, 84, ["refrigerant work but", "no type/qty -> HOLD", "until a person enters it"], "rule", "4  EPA 608 check")
    bx(1070, 180, 180, 84, ["parts vs catalog (S2)", "warranty vs registry (S3)", "exact match only"], "rule", "5  Reconcile")
    bx(1070, 355, 180, 80, ["bills or excludes each", "part finding; cannot", "approve warranty"], "human", "5a Dispose parts")
    bx(1280, 470, 160, 72, ["approves or denies", "warranty credit"], "human", "6  Warranty")
    bx(1280, 180, 160, 84, ["deterministic math;", "exception rules", "(total, hours, credit)"], "rule", "7  Draft invoice")
    bx(1470, 355, 150, 80, ["routine invoice:", "named approval"], "human", "8  Approve")
    bx(1470, 470, 150, 72, ["exception invoice:", "OM approval only"], "human", "8  Exception")
    bx(1470, 578, 150, 66, ["single-use token", "-> mock ERP -> client"], "rule", "9  Release", 12)

    # arrows (gate = needs a named human decision)
    b.append(arrow([(275, 147), (470, 180)]))
    b.append(arrow([(495, 316), (690, 355)]))
    b.append(arrow([(727, 355), (727, 147)], dashed=True, label="send back", label_at=0.5, label_dy=4, label_dx=8, anchor="start"))
    b.append(arrow([(815, 385), (930, 264)], gate=True, label="GATE: reviewed", label_at=0.5, label_dx=-10, anchor="end"))
    b.append(arrow([(1040, 222), (1070, 222)]))
    b.append(arrow([(1160, 264), (1160, 355)]))
    b.append(arrow([(1250, 420), (1300, 470)], gate=True))
    b.append(text_lines(1258, 462, ["warranty", "match"], size=11.5, weight="600", color=C["rule_b"], anchor="end", lh=13))
    b.append(arrow([(1250, 372), (1310, 264)], gate=True, label="GATE: done", label_at=0.55, label_dx=-6, anchor="end"))
    b.append(arrow([(1400, 470), (1400, 264)], gate=True, label="GATE", label_at=0.5, label_dx=6, label_dy=4, anchor="start"))
    b.append(arrow([(1440, 205), (1500, 355)]))
    b.append(arrow([(1440, 250), (1455, 250), (1455, 506), (1470, 506)]))
    b.append(arrow([(1620, 395), (1645, 395), (1645, 611), (1620, 611)], gate=True, label="GATE", label_at=0.5, label_dx=4, anchor="start"))
    b.append(arrow([(1545, 542), (1545, 578)], gate=True))
    b.append(arrow([(1470, 611), (770, 611), (770, 435)], dashed=True,
                   label="client dispute reopens the case (same gates again)", label_at=0.5, label_dy=-6))

    # legend
    lx, ly = 220, H - 28
    items = [("human", "person decides"), ("ai", "AI proposes (candidate only)"), ("rule", "deterministic rule / control")]
    for i, (k, t) in enumerate(items):
        x = lx + i * 260
        b.append(f'<rect x="{x}" y="{ly - 12}" width="22" height="14" rx="3" fill="{C[k]}" stroke="{C[k + "_b"]}"/>')
        b.append(text_lines(x + 30, ly, [t], size=12.5, anchor="start"))
    b.append(f'<line x1="{lx + 790}" y1="{ly - 5}" x2="{lx + 830}" y2="{ly - 5}" stroke="{C["rule_b"]}" stroke-width="2.4"/>')
    b.append(text_lines(lx + 838, ly, ["GATE: cannot pass without a named, logged human action"], size=12.5, anchor="start"))
    return svg(W, H, "".join(b), "How one service ticket moves through FieldTicket AI")


# ---- 2. architecture ---------------------------------------------------------------------

def architecture() -> str:
    W, H = 1500, 745
    b = [text_lines(24, 40, ["Solution architecture: two canonical pipelines, one guarded state machine"], size=20, weight="700", anchor="start")]
    # containers
    b.append(f'<rect x="20" y="70" width="700" height="520" rx="14" fill="#f8f5ff" stroke="{C["ai_b"]}" stroke-dasharray="7 5"/>')
    b.append(text_lines(40, 96, ["Document Intelligence pipeline (canonical 1)"], size=15, weight="700", color=C["ai_b"], anchor="start"))
    b.append(f'<rect x="740" y="70" width="740" height="520" rx="14" fill="#f4f8fd" stroke="{C["brand"]}" stroke-dasharray="7 5"/>')
    b.append(text_lines(760, 96, ["Case and Workflow Intelligence pipeline (canonical 6)"], size=15, weight="700", color=C["brand"], anchor="start"))

    def comp(x, y, cid, name, file, kind, w=200, h=74):
        return box(x, y, w, h, [name, file], kind, size=12.5, title=cid)

    b.append(comp(50, 120, "C1", "Ticket Intake", "service.submit_ticket", "store"))
    b.append(comp(50, 260, "C2", "Document Store", "documents.py (SHA-256)", "store"))
    b.append(comp(290, 120, "C3", "GenAI Extraction", "extraction.py", "ai"))
    b.append(comp(290, 260, "C4", "Fact Store", "facts.py", "store"))
    b.append(comp(290, 400, "C5", "Reconciliation", "reconciliation.py", "rule"))
    b.append(comp(510, 260, "C11", "Coordinator Workbench", "web.py + case.html", "human"))
    b.append(comp(510, 400, "C6", "Invoice Composer", "invoicing.py", "rule"))

    b.append(comp(780, 120, "C8", "Orchestrator + Gate", "workflow.py + service.py", "rule", w=220))
    b.append(comp(1030, 120, "C7", "Case + State Store", "cases.py", "store"))
    b.append(comp(1260, 120, "C9", "Task + Queues", "service.queue()", "store"))
    b.append(comp(780, 260, "C12", "Ops Manager Workbench", "web.py + admin.html", "human", w=220))
    b.append(comp(1030, 260, "C13", "ERP Adapter", "release.py (tokens)", "rule"))
    b.append(comp(1260, 260, "C14", "Audit Record", "audit.py (hash chain)", "store"))
    b.append(f'<rect x="1260" y="400" width="200" height="74" rx="9" fill="#fff" stroke="{C["line"]}" stroke-dasharray="5 4"/>')
    b.append(text_lines(1360, 430, ["C10 Deadline + SLA Monitor", "not built (out of scope)"], size=12.5, color=C["muted"]))
    b.append(comp(780, 400, "", "Client AP view", "dispute -> C1 (I-12)", "human", w=220))

    # cross-cutting identity bar
    b.append(f'<rect x="20" y="605" width="1460" height="44" rx="10" fill="{C["store"]}" stroke="{C["store_b"]}"/>')
    b.append(text_lines(750, 633, ["C15 Identity and Access (identity.py): 4 human roles + system role; checked on every action and every transition"], size=13.5, weight="600"))

    # externals
    b.append(f'<rect x="520" y="118" width="185" height="58" rx="9" fill="{C["ext"]}" stroke="{C["store_b"]}" stroke-dasharray="4 3"/>')
    b.append(text_lines(612, 142, ["External: Claude API", "or offline simulated mode"], size=12))
    b.append(f'<rect x="1015" y="670" width="230" height="58" rx="9" fill="{C["ext"]}" stroke="{C["store_b"]}" stroke-dasharray="4 3"/>')
    b.append(text_lines(1130, 694, ["External: ERP / billing", "mock table in the prototype"], size=12.5))

    # flows
    b.append(arrow([(150, 194), (150, 260)], label="I-2", label_at=0.5, label_dy=4))
    b.append(arrow([(250, 157), (290, 157)], label="I-3", label_dy=-8))
    b.append(arrow([(390, 194), (390, 260)], label="I-4 candidates", label_at=0.5, label_dy=4))
    b.append(arrow([(490, 297), (510, 297)]))
    b.append(arrow([(390, 334), (390, 400)], label="validated facts only", label_at=0.5, label_dy=4))
    b.append(arrow([(490, 437), (510, 437)], label="I-8"))
    b.append(arrow([(520, 147), (490, 147)], dashed=True, label="I-15", label_dy=-8))
    b.append(arrow([(720, 300), (780, 160)], gate=True, label="review actions (I-6)", label_at=0.45, label_dy=-10))
    b.append(arrow([(1000, 157), (1030, 157)], gate=True))
    b.append(arrow([(1230, 157), (1260, 157)]))
    b.append(arrow([(890, 260), (890, 194)], gate=True, label="approvals (I-9)", label_at=0.5, label_dy=0))
    b.append(arrow([(1000, 180), (1060, 260)], gate=True, label="release token (I-10)", label_at=0.6, label_dy=-2))
    b.append(arrow([(1130, 334), (1130, 670)], label="I-11", label_at=0.35, label_dx=8, anchor="start"))
    b.append(arrow([(1200, 194), (1300, 260)], dashed=True, label="I-14 every event", label_at=0.6, label_dy=-4))
    return svg(W, H, "".join(b), "Solution architecture")


# ---- 3. state machine --------------------------------------------------------------------

POS = {
    S: p for S, p in {
        Status.SUBMITTED: (0, 0), Status.EXTRACTING: (1, 0), Status.AI_DRAFTED: (2, 0),
        Status.AWAITING_COORDINATOR_REVIEW: (3, 0), Status.COORDINATOR_REVIEWED: (4, 0), Status.RECONCILING: (5, 0),
        Status.EXTRACTION_FAILED: (2, 1), Status.PENDING_CLARIFICATION: (3, 1), Status.HELD_REFRIGERANT_DATA: (4, 1),
        Status.AWAITING_PARTS_DISPOSITION: (5, 1), Status.WARRANTY_PENDING_OM: (4, 2), Status.READY_TO_DRAFT: (5, 2),
        Status.EXCEPTION_HELD: (4, 3), Status.INVOICE_DRAFTED: (5, 3), Status.DISPUTED: (1, 3),
        Status.PAID_CLOSED: (0, 4), Status.SENT_TO_CLIENT: (1, 4), Status.APPROVED_FOR_RELEASE: (2, 4),
        Status.AWAITING_INVOICE_APPROVAL: (3, 4),
    }.items()
}
ROLE_SHORT = {Role.TECHNICIAN: "Tech", Role.COORDINATOR: "Coord", Role.OPERATIONS_MANAGER: "OM"}


def state_machine() -> str:
    BW, BH, GX, GY, X0, Y0 = 196, 54, 236, 128, 30, 80
    W, H = X0 * 2 + 5 * GX + BW, Y0 + 4 * GY + BH + 80

    def rect(s):
        c, r = POS[s]
        return X0 + c * GX, Y0 + r * GY

    def center(s):
        x, y = rect(s)
        return x + BW / 2, y + BH / 2

    def clip(s, dx, dy):
        cx, cy = center(s)
        tx = (BW / 2) / abs(dx) if dx else math.inf
        ty = (BH / 2) / abs(dy) if dy else math.inf
        t = min(tx, ty)
        return cx + dx * t, cy + dy * t

    b = [text_lines(24, 40, ["Case state machine (generated from workflow.EDGES)"], size=20, weight="700", anchor="start")]
    human_states = {s for (a, s), g in EDGES.items() if g is not SYSTEM} | {a for (a, s), g in EDGES.items() if g is not SYSTEM}
    for s in Status:
        x, y = rect(s)
        waiting = any(a == s and g is not SYSTEM for (a, _), g in EDGES.items())
        fill, stroke = (C["rule"], C["rule_b"]) if waiting else (C["store"], C["store_b"])
        if s is Status.PAID_CLOSED:
            fill, stroke = C["human"], C["human_b"]
        b.append(f'<rect x="{x}" y="{y}" width="{BW}" height="{BH}" rx="8" fill="{fill}" stroke="{stroke}" stroke-width="1.6"/>')
        label = s.value.replace("_", " ")
        words, lines, cur = label.split(), [], ""
        for w_ in words:
            if len(cur) + len(w_) + 1 > 20 and cur:
                lines.append(cur)
                cur = w_
            else:
                cur = (cur + " " + w_).strip()
        lines.append(cur)
        b.append(text_lines(x + BW / 2, y + BH / 2 - (len(lines) - 1) * 7 + 5, lines, size=12, weight="600"))
    del human_states

    edges = list(EDGES.items())
    pairs = {(a, s) for (a, s), _ in edges}
    for (a, s), gate in edges:
        human = gate is not SYSTEM
        roles = [r for r, acts in PERMISSIONS.items() if gate.action in acts and r in ROLE_SHORT]
        label = "/".join(ROLE_SHORT[r] for r in roles) if human else None
        if human and gate.approval:
            label += " + approval"
        if (a, s) == (Status.DISPUTED, Status.AWAITING_COORDINATOR_REVIEW):
            x1, y1 = rect(a)
            x2, y2 = rect(s)
            ymid = Y0 + BH + (GY - BH) / 2
            pts = [(x1 + BW / 2, y1), (x1 + BW / 2, ymid + 8), (x2 + 30, ymid + 8), (x2 + 30, y2 + BH)]
            b.append(arrow(pts, label="dispute reopens", label_at=0.5, label_dy=-6))
            continue
        (cx1, cy1), (cx2, cy2) = center(a), center(s)
        dx, dy = cx2 - cx1, cy2 - cy1
        ox = oy = 0.0
        if (s, a) in pairs:  # two-way: offset the pair
            n = math.hypot(dx, dy)
            ox, oy = -dy / n * 9, dx / n * 9
        p1 = clip(a, dx, dy)
        p2 = clip(s, -dx, -dy)
        p1, p2 = (p1[0] + ox, p1[1] + oy), (p2[0] + ox, p2[1] + oy)
        if ox:  # two-way pair: label each direction on its own side
            side = 1 if (ox > 0 if abs(dy) > abs(dx) else oy > 0) else -1
            b.append(arrow([p1, p2], gate=human, label=label, label_at=0.5,
                           label_dx=side * 8 if abs(dy) > abs(dx) else 0,
                           label_dy=4 if abs(dy) > abs(dx) else side * 14,
                           anchor=("start" if side > 0 else "end") if abs(dy) > abs(dx) else "middle"))
        else:
            b.append(arrow([p1, p2], gate=human, label=label, label_at=0.5, label_dy=-7 if abs(dy) < 1 else 4))

    ly = H - 30
    b.append(f'<rect x="30" y="{ly - 13}" width="22" height="14" rx="3" fill="{C["rule"]}" stroke="{C["rule_b"]}"/>')
    b.append(text_lines(60, ly, ["waits for a person"], size=12.5, anchor="start"))
    b.append(f'<rect x="230" y="{ly - 13}" width="22" height="14" rx="3" fill="{C["store"]}" stroke="{C["store_b"]}"/>')
    b.append(text_lines(260, ly, ["system step"], size=12.5, anchor="start"))
    b.append(f'<line x1="390" y1="{ly - 6}" x2="430" y2="{ly - 6}" stroke="{C["rule_b"]}" stroke-width="2.4"/>')
    b.append(text_lines(438, ly, ["human-gated transition (role checked; some also need an ApprovalRecord)"], size=12.5, anchor="start"))
    b.append(f'<line x1="900" y1="{ly - 6}" x2="940" y2="{ly - 6}" stroke="{C["muted"]}" stroke-width="1.6"/>')
    b.append(text_lines(948, ly, ["system transition (C8 only)"], size=12.5, anchor="start"))
    b.append(text_lines(30, ly + 22, [f"{len(EDGES)} permitted transitions; every other status change is rejected and logged."],
                        size=12, color=C["muted"], anchor="start"))
    return svg(W, H + 20, "".join(b), "Case state machine")


def render_png(paths: list[Path]) -> None:
    from playwright.sync_api import sync_playwright

    with sync_playwright() as pw:
        browser = pw.chromium.launch(channel="msedge")
        page = browser.new_page(device_scale_factor=2)
        for p in paths:
            page.goto(p.resolve().as_uri())
            el = page.locator("svg")
            el.screenshot(path=str(p.with_suffix(".png")))
        browser.close()


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--svg-only", action="store_true")
    args = ap.parse_args()
    OUT.mkdir(parents=True, exist_ok=True)
    files = []
    for name, fn in (("workflow", workflow), ("architecture", architecture), ("state_machine", state_machine)):
        p = OUT / f"{name}.svg"
        p.write_text(fn(), encoding="utf-8")
        files.append(p)
        print("wrote", p.relative_to(ROOT))
    if not args.svg_only:
        render_png(files)
        print("rendered PNG copies")


if __name__ == "__main__":
    main()
