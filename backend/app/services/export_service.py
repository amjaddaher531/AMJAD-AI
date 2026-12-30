"""
Report export: JSON is just the Pydantic model dump; PDF uses reportlab;
Excel uses openpyxl with one sheet per major table.
"""
import io
from xml.sax.saxutils import escape
from pathlib import Path
from reportlab.lib.pagesizes import A4
from reportlab.lib import colors
from reportlab.lib.enums import TA_RIGHT
from reportlab.lib.units import mm
from reportlab.lib.styles import ParagraphStyle
from reportlab.pdfbase import pdfmetrics
from reportlab.pdfbase.ttfonts import TTFont
from reportlab.pdfbase.pdfmetrics import registerFontFamily
from reportlab.platypus import SimpleDocTemplate, Table, TableStyle, Paragraph, Spacer, KeepTogether
import openpyxl

from app.models.schemas import PipelineResult
from app.services.intake_form import LABELS

FORM_LABELS_NOTES = LABELS["case_notes"]
FORM_LABELS = set(LABELS.values()) | {"File no.", "Guarantor", "Case ref.", "Attachment link (not opened)"}


# Site identity: navy and gold.
NAVY = colors.HexColor("#0B1A2E")
GOLD = colors.HexColor("#C9A227")
GOLD_DARK = colors.HexColor("#8C6F14")
CREAM = colors.HexColor("#FBF8EF")
ZEBRA = colors.HexColor("#F5F7FA")
LINE = colors.HexColor("#DDE3EC")
MUTED = colors.HexColor("#6B7688")
RISK = {"LOW": "#1E7F5C", "MEDIUM": "#B26A00", "HIGH": "#B3261E"}


def _fonts():
    """Caladea has Cambria's metrics, Carlito has Calibri's. Falls back to the built-in PDF fonts."""
    here = Path(__file__).parent
    names = ("Caladea-Regular", "Caladea-Bold", "Carlito-Regular", "Carlito-Bold")
    try:
        for n in names:
            pdfmetrics.registerFont(TTFont(n, str(here / f"{n}.ttf")))
        for n in ("Caladea", "Carlito"):
            registerFontFamily(f"{n}-Regular", normal=f"{n}-Regular", bold=f"{n}-Bold",
                               italic=f"{n}-Regular", boldItalic=f"{n}-Bold")
        return names
    except Exception:  # noqa: BLE001
        return ("Times-Roman", "Times-Bold", "Helvetica", "Helvetica-Bold")


SERIF, SERIF_B, SANS, SANS_B = _fonts()
PAGE_W, PAGE_H = A4
MARGIN = 16 * mm
WIDTH = PAGE_W - 2 * MARGIN


def _style(name, font=None, size=10, color=NAVY, **kw):
    kw.setdefault("leading", size * 1.3)
    return ParagraphStyle(name, fontName=font or SANS, fontSize=size, textColor=color, **kw)


BODY = _style("body", size=10.5)
SMALL = _style("small", size=8.5, color=MUTED)
LABEL = _style("label", SANS_B, 7.5, MUTED)
VALUE = _style("value", size=10.5)
HEAD = _style("head", SANS_B, 8.5, colors.white)
CODE = _style("code", SERIF_B, 11)
NUM = _style("num", SERIF, 11)


def _p(text, style=BODY):
    return Paragraph(escape(str(text)).replace("\n", "<br/>"), style)


def _section(title):
    t = Table([["", _p(title, _style("h", SERIF_B, 12.5))]], colWidths=[3, WIDTH - 3])
    t.setStyle(TableStyle([
        ("BACKGROUND", (0, 0), (0, 0), GOLD), ("LINEBELOW", (1, 0), (1, 0), 0.6, LINE),
        ("VALIGN", (0, 0), (-1, -1), "MIDDLE"), ("LEFTPADDING", (0, 0), (-1, -1), 0),
        ("LEFTPADDING", (1, 0), (1, 0), 8), ("TOPPADDING", (0, 0), (-1, -1), 2),
        ("BOTTOMPADDING", (0, 0), (-1, -1), 5),
    ]))
    t.spaceBefore, t.spaceAfter, t.keepWithNext = 14, 8, 1
    return t


def _grid(header, rows, widths):
    data = [[_p(h.upper(), HEAD) for h in header], *rows]
    t = Table(data, colWidths=widths, repeatRows=1)
    t.setStyle(TableStyle([
        ("BACKGROUND", (0, 0), (-1, 0), NAVY), ("LINEBELOW", (0, 0), (-1, 0), 1.5, GOLD),
        ("ROWBACKGROUNDS", (0, 1), (-1, -1), [colors.white, ZEBRA]),
        ("LINEBELOW", (0, 1), (-1, -1), 0.5, LINE), ("VALIGN", (0, 0), (-1, -1), "MIDDLE"),
        ("LEFTPADDING", (0, 0), (-1, -1), 8), ("RIGHTPADDING", (0, 0), (-1, -1), 8),
        ("TOPPADDING", (0, 0), (-1, -1), 6), ("BOTTOMPADDING", (0, 0), (-1, -1), 6),
    ]))
    return t


