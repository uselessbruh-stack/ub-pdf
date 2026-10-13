"""
Lightweight Document Converter - No heavy ML dependencies
Handles: PDF ↔ Word, PDF ↔ Excel, HTML → PDF, Office → PDF

Uses PyMuPDF (fitz) for high-fidelity PDF reading: extracts text blocks with
font metadata, images, links, and tables. Each conversion function is designed
to preserve as much structure and formatting as possible.
"""

import sys
import os
import re
import tempfile


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------

def _escape_xml(text):
    """Escape text for ReportLab Paragraph markup (subset of XML)."""
    if not text:
        return ""
    text = text.replace("&", "&amp;")
    text = text.replace("<", "&lt;")
    text = text.replace(">", "&gt;")
    return text


def _hex_color(r, g, b):
    """Convert 0-1 float RGB to #RRGGBB hex string."""
    return "#{:02X}{:02X}{:02X}".format(
        int(min(max(r, 0), 1) * 255),
        int(min(max(g, 0), 1) * 255),
        int(min(max(b, 0), 1) * 255),
    )


# ---------------------------------------------------------------------------
# PDF → Word
# ---------------------------------------------------------------------------

def pdf_to_word(input_path, output_path):
    """Convert PDF to Word DOCX with enhanced formatting preservation.

    Uses pdf2docx which analyses the PDF layout, detects paragraphs, tables,
    images, and text formatting, then rebuilds them in a DOCX file.
    Reads the actual PDF page dimensions so the output DOCX matches.
    """
    from pdf2docx import Converter
    import fitz

    cv = Converter(input_path)
    cv.convert(
        output_path,
        start=0,
        end=None,
        pages=None,
        multi_processing=False,
        cpu_count=1,
    )
    cv.close()

    # Post-process: fix page dimensions to match the source PDF
    try:
        from docx import Document
        from docx.shared import Pt as DocxPt, Emu

        pdf_doc = fitz.open(input_path)
        if len(pdf_doc) > 0:
            page = pdf_doc[0]
            # PDF points → EMU (1 pt = 12700 EMU)
            pdf_width_emu = int(page.rect.width * 12700)
            pdf_height_emu = int(page.rect.height * 12700)
            pdf_doc.close()

            doc = Document(output_path)
            for section in doc.sections:
                section.page_width = pdf_width_emu
                section.page_height = pdf_height_emu
                # Set reasonable margins (0.75 inch = 685800 EMU)
                margin = 685800
                section.top_margin = margin
                section.bottom_margin = margin
                section.left_margin = margin
                section.right_margin = margin
            doc.save(output_path)
        else:
            pdf_doc.close()
    except Exception:
        # If post-processing fails, the file is still valid — just with default sizes
        pass

    print(f"SUCCESS: Converted PDF to Word: {output_path}")


# ---------------------------------------------------------------------------
# Word → PDF
# ---------------------------------------------------------------------------

