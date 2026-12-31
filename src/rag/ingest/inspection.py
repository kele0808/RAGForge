"""Prepare a private local review file without sending text to any model."""

import argparse
import asyncio
import json
import os
import unicodedata
from dataclasses import asdict
from pathlib import Path

from rag.ingest.formats import InvalidDocument
from rag.ingest.parser import load_file, parse_upload, valid_upload_name
from rag.ingest.review import REVIEW_VERSION, review_digest


async def _material(source: Path) -> tuple[bytes, str]:
    if not valid_upload_name(source.name):
        raise InvalidDocument("Invalid filename")
    _, raw = load_file(str(source))
    sections = await parse_upload(source.name, raw)
    if not any(section.text.strip() for section in sections):
        raise InvalidDocument("No document text")
    report = {
        "version": REVIEW_VERSION,
        "source": source.name,
        "digest": review_digest(source.name, raw, sections),
        "sections": [asdict(section) for section in sections],
    }
    # Keep Chinese readable but make invisible formatting controls explicit
    # in the raw JSON. Their original values still participate in the digest.
    encoded = json.dumps(report, ensure_ascii=False, indent=2)
    escapes = {
        ord(c): json.dumps(c, ensure_ascii=True)[1:-1]
        for c in set(encoded)
        if c != "\n" and unicodedata.category(c) in {"Cc", "Cf", "Zl", "Zp"}
    }
    return (encoded.translate(escapes) + "\n").encode("utf-8"), report["digest"]


async def verify_document(source: Path, output: Path) -> str:
    """Re-extract locally. Do not rely on a digest copied from an untrusted report."""
    expected, digest = await _material(source)
    with output.open("rb") as report:
        if report.read(len(expected) + 1) != expected:
            raise ValueError("Review material changed")
    return digest


async def inspect_document(source: Path, output: Path) -> None:
    payload, _ = await _material(source)
    # Write only after successful extraction. Never follow an existing symlink.
    fd = os.open(output, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
    with os.fdopen(fd, "wb") as stream:
        stream.write(payload)


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__, allow_abbrev=False)
    parser.add_argument("source", type=Path)
    actions = parser.add_mutually_exclusive_group(required=True)
    actions.add_argument("--out", type=Path)
    actions.add_argument("--verify", type=Path)
    args = parser.parse_args()
    try:
        if args.verify is not None:
            print(asyncio.run(verify_document(args.source, args.verify)))
        else:
            asyncio.run(inspect_document(args.source, args.out))
    except Exception as exc:  # noqa: BLE001 - redact parser and filesystem errors.
        parser.exit(1, f"Inspection failed ({type(exc).__name__})\n")


if __name__ == "__main__":
    main()
