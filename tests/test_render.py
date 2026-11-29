"""PDF rendering, photo passthrough, and the low-resolution upscale path."""
from __future__ import annotations

import shutil
import subprocess
import unittest
from pathlib import Path

from invoicecapture import render
from tests.support import FIXTURES, fresh_dir, rendered_300

MAGICK = render.which(render.MAGICK_NAMES)


class PdfRenderTests(unittest.TestCase):
    def test_a_pdf_becomes_a_300_dpi_page_wide_enough_for_ocr(self) -> None:
        rendered = rendered_300()
        self.assertEqual(rendered.dpi, 300)
        self.assertTrue(rendered.renderer.startswith("pdf-"), rendered.renderer)
        self.assertGreaterEqual(rendered.width, 2400)
        self.assertFalse(rendered.upscaled)
        self.assertTrue(rendered.path.exists())

    def test_a_300_dpi_png_is_passed_through_unchanged(self) -> None:
        pdf_render = rendered_300()
        passed = render.render(pdf_render.path, fresh_dir())
        self.assertEqual(passed.renderer, "photo-passthrough")
        self.assertFalse(passed.upscaled)
        self.assertEqual(passed.width, pdf_render.width)

    def test_a_missing_file_is_a_named_error(self) -> None:
        with self.assertRaises(render.RenderError):
            render.render(FIXTURES / "does-not-exist.pdf", fresh_dir())

    def test_an_unsupported_type_is_refused_before_ocr(self) -> None:
        bad = fresh_dir() / "notes.txt"
        bad.write_text("not an invoice")
        with self.assertRaises(render.RenderError):
            render.render(bad, fresh_dir())


@unittest.skipUnless(MAGICK, "ImageMagick is needed to make the 72-dpi control")
class LowResolutionTests(unittest.TestCase):
    def test_a_72_dpi_render_is_upscaled_and_flagged(self) -> None:
        work = fresh_dir("invoice-lowres-")
        png = work / "page-72.png"
        subprocess.run([
            MAGICK, "-density", "72", f"{FIXTURES / '01-halton-property.pdf'}[0]",
            "-background", "white", "-alpha", "remove", "-alpha", "off", str(png),
        ], check=True)
        rendered = render.render(png, work)
        self.assertTrue(rendered.upscaled)
        self.assertGreaterEqual(rendered.width, 2400)
        self.assertTrue(any("low-resolution" in warning for warning in rendered.warnings))
        self.assertEqual(rendered.source_width, 612)


class PngHeaderTests(unittest.TestCase):
    def test_the_png_reader_returns_geometry_and_declared_dpi(self) -> None:
        rendered = rendered_300()
        width, height, dpi = render._png_info(rendered.path)
        self.assertEqual(width, rendered.width)
        self.assertGreater(height, 3000)
        self.assertEqual(dpi, 300)


if __name__ == "__main__":
    unittest.main()