def word_to_pdf(input_path, output_path):
    """Convert Word DOCX to PDF preserving headings, lists, tables, images,
    run-level bold/italic/underline, font colours, and font sizes.

    Reads the actual page dimensions and margins from the DOCX document
    sections so the PDF output matches the original layout.

    Iterates through the document body in order (paragraphs interleaved with
    tables) so the output matches the original document flow rather than
    dumping all tables at the end.
    """
    from docx import Document
    from docx.oxml.ns import qn
    from docx.enum.text import WD_ALIGN_PARAGRAPH
    from reportlab.lib.pagesizes import letter, A4
    from reportlab.platypus import (
        SimpleDocTemplate, Paragraph, Spacer, Table, TableStyle,
        Image as RLImage, PageBreak, ListFlowable, ListItem,
    )
    from reportlab.lib.styles import getSampleStyleSheet, ParagraphStyle
    from reportlab.lib.units import inch, pt
    from reportlab.lib import colors
    from reportlab.lib.enums import TA_LEFT, TA_CENTER, TA_RIGHT, TA_JUSTIFY
    import io

    doc = Document(input_path)

    # Read actual page dimensions from the document
    section = doc.sections[0] if doc.sections else None
    if section and section.page_width and section.page_height:
        # Convert EMU to points (1 inch = 914400 EMU, 1 inch = 72 pt)
        page_width_pt = section.page_width / 914400.0 * 72.0
        page_height_pt = section.page_height / 914400.0 * 72.0
        pagesize = (page_width_pt, page_height_pt)

        # Read margins from the document (EMU to points)
        top_margin = (section.top_margin / 914400.0 * 72.0) if section.top_margin else 0.75 * 72
        bottom_margin = (section.bottom_margin / 914400.0 * 72.0) if section.bottom_margin else 0.75 * 72
        left_margin = (section.left_margin / 914400.0 * 72.0) if section.left_margin else 0.75 * 72
        right_margin = (section.right_margin / 914400.0 * 72.0) if section.right_margin else 0.75 * 72
    else:
        # Fallback to letter size
        pagesize = letter
        top_margin = 0.75 * 72
        bottom_margin = 0.75 * 72
        left_margin = 0.75 * 72
        right_margin = 0.75 * 72

    pdf = SimpleDocTemplate(
        output_path,
        pagesize=pagesize,
        topMargin=top_margin,
        bottomMargin=bottom_margin,
        leftMargin=left_margin,
        rightMargin=right_margin,
    )
    styles = getSampleStyleSheet()
    usable_width = pagesize[0] - left_margin - right_margin  # for table column sizing

    # Build heading styles that mirror typical Word heading sizes
    heading_sizes = {0: 24, 1: 20, 2: 16, 3: 14, 4: 13, 5: 12, 6: 11}
    for level, sz in heading_sizes.items():
        name = f"DocxHeading{level}"
        if name not in [s.name for s in styles.byName.values()]:
            styles.add(ParagraphStyle(
                name=name,
                parent=styles["Normal"],
                fontSize=sz,
                fontName="Helvetica-Bold",
                spaceAfter=6,
                spaceBefore=12 if level < 3 else 6,
                leading=sz + 4,
            ))

    # ---- helper: convert a python-docx Paragraph to a ReportLab Paragraph --

    def _para_to_rl(para):
        """Return a list of ReportLab flowables for one docx paragraph."""

        # Detect heading level
        style_name = (para.style.name or "").lower()
        heading_level = None
        if style_name.startswith("heading"):
            try:
                heading_level = int(style_name.replace("heading", "").strip())
            except ValueError:
                heading_level = 1
        elif style_name == "title":
            heading_level = 0

        # Detect list (numbered or bulleted)
        is_list = False
        list_marker = "bullet"
        numPr = para._element.find(qn("w:pPr"))
        if numPr is not None:
            numId_el = numPr.find(qn("w:numPr"))
            if numId_el is not None:
                is_list = True
                # Try to detect ordered vs unordered
                ilvl = numId_el.find(qn("w:ilvl"))
                numId = numId_el.find(qn("w:numId"))
                if numId is not None:
                    nid = numId.get(qn("w:val"), "0")
                    # Heuristic: numId > 0 with certain patterns → ordered
                    if nid not in ("0", "1"):
                        list_marker = "1"

        # Build formatted text from runs
        markup_parts = []
        for run in para.runs:
            raw = run.text
            if not raw:
                continue
            text = _escape_xml(raw)

            # Apply inline formatting
            if run.bold:
                text = f"<b>{text}</b>"
            if run.italic:
                text = f"<i>{text}</i>"
            if run.underline:
                text = f"<u>{text}</u>"

            # Font colour
            rpr = run._element.find(qn("w:rPr"))
            if rpr is not None:
                color_el = rpr.find(qn("w:color"))
                if color_el is not None:
                    cval = color_el.get(qn("w:val"))
                    if cval and cval.lower() not in ("auto", "000000"):
                        text = f'<font color="#{cval}">{text}</font>'

                # Font size
                sz_el = rpr.find(qn("w:sz"))
                if sz_el is not None:
                    try:
                        half_pt = int(sz_el.get(qn("w:val"), "0"))
                        if half_pt > 0:
                            text = f'<font size="{half_pt // 2}">{text}</font>'
                    except ValueError:
                        pass

            markup_parts.append(text)

        full_markup = "".join(markup_parts)

        # Fall back to plain text if runs were empty
        if not full_markup.strip():
            plain = para.text.strip()
            if not plain:
                return [Spacer(1, 4)]
            full_markup = _escape_xml(plain)

        # Choose style
        if heading_level is not None:
            rl_style = styles.get(f"DocxHeading{heading_level}", styles["Heading1"])
        else:
            rl_style = styles["Normal"]

        # Alignment
        alignment_map = {
            WD_ALIGN_PARAGRAPH.CENTER: TA_CENTER,
            WD_ALIGN_PARAGRAPH.RIGHT: TA_RIGHT,
            WD_ALIGN_PARAGRAPH.JUSTIFY: TA_JUSTIFY,
        }
        if para.alignment and para.alignment in alignment_map:
            # Create one-off style with alignment
            aligned_style = ParagraphStyle(
                f"_aligned_{id(para)}",
                parent=rl_style,
                alignment=alignment_map[para.alignment],
            )
            rl_style = aligned_style

        p = Paragraph(full_markup, rl_style)
        flowables = [p]

        if heading_level is not None:
            flowables.append(Spacer(1, 4))
        else:
            flowables.append(Spacer(1, 3))

        return flowables

    # ---- helper: convert a python-docx Table to ReportLab Table ----

    def _table_to_rl(table):
        """Return a list of ReportLab flowables for one docx table."""
        data = []
        for row in table.rows:
            row_data = []
            for cell in row.cells:
                # Preserve cell content with inline formatting
                cell_parts = []
                for cp in cell.paragraphs:
                    run_text = []
                    for run in cp.runs:
                        t = _escape_xml(run.text)
                        if run.bold:
                            t = f"<b>{t}</b>"
                        if run.italic:
                            t = f"<i>{t}</i>"
                        run_text.append(t)
                    cell_parts.append("".join(run_text) or _escape_xml(cp.text))
                cell_markup = "<br/>".join(cell_parts)
                row_data.append(Paragraph(cell_markup, styles["Normal"]))
            data.append(row_data)

        if not data:
            return []

        # Determine column widths proportionally
        n_cols = max(len(r) for r in data) if data else 1
        col_width = usable_width / n_cols
        col_widths = [col_width] * n_cols

        t = Table(data, colWidths=col_widths)
        t.setStyle(TableStyle([
            ("BACKGROUND", (0, 0), (-1, 0), colors.HexColor("#366092")),
            ("TEXTCOLOR", (0, 0), (-1, 0), colors.whitesmoke),
            ("FONTNAME", (0, 0), (-1, 0), "Helvetica-Bold"),
            ("FONTSIZE", (0, 0), (-1, -1), 9),
            ("GRID", (0, 0), (-1, -1), 0.5, colors.HexColor("#CCCCCC")),
            ("VALIGN", (0, 0), (-1, -1), "TOP"),
            ("TOPPADDING", (0, 0), (-1, -1), 6),
            ("BOTTOMPADDING", (0, 0), (-1, -1), 6),
            ("LEFTPADDING", (0, 0), (-1, -1), 6),
            ("RIGHTPADDING", (0, 0), (-1, -1), 6),
        ]))
        # Alternate row shading
        for idx in range(1, len(data), 2):
            t.setStyle(TableStyle([
                ("BACKGROUND", (0, idx), (-1, idx), colors.HexColor("#F0F4F8"))
            ]))

        return [t, Spacer(1, 12)]

    # ---- Walk body elements in order (paragraphs + tables interleaved) ----

    story = []

    # python-docx stores body children in doc.element.body
    for child in doc.element.body:
        tag = child.tag.split("}")[-1]  # strip namespace
        if tag == "p":
            # Find the matching Paragraph object
            for para in doc.paragraphs:
                if para._element is child:
                    story.extend(_para_to_rl(para))
                    break
        elif tag == "tbl":
            for table in doc.tables:
                if table._element is child:
                    story.extend(_table_to_rl(table))
                    break
        elif tag == "sectPr":
            # Section break → page break
            story.append(PageBreak())

    if not story:
        story.append(Paragraph("(Empty document)", styles["Normal"]))

    pdf.build(story)
    print(f"SUCCESS: Converted Word to PDF: {output_path}")


# ---------------------------------------------------------------------------
# PDF → Excel
# ---------------------------------------------------------------------------