def _patient_fields(info):
    """Returns (short label/value pairs, long notes) from the extraction and the typed form."""
    fields, notes, last = {}, [], None
    for line in (info.intake_form or "").splitlines():
        label, sep, value = line.partition(": ")
        if sep and (label in FORM_LABELS or label.startswith("Procedure line")):
            fields[label], last = value, label
        elif last:
            fields[last] += "\n" + line
    for label, value in (("Patient", info.patient_name), ("Date of birth", info.patient_dob),
                         ("Gender", info.patient_sex), ("Service provider", info.provider_name),
                         ("Facility", info.facility_name), ("Service date", info.visit_date)):
        if value:
            fields.setdefault(label, value)
    case_notes = fields.pop(FORM_LABELS_NOTES, None)
    if case_notes:
        notes.append(("Clinical notes", case_notes))
    for label in list(fields):
        if label.startswith("Procedure line") or len(fields[label]) > 120:
            notes.append((label, fields.pop(label)))
    first = [k for k in ("Patient", "File no.", "Age", "Gender", "Date of birth", "Service date") if k in fields]
    return [(k, fields[k]) for k in first + [k for k in fields if k not in first]], notes


def _decorate(case_id, date):
    logo = str(Path(__file__).with_name("logo.png"))

    def draw(c, doc):
        c.saveState()
        first = doc.page == 1
        band = 34 * mm if first else 17 * mm
        c.setFillColor(NAVY)
        c.rect(0, PAGE_H - band, PAGE_W, band, fill=1, stroke=0)
        c.setFillColor(GOLD)
        c.rect(0, PAGE_H - band - 2.5, PAGE_W, 2.5, fill=1, stroke=0)
        w = 52 * mm if first else 30 * mm
        h = w * 180 / 900
        c.drawImage(logo, MARGIN, PAGE_H - band / 2 - h / 2, width=w, height=h, mask="auto")
        right = PAGE_W - MARGIN
        if first:
            c.setFillColor(colors.white)
            c.setFont(SERIF_B, 17)
            c.drawRightString(right, PAGE_H - 16 * mm, "Medical Coding & Audit Report")
            c.setFillColor(GOLD)
            c.setFont(SANS, 9.5)
            c.drawRightString(right, PAGE_H - 22.5 * mm, f"Amjad AI  |  Case {case_id}  |  {date}")
        else:
            c.setFillColor(colors.white)
            c.setFont(SANS, 9)
            c.drawRightString(right, PAGE_H - 10 * mm, f"Case {case_id}")
        c.setStrokeColor(GOLD)
        c.setLineWidth(0.8)
        c.line(MARGIN, 14 * mm, right, 14 * mm)
        c.setFillColor(MUTED)
        c.setFont(SANS, 8)
        c.drawString(MARGIN, 9.5 * mm, "Confidential: contains patient information")
        c.drawRightString(right, 9.5 * mm, f"Page {doc.page}")
        c.restoreState()

    return draw


