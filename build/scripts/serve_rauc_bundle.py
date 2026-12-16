#!/usr/bin/env python3
"""Serve RAUC bundles over HTTP with byte-range support."""

from __future__ import annotations

import argparse
import http.server
import os
from pathlib import Path


class RangeRequestHandler(http.server.SimpleHTTPRequestHandler):
    def send_head(self):  # noqa: D401 - inherited API
        path = self.translate_path(self.path)
        if os.path.isdir(path):
            return super().send_head()

        try:
            file_obj = open(path, "rb")
        except OSError:
            self.send_error(http.HTTPStatus.NOT_FOUND, "File not found")
            return None

        file_size = os.fstat(file_obj.fileno()).st_size
        range_header = self.headers.get("Range")
        if not range_header:
            self.send_response(http.HTTPStatus.OK)
            self.send_header("Content-type", self.guess_type(path))
            self.send_header("Content-Length", str(file_size))
            self.send_header("Accept-Ranges", "bytes")
            self.end_headers()
            return file_obj

        try:
            start, end = self._parse_range(range_header, file_size)
        except ValueError:
            file_obj.close()
            self.send_error(http.HTTPStatus.REQUESTED_RANGE_NOT_SATISFIABLE)
            return None

        file_obj.seek(start)
        self.range = (start, end)
        self.send_response(http.HTTPStatus.PARTIAL_CONTENT)
        self.send_header("Content-type", self.guess_type(path))
        self.send_header("Content-Range", f"bytes {start}-{end}/{file_size}")
        self.send_header("Content-Length", str(end - start + 1))
        self.send_header("Accept-Ranges", "bytes")
        self.end_headers()
        return file_obj

    @staticmethod
    def _parse_range(header: str, file_size: int) -> tuple[int, int]:
        unit, _, value = header.partition("=")
        if unit.strip().lower() != "bytes" or "," in value:
            raise ValueError("unsupported range")

        start_text, _, end_text = value.strip().partition("-")
        if start_text:
            start = int(start_text)
            end = int(end_text) if end_text else file_size - 1
        else:
            suffix_len = int(end_text)
            if suffix_len <= 0:
                raise ValueError("invalid suffix range")
            start = max(file_size - suffix_len, 0)
            end = file_size - 1

        if start < 0 or end < start or start >= file_size:
            raise ValueError("unsatisfiable range")
        return start, min(end, file_size - 1)

    def copyfile(self, source, outputfile):
        range_tuple = getattr(self, "range", None)
        if range_tuple is None:
            return super().copyfile(source, outputfile)

        start, end = range_tuple
        remaining = end - start + 1
        while remaining > 0:
            chunk = source.read(min(1024 * 1024, remaining))
            if not chunk:
                break
            outputfile.write(chunk)
            remaining -= len(chunk)


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("directory", type=Path, help="directory to serve")
    parser.add_argument("--bind", default="0.0.0.0", help="address to bind")
    parser.add_argument("--port", type=int, default=8008, help="port to bind")
    args = parser.parse_args()

    handler = lambda *handler_args, **handler_kwargs: RangeRequestHandler(  # noqa: E731
        *handler_args,
        directory=str(args.directory),
        **handler_kwargs,
    )
    with http.server.ThreadingHTTPServer((args.bind, args.port), handler) as server:
        print(f"Serving {args.directory} on http://{args.bind}:{args.port}/")
        server.serve_forever()


if __name__ == "__main__":
    raise SystemExit(main())
