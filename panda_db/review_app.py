"""A local editor for product_literature/<line>/human_extracted/<stem>.json.

    uv run python -m panda_db.review_app [--port 8765]      (make review-app)

Serves one page on 127.0.0.1: the review backlog, and per paper the PDF next
to the populations of the human file as a form. Saving writes the same file a
text editor would, after the same checks make update applies. The app is an
optional second client of that file; the manual route (make review, an
editor, make update) works without it, and make update stays the step that
loads a review into the database.
"""

import argparse
import json
from functools import lru_cache
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import unquote
from webbrowser import open as open_browser

from panda_db import docling_io, review
from panda_db.config import ProductLine, selected_lines

_HTML = Path(__file__).with_name("review_app.html")


def _flat(text: str) -> str:
    return " ".join(text.split())


def single_line() -> ProductLine:
    """The product line the app edits: PRODUCT_LINE, or the only one there is."""
    lines = selected_lines()
    if len(lines) != 1:
        # ponytail: one line per app run; a line selector in the page comes with phase 2
        raise SystemExit(f"product lines: {', '.join(l.name for l in lines) or 'none'}; "
                         "set PRODUCT_LINE to the one to review, a line selector comes with phase 2")
    return lines[0]


@lru_cache(maxsize=None)
def vocabulary(line: ProductLine) -> dict[str, list[str]]:
    """Catalogue values for the dropdowns, one list per attribute that has values."""
    c = line.catalog
    return {a.name: c.values(a.name) for a in c.attributes.values() if a.kind != "free"}


@lru_cache(maxsize=8)
def _pages(stem: str, line: ProductLine) -> dict[int, str]:
    return docling_io.pages(docling_io.load(stem, line))


def _known(stem: str, line: ProductLine) -> str:
    """The stem, if it names a converted paper and nothing else (no path segments)."""
    if "/" in stem or "\\" in stem or not stem or not (line.metadata_dir / f"{stem}.json").is_file():
        raise KeyError(stem)
    return stem


def backlog_payload() -> dict:
    """The backlog groups, the broken files' errors, and the finished papers (those in no group)."""
    line = single_line()
    groups, errors = review.backlog(line)
    listed = {s for stems in groups.values() for s in stems}
    stems = sorted(p.stem for p in line.metadata_dir.glob("*.json"))
    return {"groups": groups, "errors": errors, "reviewed": [s for s in stems if s not in listed]}


def paper_payload(stem: str) -> dict:
    """The human file (a draft is written first if none exists), the page texts, the vocabulary."""
    line = single_line()
    path = line.human_extracted_dir / f"{_known(stem, line)}.json"
    if not path.exists():
        try:
            review.draft(stem, line)
        except FileExistsError:  # another tab opened the same paper a moment ago
            pass
    try:
        doc = review.load_human(path, line)
    except ValueError as e:
        raise ValueError(f"{e}; fix it in a text editor first") from None
    return {"doc": doc, "pages": {str(n): text for n, text in _pages(stem, line).items()}, "vocabulary": vocabulary(line)}


def save(stem: str, doc: dict) -> list[str]:
    """Check and write the human file. Raises ValueError with the reason; returns warnings.

    A quote that does not occur on its page is a warning, not a refusal: the
    model's quotes are often slightly off, and retyping them all before a
    first save would block the review. The reviewer sees which ones to fix.
    """
    line = single_line()
    name = f"{_known(stem, line)}.json"
    review.check(doc, name, line)
    pages = _pages(stem, line)
    warnings = [
        f"population {i}: the quote was not found on page {pop['page']}"
        for i, pop in enumerate(doc["populations"], 1)
        if _flat(pop["quote"]) not in _flat(pages.get(pop["page"], "") + " " + pages.get(pop["page"] + 1, ""))
    ]
    path = line.human_extracted_dir / name
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(doc, indent=2, ensure_ascii=False), encoding="utf-8")
    return warnings


def same_origin(headers, port: int) -> bool:
    """Only the app's own page may talk to it. Another site open in the same browser can
    send requests to 127.0.0.1, so Host and, when present, Origin must be ours."""
    hosts = {f"127.0.0.1:{port}", f"localhost:{port}"}
    origin = headers.get("Origin")
    return headers.get("Host") in hosts and (origin is None or origin.removeprefix("http://") in hosts)


class _Handler(BaseHTTPRequestHandler):
    def log_message(self, *args) -> None:  # one line per request is noise in the reviewer's terminal
        pass

    def _guard(self) -> bool:
        if same_origin(self.headers, self.server.server_address[1]):
            return True
        self._json(403, {"error": "request did not come from the review app's own page"})
        return False

    def _send(self, status: int, body: bytes, content_type: str) -> None:
        self.send_response(status)
        self.send_header("Content-Type", content_type)
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def _json(self, status: int, payload: dict) -> None:
        self._send(status, json.dumps(payload, ensure_ascii=False).encode("utf-8"), "application/json; charset=utf-8")

    def do_GET(self) -> None:
        if not self._guard():
            return
        path = unquote(self.path.split("?", 1)[0])
        try:
            if path == "/":
                self._send(200, _HTML.read_bytes(), "text/html; charset=utf-8")
            elif path == "/api/backlog":
                self._json(200, backlog_payload())
            elif path.startswith("/api/paper/"):
                self._json(200, paper_payload(path[len("/api/paper/"):]))
            elif path.startswith("/pdf/"):
                line = single_line()
                pdf = line.pdf_dir / f"{_known(path[len('/pdf/'):], line)}.pdf"
                if not pdf.is_file():
                    raise KeyError(pdf.name)
                self._send(200, pdf.read_bytes(), "application/pdf")
            else:
                raise KeyError(path)
        except KeyError as e:
            self._json(404, {"error": f"not found: {e.args[0]}"})
        except ValueError as e:
            self._json(400, {"error": str(e)})
        except (BrokenPipeError, ConnectionResetError):
            return  # the browser gave up on this response (a page jump cancels the PDF download)
        except Exception as e:  # anything else still gets a readable answer instead of a dropped connection
            self._json(500, {"error": f"{type(e).__name__}: {e}"})

    def do_POST(self) -> None:
        if not self._guard():
            return
        path = unquote(self.path.split("?", 1)[0])
        if not path.startswith("/api/paper/"):
            self._json(404, {"error": f"not found: {path}"})
            return
        try:
            body = self.rfile.read(int(self.headers.get("Content-Length", "0")))
            doc = json.loads(body.decode("utf-8"))
            if not isinstance(doc, dict):
                raise ValueError("the body must be the paper's JSON object")
            self._json(200, {"warnings": save(path[len("/api/paper/"):], doc)})
        except KeyError as e:
            self._json(404, {"error": f"not found: {e.args[0]}"})
        except ValueError as e:
            self._json(400, {"error": str(e)})
        except (BrokenPipeError, ConnectionResetError):
            return
        except Exception as e:
            self._json(500, {"error": f"{type(e).__name__}: {e}"})


def main() -> None:
    parser = argparse.ArgumentParser(description="Local editor for the reviewed papers.")
    parser.add_argument("--port", type=int, default=8765)
    args = parser.parse_args()
    line = single_line()
    server = ThreadingHTTPServer(("127.0.0.1", args.port), _Handler)
    url = f"http://127.0.0.1:{args.port}/"
    print(f"review app for {line.name} on {url}  (Ctrl-C stops it; run make update afterwards)")
    open_browser(url)
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass


if __name__ == "__main__":
    main()
