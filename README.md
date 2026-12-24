# Fantasy Premier League Engine [IN PROGRESS]

A tool that tells an FPL manager which transfers to make this gameweek, and when to just roll. Spec: [`docs/prd.md`](docs/prd.md).

## Backend setup

```
cd backend
python3 -m venv .venv
.venv/bin/pip install -e '.[dev]'
```

## Tests

```
cd backend
.venv/bin/pytest
.venv/bin/ruff check .
```
