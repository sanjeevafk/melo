from __future__ import annotations

import html
import re
import xml.etree.ElementTree as ET
import zipfile
from dataclasses import dataclass
from html.parser import HTMLParser
from pathlib import Path


@dataclass(frozen=True)
class ParsedChapter:
    title: str
    text: str


@dataclass(frozen=True)
class ParsedDocument:
    title: str
    author: str | None
    chapters: list[ParsedChapter]


class _HTMLTextExtractor(HTMLParser):
    def __init__(self) -> None:
        super().__init__()
        self.paragraphs: list[str] = []
        self._current_text: list[str] = []
        self.title: str | None = None
        self._in_title = False

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        if tag.lower() == "title":
            self._in_title = True
        elif (
            tag.lower() in {"h1", "h2", "p", "div", "blockquote", "li", "h3", "h4", "h5", "h6"}
            and self._current_text
        ):
            text = " ".join("".join(self._current_text).split())
            if text:
                self.paragraphs.append(text)
            self._current_text = []

    def handle_endtag(self, tag: str) -> None:
        if tag.lower() == "title":
            self._in_title = False
        elif (
            tag.lower() in {"h1", "h2", "p", "div", "blockquote", "li", "h3", "h4", "h5", "h6"}
            and self._current_text
        ):
            text = " ".join("".join(self._current_text).split())
            if text:
                if tag.lower() in {"h1", "h2"} and not self.title:
                    self.title = text
                self.paragraphs.append(text)
            self._current_text = []

    def handle_data(self, data: str) -> None:
        clean = data.strip()
        if not clean:
            return
        if self._in_title and not self.title:
            self.title = clean
        self._current_text.append(data)

    def close(self) -> None:
        super().close()
        if self._current_text:
            text = " ".join("".join(self._current_text).split())
            if text:
                self.paragraphs.append(text)
            self._current_text = []


def _clean_html_text(raw_html: str) -> tuple[str, str | None]:
    parser = _HTMLTextExtractor()
    parser.feed(html.unescape(raw_html))
    parser.close()
    return "\n\n".join(parser.paragraphs), parser.title


def parse_epub(path: Path, fallback_title: str | None = None) -> ParsedDocument:
    with zipfile.ZipFile(path, "r") as z:
        try:
            container_xml = z.read("META-INF/container.xml")
            c_root = ET.fromstring(container_xml)
            rootfile = c_root.find(".//{urn:oasis:names:tc:opendocument:xmlns:container}rootfile")
            if rootfile is None:
                rootfile = c_root.find(".//rootfile")
            if rootfile is None or "full-path" not in rootfile.attrib:
                raise ValueError("Could not find OPF full-path in container.xml")
            opf_path = rootfile.attrib["full-path"]
        except Exception as exc:
            raise ValueError(f"Invalid EPUB structure: {exc}") from exc

        opf_bytes = z.read(opf_path)
        opf_root = ET.fromstring(opf_bytes)
        opf_dir = Path(opf_path).parent

        ns = {"dc": "http://purl.org/dc/elements/1.1/", "opf": "http://www.idpf.org/2007/opf"}
        title_el = opf_root.find(".//dc:title", ns)
        if title_el is None:
            title_el = opf_root.find(".//{http://purl.org/dc/elements/1.1/}title")
        doc_title = (
            title_el.text.strip()
            if title_el is not None and title_el.text
            else (fallback_title or path.stem)
        )

        author_el = opf_root.find(".//dc:creator", ns)
        if author_el is None:
            author_el = opf_root.find(".//{http://purl.org/dc/elements/1.1/}creator")
        doc_author = author_el.text.strip() if author_el is not None and author_el.text else None

        manifest_items: dict[str, str] = {}
        for item in opf_root.findall(".//opf:item", ns) or opf_root.findall(
            ".//{http://www.idpf.org/2007/opf}item"
        ):
            item_id = item.attrib.get("id")
            href = item.attrib.get("href")
            if item_id and href:
                manifest_items[item_id] = href

        spine_ids: list[str] = []
        for itemref in opf_root.findall(".//opf:itemref", ns) or opf_root.findall(
            ".//{http://www.idpf.org/2007/opf}itemref"
        ):
            idref = itemref.attrib.get("idref")
            if idref:
                spine_ids.append(idref)

        chapters: list[ParsedChapter] = []
        for idx, idref in enumerate(spine_ids, start=1):
            href = manifest_items.get(idref)
            if not href:
                continue
            item_path = (opf_dir / href).as_posix() if str(opf_dir) != "." else href
            try:
                raw_bytes = z.read(item_path)
            except KeyError:
                continue
            raw_html = raw_bytes.decode("utf-8", errors="replace")
            body, ch_title = _clean_html_text(raw_html)
            if len(body.strip()) < 10:
                continue
            chapters.append(ParsedChapter(title=ch_title or f"Section {idx}", text=body))

        if not chapters:
            raise ValueError("No readable text found inside EPUB")
        return ParsedDocument(title=doc_title, author=doc_author, chapters=chapters)


