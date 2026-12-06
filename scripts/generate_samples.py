"""Generate the synthetic sample data (DS-02..DS-05 in docs/DATA_SOURCES.md).

Creates, under sample_data/:
  reference/parts_catalog.csv       S2, 24 parts with prices
  reference/warranty_registry.csv   S3, 16 units with warranty windows
  tickets/Txx.png                   20 handwritten-style service tickets
  tickets/Txx_nameplate.png         nameplate photos for some tickets
  tickets/Txx.truth.json            what is actually written on each ticket (ground truth)
  tickets/Txx.simulated.json        a recorded "model output" for the offline extractor

Everything is invented: companies, people, addresses, and serial numbers. The simulated
outputs are hand-designed to exercise each scenario (low confidence, blank refrigerant
quantity, a misread character, and so on). They are NOT a measurement of any AI model.

Run:  python scripts/generate_samples.py   (needs Pillow; uses Windows handwriting fonts
      Ink Free / Segoe Print if present, otherwise Pillow's default font)
"""

from __future__ import annotations

import csv
import hashlib
import json
import random
from pathlib import Path

from PIL import Image, ImageDraw, ImageFilter, ImageFont

ROOT = Path(__file__).resolve().parents[1]
OUT = ROOT / "sample_data"
W, H = 1240, 1650

FONT_DIRS = [Path("C:/Windows/Fonts"), Path("/usr/share/fonts/truetype"), Path("/Library/Fonts")]


def font(names: list[str], size: int) -> ImageFont.FreeTypeFont | ImageFont.ImageFont:
    for d in FONT_DIRS:
        for n in names:
            p = d / n
            if p.exists():
                return ImageFont.truetype(str(p), size)
    return ImageFont.load_default(size=size)


PRINT = font(["arial.ttf", "DejaVuSans.ttf", "Arial.ttf"], 26)
PRINT_B = font(["arialbd.ttf", "DejaVuSans-Bold.ttf", "Arial Bold.ttf"], 34)
SMALL = font(["arial.ttf", "DejaVuSans.ttf", "Arial.ttf"], 19)
HANDS = [font(["Inkfree.ttf"], 40), font(["segoepr.ttf"], 34)]

PARTS = [
    ("CAP-4555", "Dual run capacitor 45/5 uF", "38.50"),
    ("CAP-3055", "Dual run capacitor 30/5 uF", "32.75"),
    ("CON-2P40", "Contactor 2-pole 40A", "54.20"),
    ("CON-3P50", "Contactor 3-pole 50A", "88.00"),
    ("FLT-2025", "Pleated filter 20x25x2 MERV 13", "14.90"),
    ("FLT-1620", "Pleated filter 16x20x2 MERV 8", "9.60"),
    ("BLT-A48", "V-belt A48", "17.25"),
    ("BLT-B52", "V-belt B52", "21.40"),
    ("MTR-CF14", "Condenser fan motor 1/4 HP", "212.00"),
    ("MTR-CF13", "Condenser fan motor 1/3 HP", "248.00"),
    ("BRG-6203", "Bearing 6203-2RS", "11.80"),
    ("TXV-R410", "TXV valve R-410A 4 ton", "186.50"),
    ("FDR-083", "Filter drier 3/8 flare", "24.30"),
    ("PRS-HI450", "High pressure switch 450 psi", "46.75"),
    ("PRS-LO50", "Low pressure switch 50 psi", "41.20"),
    ("THR-T6", "Programmable thermostat T6", "139.00"),
    ("SNS-DAT", "Discharge air temp sensor", "58.90"),
    ("IGN-HSI", "Hot surface igniter", "64.00"),
    ("FLM-ROD", "Flame sensor rod", "18.40"),
    ("RLY-24V", "Relay 24V SPDT", "16.10"),
    ("TRN-4075", "Control transformer 75VA", "52.60"),
    ("CBL-COMP", "Compressor terminal kit", "27.00"),
    ("DRN-PAN", "Condensate drain pan treatment", "8.75"),
    ("CPL-FAN", "Blower wheel coupling", "33.40"),
]