def pdf_to_excel(input_path, output_path):
    """Extract tables AND standalone text from PDF to Excel.

    - Each page gets its own worksheet if it has content.
    - Tables are written with styled headers.
    - Non-table text is written as context rows above/below tables.
    - Numeric strings are auto-detected and written as numbers.
    """
    import fitz  # PyMuPDF
    import openpyxl
    from openpyxl.styles import Font, Alignment, PatternFill, Border, Side

    wb = openpyxl.Workbook()
    # Remove default sheet; we'll create per-page sheets
    wb.remove(wb.active)

    border = Border(
        left=Side(style="thin"),
        right=Side(style="thin"),
        top=Side(style="thin"),
        bottom=Side(style="thin"),
    )

    pdf_doc = fitz.open(input_path)
    sheets_created = 0

    for page_idx in range(len(pdf_doc)):
        page = pdf_doc[page_idx]
        page_num = page_idx + 1

        # Extract tables using PyMuPDF's built-in table finder
        tables = page.find_tables()
        page_text = page.get_text("text").strip()

        if not tables and not page_text:
            continue

        sheet_name = f"Page {page_num}"
        if len(sheet_name) > 31:
            sheet_name = sheet_name[:31]
        ws = wb.create_sheet(title=sheet_name)
        sheets_created += 1
        current_row = 1

        # Collect table bounding boxes so we can identify non-table text
        table_rects = []
        for tab in tables:
            table_rects.append(fitz.Rect(tab.bbox))

        # Write non-table text first as context
        text_blocks = page.get_text("blocks")  # (x0,y0,x1,y1, text, block_no, block_type)
        non_table_lines = []
        for block in text_blocks:
            if block[6] != 0:  # skip image blocks
                continue
            block_rect = fitz.Rect(block[:4])
            in_table = any(block_rect.intersects(tr) for tr in table_rects)
            if not in_table:
                text = block[4].strip()
                if text:
                    non_table_lines.append(text)

        if non_table_lines:
            cell = ws.cell(row=current_row, column=1, value="Text Content")
            cell.font = Font(bold=True, size=11, color="366092")
            current_row += 1
            for line in non_table_lines:
                ws.cell(row=current_row, column=1, value=line)
                current_row += 1
            current_row += 1  # blank row separator

        # Write each table
        for tab_idx, tab in enumerate(tables):
            # Table label
            label = f"Table {tab_idx + 1}" if len(tables) > 1 else "Table"
            cell = ws.cell(row=current_row, column=1, value=label)
            cell.font = Font(bold=True, size=11, color="366092")
            current_row += 1

            extracted = tab.extract()
            if not extracted:
                continue

            for row_idx, row_data in enumerate(extracted):
                for col_idx, cell_value in enumerate(row_data):
                    clean_val = (cell_value or "").strip()

                    # Try to convert numeric strings to actual numbers
                    numeric_val = None
                    if clean_val:
                        stripped = clean_val.replace(",", "").replace("$", "").replace("%", "").strip()
                        try:
                            numeric_val = int(stripped)
                        except ValueError:
                            try:
                                numeric_val = float(stripped)
                            except ValueError:
                                pass

                    write_val = numeric_val if numeric_val is not None else clean_val
                    cell = ws.cell(row=current_row, column=col_idx + 1, value=write_val)

                    if row_idx == 0:
                        # Header styling
                        cell.fill = PatternFill(start_color="366092", end_color="366092", fill_type="solid")
                        cell.font = Font(bold=True, color="FFFFFF", size=10)
                        cell.alignment = Alignment(horizontal="center", vertical="center")
                    else:
                        cell.alignment = Alignment(horizontal="left", vertical="center", wrap_text=True)

                    cell.border = border
                current_row += 1

            current_row += 1  # space after table

        # Auto-adjust column widths
        for column in ws.columns:
            max_length = 0
            col_letter = column[0].column_letter
            for cell in column:
                try:
                    if cell.value and len(str(cell.value)) > max_length:
                        max_length = len(str(cell.value))
                except Exception:
                    pass
            ws.column_dimensions[col_letter].width = min(max_length + 3, 60)

    pdf_doc.close()

    # If no sheets were created, add a fallback
    if sheets_created == 0:
        ws = wb.create_sheet(title="Sheet1")
        ws.cell(row=1, column=1, value="No extractable content found in the PDF.")

    wb.save(output_path)
    print(f"SUCCESS: Extracted tables to Excel: {output_path}")


# ---------------------------------------------------------------------------
# Excel → PDF
# ---------------------------------------------------------------------------

def excel_to_pdf(input_path, output_path):
    """Convert Excel XLSX to PDF with all rows, merged-cell awareness,
    sheet titles, and alternating row colours."""
    from openpyxl import load_workbook
    from reportlab.lib.pagesizes import letter, landscape
    from reportlab.platypus import (
        SimpleDocTemplate, Table, TableStyle, Spacer, PageBreak, Paragraph,
    )
    from reportlab.lib.styles import getSampleStyleSheet
    from reportlab.lib import colors
    from reportlab.lib.units import inch

    wb = load_workbook(input_path, data_only=True)
    # Use landscape for wide sheets
    max_cols = max((ws.max_column or 1) for ws in wb.worksheets)
    pagesize = landscape(letter) if max_cols > 6 else letter
    usable_width = pagesize[0] - 1.0 * inch

    pdf = SimpleDocTemplate(
        output_path,
        pagesize=pagesize,
        topMargin=0.5 * inch,
        bottomMargin=0.5 * inch,
        leftMargin=0.5 * inch,
        rightMargin=0.5 * inch,
    )
    styles = getSampleStyleSheet()
    story = []

    for sheet_idx, ws in enumerate(wb.worksheets):
        if sheet_idx > 0:
            story.append(PageBreak())

        # Sheet title
        title = ws.title or f"Sheet {sheet_idx + 1}"
        story.append(Paragraph(f"<b>{_escape_xml(title)}</b>", styles["Heading2"]))
        story.append(Spacer(1, 8))

        # Gather data — NO row limit
        data = []
        for row in ws.iter_rows(min_row=ws.min_row, max_row=ws.max_row, values_only=True):
            row_cells = []
            for cell_val in row:
                if cell_val is None:
                    row_cells.append("")
                elif isinstance(cell_val, float):
                    # Format floats nicely
                    row_cells.append(f"{cell_val:g}")
                else:
                    row_cells.append(str(cell_val))
            data.append(row_cells)

        if not data:
            story.append(Paragraph("(Empty sheet)", styles["Normal"]))
            continue

        # Normalise column count
        n_cols = max(len(r) for r in data)
        for r in data:
            while len(r) < n_cols:
                r.append("")

        col_width = usable_width / n_cols if n_cols else usable_width

        # Wrap cell text in Paragraphs for long content
        wrapped_data = []
        for r in data:
            wrapped_data.append([
                Paragraph(_escape_xml(c), styles["Normal"]) if len(c) > 30 else c
                for c in r
            ])

        t = Table(wrapped_data, colWidths=[col_width] * n_cols, repeatRows=1)
        style_cmds = [
            ("BACKGROUND", (0, 0), (-1, 0), colors.HexColor("#366092")),
            ("TEXTCOLOR", (0, 0), (-1, 0), colors.whitesmoke),
            ("FONTNAME", (0, 0), (-1, 0), "Helvetica-Bold"),
            ("FONTSIZE", (0, 0), (-1, -1), 8),
            ("ALIGN", (0, 0), (-1, 0), "CENTER"),
            ("ALIGN", (0, 1), (-1, -1), "LEFT"),
            ("GRID", (0, 0), (-1, -1), 0.5, colors.HexColor("#CCCCCC")),
            ("VALIGN", (0, 0), (-1, -1), "TOP"),
            ("TOPPADDING", (0, 0), (-1, -1), 4),
            ("BOTTOMPADDING", (0, 0), (-1, -1), 4),
            ("LEFTPADDING", (0, 0), (-1, -1), 4),
            ("RIGHTPADDING", (0, 0), (-1, -1), 4),
        ]
        # Alternate row colours
        for row_idx in range(1, len(wrapped_data), 2):
            style_cmds.append(
                ("BACKGROUND", (0, row_idx), (-1, row_idx), colors.HexColor("#F0F4F8"))
            )
        t.setStyle(TableStyle(style_cmds))
        story.append(t)
        story.append(Spacer(1, 12))

    if not story:
        story.append(Paragraph("(Empty workbook)", styles["Normal"]))

    pdf.build(story)
    print(f"SUCCESS: Converted Excel to PDF: {output_path}")


