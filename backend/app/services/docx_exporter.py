import io
import gc
import json


class DocxExporter:
    """
    Native Word (.docx) Redline Export Engine.
    Generates professional contract redlines with:
    - Clean clause headings (eliminating redundant "Clause X: Clause X" titles)
    - Category & color-coded risk badges ([HIGH RISK], [MEDIUM RISK], [LOW RISK])
    - Highlighted original clause text & suggested redline counter-language
    - Shaded Legal Risk Notes & Rationale callout boxes per clause
    Uses lazy loading and explicit garbage collection for minimal memory overhead.
    """

    @staticmethod
    def _set_cell_background(cell, fill_hex: str):
        from docx.oxml import parse_xml
        from docx.oxml.ns import nsdecls
        shading_elm = parse_xml(f'<w:shd {nsdecls("w")} w:fill="{fill_hex}"/>')
        cell._tc.get_or_add_tcPr().append(shading_elm)

    @staticmethod
    def _set_cell_left_border(cell, color_hex: str, size_eighths: str = "24"):
        from docx.oxml import parse_xml
        from docx.oxml.ns import nsdecls
        borders = parse_xml(
            f'<w:tcBorders {nsdecls("w")}>'
            f'  <w:left w:val="single" w:sz="{size_eighths}" w:space="0" w:color="{color_hex}"/>'
            f'  <w:top w:val="none"/>'
            f'  <w:right w:val="none"/>'
            f'  <w:bottom w:val="none"/>'
            f'</w:tcBorders>'
        )
        cell._tc.get_or_add_tcPr().append(borders)

    @staticmethod
    def _build_clause_locator(original_text: str, max_chars: int = 240, max_lines: int = 3) -> str:
        """Returns only the clause heading and opening lines so users can locate it in their original document."""
        if not original_text:
            return ""
        lines = [line.strip() for line in original_text.splitlines() if line.strip()]
        snippet = "\n".join(lines[:max_lines])
        if len(snippet) > max_chars:
            snippet = snippet[:max_chars].rsplit(" ", 1)[0].rstrip(" ,;:") + "..."
        elif len(lines) > max_lines:
            snippet = snippet.rstrip(" ,;:") + "..."
        return snippet

    @staticmethod
    def _extract_clause_heading(raw_title: str, c_num: int, original_text: str) -> str:
        """Extracts a meaningful clause heading from clause_name or the opening line of original_text."""
        if raw_title and raw_title.lower() != f"clause {c_num}":
            return raw_title
        if original_text:
            first_line = next((l.strip() for l in original_text.splitlines() if l.strip()), "")
            if first_line and len(first_line) <= 100:
                return first_line
        return ""

    @classmethod
    def generate_redline_docx(cls, report_data: dict) -> io.BytesIO:
        from docx import Document
        from docx.shared import Inches, Pt, RGBColor
        from docx.enum.text import WD_ALIGN_PARAGRAPH
        from docx.enum.table import WD_TABLE_ALIGNMENT

        doc = Document()
        try:
            # Document Title
            title_p = doc.add_paragraph()
            title_run = title_p.add_run("TraceClause AI — Contract Redline & Risk Report")
            title_run.font.name = "Arial"
            title_run.font.size = Pt(20)
            title_run.font.bold = True
            title_run.font.color.rgb = RGBColor(15, 23, 42)  # Slate 900
            title_p.alignment = WD_ALIGN_PARAGRAPH.LEFT

            # Metadata Header
            file_name = report_data.get("file_name", "Contract Audit Report")
            risk_score = str(report_data.get("overall_risk_score", "MEDIUM")).upper()

            summary_json = report_data.get("summary_json", {})
            if isinstance(summary_json, str):
                try:
                    summary_json = json.loads(summary_json)
                except Exception:
                    summary_json = {"executive_summary": summary_json}
            if not isinstance(summary_json, dict):
                summary_json = {}

            meta_p = doc.add_paragraph()
            meta_p.paragraph_format.space_after = Pt(12)

            r1 = meta_p.add_run("Document File: ")
            r1.bold = True
            meta_p.add_run(f"{file_name}\n")

            r2 = meta_p.add_run("Overall Risk Score: ")
            r2.bold = True
            risk_run = meta_p.add_run(f"{risk_score}\n")
            risk_run.bold = True
            if "HIGH" in risk_score:
                risk_run.font.color.rgb = RGBColor(225, 29, 72)
            elif "LOW" in risk_score:
                risk_run.font.color.rgb = RGBColor(22, 163, 74)
            else:
                risk_run.font.color.rgb = RGBColor(217, 119, 6)

            if summary_json.get("total_clauses") is not None:
                r3 = meta_p.add_run("Risk Breakdown: ")
                r3.bold = True
                meta_p.add_run(
                    f"{summary_json.get('total_clauses', 0)} Clauses Analyzed  |  "
                    f"{summary_json.get('high_risks', 0)} High Risk  |  "
                    f"{summary_json.get('medium_risks', 0)} Medium Risk  |  "
                    f"{summary_json.get('low_risks', 0)} Low Risk"
                )

            exec_summary = summary_json.get("executive_summary", "")
            if exec_summary:
                h2 = doc.add_heading("Executive Risk Summary", level=2)
                h2.runs[0].font.color.rgb = RGBColor(30, 41, 59)
                p = doc.add_paragraph(exec_summary)
                p.paragraph_format.space_after = Pt(14)

            # Clauses & Redlines Section
            clauses_heading = doc.add_heading("Clause-by-Clause Redline Analysis & Notes", level=2)
            clauses_heading.runs[0].font.color.rgb = RGBColor(30, 41, 59)

            clauses = report_data.get("clauses_json", [])
            if isinstance(clauses, str):
                try:
                    clauses = json.loads(clauses)
                except Exception:
                    clauses = []

            for idx, clause in enumerate(clauses, start=1):
                c_num = clause.get("clause_number", idx)
                raw_title = (clause.get("clause_name") or clause.get("title") or "").strip()
                category = (clause.get("category") or "General").strip()
                original_text = (clause.get("original_text") or clause.get("clause_text") or "").strip()
                risk_level = str(clause.get("risk_level", "LOW")).upper()
                explanation = (
                    clause.get("risk_explanation")
                    or clause.get("explanation")
                    or clause.get("summary")
                    or ""
                ).strip()
                counter_lang = (
                    clause.get("suggested_counter_language")
                    or clause.get("counter_language")
                    or clause.get("recommended_fix")
                    or ""
                ).strip()

                # Extract meaningful heading if clause_name is generic ("Clause 3")
                display_title = cls._extract_clause_heading(raw_title, c_num, original_text)
                heading_text = f"Clause {c_num}: " if not display_title else f"Clause {c_num} — {display_title}  "

                c_head = doc.add_paragraph()
                c_head.paragraph_format.space_before = Pt(14)
                c_head.paragraph_format.space_after = Pt(2)

                c_head_run = c_head.add_run(heading_text)
                c_head_run.bold = True
                c_head_run.font.size = Pt(12.5)
                c_head_run.font.color.rgb = RGBColor(15, 23, 42)

                c_badge = c_head.add_run(f"[{risk_level} RISK]")
                c_badge.bold = True
                c_badge.font.size = Pt(10.5)
                if "HIGH" in risk_level:
                    c_badge.font.color.rgb = RGBColor(225, 29, 72)
                elif "MEDIUM" in risk_level:
                    c_badge.font.color.rgb = RGBColor(217, 119, 6)
                else:
                    c_badge.font.color.rgb = RGBColor(22, 163, 74)

                # Category sub-label
                cat_p = doc.add_paragraph()
                cat_p.paragraph_format.space_before = Pt(0)
                cat_p.paragraph_format.space_after = Pt(6)
                cat_run = cat_p.add_run(f"Category: {category}")
                cat_run.font.size = Pt(9.5)
                cat_run.font.color.rgb = RGBColor(100, 116, 139)

                # Notes & Risk Rationale Callout Box (Highlighted Note Card)
                if explanation:
                    table = doc.add_table(rows=1, cols=1)
                    table.alignment = WD_TABLE_ALIGNMENT.CENTER
                    cell = table.cell(0, 0)
                    cell.width = Inches(6.5)

                    if "HIGH" in risk_level:
                        cls._set_cell_background(cell, "FFF1F2")  # Light red
                        cls._set_cell_left_border(cell, "E11D48")
                    elif "MEDIUM" in risk_level:
                        cls._set_cell_background(cell, "FEF3C7")  # Light amber
                        cls._set_cell_left_border(cell, "D97706")
                    else:
                        cls._set_cell_background(cell, "F0FDF4")  # Light green
                        cls._set_cell_left_border(cell, "16A34A")

                    cp = cell.paragraphs[0]
                    cp.paragraph_format.space_before = Pt(6)
                    cp.paragraph_format.space_after = Pt(6)

                    c_label = cp.add_run("Legal Risk Notes & Explanation:\n")
                    c_label.bold = True
                    c_label.font.size = Pt(10)
                    c_label.font.color.rgb = RGBColor(15, 23, 42)

                    c_exp = cp.add_run(explanation)
                    c_exp.font.size = Pt(10)
                    c_exp.font.color.rgb = RGBColor(51, 65, 85)

                # Original Clause Reference (Heading + opening lines only, no full text dump or strikethrough)
                locator_text = cls._build_clause_locator(original_text)
                if locator_text:
                    orig_p = doc.add_paragraph()
                    orig_p.paragraph_format.space_before = Pt(6)
                    orig_p.paragraph_format.space_after = Pt(4)

                    orig_lbl = orig_p.add_run("Locate in Original Document:\n")
                    orig_lbl.bold = True
                    orig_lbl.font.size = Pt(9.5)
                    orig_lbl.font.color.rgb = RGBColor(71, 85, 105)

                    orig_run = orig_p.add_run(locator_text)
                    orig_run.font.size = Pt(9.5)
                    orig_run.font.color.rgb = RGBColor(51, 65, 85)

                has_actionable_redline = (
                    bool(counter_lang)
                    and counter_lang.lower() not in ("acceptable as written", "acceptable as written.", "none", "n/a")
                )

                if has_actionable_redline:
                    fix_p = doc.add_paragraph()
                    fix_p.paragraph_format.space_before = Pt(2)
                    fix_p.paragraph_format.space_after = Pt(8)

                    fix_lbl = fix_p.add_run("Suggested Redline / Counter-Language:\n")
                    fix_lbl.bold = True
                    fix_lbl.font.size = Pt(10)
                    fix_lbl.font.color.rgb = RGBColor(21, 128, 61)  # Green 700

                    fix_run = fix_p.add_run(counter_lang)
                    fix_run.font.size = Pt(10)
                    fix_run.font.color.rgb = RGBColor(22, 101, 52)  # Green 800
                elif counter_lang:
                    ok_p = doc.add_paragraph()
                    ok_p.paragraph_format.space_before = Pt(2)
                    ok_p.paragraph_format.space_after = Pt(8)
                    ok_lbl = ok_p.add_run("Status: ")
                    ok_lbl.bold = True
                    ok_lbl.font.size = Pt(10)
                    ok_lbl.font.color.rgb = RGBColor(22, 163, 74)
                    ok_val = ok_p.add_run(counter_lang)
                    ok_val.font.size = Pt(10)
                    ok_val.font.color.rgb = RGBColor(22, 163, 74)

                doc.add_paragraph().paragraph_format.space_after = Pt(4)

            target_stream = io.BytesIO()
            doc.save(target_stream)
            target_stream.seek(0)
            return target_stream
        finally:
            del doc
            gc.collect()
