"""
CLI and core tests for Kindle Toolbox.
Run with:
    ~/miniconda3/envs/pdf-toolkit/bin/python -m unittest discover -s tests -v
"""

import json
import subprocess
import sys
import tempfile
import unittest
import zipfile
from pathlib import Path
from unittest.mock import patch

import pymupdf

BASE_DIR = Path(__file__).resolve().parent.parent
CLI = BASE_DIR / "cli.py"
sys.path.insert(0, str(BASE_DIR))


def run_cli(*args, cwd=None):
    return subprocess.run(
        [sys.executable, str(CLI), *args],
        capture_output=True,
        text=True,
        cwd=cwd,
        timeout=120,
    )


def make_book_pdf(path: Path) -> Path:
    doc = pymupdf.open()
    p1 = doc.new_page(width=595, height=842)
    p1.insert_text((72, 120), "Chapter 1: Introduction", fontsize=18)
    p1.insert_text((72, 160), "This is the first paragraph of the introduction chapter for testing EPUB generation.", fontsize=11)
    p2 = doc.new_page(width=595, height=842)
    p2.insert_text((72, 120), "Chapter 2: Conclusion", fontsize=18)
    p2.insert_text((72, 160), "This is the second chapter body with clean flowing text for E-Ink devices.", fontsize=11)
    doc.set_metadata({"title": "Test Book", "author": "Ada Lovelace"})
    doc.save(str(path))
    doc.close()
    return path


