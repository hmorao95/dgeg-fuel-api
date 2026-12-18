# Installation

Requires Python 3.12 or newer.

Install it from [PyPI](https://pypi.org/project/dgeg-fuel-api/) into a
[uv](https://docs.astral.sh/uv/) project, or with pip:

```bash
uv add dgeg-fuel-api
# or
pip install dgeg-fuel-api
```

`as_polars=True` needs the optional `polars` extra:

```bash
uv add "dgeg-fuel-api[polars]"
# or
pip install "dgeg-fuel-api[polars]"
```

To work on the code, clone the repository and let uv set up the environment:

```bash
git clone https://github.com/hmorao95/dgeg-fuel-api.git
cd dgeg-fuel-api
uv sync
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
