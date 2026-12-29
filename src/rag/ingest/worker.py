"""One-shot parser process. Only validated text crosses the JSON boundary."""

import json
import logging
import sys

from rag.ingest.formats import (
    DocumentTooLarge,
    EncryptedDocument,
    OCRRequired,
    extract_binary,
)


def main() -> int:
    import resource

    # File sizes alone do not bound decompressed PDF streams or XML trees.
    memory = 512 * 1024 * 1024
    resource.setrlimit(resource.RLIMIT_AS, (memory, memory))
    resource.setrlimit(resource.RLIMIT_CPU, (8, 9))
    resource.setrlimit(resource.RLIMIT_CORE, (0, 0))
    logging.getLogger("pypdf").addHandler(logging.NullHandler())
    suffix, page_limit = sys.argv[1:]
    try:
        sections = extract_binary(sys.stdin.buffer.read(), suffix, int(page_limit))
        payload = json.dumps([(s.text, s.page) for s in sections], ensure_ascii=False)
        sys.stdout.buffer.write(payload.encode())
    except EncryptedDocument:
        return 2
    except OCRRequired:
        return 3
    except (DocumentTooLarge, MemoryError):
        return 4
    except Exception:  # noqa: BLE001 - never serialize third-party parser exceptions
        return 5
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
