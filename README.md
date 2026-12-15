<p align="center">
  <img src="https://raw.githubusercontent.com/MarcusGros/caddix/main/caddix.jpeg" alt="Caddix Logo" width="320" />
</p>

# Caddix

**Caddix makes working with PostgreSQL from Python simple and safe.**

You register your database once, then read and write rows with plain Python methods such as `select_all`, `insert` and `update`. Caddix takes care of connections, writes the SQL for everyday tasks safely, and never saves anything by accident. When you need the full power of SQL, you can still write it yourself.

Caddix is built on [psycopg 3](https://www.psycopg.org/psycopg3/docs/), the standard PostgreSQL driver for Python. It is not an ORM: you work with tables and rows, not with mapped classes.

---

## Why Caddix?

- **Less code**: `db.select_all('users', active=True)` instead of cursor handling and SQL strings.
- **Nothing is saved by accident**: changes are only stored when you call `commit()`. If an error happens, everything is rolled back.
- **Safe against SQL injection**: table names, column names and values are always passed safely.
- **Safe against mistakes**: `update()` and `delete()` refuse to change a whole table unless you pass `allow_all=True`.
- **Fast**: open connections are reused, and `insert_batch` loads large amounts of data with PostgreSQL's `COPY`.
- **Works in real applications**: thread-safe, works with multiple worker processes, web frameworks and PgBouncer.

---

## Installation

Requires **Python 3.10+** and a PostgreSQL server.

```bash
pip install caddix
# or
uv add caddix
```

The PostgreSQL driver `psycopg` is installed automatically.

---

## Quick start

```python
import caddix

# 1. Tell Caddix how to reach your database (once, at program start)
caddix.Setup(
    databasename='shop',
    username='shop_user',
    password='secret',
    hostname='localhost',
)

# 2. Open a session and work with your data
with caddix.DatabaseSession() as db:
    db.insert('users', name='Alice', email='alice@example.com')
    db.commit()                                   # save the change

    user = db.select_one('users', email='alice@example.com')
    print(user['name'])                           # Alice

    admins = db.select_all('users', role='admin', active=True)
```

> [!IMPORTANT]
> Changes are only saved when you call `db.commit()`. At the end of the `with` block, everything not committed is undone. This keeps half-finished changes out of your database.

Need something more complex? Write SQL with placeholders:

```python
with caddix.DatabaseSession() as db:
    top = db.execute_fetchall(
        "SELECT name, score FROM users WHERE score > %(min)s ORDER BY score DESC LIMIT 10",
        min=100,
    )
```

---

## Documentation

| Document | For |
|---|---|
| [User Guide](https://github.com/MarcusGros/caddix/blob/main/docs/USER_GUIDE.md) | Learning Caddix step by step, beginner-friendly. |
| [API Reference](https://github.com/MarcusGros/caddix/blob/main/docs/API_REFERENCE.md) | Every method with parameters, return values and errors. |
| [Architecture](https://github.com/MarcusGros/caddix/blob/main/docs/ARCHITECTURE.md) | How Caddix works internally. |
| [Developer Guide](https://github.com/MarcusGros/caddix/blob/main/docs/DEVELOPER_GUIDE.md) | Contributing, running tests, conventions. |
| [AI Context](https://github.com/MarcusGros/caddix/blob/main/docs/AI_CONTEXT.md) | Compact project facts for AI assistants and coding agents. |
| [Changelog](https://github.com/MarcusGros/caddix/blob/main/CHANGELOG.md) | What changed in each version. |

---

## Tested with

- Python 3.10 to 3.14 and PostgreSQL 16 to 18 on Linux (CI runs every combination).
- Threads and multiple processes (fork and spawn) in the test suite; gunicorn, uvicorn, Litestar and PgBouncer in manual tests.
- Windows: a manual smoke test (version 1.1.1) and the full test suite under Wine (version 1.2.1). macOS is not tested.

Details and limits: [Developer Guide](https://github.com/MarcusGros/caddix/blob/main/docs/DEVELOPER_GUIDE.md).

---

## Author and license

- **Author**: Marcus Gros
- **License**: [MIT](https://github.com/MarcusGros/caddix/blob/main/LICENSE), Copyright 2026 Marcus Gros

---

<sub>*Logo AI-generated via <a href="https://perchance.org">perchance.org</a>*</sub>
