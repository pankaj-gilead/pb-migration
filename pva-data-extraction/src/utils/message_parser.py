"""Text extraction for e-mail (.msg/.eml), legacy Word (.doc) and plain-text files.

Used for SharePoint inventory documents that are not PDF/DOCX. E-mail bodies
and their attachments (PDF, DOCX, DOC, nested e-mails, text) are parsed so the
existing template matching can run on the full content.

- .eml and .msg are parsed in memory (stdlib `email`, `extract_msg`).
- .doc needs Microsoft Word: the bytes are written to a private temporary
  folder, read through Word automation, and the folder is deleted immediately.
- PDF attachments reuse the existing parser (Windows OCR fallback in memory).
"""

import email
import email.policy
import io
import re
import shutil
import tempfile
from html.parser import HTMLParser
from pathlib import Path, PurePath

MESSAGE_EXTENSIONS = (".msg", ".eml")
OTHER_EXTENSIONS = (".doc", ".txt")
MAX_ATTACHMENT_DEPTH = 2

OLE_SIGNATURE = b"\xd0\xcf\x11\xe0\xa1\xb1\x1a\xe1"
IMAGE_EXTENSIONS = (".png", ".jpg", ".jpeg", ".tif", ".tiff", ".bmp", ".gif")
# Inline logos and signatures are small; scanned pages are not.
MIN_OCR_IMAGE_BYTES = 50 * 1024
MIN_OCR_IMAGE_SIDE = 500


class EmptyFileError(ValueError):
    pass


def _ocr_image(data):
    """Windows OCR for image attachments large enough to be scanned pages."""
    from PIL import Image
    from src.utils.windows_ocr import image_to_string

    if len(data) < MIN_OCR_IMAGE_BYTES:
        return None
    with Image.open(io.BytesIO(data)) as image:
        if min(image.size) < MIN_OCR_IMAGE_SIDE:
            return None
        image.seek(0)
        rgb = image.convert("RGB")
        scale = min(1.0, 1900.0 / max(rgb.size))
        if scale < 1.0:
            rgb = rgb.resize((int(rgb.width * scale), int(rgb.height * scale)))
        try:
            return image_to_string(rgb)
        finally:
            rgb.close()


class _HtmlText(HTMLParser):
    def __init__(self):
        super().__init__()
        self.parts = []
        self._skip = 0

    def handle_starttag(self, tag, attrs):
        if tag in ("script", "style"):
            self._skip += 1
        elif tag in ("br", "p", "div", "tr", "li", "h1", "h2", "h3", "table"):
            self.parts.append("\n")

    def handle_endtag(self, tag):
        if tag in ("script", "style") and self._skip:
            self._skip -= 1

    def handle_data(self, data):
        if not self._skip:
            self.parts.append(data)


def html_to_text(html):
    parser = _HtmlText()
    parser.feed(html or "")
    return re.sub(r"[ \t\r\f\v]+", " ", "".join(parser.parts)).strip()


def sniff_extension(data):
    """Best-effort format detection for files without a usable extension."""
    head = data[:4096]
    if head.startswith(b"%PDF"):
        return ".pdf"
    if head.startswith(b"PK") and b"word/" in data[:200000]:
        return ".docx"
    if head.startswith(OLE_SIGNATURE):
        if b"_\x00_\x00s\x00u\x00b\x00s\x00t\x00g\x00" in data[:200000] or b"__substg1.0_" in data[:200000]:
            return ".msg"
        return ".doc"
    if re.search(rb"^(Received|From|Return-Path|MIME-Version|Subject):", head, re.M):
        return ".eml"
    try:
        head.decode("utf-8")
        return ".txt"
    except UnicodeDecodeError:
        return ""


def _decode_text(data):
    for encoding in ("utf-8-sig", "utf-16", "cp1252", "latin-1"):
        try:
            return data.decode(encoding)
        except UnicodeDecodeError:
            continue
    return data.decode("latin-1", errors="replace")


