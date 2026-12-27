"""YAML load and dump through PyYAML's libyaml bindings when they are
installed, else the pure-Python safe loader and dumper.

The C loader parses a shipped config about ten times faster than the pure
Python one. Both produce the same data: `load` is `yaml.safe_load` with a
faster scanner, and `dump` is `yaml.dump` restricted to the safe representer
(plain Python data: dicts, lists, scalars, dates), which is all the project
ever writes.
"""

from __future__ import annotations

from typing import Any

import yaml

_Loader = getattr(yaml, "CSafeLoader", yaml.SafeLoader)
_Dumper = getattr(yaml, "CSafeDumper", yaml.SafeDumper)


def load(text: str | bytes) -> Any:
    """Parse one YAML document safely (same result as `yaml.safe_load`)."""
    return yaml.load(text, Loader=_Loader)


def dump(data: Any, **kwargs: Any) -> str:
    """Serialize plain data to YAML text (same text as `yaml.safe_dump`)."""
    kwargs.setdefault("Dumper", _Dumper)
    return yaml.dump(data, **kwargs)
