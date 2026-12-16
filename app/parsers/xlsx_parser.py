from app.parsers.base import BaseParser
from app.parsers.utils import check_zip_container, quote_ident, safe_duckdb_connect


class XlsxParser(BaseParser):
    def _duck_query(self) -> str:
        safe_path = self.path.replace("'", "''")
        return f"SELECT * FROM read_xlsx('{safe_path}', all_varchar=true)"

    def to_postgres(self, ingestor, table_name: str, schema: str = "public"):
        check_zip_container(self.path)
        con = ingestor._connect()
        q_schema = quote_ident(schema)
        q_table = quote_ident(table_name)
        try:
            con.execute("INSTALL excel; LOAD excel;")
            q = self._duck_query()
            con.execute(f"CREATE TABLE IF NOT EXISTS pg_db.{q_schema}.{q_table} AS SELECT * FROM ({q}) LIMIT 0;")
            con.execute(f"INSERT INTO pg_db.{q_schema}.{q_table} {q};")
        except Exception:
            # Fallback на потоковый openpyxl через BaseParser.to_postgres
            super().to_postgres(ingestor, table_name, schema)
        finally:
            con.close()

    def parse(self):
        check_zip_container(self.path)
        con = None
        try:
            con = safe_duckdb_connect(lock_external=False)
            con.execute("LOAD excel;")
            con.execute("SET enable_external_access = false;")
            cursor = con.execute(self._duck_query())
            cols = [d[0] for d in cursor.description]
            while rows := cursor.fetchmany(10_000):
                for r in rows:
                    yield dict(zip(cols, r))
            return
        except Exception:
            pass
        finally:
            if con is not None:
                con.close()
        yield from self._fallback_openpyxl()

    def _fallback_openpyxl(self):
        import openpyxl

        wb = openpyxl.load_workbook(self.path, read_only=True, data_only=True)
        try:
            for sheet in wb.worksheets:
                rows_iter = sheet.iter_rows(values_only=True)
                header = None
                for row in rows_iter:
                    if not row:
                        continue
                    row = row[:256]
                    if not any(v is not None and str(v).strip() != "" for v in row):
                        continue
                    if header is None:
                        header = [str(h).strip() if h is not None and str(h).strip() else f"col{i + 1}" for i, h in enumerate(row)]
                        continue
                    yield {
                        (header[i] if i < len(header) else f"col{i + 1}"): ("" if v is None else str(v))
                        for i, v in enumerate(row)
                    }
        finally:
            wb.close()