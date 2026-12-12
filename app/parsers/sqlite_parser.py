import sqlite3

from app.parsers.base import BaseParser
from app.parsers.utils import quote_ident


class SqliteParser(BaseParser):
    def to_postgres(self, ingestor, table_name: str, schema: str = "public"):
        con = ingestor._connect()
        safe_path = self.path.replace("'", "''")
        q_schema = quote_ident(schema)
        try:
            con.execute("INSTALL sqlite; LOAD sqlite;")
            con.execute(f"ATTACH '{safe_path}' AS src_sqlite (TYPE sqlite, READ_ONLY);")
            tables = [r[0] for r in con.execute("SHOW TABLES FROM src_sqlite;").fetchall()]
            for tbl in tables:
                dest = table_name if len(tables) == 1 else f"{table_name}_{tbl}"
                q_dest = quote_ident(dest)
                q_tbl = quote_ident(tbl)
                con.execute(f"CREATE TABLE IF NOT EXISTS pg_db.{q_schema}.{q_dest} AS SELECT * FROM src_sqlite.{q_tbl} LIMIT 0;")
                con.execute(f"INSERT INTO pg_db.{q_schema}.{q_dest} SELECT * FROM src_sqlite.{q_tbl};")
        finally:
            con.close()

    def parse(self):
        con = sqlite3.connect(f"file:{self.path}?mode=ro", uri=True)
        try:
            con.execute("PRAGMA trusted_schema = OFF")
            con.execute("PRAGMA cell_size_check = ON")
            tables = [
                r[0]
                for r in con.execute(
                    "SELECT name FROM sqlite_master WHERE type='table' AND name NOT LIKE 'sqlite_%' AND sql NOT LIKE '%VIRTUAL%'"
                ).fetchall()
            ]
            total_tables = max(1, len(tables))
            for idx, tbl in enumerate(tables):
                self.fraction = idx / total_tables
                safe_tbl = tbl.replace('"', '""')
                cur = con.execute(f'SELECT * FROM "{safe_tbl}"')
                cols = [d[0] for d in cur.description] if cur.description else []
                while rows := cur.fetchmany(10_000):
                    for row in rows:
                        rec = dict(zip(cols, row))
                        if len(tables) > 1:
                            rec["_table"] = tbl
                        yield rec
            self.fraction = 1.0
        finally:
            con.close()