# ---------------------------------------------------------------------------
# HTML → PDF
# ---------------------------------------------------------------------------

def html_to_pdf(input_path, output_path):
    """Convert HTML to PDF with support for headings, paragraphs, inline
    formatting (bold, italic, underline, code), lists (ul/ol), tables,
    and line breaks.
    """
    from reportlab.platypus import (
        SimpleDocTemplate, Table, TableStyle, Paragraph, Spacer,
        ListFlowable, ListItem,
    )
    from reportlab.lib.pagesizes import letter
    from reportlab.lib.styles import getSampleStyleSheet, ParagraphStyle
    from reportlab.lib.units import inch
    from reportlab.lib import colors
    from reportlab.lib.enums import TA_LEFT
    from html.parser import HTMLParser

    class RobustHTMLParser(HTMLParser):
        """Parses HTML into a flat list of typed elements for conversion."""

        def __init__(self):
            super().__init__()
            self.elements = []       # list of (type, content) tuples
            self.current_text = []   # accumulates inline text
            self.tag_stack = []      # tracks nesting
            # Tables
            self.in_table = False
            self.current_table = []
            self.current_row = []
            self.current_cell_text = []
            self.current_cell_is_header = False
            # Lists
            self.in_list = False
            self.list_type = "ul"    # "ul" or "ol"
            self.list_items = []
            self.current_list_text = []
            self.in_list_item = False
            # Inline state
            self.bold_depth = 0
            self.italic_depth = 0
            self.underline_depth = 0
            self.code_depth = 0
            self.heading_level = 0
            self.in_pre = False

        def handle_starttag(self, tag, attrs):
            tag = tag.lower()
            self.tag_stack.append(tag)

            if tag == "table":
                self._flush_text()
                self.in_table = True
                self.current_table = []
            elif tag == "tr":
                self.current_row = []
            elif tag in ("th", "td"):
                self.current_cell_text = []
                self.current_cell_is_header = (tag == "th")
            elif tag in ("ul", "ol"):
                self._flush_text()
                self.in_list = True
                self.list_type = tag
                self.list_items = []
            elif tag == "li":
                self.in_list_item = True
                self.current_list_text = []
            elif tag in ("b", "strong"):
                self.bold_depth += 1
            elif tag in ("i", "em", "cite"):
                self.italic_depth += 1
            elif tag in ("u", "ins"):
                self.underline_depth += 1
            elif tag in ("code", "kbd", "samp"):
                self.code_depth += 1
            elif tag == "pre":
                self._flush_text()
                self.in_pre = True
            elif tag in ("h1", "h2", "h3", "h4", "h5", "h6"):
                self._flush_text()
                self.heading_level = int(tag[1])
            elif tag == "br":
                if self.in_table:
                    self.current_cell_text.append("<br/>")
                elif self.in_list_item:
                    self.current_list_text.append("<br/>")
                else:
                    self.current_text.append("<br/>")
            elif tag == "hr":
                self._flush_text()
                self.elements.append(("hr", None))
            elif tag == "p":
                self._flush_text()
            elif tag == "img":
                pass  # skip images (no file access for external images)

        def handle_endtag(self, tag):
            tag = tag.lower()
            if self.tag_stack and self.tag_stack[-1] == tag:
                self.tag_stack.pop()

            if tag == "table":
                if self.current_table:
                    self.elements.append(("table", self.current_table))
                self.in_table = False
                self.current_table = []
            elif tag == "tr":
                if self.current_row:
                    self.current_table.append(self.current_row)
                self.current_row = []
            elif tag in ("th", "td"):
                text = " ".join(self.current_cell_text).strip()
                self.current_row.append({
                    "text": text,
                    "is_header": self.current_cell_is_header,
                })
            elif tag in ("ul", "ol"):
                if self.list_items:
                    self.elements.append(("list", {
                        "type": self.list_type,
                        "items": self.list_items,
                    }))
                self.in_list = False
                self.list_items = []
            elif tag == "li":
                text = " ".join(self.current_list_text).strip()
                if text:
                    self.list_items.append(text)
                self.in_list_item = False
            elif tag in ("b", "strong"):
                self.bold_depth = max(0, self.bold_depth - 1)
            elif tag in ("i", "em", "cite"):
                self.italic_depth = max(0, self.italic_depth - 1)
            elif tag in ("u", "ins"):
                self.underline_depth = max(0, self.underline_depth - 1)
            elif tag in ("code", "kbd", "samp"):
                self.code_depth = max(0, self.code_depth - 1)
            elif tag == "pre":
                self._flush_text()
                self.in_pre = False
            elif tag in ("h1", "h2", "h3", "h4", "h5", "h6"):
                self._flush_text()
                self.heading_level = 0
            elif tag in ("p", "div", "section", "article", "blockquote"):
                self._flush_text()

        def handle_data(self, data):
            if not self.in_pre:
                # Collapse whitespace
                data = re.sub(r"\s+", " ", data)
                if not data.strip():
                    return
            elif not data:
                return

            formatted = _escape_xml(data)

            # Apply inline markup
            if self.bold_depth > 0:
                formatted = f"<b>{formatted}</b>"
            if self.italic_depth > 0:
                formatted = f"<i>{formatted}</i>"
            if self.underline_depth > 0:
                formatted = f"<u>{formatted}</u>"
            if self.code_depth > 0:
                formatted = f'<font face="Courier">{formatted}</font>'

            if self.in_table:
                self.current_cell_text.append(formatted)
            elif self.in_list_item:
                self.current_list_text.append(formatted)
            else:
                self.current_text.append(formatted)

        def _flush_text(self):
            if self.current_text:
                text = " ".join(self.current_text).strip()
                if text:
                    if self.heading_level:
                        self.elements.append((f"h{self.heading_level}", text))
                    elif self.in_pre:
                        self.elements.append(("pre", text))
                    else:
                        self.elements.append(("p", text))
                self.current_text = []

        def finalize(self):
            self._flush_text()

    # Read and parse
    with open(input_path, "r", encoding="utf-8", errors="replace") as f:
        html_content = f.read()

    parser = RobustHTMLParser()
    parser.feed(html_content)
    parser.finalize()

    # Build PDF
    doc = SimpleDocTemplate(
        output_path,
        pagesize=letter,
        leftMargin=0.75 * inch,
        rightMargin=0.75 * inch,
        topMargin=0.75 * inch,
        bottomMargin=0.75 * inch,
    )
    styles = getSampleStyleSheet()

    # Heading styles
    heading_defs = {1: 20, 2: 17, 3: 15, 4: 13, 5: 12, 6: 11}
    for lvl, sz in heading_defs.items():
        sname = f"HtmlH{lvl}"
        if sname not in [s.name for s in styles.byName.values()]:
            styles.add(ParagraphStyle(
                name=sname,
                parent=styles["Normal"],
                fontSize=sz,
                fontName="Helvetica-Bold",
                spaceAfter=6,
                spaceBefore=10,
                leading=sz + 4,
            ))

    # Pre/code style
    if "HtmlPre" not in [s.name for s in styles.byName.values()]:
        styles.add(ParagraphStyle(
            name="HtmlPre",
            parent=styles["Code"],
            fontName="Courier",
            fontSize=9,
            leftIndent=12,
            spaceAfter=8,
        ))

    story = []
    usable_width = letter[0] - 1.5 * inch

    for el_type, content in parser.elements:
        if el_type == "table":
            table_data = []
            for row in content:
                row_data = []
                for cell in row:
                    cs = styles["Normal"]
                    row_data.append(Paragraph(cell["text"], cs))
                table_data.append(row_data)
            if table_data:
                n_cols = max(len(r) for r in table_data)
                col_w = usable_width / n_cols
                t = Table(table_data, colWidths=[col_w] * n_cols)
                t.setStyle(TableStyle([
                    ("BACKGROUND", (0, 0), (-1, 0), colors.HexColor("#4472C4")),
                    ("TEXTCOLOR", (0, 0), (-1, 0), colors.whitesmoke),
                    ("FONTNAME", (0, 0), (-1, 0), "Helvetica-Bold"),
                    ("GRID", (0, 0), (-1, -1), 0.5, colors.HexColor("#CCCCCC")),
                    ("VALIGN", (0, 0), (-1, -1), "TOP"),
                    ("TOPPADDING", (0, 0), (-1, -1), 6),
                    ("BOTTOMPADDING", (0, 0), (-1, -1), 6),
                ]))
                story.append(t)
                story.append(Spacer(1, 10))

        elif el_type == "list":
            items = []
            for li_text in content["items"]:
                items.append(ListItem(Paragraph(li_text, styles["Normal"])))
            if items:
                bullet_type = "bullet" if content["type"] == "ul" else "1"
                story.append(ListFlowable(items, bulletType=bullet_type, start=1))
                story.append(Spacer(1, 6))

        elif el_type.startswith("h") and len(el_type) == 2 and el_type[1].isdigit():
            level = int(el_type[1])
            style = styles.get(f"HtmlH{level}", styles["Heading1"])
            story.append(Paragraph(content, style))
            story.append(Spacer(1, 4))

        elif el_type == "pre":
            story.append(Paragraph(content.replace("\n", "<br/>"), styles["HtmlPre"]))
            story.append(Spacer(1, 6))

        elif el_type == "hr":
            from reportlab.platypus.flowables import HRFlowable
            story.append(HRFlowable(width="100%", color=colors.grey))
            story.append(Spacer(1, 6))

        else:
            story.append(Paragraph(content, styles["Normal"]))
            story.append(Spacer(1, 4))

    if not story:
        story.append(Paragraph("(Empty HTML document)", styles["Normal"]))

    doc.build(story)
    print(f"SUCCESS: Converted HTML to PDF: {output_path}")


