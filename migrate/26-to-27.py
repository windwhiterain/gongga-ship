#!/usr/bin/env -S uv run --no-project python
"""Take a gongga home from version 26 to version 27.

Version 27 keeps a model's argument aliases in the model's own space: the
`model` column holds the model's own id, not the `provider/model` spelling the
row was registered under, so every route that sells one model shares its
aliases. A row registered as `provider/model_name` is rekeyed to `model_name`:
the provider is dropped, which is all this step can know without the roster. A
route whose wire name is not the model's own id keeps a key no route matches;
such a row annotates and translates nothing until it is registered again.
"""

import argparse
import sqlite3
import sys
from pathlib import Path


def migrate(conn):
    columns = {row[1] for row in conn.execute("pragma table_info(model_aliases)")}
    if not columns:
        print("26-to-27: no model_aliases table yet")
        return
    rows = conn.execute(
        "SELECT model, tool, parameter, alias FROM model_aliases ORDER BY model, tool, parameter"
    ).fetchall()
    prefixed = [row for row in rows if "/" in row[0]]
    if not prefixed:
        print("26-to-27: model aliases already hold model ids")
        return
    # One transaction, so a failure leaves every row under the key it had.
    for model, tool, parameter, alias in prefixed:
        conn.execute(
            "DELETE FROM model_aliases WHERE model = ? AND tool = ? AND parameter = ?",
            (model, tool, parameter),
        )
    for model, tool, parameter, alias in prefixed:
        bare = model.split("/", 1)[1]
        conn.execute(
            "INSERT OR REPLACE INTO model_aliases (model, tool, parameter, alias) VALUES (?, ?, ?, ?)",
            (bare, tool, parameter, alias),
        )
    print(f"26-to-27: rekeyed {len(prefixed)} model alias row(s) to the model's own id")


def main():
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--home", required=True)
    parser.add_argument("--db", required=True)
    args = parser.parse_args()
    conn = sqlite3.connect(str(Path(args.db)))
    try:
        with conn:
            migrate(conn)
    finally:
        conn.close()
    return 0


if __name__ == "__main__":
    sys.exit(main())
