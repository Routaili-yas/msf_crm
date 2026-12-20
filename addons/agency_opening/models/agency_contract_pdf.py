"""Contrats cadre « personne physique » et « personne morale » : les PDF officiels
MSF (14 pages, FR/AR) sont repris tels quels et les informations du lead sont
écrites sur les pointillés.

Les positions sont en points PDF, mesurées sur le fichier
``data/contracts/contrat_personne_*.pdf`` (A4, MediaBox 0 7.83 595.5 850.08) avec
``pdftotext -bbox``. Si MSF fournit une nouvelle version du contrat, il faut
re-mesurer ces positions.
"""

import io

from odoo.tools.misc import file_open
from odoo.tools.pdf import PdfFileReader, PdfFileWriter

CONTRACT_PHYSICAL_PATH = "agency_opening/data/contracts/contrat_personne_physique.pdf"
CONTRACT_MORAL_PATH = "agency_opening/data/contracts/contrat_personne_morale.pdf"

# (clé, page (0 = page 1), x_min, x_max, y_max (depuis le haut), alignement ou "mask")
PHYSICAL_FIELDS = [
    # Colonne française, page 1
    ("name", 0, 60.0, 173.0, 162.8, "left"),
    ("cin", 0, 31.0, 86.0, 173.4, "left"),
    ("rc_court", 0, 31.0, 76.5, 184.1, "left"),
    ("rc_number", 0, 152.5, 193.0, 184.1, "left"),
    ("address", 0, 31.0, 281.5, 205.4, "left"),
    ("address", 0, 31.0, 67.5, 216.1, "mask"),  # fin des pointillés de l'adresse
    # Colonne arabe, page 1 (lecture de droite à gauche)
    ("name", 0, 330.0, 451.0, 165.5, "right"),
    ("cin", 0, 437.0, 505.0, 178.0, "right"),
    ("rc_court", 0, 500.0, 563.0, 190.0, "right"),
    ("rc_number", 0, 378.0, 446.0, 190.0, "right"),
    ("address", 0, 368.0, 563.0, 213.5, "right"),
    # Page 14 : signataire de l'Agent de Paiement Principal
    ("name", 13, 150.0, 260.0, 593.0, "center"),
]

# Personne morale : « Société … au capital de … dirhams, siège … RC de … n° …
# représentée par M. / Mme … CIN N° … »
MORAL_FIELDS = [
    # Colonne française, page 1
    ("company", 0, 62.0, 124.0, 162.8, "left"),
    ("capital", 0, 186.0, 237.0, 162.8, "left"),
    ("address1", 0, 147.5, 287.5, 173.4, "left"),
    ("address2", 0, 33.0, 179.5, 184.1, "left"),
    ("rc_court", 0, 87.0, 146.0, 194.8, "left"),
    ("rc_number", 0, 212.5, 287.5, 194.8, "left"),
    ("name", 0, 141.0, 250.5, 205.4, "left"),
    ("cin", 0, 31.0, 128.5, 216.1, "left"),
    # Colonne arabe, page 1 (lecture de droite à gauche)
    ("company", 0, 479.0, 541.0, 165.6, "right"),
    ("capital", 0, 377.0, 440.0, 165.6, "right"),
    ("address", 0, 310.0, 525.0, 177.6, "right"),
    ("rc_court", 0, 423.0, 478.0, 189.6, "right"),
    ("rc_number", 0, 337.0, 384.0, 189.6, "right"),
    ("name", 0, 479.5, 564.5, 201.6, "right"),
    ("cin", 0, 307.5, 375.0, 201.6, "right"),
    # Page 14 : signataire de l'Agent de Paiement Principal
    ("name", 13, 150.0, 260.0, 593.0, "center"),
]


def _fit_font_size(text, width, font, size=8.0, minimum=5.0):
    from reportlab.pdfbase.pdfmetrics import stringWidth  # noqa: PLC0415

    while size > minimum and stringWidth(text, font, size) > width:
        size -= 0.25
    return size


def render_physical_contract(values):
    return _render_contract(CONTRACT_PHYSICAL_PATH, PHYSICAL_FIELDS, values)


def render_moral_contract(values):
    return _render_contract(CONTRACT_MORAL_PATH, MORAL_FIELDS, values)


def _render_contract(path, layout, values):
    """Retourne le PDF du contrat ``path`` rempli avec ``values`` (dict clé -> texte)."""
    from reportlab.pdfgen import canvas  # noqa: PLC0415

    with file_open(path, mode="rb") as f:
        source = io.BytesIO(f.read())
    reader = PdfFileReader(source, strict=False, overwriteWarnings=False)
    page_count = reader.getNumPages()

    font = "Helvetica-Bold"
    packet = io.BytesIO()
    can = canvas.Canvas(packet)
    pages_with_overlay = set()
    for page_index in range(page_count):
        page = reader.getPage(page_index)
        box = page.mediaBox
        # Les positions sont mesurées depuis le haut de la page (MediaBox décalée de 7,83 pt).
        page_top = float(box.getUpperRight_y())
        can.setPageSize((float(box.getUpperRight_x()), page_top))
        for key, p, x_min, x_max, y_max, align in layout:
            text = (values.get(key) or "").strip()
            if p != page_index or not text:
                continue
            pages_with_overlay.add(page_index)
            width = x_max - x_min
            size = _fit_font_size(text, width, font)
            y_base = page_top - y_max
            # Masque les pointillés puis écrit la valeur.
            can.setFillColorRGB(1, 1, 1)
            can.rect(x_min - 1, y_base, width + 2, 10.5, stroke=0, fill=1)
            can.setFillColorRGB(0.05, 0.15, 0.45)
            can.setFont(font, size)
            if align == "mask":
                continue
            if align == "right":
                can.drawRightString(x_max, y_base + 2.6, text)
            elif align == "center":
                can.drawCentredString((x_min + x_max) / 2, y_base + 2.6, text)
            else:
                can.drawString(x_min, y_base + 2.6, text)
        can.showPage()
    can.save()

    overlay = PdfFileReader(packet, overwriteWarnings=False)
    writer = PdfFileWriter()
    for page_index in range(page_count):
        writer.addPage(reader.getPage(page_index))
        if page_index in pages_with_overlay:
            writer.getPage(-1).mergePage(overlay.getPage(page_index))
    output = io.BytesIO()
    writer.write(output)
    return output.getvalue()
