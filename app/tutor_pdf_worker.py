"""Resource-limited text extraction entry point. Run with Python isolated mode."""

from io import BytesIO
import json
import re
import sys
import unicodedata


MAX_PDF_BYTES = 5_000_000
MAX_PAGES = 20
MAX_PAGE_TEXT_BYTES = 6_000
MAX_OUTPUT_BYTES = 256 * 1024
MAX_MEMORY_BYTES = 256 * 1024 * 1024
MAX_CPU_SECONDS = 3
PDF_HEADER = re.compile(rb"%PDF-(?:1\.[0-7]|2\.0)(?:\r\n?|\n)")
FUNCTION_RELATION = re.compile(r"\b[^\W\d_]\s*\([^()\n]{1,30}\)\s*[=≈≠≤≥]")


def set_limits():
    import resource

    for kind, cap in (
        (resource.RLIMIT_AS, MAX_MEMORY_BYTES),
        (resource.RLIMIT_CPU, MAX_CPU_SECONDS),
        (resource.RLIMIT_FSIZE, MAX_OUTPUT_BYTES),
        (resource.RLIMIT_NOFILE, 32),
        (resource.RLIMIT_CORE, 0),
    ):
        _, hard = resource.getrlimit(kind)
        bound = cap if hard == resource.RLIM_INFINITY else min(cap, hard)
        resource.setrlimit(kind, (bound, bound))


def deny_external_operations(event, _args):
    if event.startswith(("socket.", "os.exec", "os.spawn", "os.fork", "os.posix_spawn", "subprocess.")) or event == "os.system":
        raise PermissionError("External operations are disabled during PDF extraction")


def normalize_page_text(value):
    value = unicodedata.normalize("NFC", value.replace("\r\n", "\n").replace("\r", "\n"))
    text = "".join(
        char if char.isprintable() or char in "\n\t"
        else "�" if unicodedata.category(char) == "Co"
        else " " if unicodedata.category(char) == "Zs" else ""
        for char in value
    )
    return "\n".join(line.rstrip() for line in text.split("\n")).strip("\n")


def extract_page_text(page):
    from pypdf.errors import PdfReadError

    plain = normalize_page_text(page.extract_text(extraction_mode="plain"))
    if not plain:
        return plain, False
    math_symbols = re.compile(r"[=∑∫√≈≤≥²³]")
    try:
        layout = normalize_page_text(page.extract_text(extraction_mode="layout", layout_mode_strip_rotated=False))
    except (PdfReadError, NotImplementedError):
        return plain, "�" in plain or bool(math_symbols.search(plain))
    same_order = "".join(plain.split()) == "".join(layout.split())
    # Keep the clearer layout only when it retains the extracted characters in order.
    # Keep plain extraction for blocks with no layout advantage or excessive padding.
    value = plain
    if same_order and len(layout) <= 2 * len(plain) and (
        layout.count("\n\n") > plain.count("\n\n")
        or any(re.match(r" {2,}\S", line) for line in layout.split("\n")[1:])
    ):
        value = layout
    uncertain = "�" in value or (not same_order and bool(math_symbols.search(plain + "\n" + layout)))
    return value, uncertain


def extract(raw):
    from pypdf import PdfReader

    if (len(raw) > MAX_PDF_BYTES or not PDF_HEADER.match(raw)
            or not raw.rstrip(b"\x00\t\n\f\r ").endswith(b"%%EOF")):
        return {"error": "malformed"}
    with PdfReader(BytesIO(raw), strict=True) as reader:
        if reader.is_encrypted:
            return {"error": "encrypted"}
        root = reader.root_object
        tree = root["/Pages"]
        if root.get("/Type") != "/Catalog" or tree.get("/Type") != "/Pages":
            return {"error": "malformed"}
        names = root.get("/Names")
        form = root.get("/AcroForm")
        if ("/Collection" in root or "/AF" in root
                or (names is not None and "/EmbeddedFiles" in names.get_object())
                or (form is not None and "/XFA" in form.get_object())):
            return {"error": "unsupported"}
        count = tree["/Count"]
        if not isinstance(count, int) or count < 1:
            return {"error": "malformed"}
        if count > MAX_PAGES:
            return {"error": "pages"}
        if len(reader.pages) != count:
            return {"error": "malformed"}
        pages = []
        for number, page in enumerate(reader.pages, 1):
            value, math_uncertain = extract_page_text(page)
            if any(char.isalnum() for char in value):
                encoded = value.encode("utf-8")
                pages.append({
                    "page": number,
                    "text": encoded[:MAX_PAGE_TEXT_BYTES].decode("utf-8", errors="ignore").rstrip(),
                    "truncated": len(encoded) > MAX_PAGE_TEXT_BYTES,
                    "math_uncertain": math_uncertain,
                })
        return {"page_count": count, "pages": pages} if pages else {"error": "no_text"}


def main():
    try:
        set_limits()
    except (ImportError, AttributeError, OSError, ValueError):
        result = {"error": "unavailable"}
    else:
        sys.addaudithook(deny_external_operations)
        try:
            result = extract(sys.stdin.buffer.read(MAX_PDF_BYTES + 1))
        except ImportError:
            result = {"error": "unavailable"}
        except MemoryError:
            result = {"error": "resources"}
        except NotImplementedError:
            result = {"error": "unsupported"}
        except Exception:
            # Parser exception text may contain bytes from the document.
            result = {"error": "malformed"}
    sys.stdout.buffer.write(json.dumps(result, ensure_ascii=False).encode("utf-8"))


if __name__ == "__main__":
    main()
