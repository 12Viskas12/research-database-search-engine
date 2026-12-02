import os


class BaseParser:
    def __init__(self, path: str):
        self.path = path
        self.size = max(1, os.path.getsize(path)) if path and os.path.exists(path) else 1
        self.consumed = 0
        self.fraction = 0.0

    @property
    def progress(self):
        if self.fraction:
            return min(1.0, self.fraction)
        return min(1.0, self.consumed / self.size)

    def parse(self):
        """Медленный режим обратной совместимости (построчный yield dict)."""
        raise NotImplementedError

    def rows(self):
        return self.parse()

    def __iter__(self):
        return iter(self.rows())

    def to_postgres(self, ingestor, table_name: str, schema: str = "public"):
        """Быстрый режим заливки в БД. Переопределяется в DuckDB-парсерах."""
        # Fallback для Python-парсеров (PDF, DOCX, HTML): собираем чанками и льем через pyarrow -> DuckDB -> Postgres
        import pyarrow as pa

        from app.parsers.utils import quote_ident

        batch = []
        batch_size = 50_000
        con = ingestor._connect()
        q_schema = quote_ident(schema)
        q_table = quote_ident(table_name)
        created = False

        try:
            for record in self.parse():
                batch.append(record)
                if len(batch) >= batch_size:
                    arrow_tbl = pa.Table.from_pylist(batch)
                    con.register("tmp_batch", arrow_tbl)
                    if not created:
                        con.execute(f"CREATE TABLE IF NOT EXISTS pg_db.{q_schema}.{q_table} AS SELECT * FROM tmp_batch LIMIT 0;")
                        created = True
                    con.execute(f"INSERT INTO pg_db.{q_schema}.{q_table} SELECT * FROM tmp_batch;")
                    con.unregister("tmp_batch")
                    batch.clear()

            if batch:
                arrow_tbl = pa.Table.from_pylist(batch)
                con.register("tmp_batch", arrow_tbl)
                if not created:
                    con.execute(f"CREATE TABLE IF NOT EXISTS pg_db.{q_schema}.{q_table} AS SELECT * FROM tmp_batch LIMIT 0;")
                con.execute(f"INSERT INTO pg_db.{q_schema}.{q_table} SELECT * FROM tmp_batch;")
                con.unregister("tmp_batch")
        finally:
            con.close()
