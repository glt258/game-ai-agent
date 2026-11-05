"""Packaged runtime data for Along the Street."""

import os
from functools import lru_cache
from pathlib import Path

try:
    from importlib.resources.abc import Traversable  # type: ignore[import-not-found]
except ModuleNotFoundError:  # Python 3.10
    from importlib.abc import Traversable
from importlib.resources import files

_DATA_ROOT_ENV_VAR = "ALONG_STREET_DATA_ROOT"
_RESOURCE_SUFFIXES = frozenset({".yaml", ".yml", ".md"})


def _resource_file_names(root: Traversable, prefix: str = "") -> set[str]:
    names: set[str] = set()
    for child in root.iterdir():
        name = f"{prefix}{child.name}"
        if child.is_dir():
            names.update(_resource_file_names(child, f"{name}/"))
        elif child.is_file() and Path(child.name).suffix in _RESOURCE_SUFFIXES:
            names.add(name)
    return names


@lru_cache(maxsize=1)
def _packaged_resource_file_names() -> tuple[str, ...]:
    packaged_root = files(__package__).joinpath("data")
    return tuple(sorted(_resource_file_names(packaged_root)))


def _external_data_root(configured_root: str) -> Path:
    if not configured_root.strip():
        raise ValueError(f"{_DATA_ROOT_ENV_VAR} must be a non-empty absolute directory.")

    root = Path(configured_root).expanduser()
    if not root.is_absolute():
        raise ValueError(f"{_DATA_ROOT_ENV_VAR} must be an absolute directory.")
    if not root.exists():
        raise FileNotFoundError(f"{_DATA_ROOT_ENV_VAR} does not exist.")
    if not root.is_dir():
        raise NotADirectoryError(f"{_DATA_ROOT_ENV_VAR} must point to a data directory.")

    root = root.resolve()
    missing = [
        relative_path
        for relative_path in _packaged_resource_file_names()
        if not root.joinpath(*relative_path.split("/")).is_file()
    ]
    if missing:
        missing_list = ", ".join(missing)
        raise FileNotFoundError(
            f"{_DATA_ROOT_ENV_VAR} is incomplete; missing packaged resources: {missing_list}"
        )
    return root


def data_root() -> Path | Traversable:
    """Return the configured complete data root or packaged runtime resources.

    ``ALONG_STREET_DATA_ROOT`` is an explicit local override. When configured,
    it must contain every packaged YAML/Markdown resource so consumers cannot
    silently combine an incomplete external Canon with bundled fallback data.
    """

    configured_root = os.environ.get(_DATA_ROOT_ENV_VAR)
    if configured_root is not None:
        return _external_data_root(configured_root)
    return files(__package__).joinpath("data")


def data_resource(*parts: str) -> Path | Traversable:
    """Return one configured or packaged data resource."""

    resource = data_root()
    for part in parts:
        resource = resource.joinpath(part)
    return resource


__all__ = ["data_resource", "data_root"]
