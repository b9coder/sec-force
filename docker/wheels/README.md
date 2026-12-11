# Local Python wheels

Put `.whl` files here (for example a SQLAlchemy wheel your network only provides as a file). Every Python image build
installs these wheels in place of the index's copy of the same package; set `PYPI_NO_INDEX=true` in `.env` to install from this
folder only (offline builds). Wheels are not committed.

The images run Linux, Python 3.13: a wheel must be `py3-none-any` (pure Python) or built for
`cp313-...-manylinux..._x86_64` (or `_aarch64` on ARM machines), not the Windows or macOS one. SQLAlchemy publishes a
`py3-none-any` wheel, e.g. `sqlalchemy-2.1.9-py3-none-any.whl`; the version must match `shared/python/requirements.txt`.