class KindleToolboxCLITests(unittest.TestCase):
    def test_help_for_all_subcommands(self):
        for sub in ([], ["web"], ["pdf"], ["pdf-info"]):
            res = run_cli(*sub, "--help")
            self.assertEqual(res.returncode, 0, res.stderr)
            self.assertIn("usage:", res.stdout)

    def test_no_command_exits_with_usage_code(self):
        self.assertEqual(run_cli().returncode, 2)

    def test_pdf_info_and_pdf_to_epub_in_cwd(self):
        with tempfile.TemporaryDirectory() as tmp:
            tmp_path = Path(tmp).resolve()
            pdf = make_book_pdf(tmp_path / "sample.pdf")

            # pdf-info --json
            r_info = run_cli("pdf-info", str(pdf), "--json", cwd=tmp)
            self.assertEqual(r_info.returncode, 0, r_info.stderr)
            info = json.loads(r_info.stdout)
            self.assertEqual(info["total_pages"], 2)
            self.assertGreaterEqual(info["chapters_count"], 1)

            # pdf conversion -> writes valid EPUB zip in cwd
            r_conv = run_cli("pdf", str(pdf), "--title", "Custom Book", "--author", "Ada", "--json", cwd=tmp)
            self.assertEqual(r_conv.returncode, 0, r_conv.stderr)
            payload = json.loads(r_conv.stdout)
            epub_path = Path(payload["filepath"])
            self.assertEqual(epub_path.parent, tmp_path)
            self.assertTrue(epub_path.is_file())
            with zipfile.ZipFile(epub_path, "r") as zf:
                self.assertIn("mimetype", zf.namelist())

            # second run does not overwrite existing EPUB
            r_conv2 = run_cli("pdf", str(pdf), "--title", "Custom Book", "--author", "Ada", cwd=tmp)
            self.assertEqual(r_conv2.returncode, 0, r_conv2.stderr)
            epub_path2 = Path(r_conv2.stdout.strip())
            self.assertNotEqual(epub_path, epub_path2)
            self.assertTrue(epub_path2.is_file())

    def test_web_subcommand_with_mocked_scraper(self):
        import cli

        fake_article = {
            "title": "Mocked Essay",
            "author": "Test Writer",
            "date": "2026-11-11",
            "sitename": "Example",
            "url": "https://example.com/essay",
            "language": "en",
            "html_body": "<p>First paragraph of the mocked essay.</p>",
            "images": [],
        }
        with tempfile.TemporaryDirectory() as tmp:
            out_file = Path(tmp) / "essay.epub"
            with patch("core.scraper.extract_clean_article", return_value=fake_article):
                rc = cli.main(["web", "https://example.com/essay", "-o", str(out_file), "-q"])
            self.assertEqual(rc, 0)
            self.assertTrue(out_file.is_file())

    def test_single_essay_visual_title_and_asterisk_footnotes(self):
        import xml.etree.ElementTree as ET
        from core.epub_generator import build_epub_from_pdf
        from core.pdf_to_epub import extract_structured_pdf

        with tempfile.TemporaryDirectory() as tmp:
            tmp_path = Path(tmp).resolve()
            pdf_path = tmp_path / "George Novack - Understanding History_ Essays (1980, Pathfinder Press (NY)) - libgen.li-part-2.pdf"

            doc = pymupdf.open()
            # Compact paperback geometry (356x567) with NO embedded metadata
            p1 = doc.new_page(width=356, height=567)
            p1.insert_text((170, 22), "6", fontsize=20)
            p1.insert_text((105, 125), "Hybrid formations", fontname="hebo", fontsize=17)
            p1.insert_text((90, 225), "FIRST SECTION IN LATIN AMERICA*", fontsize=11.5)
            p1.insert_text((45, 260), "This essay examines uneven and combined development across history.", fontsize=11.5)
            p1.insert_text((34, 465), "* These questions were addressed to the author on historical revolu-", fontsize=9.2)
            p1.insert_text((34, 478), "tionary theory and politics.", fontsize=9.2)
            p1.insert_text((170, 550), "203", fontsize=9.0)

            p2 = doc.new_page(width=356, height=567)
            p2.insert_text((34, 20), "204  UNDERSTANDING HISTORY", fontsize=9.0)
            p2.insert_text((34, 45), "Top body line that must never be dropped on compact pages.", fontsize=11.5)
            p2.insert_text((95, 115), "SECOND SECTION ON THEORY*", fontsize=11.5)
            p2.insert_text((45, 150), "Another discussion appears here with a double-star note** as well.", fontsize=11.5)
            p2.insert_text((34, 470), "*The second asterisk note has no space after the marker.", fontsize=9.2)
            p2.insert_text((34, 495), "** A double-asterisk symbol footnote on the same page.", fontsize=9.2)

            doc.set_metadata({"title": "", "author": ""})
            doc.save(str(pdf_path))
            doc.close()

            data = extract_structured_pdf(str(pdf_path))
            self.assertEqual(data["title"], "Hybrid formations")
            self.assertEqual(data["author"], "George Novack")
            self.assertEqual(data["chapters_count"], 1)
            self.assertEqual(data["chapters"][0]["title"], "Hybrid formations")
            self.assertNotIn("Final Chapter", data["chapters"][0]["title"])
            self.assertEqual(data["total_footnotes"], 3)

            body = data["chapters"][0]["html_body"]
            self.assertIn("Top body line that must never be dropped on compact pages.", body)
            self.assertIn("historical revolutionary theory and politics.", body)
            self.assertIn('href="#note-1" id="ref-1" class="footnote-ref" epub:type="noteref" role="doc-noteref"><sup>*</sup></a>', body)
            self.assertIn('href="#note-2" id="ref-2" class="footnote-ref" epub:type="noteref" role="doc-noteref"><sup>*</sup></a>', body)
            self.assertIn('href="#note-3" id="ref-3" class="footnote-ref" epub:type="noteref" role="doc-noteref"><sup>**</sup></a>', body)

            out_epub = tmp_path / "hybrid.epub"
            build_epub_from_pdf(str(pdf_path), output_path=out_epub)
            self.assertTrue(out_epub.is_file())
            with zipfile.ZipFile(out_epub, "r") as zf:
                for name in zf.namelist():
                    if name.endswith(".xhtml"):
                        ET.fromstring(zf.read(name))
                chap1 = zf.read("EPUB/chap_01.xhtml").decode("utf-8")
                self.assertIn('<h1 class="chapter-title">Hybrid formations</h1>', chap1)
                self.assertNotIn("Final Chapter", chap1)

    def test_cover_cascade_primary_image_and_generative_styles(self):
        import io
        from PIL import Image, ImageDraw
        from fastapi.testclient import TestClient
        from app import app
        from core.cover_generator import COVER_H, COVER_W, GENERATIVE_STYLES, generate_cover_image
        from core.pdf_to_epub import extract_structured_pdf

        # 1. All generative styles produce valid deterministic 1200x1800 JPEGs
        for style in GENERATIVE_STYLES:
            b1 = generate_cover_image("Hybrid formations", "George Novack", "Pathfinder", style=style)
            b2 = generate_cover_image("Hybrid formations", "George Novack", "Pathfinder", style=style)
            self.assertEqual(b1, b2, f"Style {style} should be deterministic")
            im = Image.open(io.BytesIO(b1))
            self.assertEqual(im.size, (COVER_W, COVER_H))

        # 2. Create a sample primary artwork image
        art = Image.new("RGB", (900, 600), "#2E4057")
        d = ImageDraw.Draw(art)
        d.ellipse((250, 100, 650, 500), fill="#D9822B")
        art_buf = io.BytesIO()
        art.save(art_buf, format="JPEG")
        art_bytes = art_buf.getvalue()

        # Editorial framed cover (web article primary image)
        framed = generate_cover_image("Sample Article", "Author Name", "Example", cover_image_bytes=art_bytes, is_full_cover=False)
        self.assertEqual(Image.open(io.BytesIO(framed)).size, (COVER_W, COVER_H))

        # Full-bleed cover
        full = generate_cover_image("Sample Book", "Author Name", cover_image_bytes=art_bytes, is_full_cover=True)
        self.assertEqual(Image.open(io.BytesIO(full)).size, (COVER_W, COVER_H))

        # 3. PDF with real graphic cover on page 1 -> detected as has_cover_image=True
        with tempfile.TemporaryDirectory() as tmp:
            pdf_path = Path(tmp) / "graphic_cover_book.pdf"
            doc = pymupdf.open()
            p1 = doc.new_page(width=400, height=600)
            p1.insert_image(p1.rect, stream=art_bytes)
            p2 = doc.new_page(width=400, height=600)
            p2.insert_text((40, 100), "Chapter 1: Opening", fontsize=16)
            p2.insert_text((40, 140), "Body paragraph content after the graphic cover page.", fontsize=11)
            doc.set_metadata({"title": "Illustrated Book", "author": "Ada Lovelace"})
            doc.save(str(pdf_path))
            doc.close()

            data = extract_structured_pdf(str(pdf_path))
            self.assertTrue(data["has_cover_image"])
            self.assertTrue(data["cover_is_full"])
            self.assertIsNotNone(data["cover_image_bytes"])

        # 4. Live cover preview & upload endpoints
        client = TestClient(app)
        up = client.post("/api/cover/upload", files={"file": ("cover.jpg", art_bytes, "image/jpeg")})
        self.assertEqual(up.status_code, 200, up.text)
        cover_id = up.json()["cover_id"]

        prev = client.post(
            "/api/cover/preview",
            json={"title": "Preview Test", "author": "Tester", "cover_style": "bauhaus"},
        )
        self.assertEqual(prev.status_code, 200)
        self.assertEqual(prev.headers["content-type"], "image/jpeg")
        self.assertEqual(Image.open(io.BytesIO(prev.content)).size, (COVER_W, COVER_H))

        prev_custom = client.post(
            "/api/cover/preview",
            json={"title": "Preview Test", "author": "Tester", "cover_id": cover_id, "cover_is_full": False},
        )
        self.assertEqual(prev_custom.status_code, 200)
        self.assertEqual(Image.open(io.BytesIO(prev_custom.content)).size, (COVER_W, COVER_H))

    def test_pua_ligatures_embedded_toc_and_content_images(self):
        import io
        import xml.etree.ElementTree as ET
        from PIL import Image, ImageDraw
        from core.epub_generator import build_epub_from_pdf
        from core.pdf_to_epub import clean_pdf_text_artifacts, detect_pua_ligature_map, extract_structured_pdf

        # 1. Standard Unicode ligatures & PUA ligature replacement helper
        sample_map = {"\ue053": "Th", "\ue04e": "Th"}
        cleaned = clean_pdf_text_artifacts("\ue053e diﬀerence in \ue04eeory and Reuniﬁcation", sample_map)
        self.assertEqual(cleaned, "The difference in Theory and Reunification")

        # 2. Build a multi-part PDF with embedded TOC, printed TOC without dot leaders,
        # a graphic cover, a real content illustration + caption, and an OCR-style full-page background
        art = Image.new("RGB", (600, 420), "#2F4858")
        ImageDraw.Draw(art).rectangle([(80, 60), (520, 360)], fill="#E5D8D0")
        art_buf = io.BytesIO()
        art.save(art_buf, format="JPEG")
        art_bytes = art_buf.getvalue()

        with tempfile.TemporaryDirectory() as tmp:
            tmp_path = Path(tmp).resolve()
            pdf_path = tmp_path / "structured_book.pdf"
            doc = pymupdf.open()

            # Page 1: Graphic cover
            p1 = doc.new_page(width=360, height=504)
            p1.insert_image(p1.rect, stream=art_bytes)

            # Page 2: Credits page
            p2 = doc.new_page(width=360, height=504)
            p2.insert_text((36, 90), "Structured History\nAlan Author\nSecond edition\nISBN: 978-0-000000-00-0", fontsize=10)

            # Page 3: Printed Table of Contents (no dot leaders)
            p3 = doc.new_page(width=360, height=504)
            p3.insert_text(
                (36, 70),
                "Table of Contents\nPreface\nPart One: Origins\nFirst Chapter\nSecond Chapter",
                fontsize=10,
            )

            # Page 4: Preface
            p4 = doc.new_page(width=360, height=504)
            p4.insert_text((36, 65), "Preface", fontsize=18)
            p4.insert_text((36, 110), "This preface introduces the full historical analysis.", fontsize=10)

            # Page 5: Part One + First Chapter + real illustration with numbered caption
            p5 = doc.new_page(width=360, height=504)
            p5.insert_text((36, 55), "Part One: Origins", fontsize=16)
            p5.insert_text((36, 85), "First Chapter", fontsize=16)
            p5.insert_text((36, 120), "Narrative text before the historical photograph.", fontsize=10)
            p5.insert_image(pymupdf.Rect(60, 150, 300, 310), stream=art_bytes)
            p5.insert_text((60, 330), "1. Historical archive photograph.", fontsize=9)

            # Page 6: Second Chapter with an OCR-like background image covered by text (must be ignored!)
            p6 = doc.new_page(width=360, height=504)
            p6.insert_image(p6.rect, stream=art_bytes, keep_proportion=False)
            p6.insert_text((36, 65), "Second Chapter", fontsize=16)
            p6.insert_text((36, 110), "Long body paragraph overlapping a scanned background image must not embed the scan.", fontsize=10)

            doc.set_metadata({"title": "Structured History", "author": "Alan Author"})
            doc.set_toc([
                [1, "Preface", 4],
                [1, "Part One: Origins", 5],
                [2, "First Chapter", 5],
                [2, "Second Chapter", 6],
            ])
            doc.save(str(pdf_path))
            doc.close()

            data = extract_structured_pdf(str(pdf_path))
            self.assertEqual(data["title"], "Structured History")
            self.assertEqual(data["author"], "Alan Author")
            self.assertTrue(data["has_cover_image"])
            self.assertEqual(data["chapters_count"], 3)
            self.assertEqual([c["title"] for c in data["chapters"]], ["Preface", "First Chapter", "Second Chapter"])
            self.assertEqual(data["chapters"][1]["part"], "Part One: Origins")
            self.assertEqual(data["images_count"], 1)
            self.assertIn("<figure>", data["chapters"][1]["html_body"])
            self.assertIn("<figcaption>1. Historical archive photograph.</figcaption>", data["chapters"][1]["html_body"])
            self.assertNotIn("Table of Contents", data["chapters"][0]["html_body"])
            self.assertIn("ISBN: 978-0-000000-00-0", data["edition_info"])

            out_epub = tmp_path / "structured.epub"
            build_epub_from_pdf(str(pdf_path), output_path=out_epub)
            with zipfile.ZipFile(out_epub, "r") as zf:
                names = zf.namelist()
                self.assertTrue(any("images/pdf_img_001.jpg" in n for n in names))
                for n in names:
                    if n.endswith((".xhtml", ".ncx")):
                        ET.fromstring(zf.read(n))
                nav_xml = zf.read("EPUB/nav.xhtml").decode("utf-8")
                self.assertIn("Part One: Origins", nav_xml)
                self.assertIn("First Chapter", nav_xml)

    def test_drop_caps_wrapped_headings_and_running_header_author(self):
        from core.pdf_to_epub import extract_structured_pdf

        with tempfile.TemporaryDirectory() as tmp:
            pdf_path = Path(tmp) / "1-bolivia-essay.pdf"
            doc = pymupdf.open()

            # Page 1: Opening centered ALL-CAPS title, running header with author, Chapter I with drop cap 'E'
            p1 = doc.new_page(width=595, height=842)
            p1.insert_text((36, 30), "Guillermo Lora", fontsize=12)
            p1.insert_text((340, 30), "Bolivia: historia", fontsize=12)
            p1.insert_text((170, 75), "BOLIVIA: EVOLUCIÓN POLÍTICA", fontsize=18, fontname="hebo")
            p1.insert_text((230, 98), "DE 1943 A 1946", fontsize=18, fontname="hebo")
            p1.insert_text((36, 140), "I. Vistazo inicial", fontsize=18, fontname="hebo")
            p1.insert_text((36, 205), "E", fontsize=50)
            p1.insert_text((70, 178), "ste período histórico comienza con grandes cambios.", fontsize=18)
            p1.insert_text((70, 200), "Aquí continúa el primer párrafo sin romperse.", fontsize=18)
            p1.insert_text((36, 222), "Tercera línea alineada al margen izquierdo.", fontsize=18)

            # Page 2: Chapter II with drop cap 'A ' (trailing space) and running header
            p2 = doc.new_page(width=595, height=842)
            p2.insert_text((36, 30), "Guillermo Lora", fontsize=12)
            p2.insert_text((340, 30), "Bolivia: historia", fontsize=12)
            p2.insert_text((36, 95), "II. Acerca de la Federación Sindical de", fontsize=18, fontname="hebo")
            p2.insert_text((36, 117), "Trabajadores Mineros de Bolivia", fontsize=18, fontname="hebo")
            p2.insert_text((36, 175), "A ", fontsize=50)
            p2.insert_text((76, 148), "un año de la masacre el movimiento sindical creció.", fontsize=18)
            p2.insert_text((76, 170), "Segunda línea junto a la letra capital.", fontsize=18)

            # Page 3: Extra running header occurrence so author repeats >= 3 times
            p3 = doc.new_page(width=595, height=842)
            p3.insert_text((36, 30), "Guillermo Lora", fontsize=12)
            p3.insert_text((340, 30), "Bolivia: historia", fontsize=12)
            p3.insert_text((36, 100), "Párrafo final de cierre del ensayo político.", fontsize=18)

            doc.save(str(pdf_path))
            doc.close()

            data = extract_structured_pdf(str(pdf_path))
            self.assertEqual(data["title"], "BOLIVIA: EVOLUCIÓN POLÍTICA DE 1943 A 1946")
            self.assertEqual(data["author"], "Guillermo Lora")
            self.assertEqual(data["chapters_count"], 2)
            self.assertEqual(data["chapters"][0]["title"], "I. Vistazo inicial")
            self.assertEqual(
                data["chapters"][1]["title"],
                "II. Acerca de la Federación Sindical de Trabajadores Mineros de Bolivia",
            )
            # Drop cap 'E' merged cleanly without space and without splitting paragraph after period
            self.assertIn(
                "Este período histórico comienza con grandes cambios. Aquí continúa el primer párrafo sin romperse.",
                data["chapters"][0]["html_body"],
            )
            # Drop cap 'A ' preserves its explicit space
            self.assertIn("A un año de la masacre", data["chapters"][1]["html_body"])
            self.assertNotIn("Trabajadores Mineros de Bolivia A", data["chapters"][1]["html_body"])

    def test_typographic_title_page_printed_toc_adaptive_headers_and_dotted_footnotes(self):
        from core.pdf_to_epub import extract_structured_pdf

        with tempfile.TemporaryDirectory() as tmp:
            pdf_path = Path(tmp) / "raw_export.pdf"
            doc = pymupdf.open()

            # Page 1: Typographic title page (portadilla) with junk DTP metadata (.qxd / Administrador)
            p1 = doc.new_page(width=595, height=842)
            p1.insert_text((170, 170), "BOLCHEVISMO", fontsize=36, fontname="hebo")
            p1.insert_text((130, 210), "EL CAMINO A LA REVOLUCIÓN", fontsize=22, fontname="hebo")
            p1.insert_text((160, 250), "Historia del Partido Bolchevique", fontsize=16, fontname="heit")
            p1.insert_text((240, 380), "Alan Woods", fontsize=22)
            p1.insert_text((195, 600), "Fundación Federico Engels", fontsize=16)

            # Page 2: Copyright / credits page
            p2 = doc.new_page(width=595, height=842)
            p2.insert_text((88, 170), "Primera edición: mayo 2003\n© 2003, Fundación Federico Engels\nISBN: 84-932118-3-4", fontsize=11)

            # Page 3: Pre-TOC front matter ('Agradecimientos')
            p3 = doc.new_page(width=595, height=842)
            p3.insert_text((220, 160), "Agradecimientos", fontsize=19, fontname="hebo")
            p3.insert_text(
                (88, 220),
                "El material para el presente libro ha tomado forma durante un largo período de tiempo y colaboración editorial constante.",
                fontsize=13,
            )
            p3.insert_text(
                (88, 250),
                "Agradezco a todos los compañeros que revisaron los borradores, verificaron fuentes históricas y prepararon esta edición.",
                fontsize=13,
            )

            # Page 4: Printed TOC with spaced dot leaders and page numbers on following lines
            p4 = doc.new_page(width=595, height=842)
            p4.insert_text((260, 140), "Índice", fontsize=19, fontname="hebo")
            toc_lines = [
                ("Prefacio del autor . . . . . . . . . . . .", 180),
                ("5", 196),
                ("PRIMERA PARTE: EL NACIMIENTO DEL MARXISMO RUSO", 224),
                ("La muerte de un autócrata . . . . . . . . .", 248),
                ("6", 264),
                ("Id al pueblo . . . . . . . . . . . . . . .", 288),
                ("7", 304),
                ("Bibliografía . . . . . . . . . . . . . . . .", 332),
                ("8", 348),
            ]
            for txt, y in toc_lines:
                p4.insert_text((88, y), txt, fontsize=11)

            def add_running_header(pg, left, right):
                pg.insert_text((88, 84), left, fontsize=9.5)
                pg.insert_text((440, 84), right, fontsize=9.5)

            # Page 5: Prefacio del autor
            p5 = doc.new_page(width=595, height=842)
            add_running_header(p5, "PREFACIO DEL AUTOR", "5")
            p5.insert_text((200, 175), "PREFACIO DEL AUTOR", fontsize=15, fontname="hebo")
            p5.insert_text((88, 220), "Este prefacio explica por qué estudiar la historia del movimiento obrero ruso.", fontsize=13)
            p5.insert_text((88, 250), "Segundo párrafo de introducción con referencia histórica clara.", fontsize=13)
            p5.insert_text((88, 280), "Tercer párrafo del prefacio para dar cuerpo narrativo a la página.", fontsize=13)

            # Page 6: Part One + Chapter 1 + dotted footnote 1
            p6 = doc.new_page(width=595, height=842)
            add_running_header(p6, "6", "BOLCHEVISMO: EL CAMINO A LA REVOLUCIÓN")
            p6.insert_text((88, 175), "PRIMERA PARTE", fontsize=15, fontname="hebo")
            p6.insert_text((88, 205), "El nacimiento del marxismo ruso", fontsize=24, fontname="hebo")
            p6.insert_text((88, 260), "LA MUERTE DE UN AUTÓCRATA", fontsize=13, fontname="hebo")
            p6.insert_text((88, 300), "El zarismo enfrentó una crisis profunda en el siglo diecinueve1.", fontsize=13)
            p6.insert_text((88, 330), "El sistema autocrático se apoyaba en la policía y la burocracia.", fontsize=13)
            p6.insert_text((88, 730), "1. Kropotkin, Memorias de un revolucionario, pág. 20.", fontsize=9.3)

            # Page 7: Chapter 2 ('¡ID AL PUEBLO!' with punctuation difference)
            p7 = doc.new_page(width=595, height=842)
            add_running_header(p7, "EL NACIMIENTO DEL MARXISMO RUSO", "7")
            p7.insert_text((88, 140), "¡ID AL PUEBLO!", fontsize=13, fontname="hebo")
            p7.insert_text((88, 180), "Este movimiento de jóvenes revolucionarios recorrió el campo ruso.", fontsize=13)
            p7.insert_text((88, 210), "Pronto comprendieron la necesidad de organizar a la clase obrera.", fontsize=13)
            p7.insert_text((88, 240), "Aquí concluye el análisis de los narodniki en la década de 1870.", fontsize=13)

            # Page 8: Bibliografía (back-matter level 1, outside Part One)
            p8 = doc.new_page(width=595, height=842)
            add_running_header(p8, "8", "BOLCHEVISMO: EL CAMINO A LA REVOLUCIÓN")
            p8.insert_text((240, 160), "Bibliografía", fontsize=19, fontname="hebo")
            p8.insert_text((88, 210), "Lenin, V. I., Obras Completas. Editorial Progreso, Moscú.", fontsize=13)
            p8.insert_text((88, 240), "Trotsky, L., Historia de la Revolución Rusa. Madrid.", fontsize=13)
            p8.insert_text((88, 270), "Carr, E. H., La revolución bolchevique. Alianza Editorial.", fontsize=13)

            doc.set_metadata({"title": "01-PREVIO_Bol.qxd", "author": "Administrador"})
            doc.save(str(pdf_path))
            doc.close()

            data = extract_structured_pdf(str(pdf_path))
            self.assertEqual(data["title"], "BOLCHEVISMO: EL CAMINO A LA REVOLUCIÓN")
            self.assertEqual(data["author"], "Alan Woods")
            self.assertIn("ISBN: 84-932118-3-4", data["edition_info"])
            self.assertEqual(
                [c["title"] for c in data["chapters"]],
                [
                    "Agradecimientos",
                    "Prefacio del autor",
                    "La muerte de un autócrata",
                    "Id al pueblo",
                    "Bibliografía",
                ],
            )
            self.assertEqual(data["chapters"][2]["part"], "PRIMERA PARTE: EL NACIMIENTO DEL MARXISMO RUSO")
            self.assertEqual(data["chapters"][3]["part"], "PRIMERA PARTE: EL NACIMIENTO DEL MARXISMO RUSO")
            self.assertEqual(data["chapters"][4]["part"], "")
            # Dotted numeric footnote extracted and linked
            self.assertEqual(data["chapters"][2]["footnotes_count"], 1)
            self.assertIn('epub:type="noteref"', data["chapters"][2]["html_body"])
            self.assertIn("Kropotkin, Memorias de un revolucionario", data["chapters"][2]["html_body"])
            # Running headers stripped cleanly from body text
            all_bodies = "\n".join(c["html_body"] for c in data["chapters"])
            self.assertNotIn("BOLCHEVISMO: EL CAMINO A LA REVOLUCIÓN", all_bodies)
            self.assertNotIn(". . . .", all_bodies)


if __name__ == "__main__":
    unittest.main()