def read_doc(data):
    """Read a legacy .doc through Microsoft Word; the temporary copy is deleted."""
    import pythoncom
    import win32com.client

    folder = tempfile.mkdtemp(prefix="pva_doc_")
    word = document = None
    pythoncom.CoInitialize()
    try:
        path = Path(folder) / "document.doc"
        path.write_bytes(data)
        word = win32com.client.DispatchEx("Word.Application")
        word.Visible = False
        word.DisplayAlerts = 0
        document = word.Documents.Open(
            str(path), ConfirmConversions=False, ReadOnly=True, AddToRecentFiles=False,
            Visible=False, OpenAndRepair=False, NoEncodingDialog=True,
        )
        return document.Content.Text.replace("\r", "\n").replace("\x07", " ")
    finally:
        if document is not None:
            document.Close(SaveChanges=False)
        if word is not None:
            word.Quit()
        pythoncom.CoUninitialize()
        shutil.rmtree(folder, ignore_errors=True)


def _attachment_text(name, data, depth, parts):
    """Parse one attachment; returns text or '' (unsupported types are listed only)."""
    from src.extraction.metadata_extractor import get_document_text
    from src.utils.pdf_parser import read_pdf_pages

    suffix = PurePath(name or "").suffix.lower() or sniff_extension(data)
    try:
        if suffix == ".pdf":
            pages = read_pdf_pages(data)
            text = "\n".join(f"[Attachment page {p['page']}]\n{p['text']}" for p in pages)
        elif suffix == ".docx":
            text = get_document_text(name if name.lower().endswith(".docx") else "a.docx", content=data)
        elif suffix in (".doc", ".msg", ".eml", ".txt") and depth < MAX_ATTACHMENT_DEPTH:
            text = extract_text(name or f"attachment{suffix}", data, depth + 1)["text"]
        elif suffix in (".txt", ".csv"):
            text = _decode_text(data)
        elif suffix in IMAGE_EXTENSIONS:
            text = _ocr_image(data)
            if text is None:
                parts.append({"part": "attachment", "name": name, "chars": 0, "parsed": False,
                              "reason": "small inline image (logo/signature); not OCR'd"})
                return ""
        else:
            parts.append({"part": "attachment", "name": name, "chars": 0, "parsed": False,
                          "reason": f"unsupported attachment type {suffix or 'unknown'}"})
            return ""
    except Exception as exc:  # a broken attachment must not lose the message body
        parts.append({"part": "attachment", "name": name, "chars": 0, "parsed": False,
                      "reason": f"{type(exc).__name__}: {exc}"[:200]})
        return ""
    parts.append({"part": "attachment", "name": name, "chars": len(text), "parsed": True,
                  **({"ocr": True} if suffix in IMAGE_EXTENSIONS else {})})
    return text


def _header_block(subject, sender, to, date):
    lines = [f"Subject: {subject}" if subject else "", f"From: {sender}" if sender else "",
             f"To: {to}" if to else "", f"Date: {date}" if date else ""]
    return "\n".join(line for line in lines if line)


def read_eml(data, depth=0):
    message = email.message_from_bytes(data, policy=email.policy.default)
    parts, bodies, attachments = [], [], []
    plain = html = None
    for part in message.walk():
        if part.is_multipart():
            continue
        filename = part.get_filename()
        disposition = (part.get_content_disposition() or "").lower()
        content_type = part.get_content_type()
        if filename or disposition == "attachment" or content_type == "message/rfc822":
            payload = part.get_payload(decode=True)
            if payload is None and content_type == "message/rfc822":
                inner = part.get_payload()
                payload = inner[0].as_bytes() if isinstance(inner, list) and inner else b""
                filename = filename or "attached.eml"
            attachments.append((filename or "attachment", payload or b""))
        elif content_type == "text/plain" and plain is None:
            plain = part.get_content()
        elif content_type == "text/html" and html is None:
            html = part.get_content()
    body = plain if plain and plain.strip() else html_to_text(html or "")
    header = _header_block(message.get("subject"), message.get("from"), message.get("to"), message.get("date"))
    bodies.append(header + "\n\n" + (body or ""))
    parts.append({"part": "body", "name": "message body", "chars": len(body or ""), "parsed": True})
    for name, payload in attachments:
        text = _attachment_text(name, payload, depth, parts)
        if text.strip():
            bodies.append(f"--- Attachment: {name} ---\n{text}")
    return "\n\n".join(bodies), parts