# (make, model, serial, install, warranty_start, warranty_end, coverage)
UNITS = [
    ("Carrier", "48FC-D07", "2314A07761", "2023-04-11", "2023-04-11", "2028-04-10", "parts"),
    ("Trane", "YSC120F3", "21283K5LAD", "2021-07-02", "2021-07-02", "2026-07-01", "parts"),
    ("Lennox", "LGH092H4", "5822K04417", "2022-03-15", "2022-03-15", "2027-03-14", "parts"),
    ("York", "ZF078N15", "N1G6043201", "2020-09-30", "2020-09-30", "2025-09-29", "parts"),
    ("Daikin", "DCC0601", "1906227483", "2024-01-20", "2024-01-20", "2029-01-19", "parts"),
    ("Carrier", "50TC-A08", "1817C33092", "2018-05-04", "2018-05-04", "2023-05-03", "parts"),
    ("Trane", "TSC090A3", "20391R2WAD", "2020-10-12", "2020-10-12", "2025-10-11", "parts"),
    ("Rheem", "RKNL-B072", "W362104883", "2025-02-08", "2025-02-08", "2030-02-07", "parts"),
    ("Lennox", "KGA060S4", "5619G11205", "2019-06-21", "2019-06-21", "2024-06-20", "parts"),
    ("York", "ZJ120C00", "N2F7719054", "2022-11-03", "2022-11-03", "2027-11-02", "parts"),
    ("Daikin", "DBH0904", "2101188725", "2021-01-29", "2021-01-29", "2026-01-28", "parts"),
    ("Carrier", "48TC-D12", "2512A90318", "2025-05-19", "2025-05-19", "2030-05-18", "parts"),
    ("Goodman", "GPC1360", "1709448812", "2017-08-14", "2017-08-14", "2022-08-13", "parts"),
    ("Trane", "YHC060E3", "22447P8VAD", "2022-06-09", "2022-06-09", "2027-06-08", "parts"),
    ("Rheem", "RKKL-A048", "W172208641", "2017-02-27", "2017-02-27", "2022-02-26", "parts"),
    ("Lennox", "LCH120H4", "5923M08816", "2023-09-01", "2023-09-01", "2028-08-31", "parts"),
]

CLIENTS = [
    ("Bayview Office Park", "1200 Harbor Blvd, Suite 100, Bayview FL"),
    ("Palmetto Retail Center", "88 Palmetto Way, Coral Springs FL"),
    ("Sunrise Dental Group", "415 E Sunrise Ave, Boca Raton FL"),
    ("Gulfstream Logistics", "7720 NW 52nd St, Doral FL"),
    ("Oakridge Elementary PTO", "301 Oakridge Rd, Delray Beach FL"),
    ("Marina Grill & Bar", "9 Marina Dr, Pompano Beach FL"),
    ("Cypress Medical Plaza", "2600 Cypress Pkwy, Weston FL"),
    ("Lakeside Self Storage", "5100 Lakeside Blvd, Lake Worth FL"),
]
TECHS = ["M. Alvarez", "J. Okafor", "R. Chen", "D. Silva"]

# Scenario per ticket: what each one is meant to show. "clean" = routine path.
SCENARIOS = {
    1: "clean", 2: "warranty_in_window", 3: "serial_smudged", 4: "refrigerant_qty_blank",
    5: "unknown_part", 6: "high_labor_hours", 7: "provider_timeout", 8: "no_signature",
    9: "serial_not_in_registry", 10: "clean", 11: "misread_part_number", 12: "clean",
    13: "warranty_in_window", 14: "clean", 15: "messy_handwriting", 16: "clean",
    17: "refrigerant_qty_blank", 18: "clean", 19: "unknown_part", 20: "clean",
}

WORK = [
    "Replaced failed run capacitor, checked amp draw",
    "Quarterly PM, changed filters and belts, cleaned coils",
    "Condenser fan not running, replaced motor",
    "Leak at schrader valve, repaired + recharged",
    "Short cycling, replaced high pressure switch",
    "Unit tripping breaker, replaced contactor",
    "Heat call, replaced igniter and cleaned flame sensor",
    "Replaced thermostat, programmed schedule with manager",
]


