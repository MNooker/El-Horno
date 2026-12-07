"""Regenera las tarjetas tamaño carta. Requiere ReportLab solo para el PDF."""

from pathlib import Path

from reportlab.graphics import renderPDF
from reportlab.graphics.barcode.qr import QrCodeWidget
from reportlab.graphics.shapes import Drawing
from reportlab.lib.colors import HexColor, white
from reportlab.lib.pagesizes import letter
from reportlab.lib.units import inch
from reportlab.pdfbase import pdfmetrics
from reportlab.pdfbase.ttfonts import TTFont
from reportlab.pdfgen.canvas import Canvas

ROOT = Path(__file__).resolve().parents[1]
OUTPUT = ROOT / "assets/impresos/El-Horno-Tarjetas-QR.pdf"
STORE = "https://mnooker.github.io/El-Horno/"
PAPER = HexColor("#F8F4E9")
INK = HexColor("#302019")
ACCENT = HexColor("#913E29")
MUTED = HexColor("#645448")
GUIDE = HexColor("#857263")
CARD_WIDTH, CARD_HEIGHT = 3.5 * inch, 2 * inch
GAP = 8


def draw_card(canvas: Canvas, x: float, y: float, qr: Drawing) -> None:
    canvas.setFillColor(PAPER)
    canvas.rect(x, y, CARD_WIDTH, CARD_HEIGHT, stroke=0, fill=1)
    canvas.setStrokeColor(GUIDE)
    canvas.setDash(1.7, 2.1)
    canvas.setLineWidth(0.35)
    canvas.rect(x, y, CARD_WIDTH, CARD_HEIGHT, stroke=1, fill=0)
    canvas.setDash()
    canvas.setFillColor(ACCENT)
    canvas.rect(x + 14, y + 23, 1.6, 96, stroke=0, fill=1)

    left = x + 24
    canvas.setFillColor(INK)
    canvas.setFont("Cormorant", 29)
    canvas.drawString(left, y + 94, "El Horno")
    canvas.setFont("JakartaBold", 7.2)
    canvas.setFillColor(ACCENT)
    canvas.drawString(left, y + 79, "PANADERÍA ARTESANAL")

    canvas.setFont("Jakarta", 8.5)
    canvas.setFillColor(INK)
    canvas.drawString(left, y + 54, "Conoce nuestro menú.")
    canvas.drawString(left, y + 41, "Haz tu pedido por WhatsApp.")
    canvas.setFont("Jakarta", 6.5)
    canvas.setFillColor(MUTED)
    canvas.drawString(left, y + 24, "Nuevo Casas Grandes, Chihuahua")

    qr_x = x + CARD_WIDTH - 93
    qr_y = y + 37
    canvas.setFillColor(white)
    canvas.roundRect(qr_x - 3, qr_y - 3, 81, 81, 4, fill=1, stroke=0)
    renderPDF.draw(qr, canvas, qr_x, qr_y)
    canvas.setFillColor(INK)
    canvas.setFont("JakartaBold", 6.7)
    canvas.drawCentredString(qr_x + 37.5, y + 24, "ESCANEA EL QR")
    canvas.linkURL(STORE, (qr_x - 3, y + 18, qr_x + 78, qr_y + 78), relative=0, thickness=0)


def build(output: Path = OUTPUT) -> None:
    output.parent.mkdir(parents=True, exist_ok=True)
    fonts = ROOT / "assets/fonts"
    pdfmetrics.registerFont(TTFont("Cormorant", str(fonts / "cormorant-2.ttf")))
    pdfmetrics.registerFont(TTFont("Jakarta", str(fonts / "jakarta-0.ttf")))
    pdfmetrics.registerFont(TTFont("JakartaBold", str(fonts / "jakarta-2.ttf")))
    widget = QrCodeWidget(STORE, barWidth=75, barHeight=75, barBorder=4, barLevel="M")
    qr = Drawing(75, 75)
    qr.add(widget)

    canvas = Canvas(str(output), pagesize=letter, pageCompression=1, invariant=1)
    canvas.setTitle("El Horno | Tarjetas con QR")
    canvas.setAuthor("El Horno")
    width, height = letter
    left = (width - (2 * CARD_WIDTH + GAP)) / 2
    bottom = (height - (5 * CARD_HEIGHT + 4 * GAP)) / 2
    for row in range(5):
        for column in range(2):
            draw_card(canvas, left + column * (CARD_WIDTH + GAP), bottom + row * (CARD_HEIGHT + GAP), qr)
    canvas.showPage()
    canvas.save()


if __name__ == "__main__":
    build()
    print(OUTPUT)