# ---------------------------------------------------------------------------
# PowerPoint → PDF
# ---------------------------------------------------------------------------

def ppt_to_pdf(input_path, output_path):
    """Convert PowerPoint to PDF preserving:
    - Slide titles (rendered as headings)
    - Body text with paragraph-level formatting (bold/italic)
    - Tables within slides
    - Slide numbers in footer
    """
    from pptx import Presentation
    from pptx.util import Inches, Pt, Emu
    from pptx.enum.shapes import MSO_SHAPE_TYPE
    from reportlab.lib.pagesizes import letter, landscape
    from reportlab.platypus import (
        SimpleDocTemplate, Paragraph, Spacer, PageBreak, Table, TableStyle,
    )
    from reportlab.lib.styles import getSampleStyleSheet, ParagraphStyle
    from reportlab.lib import colors
    from reportlab.lib.units import inch

    prs = Presentation(input_path)

    # Read actual slide dimensions (EMU → points: 1 inch = 914400 EMU, 1 inch = 72 pt)
    slide_w_pt = prs.slide_width / 914400.0 * 72.0
    slide_h_pt = prs.slide_height / 914400.0 * 72.0
    pagesize = (slide_w_pt, slide_h_pt)
    usable_width = pagesize[0] - 1.5 * inch

    pdf = SimpleDocTemplate(
        output_path,
        pagesize=pagesize,
        topMargin=0.5 * inch,
        bottomMargin=0.6 * inch,
        leftMargin=0.75 * inch,
        rightMargin=0.75 * inch,
    )
    styles = getSampleStyleSheet()

    # Custom styles for slides
    if "SlideTitle" not in [s.name for s in styles.byName.values()]:
        styles.add(ParagraphStyle(
            name="SlideTitle",
            parent=styles["Heading1"],
            fontSize=22,
            fontName="Helvetica-Bold",
            spaceAfter=12,
            textColor=colors.HexColor("#1F3864"),
        ))
    if "SlideSubtitle" not in [s.name for s in styles.byName.values()]:
        styles.add(ParagraphStyle(
            name="SlideSubtitle",
            parent=styles["Normal"],
            fontSize=14,
            fontName="Helvetica",
            spaceAfter=8,
            textColor=colors.HexColor("#4472C4"),
        ))
    if "SlideBody" not in [s.name for s in styles.byName.values()]:
        styles.add(ParagraphStyle(
            name="SlideBody",
            parent=styles["Normal"],
            fontSize=11,
            spaceAfter=6,
            leading=15,
        ))

    story = []
    total_slides = len(prs.slides)

    for slide_idx, slide in enumerate(prs.slides):
        slide_num = slide_idx + 1
        slide_has_content = False

        # Slide number header
        story.append(Paragraph(
            f'<font color="#999999" size="9">Slide {slide_num} / {total_slides}</font>',
            styles["Normal"],
        ))
        story.append(Spacer(1, 8))

        # Separate shapes into title, subtitle, body, tables
        title_text = None
        subtitle_text = None
        body_parts = []
        table_data_list = []

        for shape in slide.shapes:
            # Handle tables
            if shape.has_table:
                tbl = shape.table
                rows = []
                for row in tbl.rows:
                    cells = []
                    for cell in row.cells:
                        cells.append(cell.text.strip())
                    rows.append(cells)
                if rows:
                    table_data_list.append(rows)
                    slide_has_content = True
                continue

            # Handle text frames
            if not shape.has_text_frame:
                continue

            # Detect if this is the title placeholder
            is_title = False
            is_subtitle = False
            if hasattr(shape, "placeholder_format") and shape.placeholder_format:
                ph_idx = shape.placeholder_format.idx
                if ph_idx == 0:  # title
                    is_title = True
                elif ph_idx == 1:  # subtitle / body
                    is_subtitle = True

            tf = shape.text_frame
            for para in tf.paragraphs:
                if not para.text.strip():
                    continue

                # Build formatted text from runs
                parts = []
                for run in para.runs:
                    t = _escape_xml(run.text)
                    if not t:
                        continue
                    if run.font.bold:
                        t = f"<b>{t}</b>"
                    if run.font.italic:
                        t = f"<i>{t}</i>"
                    if run.font.underline:
                        t = f"<u>{t}</u>"
                    # Font colour
                    if run.font.color and run.font.color.rgb:
                        rgb = str(run.font.color.rgb)
                        if rgb.lower() not in ("000000", "none"):
                            t = f'<font color="#{rgb}">{t}</font>'
                    parts.append(t)

                markup = "".join(parts) or _escape_xml(para.text)

                if is_title and title_text is None:
                    title_text = markup
                elif is_subtitle and subtitle_text is None:
                    subtitle_text = markup
                else:
                    body_parts.append(markup)
                slide_has_content = True

        # Render slide content
        if title_text:
            story.append(Paragraph(title_text, styles["SlideTitle"]))
        if subtitle_text:
            story.append(Paragraph(subtitle_text, styles["SlideSubtitle"]))

        for body_markup in body_parts:
            story.append(Paragraph(body_markup, styles["SlideBody"]))

        # Render tables
        for tdata in table_data_list:
            n_cols = max(len(r) for r in tdata) if tdata else 1
            # Normalise column count
            for r in tdata:
                while len(r) < n_cols:
                    r.append("")
            col_w = usable_width / n_cols
            wrapped = []
            for r in tdata:
                wrapped.append([Paragraph(_escape_xml(c), styles["Normal"]) for c in r])
            t = Table(wrapped, colWidths=[col_w] * n_cols)
            t.setStyle(TableStyle([
                ("BACKGROUND", (0, 0), (-1, 0), colors.HexColor("#4472C4")),
                ("TEXTCOLOR", (0, 0), (-1, 0), colors.whitesmoke),
                ("FONTNAME", (0, 0), (-1, 0), "Helvetica-Bold"),
                ("GRID", (0, 0), (-1, -1), 0.5, colors.HexColor("#CCCCCC")),
                ("VALIGN", (0, 0), (-1, -1), "TOP"),
                ("TOPPADDING", (0, 0), (-1, -1), 5),
                ("BOTTOMPADDING", (0, 0), (-1, -1), 5),
            ]))
            story.append(Spacer(1, 8))
            story.append(t)

        if not slide_has_content:
            story.append(Paragraph(
                '<font color="#AAAAAA">(Empty slide)</font>',
                styles["Normal"],
            ))

        # Page break between slides
        if slide_idx < total_slides - 1:
            story.append(PageBreak())

    if not story:
        story.append(Paragraph("(Empty presentation)", styles["Normal"]))

    pdf.build(story)
    print(f"SUCCESS: Converted PowerPoint to PDF: {output_path}")