_MD_HEADING_RE = re.compile(r"^(#{1,6})\s+(.+)$", re.MULTILINE)
_PLAIN_HEADING_RE = re.compile(
    r"^[ \t]*("
    r"(?i:chapter[ \t]+(?:\d+|[ivxlcdm]+|one|two|three|four|five|six|seven|eight|nine|ten|"
    r"eleven|twelve|thirteen|fourteen|fifteen|sixteen|seventeen|eighteen|nineteen|twenty))"
    r"(?:[ \t]*[:.\-—–][ \t]*[^\n.?!;]{1,80})?"
    r"|Abstract|Introduction|Background|Related Work|Model Architecture|Why Self-Attention|"
    r"Training|Experiments|Results|Conclusions?|References"
    r"|(?:[1-9]|1\d)(?:\.\d+){0,2}[ \t]+[A-Z][A-Za-z0-9 ,:'\"/-]{2,65}"
    r")[ \t]*$",
    re.MULTILINE,
)


def _markdown_to_plain(markdown: str) -> str:
    text = re.sub(r"```.*?```", " ", markdown, flags=re.DOTALL)
    text = re.sub(r"`([^`]*)`", r"\1", text)
    text = re.sub(r"!\[[^\]]*\]\([^)]*\)", " ", text)
    text = re.sub(r"\[([^\]]*)\]\([^)]*\)", r"\1", text)
    text = re.sub(r"[*_~]{1,3}", "", text)
    text = re.sub(r"^#{1,6}\s+", "", text, flags=re.MULTILINE)
    text = re.sub(r"^\s*>\s?", "", text, flags=re.MULTILINE)
    text = re.sub(r"^\s*[-*+]\s+", "", text, flags=re.MULTILINE)
    text = re.sub(r"<[^>]+>", " ", text)
    text = re.sub(r"[ \t]+", " ", text)
    text = re.sub(r"\n{3,}", "\n\n", text)
    return text.strip()


def _split_from_matches(
    markdown: str,
    matches: list[re.Match[str]],
    title_group: int,
    fallback_title: str,
) -> list[ParsedChapter]:
    chapters: list[ParsedChapter] = []
    preamble = _markdown_to_plain(markdown[: matches[0].start()])
    if len(preamble) > 20:
        chapters.append(ParsedChapter(title="Introduction", text=preamble))
    for index, match in enumerate(matches):
        title = match.group(title_group).strip()
        end = matches[index + 1].start() if index + 1 < len(matches) else len(markdown)
        body = _markdown_to_plain(markdown[match.end() : end])
        if body:
            chapters.append(ParsedChapter(title=title, text=body))
    return chapters or [ParsedChapter(title=fallback_title, text=_markdown_to_plain(markdown))]


