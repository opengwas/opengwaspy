# Install

opengwaspy needs Python 3.10 or later.

It is not yet on PyPI. Until the first release, install it from GitHub:

```bash
pip install "opengwaspy @ git+https://github.com/opengwas/opengwaspy"
```

or, with [uv](https://docs.astral.sh/uv/):

```bash
uv add "opengwaspy @ git+https://github.com/opengwas/opengwaspy"
```

It depends on [httpx](https://www.python-httpx.org/) and [pandas](https://pandas.pydata.org/).

## Credentials

Sign in to the OpenGWAS Gateway once. This opens your OpenGWAS profile, where you make a token to paste back:

```bash
opengwaspy login
```

See [Authentication](guide/authentication.md) for saving the token in one project, every setting, and developer keys. Then try the [Quickstart](quickstart.md).