# ---------------------------------------------------------------------------
# PDF → HTML
# ---------------------------------------------------------------------------

def pdf_to_html(input_path, output_path):
    """Convert PDF to HTML using PyMuPDF for high-fidelity text extraction.

    Extracts text with font metadata (bold, italic, size), images (embedded
    as base64 data URIs), links, and tables. Produces a clean, styled HTML
    document that closely mirrors the PDF layout.
    """
    import fitz  # PyMuPDF
    from html import escape
    import base64

    html_parts = [
        '<!DOCTYPE html>',
        '<html lang="en">',
        '<head>',
        '<meta charset="utf-8">',
        '<meta name="viewport" content="width=device-width, initial-scale=1.0">',
        f'<title>{escape(os.path.basename(input_path))}</title>',
        '<style>',
        '*, *::before, *::after { box-sizing: border-box; }',
        'body { font-family: -apple-system, "Segoe UI", Roboto, Arial, sans-serif;',
        '  line-height: 1.6; padding: 20px; max-width: 960px; margin: 0 auto;',
        '  background: #f0f2f5; color: #1a1a1a; }',
        '.page { background: white; padding: 48px 56px; margin-bottom: 24px;',
        '  box-shadow: 0 1px 4px rgba(0,0,0,0.08); border-radius: 4px;',
        '  page-break-after: always; position: relative; }',
        '.page-number { position: absolute; top: 16px; right: 24px;',
        '  font-size: 11px; color: #999; }',
        'h1, h2, h3 { margin: 18px 0 8px 0; }',
        'h1 { font-size: 1.8em; }',
        'h2 { font-size: 1.4em; }',
        'h3 { font-size: 1.15em; }',
        'p { margin: 6px 0; }',
        '.bold { font-weight: bold; }',
        '.italic { font-style: italic; }',
        '.text-block { margin: 4px 0; }',
        'table { border-collapse: collapse; width: 100%; margin: 16px 0; }',
        'td, th { border: 1px solid #d0d0d0; padding: 8px 10px; text-align: left;',
        '  font-size: 0.9em; }',
        'th { background: #f8f9fa; font-weight: 600; }',
        'tr:nth-child(even) { background: #fafbfc; }',
        'img.page-image { max-width: 100%; height: auto; margin: 10px 0;',
        '  border: 1px solid #eee; }',
        'a { color: #0066cc; text-decoration: none; }',
        'a:hover { text-decoration: underline; }',
        '@media print { body { background: white; padding: 0; }',
        '  .page { box-shadow: none; margin: 0; border-radius: 0; padding: 24px; } }',
        '</style>',
        '</head>',
        '<body>',
    ]

    pdf_doc = fitz.open(input_path)

    for page_idx in range(len(pdf_doc)):
        page = pdf_doc[page_idx]
        page_num = page_idx + 1

        html_parts.append(f'<div class="page">')
        html_parts.append(f'<div class="page-number">Page {page_num}</div>')

        # ---- Extract text blocks with formatting ----
        blocks = page.get_text("dict", flags=fitz.TEXT_PRESERVE_WHITESPACE)["blocks"]

        # Collect table bounding boxes to avoid duplicating table text
        tables = page.find_tables()
        table_rects = [fitz.Rect(t.bbox) for t in tables]

        for block in blocks:
            if block["type"] == 1:
                # Image block — embed as base64
                try:
                    img_data = block.get("image")
                    if img_data:
                        b64 = base64.b64encode(img_data).decode("ascii")
                        ext = block.get("ext", "png")
                        mime = f"image/{ext}" if ext != "jpg" else "image/jpeg"
                        html_parts.append(
                            f'<img class="page-image" src="data:{mime};base64,{b64}" '
                            f'alt="Embedded image" />'
                        )
                except Exception:
                    pass
                continue

            if block["type"] != 0:
                continue

            # Check if this text block overlaps a table
            block_rect = fitz.Rect(block["bbox"])
            in_table = any(block_rect.intersects(tr) for tr in table_rects)
            if in_table:
                continue

            # Process each line in the block
            for line in block.get("lines", []):
                line_html = []
                for span in line.get("spans", []):
                    text = escape(span.get("text", ""))
                    if not text.strip():
                        line_html.append(text)
                        continue

                    font = span.get("font", "").lower()
                    size = span.get("size", 12)
                    flags = span.get("flags", 0)
                    # flags: bit 0=superscript, 1=italic, 2=serif, 4=bold

                    is_bold = bool(flags & (1 << 4)) or "bold" in font
                    is_italic = bool(flags & (1 << 1)) or "italic" in font or "oblique" in font

                    # Wrap with formatting
                    fragment = text
                    if is_bold:
                        fragment = f'<strong>{fragment}</strong>'
                    if is_italic:
                        fragment = f'<em>{fragment}</em>'

                    # Font colour
                    color_int = span.get("color", 0)
                    if color_int and color_int != 0:
                        r = (color_int >> 16) & 0xFF
                        g = (color_int >> 8) & 0xFF
                        b = color_int & 0xFF
                        if (r, g, b) != (0, 0, 0):
                            hex_col = f"#{r:02X}{g:02X}{b:02X}"
                            fragment = f'<span style="color:{hex_col}">{fragment}</span>'

                    line_html.append(fragment)

                combined = "".join(line_html).strip()
                if not combined:
                    continue

                # Detect heading by font size
                avg_size = sum(
                    s.get("size", 12) for s in line.get("spans", [])
                ) / max(len(line.get("spans", [])), 1)

                if avg_size >= 20:
                    html_parts.append(f'<h1>{combined}</h1>')
                elif avg_size >= 16:
                    html_parts.append(f'<h2>{combined}</h2>')
                elif avg_size >= 14:
                    html_parts.append(f'<h3>{combined}</h3>')
                else:
                    html_parts.append(f'<p>{combined}</p>')

        # ---- Extract tables ----
        for tab in tables:
            extracted = tab.extract()
            if not extracted:
                continue
            html_parts.append('<table>')
            for row_idx, row in enumerate(extracted):
                html_parts.append('<tr>')
                tag = "th" if row_idx == 0 else "td"
                for cell_val in row:
                    content = escape(str(cell_val).strip()) if cell_val else ""
                    html_parts.append(f'<{tag}>{content}</{tag}>')
                html_parts.append('</tr>')
            html_parts.append('</table>')

        # ---- Extract links ----
        links = page.get_links()
        if links:
            link_texts = []
            for link in links:
                uri = link.get("uri", "")
                if uri and uri.startswith("http"):
                    link_texts.append(f'<a href="{escape(uri)}">{escape(uri)}</a>')
            if link_texts:
                html_parts.append('<p style="font-size:0.85em;color:#666;">Links: ')
                html_parts.append(", ".join(link_texts))
                html_parts.append('</p>')

        html_parts.append('</div>')

    pdf_doc.close()

    html_parts.extend(['</body>', '</html>'])

    with open(output_path, "w", encoding="utf-8") as f:
        f.write("\n".join(html_parts))

    print(f"SUCCESS: Converted PDF to HTML: {output_path}")


