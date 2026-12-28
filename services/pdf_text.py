"""Prints the text of a PDF. Run by chat.py as its own process:
python pdf_text.py <file> <most characters to print>"""
import sys

_MAX_MEMORY = 1024 ** 3


def main(path, limit):
    try:
        import resource
        resource.setrlimit(resource.RLIMIT_AS, (_MAX_MEMORY, _MAX_MEMORY))
    except ImportError:
        pass  # Windows doesn't have it; the time limit still applies

    from pypdf import PdfReader
    left = limit
    for page in PdfReader(path).pages:
        text = (page.extract_text() or "").strip()
        if not text:
            continue
        text = (text + "\n\n")[:left]
        sys.stdout.buffer.write(text.encode("utf-8", "replace"))
        left -= len(text)
        if left <= 0:
            break


if __name__ == "__main__":
    main(sys.argv[1], int(sys.argv[2]))
