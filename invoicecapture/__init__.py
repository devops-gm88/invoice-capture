"""invoice-capture: invoice files in, checked structured records out, offline.

The pipeline is render -> OCR (Tesseract, PSM 4 and 6) -> deterministic field
extraction -> validation -> filed record or review queue.
"""

__version__ = "0.1.0"