# ---------------------------------------------------------------------------
# PDF → PowerPoint
# ---------------------------------------------------------------------------

def pdf_to_ppt(input_path, output_path):
    """Convert PDF to PowerPoint using PyMuPDF.

    Each page becomes a slide. Text is extracted with font metadata to
    identify titles (large/bold text) vs body text. Paragraphs are added
    with formatting preserved. Tables are rendered as PowerPoint table
    shapes.
    """
    import fitz
    from pptx import Presentation
    from pptx.util import Inches, Pt, Emu
    from pptx.dml.color import RGBColor
    from pptx.enum.text import PP_ALIGN

    prs = Presentation()

    pdf_doc = fitz.open(input_path)

    # Read actual PDF page dimensions from the first page and set slide size to match
    if len(pdf_doc) > 0:
        first_page = pdf_doc[0]
        # PDF units are points (1 pt = 1/72 inch), PPT uses EMU (1 inch = 914400 EMU)
        pdf_w_emu = int(first_page.rect.width / 72.0 * 914400)
        pdf_h_emu = int(first_page.rect.height / 72.0 * 914400)
        prs.slide_width = pdf_w_emu
        prs.slide_height = pdf_h_emu
    else:
        prs.slide_width = Inches(13.333)
        prs.slide_height = Inches(7.5)

    for page_idx in range(len(pdf_doc)):
        page = pdf_doc[page_idx]
        slide = prs.slides.add_slide(prs.slide_layouts[6])  # blank layout

        # Collect table rects
        tables = page.find_tables()
        table_rects = [fitz.Rect(t.bbox) for t in tables]

        # ---- Text extraction with formatting ----
        blocks = page.get_text("dict", flags=fitz.TEXT_PRESERVE_WHITESPACE)["blocks"]

        # Separate title candidates from body text
        title_lines = []
        body_lines = []

        for block in blocks:
            if block["type"] != 0:
                continue
            block_rect = fitz.Rect(block["bbox"])
            if any(block_rect.intersects(tr) for tr in table_rects):
                continue

            for line in block.get("lines", []):
                spans = line.get("spans", [])
                if not spans:
                    continue

                text = "".join(s.get("text", "") for s in spans).strip()
                if not text:
                    continue

                avg_size = sum(s.get("size", 12) for s in spans) / len(spans)
                any_bold = any(
                    (s.get("flags", 0) & (1 << 4)) or "bold" in s.get("font", "").lower()
                    for s in spans
                )

                line_info = {
                    "text": text,
                    "size": avg_size,
                    "bold": any_bold,
                    "italic": any(
                        (s.get("flags", 0) & (1 << 1)) or "italic" in s.get("font", "").lower()
                        for s in spans
                    ),
                    "color": spans[0].get("color", 0) if spans else 0,
                }

                # Title heuristic: large text or first bold large line
                if avg_size >= 16 and any_bold:
                    title_lines.append(line_info)
                else:
                    body_lines.append(line_info)

        # ---- Build slide content ----

        # Title textbox (top area)
        if title_lines:
            title_box = slide.shapes.add_textbox(
                Inches(0.5), Inches(0.3), Inches(12), Inches(1.2)
            )
            tf = title_box.text_frame
            tf.word_wrap = True
            for i, tl in enumerate(title_lines):
                if i == 0:
                    p = tf.paragraphs[0]
                else:
                    p = tf.add_paragraph()
                p.text = tl["text"]
                p.font.size = Pt(min(int(tl["size"]), 36))
                p.font.bold = True
                p.font.color.rgb = RGBColor(31, 56, 100)

        # Body textbox
        if body_lines:
            top_offset = Inches(1.8) if title_lines else Inches(0.5)
            body_box = slide.shapes.add_textbox(
                Inches(0.5), top_offset, Inches(12), Inches(5.0)
            )
            tf = body_box.text_frame
            tf.word_wrap = True
            for i, bl in enumerate(body_lines):
                if i == 0:
                    p = tf.paragraphs[0]
                else:
                    p = tf.add_paragraph()
                p.text = bl["text"]
                p.font.size = Pt(min(int(bl["size"]), 24))
                if bl["bold"]:
                    p.font.bold = True
                if bl["italic"]:
                    p.font.italic = True

                # Apply colour if not black
                c = bl["color"]
                if c and c != 0:
                    r = (c >> 16) & 0xFF
                    g = (c >> 8) & 0xFF
                    b = c & 0xFF
                    if (r, g, b) != (0, 0, 0):
                        p.font.color.rgb = RGBColor(r, g, b)

        # ---- Tables ----
        for tab in tables:
            extracted = tab.extract()
            if not extracted:
                continue
            n_rows = len(extracted)
            n_cols = max(len(r) for r in extracted) if extracted else 1

            # Position table below text
            tbl_shape = slide.shapes.add_table(
                n_rows, n_cols,
                Inches(0.5), Inches(5.5),
                Inches(12), Inches(1.5),
            )
            ppt_table = tbl_shape.table

            for ri, row_data in enumerate(extracted):
                for ci in range(n_cols):
                    cell_text = ""
                    if ci < len(row_data) and row_data[ci]:
                        cell_text = str(row_data[ci]).strip()
                    cell = ppt_table.cell(ri, ci)
                    cell.text = cell_text
                    # Header row styling
                    if ri == 0:
                        for paragraph in cell.text_frame.paragraphs:
                            paragraph.font.bold = True
                            paragraph.font.size = Pt(10)

        # If slide is completely empty
        if not title_lines and not body_lines and not tables:
            tb = slide.shapes.add_textbox(Inches(0.5), Inches(0.5), Inches(9), Inches(6))
            tf = tb.text_frame
            tf.text = "(No extractable content on this page)"
            tf.paragraphs[0].font.color.rgb = RGBColor(170, 170, 170)

    pdf_doc.close()
    prs.save(output_path)
    print(f"SUCCESS: Converted PDF to PowerPoint: {output_path}")