def build_truth(n: int, rng: random.Random) -> dict:
    scenario = SCENARIOS[n]
    unit = UNITS[(n * 5) % len(UNITS)]
    if scenario == "warranty_in_window":
        unit = [u for u in UNITS if u[5] >= "2027"][n % 5]
    client, addr = CLIENTS[n % len(CLIENTS)]
    day = 1 + (n * 3) % 27
    month = 10 if n <= 10 else 11
    nparts = 1 + n % 3
    chosen = rng.sample(PARTS, nparts)
    parts = [(p[0], str(rng.choice([1, 1, 1, 2]))) for p in chosen]
    if scenario == "unknown_part":
        parts[-1] = ("VLV-SCH-14", "2")  # not in the catalog
    hours = rng.choice(["1.5", "2", "2.5", "3", "1", "4"])
    if scenario == "high_labor_hours":
        hours = "10.5"
    work = WORK[n % len(WORK)]
    refrig = scenario.startswith("refrigerant") or "recharged" in work or n % 4 == 0
    serial = unit[2]
    if scenario == "serial_not_in_registry":
        serial = "7731Z55120"
    fields = {
        "client_name": client,
        "site_address": addr,
        "service_date": f"2026-{month:02d}-{day:02d}",
        "technician_name": TECHS[n % len(TECHS)],
        "labor_hours": hours,
        "equipment_make": unit[0],
        "equipment_model": unit[1],
        "equipment_serial": serial,
        "work_performed": work,
        "refrigerant_work": "yes" if refrig else "no",
        "client_signature": "no" if scenario == "no_signature" else "yes",
    }
    if refrig:
        fields["refrigerant_type"] = "R-410A"
        if scenario != "refrigerant_qty_blank":
            fields["refrigerant_qty_lb"] = rng.choice(["1.5", "2", "2.5", "3.25"])
    for i, (pn, qty) in enumerate(parts, start=1):
        fields[f"part_{i}_number"] = pn
        fields[f"part_{i}_qty"] = qty
    return {"ticket": f"T{n:02d}", "scenario": scenario, "fields": fields}


def jitter_text(draw: ImageDraw.ImageDraw, xy, text, fnt, rng, fill=(25, 40, 110)) -> tuple:
    x, y = xy
    x += rng.randint(-4, 6)
    y += rng.randint(-5, 4)
    draw.text((x, y), text, font=fnt, fill=fill)
    return draw.textbbox((x, y), text, font=fnt)


