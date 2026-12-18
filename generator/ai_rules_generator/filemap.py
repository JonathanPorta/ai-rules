"""The in-memory expected file map and its entry types.

A file map is an ordered mapping of consumer-relative POSIX paths to one of:

* ``FileEntry``  -- a file the generator owns entirely
* ``BlockEntry`` -- a managed region inside a user-owned file
* ``LinkEntry``  -- a symlink with a literal relative target

It carries no absolute path, timestamp, host name or provenance, so the same
inputs render identical bytes in any directory.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Dict, Optional, Union

BEGIN_TEMPLATE = '<!-- ai-rules:generated:begin id="{id}" -->'
END_TEMPLATE = '<!-- ai-rules:generated:end id="{id}" -->'


def begin_marker(block_id: str) -> str:
    return BEGIN_TEMPLATE.format(id=block_id)


def end_marker(block_id: str) -> str:
    return END_TEMPLATE.format(id=block_id)


@dataclass(frozen=True)
class FileEntry:
    content: bytes
    mode: int = 0o644
    kind: str = "file"


@dataclass(frozen=True)
class BlockEntry:
    block_id: str
    content: str
    new_file_prefix: str = ""
    legacy_template: Optional[str] = None
    kind: str = "block"


@dataclass(frozen=True)
class LinkEntry:
    target: str
    fallback_copy_of: Optional[str] = None
    kind: str = "symlink"


Entry = Union[FileEntry, BlockEntry, LinkEntry]
FileMap = Dict[str, Entry]


def render_block_text(entry: BlockEntry) -> str:
    """The exact bytes (as text) of a managed region: markers plus content."""
    body = entry.content if entry.content.endswith("\n") else entry.content + "\n"
    return begin_marker(entry.block_id) + "\n" + body + end_marker(entry.block_id) + "\n"