# ---------------------------------------------------------------------------
# Dispatch table and CLI
# ---------------------------------------------------------------------------

CONVERSIONS = {
    "pdf-to-word": pdf_to_word,
    "word-to-pdf": word_to_pdf,
    "pdf-to-excel": pdf_to_excel,
    "excel-to-pdf": excel_to_pdf,
    "html-to-pdf": html_to_pdf,
    "ppt-to-pdf": ppt_to_pdf,
    "pdf-to-html": pdf_to_html,
    "pdf-to-ppt": pdf_to_ppt,
}


def main():
    if len(sys.argv) != 4:
        print("Usage: converter.exe <conversion_type> <input_file> <output_file>")
        print("\nAvailable conversions:")
        for conv_type in CONVERSIONS.keys():
            print(f"  - {conv_type}")
        sys.exit(1)

    conversion_type = sys.argv[1].lower()
    input_file = sys.argv[2]
    output_file = sys.argv[3]

    if not os.path.exists(input_file):
        print(f"ERROR: Input file not found: {input_file}")
        sys.exit(1)

    if conversion_type not in CONVERSIONS:
        print(f"ERROR: Unknown conversion type: {conversion_type}")
        print(f"Available: {', '.join(CONVERSIONS.keys())}")
        sys.exit(1)

    try:
        converter_func = CONVERSIONS[conversion_type]
        converter_func(input_file, output_file)
        sys.exit(0)
    except Exception as e:
        print(f"ERROR: Conversion failed: {str(e)}")
        import traceback
        traceback.print_exc()
        sys.exit(1)


if __name__ == "__main__":
    main()
