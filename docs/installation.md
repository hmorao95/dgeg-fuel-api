# Installation

Requires Python 3.12 or newer.

The package is not on PyPI yet. Clone the repository and let
[uv](https://docs.astral.sh/uv/) set up the environment:

```bash
git clone https://github.com/hmorao95/dgeg-fuel-api.git
cd dgeg-fuel-api
uv sync
```

Or add it to a uv project straight from GitHub:

```bash
uv add git+https://github.com/hmorao95/dgeg-fuel-api.git
```

`as_polars=True` needs the optional `polars` extra:

```bash
uv add "dgeg-fuel-api[polars] @ git+https://github.com/hmorao95/dgeg-fuel-api.git"
```

## No API key

The DGEG API is public and needs no key or registration.

## Building these docs

```bash
uv run --group docs sphinx-build docs docs/_build/html
```

Then open `docs/_build/html/index.html`. CI builds the site on every push and
pull request (warnings are errors) and publishes it from `main` to
<https://hmorao95.github.io/dgeg-fuel-api/>.
