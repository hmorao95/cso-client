# Installation

Requires Python 3.12 or newer.

```bash
uv add cso-client
# or
pip install cso-client
```

To work on the package itself, clone it and let uv create the environment:

```bash
git clone https://github.com/hmorao95/cso-client.git
cd cso-client
uv sync
uv run cso search consumer price index
```

## Optional extras

`as_polars=True` needs [polars](https://pola.rs/), an optional extra:

```bash
uv add "cso-client[polars]"
# or
pip install "cso-client[polars]"
```

`pyarrow` (Parquet export) is a regular dependency; Excel export uses
`openpyxl`, which comes with `wrapkit`.

## No API key

The CSO's PxStat API is public: no key or other secret is needed, for live
use or for the test suite.

## Building these docs

```bash
uv run --group docs sphinx-build docs docs/_build/html
```

Then open `docs/_build/html/index.html`.
