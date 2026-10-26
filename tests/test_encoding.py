"""Every text read or write in the pipeline names its encoding.

Without one, Python uses the platform default: UTF-8 on Linux and macOS, the
system codepage on Windows, where a Greek letter in a paper broke `make update`.
"""

import re
from pathlib import Path

_CALL = re.compile(r"(read_text|write_text|\.open)\(")
_SOURCES = [p for folder in ("panda_db", "chainlit_tool")
            for p in (Path(__file__).resolve().parent.parent / folder).glob("*.py")]


def test_every_text_io_call_names_utf8():
    offenders = [
        f"{path.name}:{n}: {line.strip()}"
        for path in _SOURCES
        for n, line in enumerate(path.read_text(encoding="utf-8").splitlines(), 1)
        if _CALL.search(line) and "encoding=" not in line
    ]
    assert not offenders, "\n".join(offenders)