def draw_ticket(truth: dict, rng: random.Random) -> tuple[Image.Image, dict]:
    img = Image.new("RGB", (W, H), (250, 248, 240))
    d = ImageDraw.Draw(img)
    hand = HANDS[rng.randint(0, len(HANDS) - 1)]
    f = truth["fields"]
    scenario = truth["scenario"]
    regions: dict[str, list[float]] = {}

    d.rectangle([30, 30, W - 30, H - 30], outline=(120, 120, 120), width=3)
    d.text((60, 55), "COASTLINE MECHANICAL SERVICES", font=PRINT_B, fill=(30, 30, 30))
    d.text((60, 100), "Field Service Ticket  -  SYNTHETIC SAMPLE, NOT A REAL RECORD", font=SMALL, fill=(150, 30, 30))
    d.text((W - 330, 60), f"No. {truth['ticket']}-2026", font=PRINT, fill=(30, 30, 30))
    d.line([60, 140, W - 60, 140], fill=(120, 120, 120), width=2)

    layout = [
        ("client_name", "Client", 60, 170), ("site_address", "Site", 60, 240),
        ("service_date", "Date", 60, 310), ("technician_name", "Technician", 640, 310),
        ("labor_hours", "Labor hours", 60, 380),
        ("equipment_make", "Make", 60, 470), ("equipment_model", "Model", 420, 470),
        ("equipment_serial", "Serial", 800, 470),
        ("work_performed", "Work performed", 60, 560),
    ]
    for name, label, x, y in layout:
        d.text((x, y + 12), label + ":", font=PRINT, fill=(60, 60, 60))
        lw = d.textlength(label + ":", font=PRINT)
        vx = x + lw + 18
        d.line([vx, y + 48, (x + 560 if x < 600 and name not in ("client_name", "site_address", "work_performed") else W - 70), y + 48],
               fill=(170, 170, 170), width=1)
        value = f[name]
        box = jitter_text(d, (vx, y), value, hand, rng)
        if name == "equipment_serial" and scenario == "serial_smudged":
            # smear across the middle characters
            sx = (box[0] + box[2]) // 2
            d.ellipse([sx - 45, box[1] + 4, sx + 35, box[3] - 2], fill=(120, 130, 170))
        regions[name] = list(box)

    # Parts table
    d.text((60, 660), "Parts used", font=PRINT_B, fill=(30, 30, 30))
    d.text((80, 715), "Part number", font=PRINT, fill=(60, 60, 60))
    d.text((560, 715), "Qty", font=PRINT, fill=(60, 60, 60))
    for i in range(1, 5):
        y = 755 + (i - 1) * 64
        d.line([70, y + 52, 700, y + 52], fill=(190, 190, 190), width=1)
        if f.get(f"part_{i}_number"):
            regions[f"part_{i}_number"] = list(jitter_text(d, (80, y), f[f"part_{i}_number"], hand, rng))
            regions[f"part_{i}_qty"] = list(jitter_text(d, (565, y), f[f"part_{i}_qty"], hand, rng))

    # Refrigerant block (EPA 608)
    d.rectangle([740, 700, W - 60, 1010], outline=(150, 150, 150), width=2)
    d.text((760, 715), "Refrigerant (EPA 608)", font=PRINT_B, fill=(30, 30, 30))
    d.text((760, 775), "Work done?  YES   NO", font=PRINT, fill=(60, 60, 60))
    yes = f["refrigerant_work"] == "yes"
    cx = 918 if yes else 993
    d.ellipse([cx - 8, 765, cx + 60, 812], outline=(25, 40, 110), width=4)
    regions["refrigerant_work"] = [cx - 8, 765, cx + 60, 812]
    d.text((760, 850), "Type:", font=PRINT, fill=(60, 60, 60))
    d.text((760, 925), "Added/recovered:         lb", font=PRINT, fill=(60, 60, 60))
    if f.get("refrigerant_type"):
        regions["refrigerant_type"] = list(jitter_text(d, (850, 838), f["refrigerant_type"], hand, rng))
    if f.get("refrigerant_qty_lb"):
        regions["refrigerant_qty_lb"] = list(jitter_text(d, (985, 912), f["refrigerant_qty_lb"], hand, rng))

    # Signature
    d.text((60, 1090), "Client signature:", font=PRINT, fill=(60, 60, 60))
    d.line([300, 1140, 900, 1140], fill=(170, 170, 170), width=1)
    if f["client_signature"] == "yes":
        pts = [(320 + i * 14, 1120 + int(14 * ((i * 7919) % 5 - 2) / 2)) for i in range(26)]
        d.line(pts, fill=(25, 40, 110), width=3)
        regions["client_signature"] = [300, 1090, 900, 1150]
    else:
        regions["client_signature"] = [300, 1090, 900, 1150]

    d.text((60, H - 90), "Synthetic data generated for the FieldTicket AI course prototype.", font=SMALL,
           fill=(120, 120, 120))

    if scenario == "messy_handwriting":
        img = img.filter(ImageFilter.GaussianBlur(1.6))
    img = img.rotate(rng.uniform(-1.2, 1.2), expand=False, fillcolor=(250, 248, 240))
    def clamp(v: float) -> float:
        return round(min(max(v, 0.0), 1.0), 4)

    norm = {k: [clamp(v[0] / W), clamp(v[1] / H), clamp(v[2] / W), clamp(v[3] / H)]
            for k, v in regions.items()}
    return img.convert("L"), norm