def build_pdf(result: PipelineResult) -> bytes:
    buf = io.BytesIO()
    fr = result.final_report
    doc = SimpleDocTemplate(buf, pagesize=A4, leftMargin=MARGIN - 6, rightMargin=MARGIN - 6,
                            topMargin=22 * mm, bottomMargin=18 * mm,
                            title=f"Amjad AI Report {fr.case_id}", author="Amjad AI")
    ready = fr.final_status.value == "READY_FOR_SUBMISSION"

    status = Table([[
        [_p("STATUS", LABEL), _p("Ready for Submission" if ready else "Requires Manual Review",
                                 _style("st", SERIF_B, 14, colors.HexColor(RISK["LOW" if ready else "MEDIUM"])))],
        [_p("OVERALL CONFIDENCE", _style("cl", SANS_B, 7.5, MUTED, alignment=TA_RIGHT)),
         _p(f"{fr.confidence_score:.0f}%", _style("cv", SERIF_B, 22, alignment=TA_RIGHT))],
    ]], colWidths=[WIDTH * 0.65, WIDTH * 0.35])
    status.setStyle(TableStyle([
        ("BACKGROUND", (0, 0), (-1, -1), CREAM), ("BOX", (0, 0), (-1, -1), 0.8, GOLD),
        ("VALIGN", (0, 0), (-1, -1), "MIDDLE"), ("LEFTPADDING", (0, 0), (-1, -1), 12),
        ("RIGHTPADDING", (0, 0), (-1, -1), 12), ("TOPPADDING", (0, 0), (-1, -1), 8),
        ("BOTTOMPADDING", (0, 0), (-1, -1), 10),
    ]))
    # The first page has a taller header band than later pages.
    story = [Spacer(1, 19 * mm), status]

    # Older saved cases still carry the engine sentence.
    summary = fr.executive_summary.replace("Coded by Amjad Engine without AI. ", "").strip()
    if summary:
        story += [_section("Executive Summary"), _p(summary)]

    fields, notes = _patient_fields(fr.patient_info)
    if fields or notes:
        story.append(_section("Patient & Visit Details"))
    if fields:
        cells = [[_p(k.upper(), LABEL), _p(v, VALUE)] for k, v in fields]
        if len(cells) % 2:
            cells.append("")
        rows = [[cells[i], cells[i + 1]] for i in range(0, len(cells), 2)]
        t = Table(rows, colWidths=[WIDTH / 2] * 2)
        t.setStyle(TableStyle([
            ("GRID", (0, 0), (-1, -1), 0.6, LINE), ("VALIGN", (0, 0), (-1, -1), "TOP"),
            ("LEFTPADDING", (0, 0), (-1, -1), 9), ("TOPPADDING", (0, 0), (-1, -1), 5),
            ("BOTTOMPADDING", (0, 0), (-1, -1), 7),
        ]))
        story.append(t)
    for label, text in notes:
        story += [Spacer(1, 7), _p(label.upper(), LABEL), _p(text)]

    empty = []
    for title, rows in (("Diagnosis Codes (ICD-10-CM)", fr.diagnosis_table),
                        ("Procedure Codes (CPT)", fr.procedure_table),
                        ("HCPCS Codes", fr.hcpcs_table), ("Modifiers", fr.modifier_table)):
        if not rows:
            empty.append(title)
            continue
        data = [[_p(c.code, CODE), _p(c.description, BODY), _p(f"{c.confidence_score:.0f}%", NUM),
                 _p(c.risk_level.value, _style("r", SANS_B, 8.5, colors.HexColor(RISK[c.risk_level.value])))]
                for c in rows]
        story += [_section(title), _grid(("Code", "Description", "Confidence", "Risk"), data,
                                         [WIDTH * 0.16, WIDTH * 0.54, WIDTH * 0.17, WIDTH * 0.13])]
    if empty:
        story += [Spacer(1, 6), _p("None identified: " + ", ".join(empty) + ".", SMALL)]

    story.append(_section("Compliance Review"))
    if fr.compliance_review.issues:
        data = [[_p(i.severity.value, _style("s", SANS_B, 8.5, colors.HexColor(RISK[i.severity.value]))),
                 _p(i.category, VALUE), _p(i.description, VALUE)] for i in fr.compliance_review.issues]
        story.append(_grid(("Severity", "Category", "Finding"), data,
                           [WIDTH * 0.14, WIDTH * 0.20, WIDTH * 0.66]))
    else:
        story.append(_p("No compliance issues identified."))

    if fr.recommendations:
        story.append(_section("Recommendations"))
        story += [Paragraph(escape(r), _style("b", size=10.5, leftIndent=12),
                            bulletText="•") for r in fr.recommendations]

    sign = Table([["", "", ""], [_p("REVIEWED BY", LABEL), _p("SIGNATURE", LABEL), _p("DATE", LABEL)]],
                 colWidths=[WIDTH * 0.4, WIDTH * 0.35, WIDTH * 0.25], rowHeights=[30, 18])
    sign.setStyle(TableStyle([("LINEBELOW", (0, 0), (-1, 0), 0.8, NAVY)]))
    story += [Spacer(1, 12), KeepTogether(sign)]

    draw = _decorate(fr.case_id, fr.generated_at.strftime("%d %b %Y"))
    doc.build(story, onFirstPage=draw, onLaterPages=draw)
    return buf.getvalue()


def build_excel(result: PipelineResult) -> bytes:
    wb = openpyxl.Workbook()
    fr = result.final_report

    ws = wb.active
    ws.title = "Summary"
    ws.append(["Case ID", fr.case_id])
    ws.append(["Final Status", fr.final_status.value])
    ws.append(["Confidence Score", fr.confidence_score])
    ws.append(["Executive Summary", fr.executive_summary])
    ws.append(["Patient", fr.patient_info.patient_name or ""])
    for line in (fr.patient_info.intake_form or "").splitlines():
        label, _, value = line.partition(": ")
        ws.append([label, value])

    def sheet_for(name: str, rows):
        s = wb.create_sheet(name)
        s.append(["Code", "Type", "Description", "Reason", "Evidence", "Confidence", "Risk"])
        for c in rows:
            s.append([c.code, c.code_type, c.description, c.reason, c.supporting_evidence,
                      c.confidence_score, c.risk_level.value])

    sheet_for("ICD-10-CM", fr.diagnosis_table)
    sheet_for("CPT", fr.procedure_table)
    sheet_for("HCPCS", fr.hcpcs_table)
    sheet_for("Modifiers", fr.modifier_table)

    compliance_sheet = wb.create_sheet("Compliance")
    compliance_sheet.append(["Category", "Severity", "Description", "Related Code", "Recommendation"])
    for issue in fr.compliance_review.issues:
        compliance_sheet.append([issue.category, issue.severity.value, issue.description,
                                  issue.related_code or "", issue.recommendation])

    buf = io.BytesIO()
    wb.save(buf)
    return buf.getvalue()