def _split_markdown_chapters(markdown: str, fallback_title: str) -> list[ParsedChapter]:
    md_matches = list(_MD_HEADING_RE.finditer(markdown))
    if md_matches:
        return _split_from_matches(markdown, md_matches, 2, fallback_title)

    plain_matches = list(_PLAIN_HEADING_RE.finditer(markdown))
    if len(plain_matches) >= 2:
        chapters = _split_from_matches(markdown, plain_matches, 1, fallback_title)
        if sum(1 for ch in chapters if len(ch.text) >= 40) >= 2:
            return chapters

    text = _markdown_to_plain(markdown)
    return [ParsedChapter(title=fallback_title, text=text)] if text else []


def parse_txt(path: Path, fallback_title: str | None = None) -> ParsedDocument:
    raw = path.read_text(encoding="utf-8", errors="replace")
    if not raw.strip():
        raise ValueError("Uploaded note file is empty")
    title = fallback_title or path.stem
    first_heading = _MD_HEADING_RE.match(raw.strip())
    if first_heading and len(first_heading.group(1)) == 1 and not fallback_title:
        title = first_heading.group(2).strip()
    chapters = _split_markdown_chapters(raw, title)
    return ParsedDocument(title=title, author=None, chapters=chapters)


_MARKITDOWN = None


def _get_markitdown():
    global _MARKITDOWN
    if _MARKITDOWN is None:
        from markitdown import MarkItDown

        _MARKITDOWN = MarkItDown(enable_plugins=False)
    return _MARKITDOWN


def parse_with_markitdown(path: Path, fallback_title: str | None = None) -> ParsedDocument:
    suffix = path.suffix.lower()
    try:
        result = _get_markitdown().convert(str(path))
        markdown = (result.text_content or "").strip()
    except Exception as exc:
        msg = str(exc)
        if suffix == ".pdf" and ("password" in msg.lower() or "encrypt" in msg.lower()):
            raise ValueError(
                "This PDF is password-protected. Remove the password and upload it again."
            ) from exc
        raise ValueError(f"Could not read this document: {exc}") from exc

    if not markdown:
        raise ValueError(
            "No extractable text found in this document (if it is a scanned PDF, please "
            "upload a text PDF, .docx, .txt, or .md file)."
        )

    title = fallback_title or path.stem
    chapters = _split_markdown_chapters(markdown, title)
    if not chapters:
        raise ValueError("No readable text found in this document")
    return ParsedDocument(title=title, author=None, chapters=chapters)


def parse_pdf(path: Path, fallback_title: str | None = None) -> ParsedDocument:
    """Extract PDF text with pypdfium2 (preserving word spacing), falling back to MarkItDown."""
    pages_text: list[str] = []
    try:
        import pypdfium2 as pdfium

        pdf = pdfium.PdfDocument(str(path))
        try:
            for page in pdf:
                tp = page.get_textpage()
                txt = (tp.get_text_bounded() or "").replace("\r\n", "\n").strip()
                if txt:
                    pages_text.append(txt)
        finally:
            pdf.close()
    except Exception as exc:
        msg = str(exc)
        if "password" in msg.lower() or "encrypt" in msg.lower():
            raise ValueError(
                "This PDF is password-protected. Remove the password and upload it again."
            ) from exc
        return parse_with_markitdown(path, fallback_title)

    raw_text = "\n\n".join(pages_text).strip()
    if not raw_text:
        return parse_with_markitdown(path, fallback_title)

    title = fallback_title or path.stem
    chapters = _split_markdown_chapters(raw_text, title)
    if not chapters:
        return parse_with_markitdown(path, fallback_title)
    return ParsedDocument(title=title, author=None, chapters=chapters)


def parse_document(path: Path, fallback_title: str | None = None) -> ParsedDocument:
    suffix = path.suffix.lower()
    if suffix == ".epub":
        return parse_epub(path, fallback_title)
    if suffix == ".pdf":
        return parse_pdf(path, fallback_title)
    if suffix in {".docx", ".html", ".htm", ".csv"}:
        return parse_with_markitdown(path, fallback_title)
    return parse_txt(path, fallback_title)