def read_msg(data, depth=0):
    import extract_msg

    try:
        return _read_msg(extract_msg.openMsg(data, delayAttachments=False), depth)
    except UnicodeDecodeError:
        # Some messages declare the wrong code page; latin-1 decodes every byte.
        return _read_msg(
            extract_msg.openMsg(data, delayAttachments=False, overrideEncoding="latin-1"), depth
        )


def _read_msg(message, depth):
    try:
        parts, bodies = [], []
        body = message.body or ""
        if not body.strip():
            html = message.htmlBody
            body = html_to_text(html.decode("utf-8", errors="replace") if isinstance(html, bytes) else html or "")
        header = _header_block(message.subject, message.sender, message.to, message.date)
        bodies.append(header + "\n\n" + body)
        parts.append({"part": "body", "name": "message body", "chars": len(body), "parsed": True})
        for attachment in message.attachments:
            name = getattr(attachment, "longFilename", None) or getattr(attachment, "shortFilename", None) or "attachment"
            payload = getattr(attachment, "data", None)
            if payload is not None and not isinstance(payload, (bytes, bytearray)):
                # Embedded e-mail: extract_msg returns a message object.
                if depth < MAX_ATTACHMENT_DEPTH and hasattr(payload, "body"):
                    inner = _header_block(payload.subject, payload.sender, payload.to, payload.date)
                    text = inner + "\n\n" + (payload.body or "")
                    parts.append({"part": "attachment", "name": name, "chars": len(text), "parsed": True})
                    bodies.append(f"--- Attached e-mail: {name} ---\n{text}")
                    for inner_attachment in getattr(payload, "attachments", []):
                        inner_data = getattr(inner_attachment, "data", None)
                        if isinstance(inner_data, (bytes, bytearray)):
                            inner_name = getattr(inner_attachment, "longFilename", None) or "attachment"
                            inner_text = _attachment_text(inner_name, bytes(inner_data), depth + 1, parts)
                            if inner_text.strip():
                                bodies.append(f"--- Attachment: {inner_name} ---\n{inner_text}")
                else:
                    parts.append({"part": "attachment", "name": name, "chars": 0, "parsed": False,
                                  "reason": "embedded item not readable"})
                continue
            text = _attachment_text(name, bytes(payload or b""), depth, parts)
            if text.strip():
                bodies.append(f"--- Attachment: {name} ---\n{text}")
        return "\n\n".join(bodies), parts
    finally:
        message.close()


def extract_text(name, data, depth=0):
    """Return {"text", "format", "parts", "method"} for a .msg/.eml/.doc/.txt file
    (or a file without extension whose format is detected from its content)."""
    suffix = PurePath(name).suffix.lower()
    if not data:
        raise EmptyFileError("File is empty (0 bytes)")
    detected = suffix if suffix in MESSAGE_EXTENSIONS + OTHER_EXTENSIONS + (".pdf", ".docx") else sniff_extension(data)
    parts = []
    if detected == ".eml":
        text, parts = read_eml(data, depth)
        method = "email_stdlib"
    elif detected == ".msg":
        text, parts = read_msg(data, depth)
        method = "extract_msg"
    elif detected == ".doc":
        text = read_doc(data)
        parts = [{"part": "document", "name": name, "chars": len(text), "parsed": True}]
        method = "microsoft_word_automation_temporary_file_deleted"
    elif detected == ".txt":
        text = _decode_text(data)
        parts = [{"part": "document", "name": name, "chars": len(text), "parsed": True}]
        method = "plain_text"
    else:
        raise ValueError(f"Unsupported or unrecognized format ({detected or 'unknown'})")
    text = re.sub(r"\n{3,}", "\n\n", text.replace("\r\n", "\n")).strip()
    return {"text": text, "format": detected, "parts": parts, "method": method}
