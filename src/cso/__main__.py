"""This module runs the ``cso`` command-line interface with ``python -m cso``."""

from __future__ import annotations  # For postponed evaluation of annotations

from cso.cli import cli  # For the console script's entry point

if __name__ == "__main__":
    cli()