def draw_nameplate(truth: dict) -> tuple[Image.Image, dict]:
    f = truth["fields"]
    img = Image.new("RGB", (900, 520), (95, 100, 105))
    d = ImageDraw.Draw(img)
    d.rounded_rectangle([40, 40, 860, 480], radius=18, fill=(205, 208, 210), outline=(60, 60, 60), width=4)
    d.text((70, 65), f["equipment_make"].upper(), font=PRINT_B, fill=(20, 20, 20))
    d.text((70, 140), "MODEL NO.", font=SMALL, fill=(40, 40, 40))
    d.text((70, 170), f["equipment_model"], font=PRINT_B, fill=(10, 10, 10))
    d.text((70, 250), "SERIAL NO.", font=SMALL, fill=(40, 40, 40))
    d.text((70, 280), f["equipment_serial"], font=PRINT_B, fill=(10, 10, 10))
    d.text((70, 380), "SYNTHETIC NAMEPLATE - COURSE PROTOTYPE", font=SMALL, fill=(90, 30, 30))
    sb = d.textbbox((70, 280), f["equipment_serial"], font=PRINT_B)
    mb = d.textbbox((70, 170), f["equipment_model"], font=PRINT_B)
    return img.convert("L"), {
        "equipment_serial": [round(sb[0] / 900, 4), round(sb[1] / 520, 4), round(sb[2] / 900, 4), round(sb[3] / 520, 4)],
        "equipment_model": [round(mb[0] / 900, 4), round(mb[1] / 520, 4), round(mb[2] / 900, 4), round(mb[3] / 520, 4)],
    }


def simulated_output(truth: dict, regions: dict, rng: random.Random) -> dict:
    """A hand-designed stand-in for model output, per scenario."""
    scenario = truth["scenario"]
    out = []
    for name, value in truth["fields"].items():
        conf = rng.randint(86, 98)
        item = {"field_name": name, "value": value, "confidence": conf, "unreadable": False,
                "doc_id": "ticket", "region": regions[name]}
        if name in ("work_performed", "site_address"):
            item["confidence"] = rng.randint(81, 92)
        if scenario == "serial_smudged" and name == "equipment_serial":
            item.update(value=None, unreadable=True, confidence=0)
        if scenario == "misread_part_number" and name == "part_1_number":
            # A confident misread (0 read as O): the dangerous kind of error. It will not be
            # flagged, so it must be caught by reconciliation (the part will not match S2).
            item.update(value=value.replace("0", "O", 1) if "0" in value else value + "O", confidence=91)
        if scenario == "messy_handwriting":
            item["confidence"] = rng.randint(55, 84)
        if scenario == "unknown_part" and value == "VLV-SCH-14":
            item["confidence"] = 77
        out.append(item)
    return {"fields": out}


def main() -> None:
    rng = random.Random(4010)
    (OUT / "reference").mkdir(parents=True, exist_ok=True)
    tickets = OUT / "tickets"
    tickets.mkdir(parents=True, exist_ok=True)

    with open(OUT / "reference" / "parts_catalog.csv", "w", newline="", encoding="utf-8") as fh:
        w = csv.writer(fh)
        w.writerow(["part_number", "description", "unit_price"])
        w.writerows(PARTS)
    with open(OUT / "reference" / "warranty_registry.csv", "w", newline="", encoding="utf-8") as fh:
        w = csv.writer(fh)
        w.writerow(["make", "model", "serial", "install_date", "warranty_start", "warranty_end", "coverage"])
        w.writerows(UNITS)

    for n in range(1, 21):
        truth = build_truth(n, rng)
        img, regions = draw_ticket(truth, rng)
        tid = truth["ticket"]
        path = tickets / f"{tid}.png"
        img.save(path, optimize=True)
        sim = simulated_output(truth, regions, rng)
        if truth["scenario"] in ("serial_smudged", "warranty_in_window"):
            plate, plate_regions = draw_nameplate(truth)
            plate.save(tickets / f"{tid}_nameplate.png", optimize=True)
            truth["nameplate"] = f"{tid}_nameplate.png"
        record = {
            "note": "SIMULATED model output for the offline demo. Not produced by an AI model.",
            "ticket": tid,
            "scenario": truth["scenario"],
            "image_sha256": hashlib.sha256(path.read_bytes()).hexdigest(),
            "behavior": "timeout" if truth["scenario"] == "provider_timeout" else "normal",
            "output": sim,
        }
        (tickets / f"{tid}.truth.json").write_text(json.dumps(truth, indent=2), encoding="utf-8")
        (tickets / f"{tid}.simulated.json").write_text(json.dumps(record, indent=2), encoding="utf-8")
        print(f"{tid}  {truth['scenario']:<24} {path.stat().st_size // 1024} KB")


if __name__ == "__main__":
    main()
