import unittest
from contextlib import contextmanager

from src.storage.postgres_store import PostgresSessionStore
from src.storage.session_store import InMemorySessionStore, SessionState


class _FakeCursor:
    def __init__(self, rows=None, one=None):
        self.executed = []
        self._rows = rows or []
        self._one = one

    def __enter__(self):
        return self

    def __exit__(self, *args):
        return False

    def execute(self, sql, params=None):
        self.executed.append((sql.strip(), params))

    def fetchone(self):
        return self._one

    def fetchall(self):
        return self._rows


class _FakeConnection:
    def __init__(self, cursor):
        self._cursor = cursor
        self.commits = 0

    def cursor(self):
        return self._cursor

    def commit(self):
        self.commits += 1


class _FakePool:
    def __init__(self, conn):
        self._conn = conn

    @contextmanager
    def connection(self):
        yield self._conn


class SessionStoreTests(unittest.TestCase):
    def test_in_memory_store_save_and_cleanup(self):
        store = InMemorySessionStore()
        state = store.get_or_create("s1", "ns1", now=100.0)
        state.api_key = "sk-test"
        state.manifest["paper.txt"] = {"chunks": 2}
        store.save("s1", state)

        expired = []
        store.cleanup_expired(ttl_seconds=60, on_expire=lambda s: expired.append(s.namespace), now=200.0)
        self.assertEqual(expired, ["ns1"])

        recreated = store.get_or_create("s1", "ns1", now=210.0)
        self.assertIsNone(recreated.api_key)
        self.assertEqual(recreated.manifest, {})

    def test_in_memory_store_retains_session_when_on_expire_fails(self):
        store = InMemorySessionStore()
        state = store.get_or_create("s1", "ns1", now=100.0)
        state.manifest["paper.txt"] = {"chunks": 1}
        store.save("s1", state)

        def fail(_state):
            raise RuntimeError("Pinecone unreachable")

        store.cleanup_expired(ttl_seconds=60, on_expire=fail, now=200.0)
        retained = store.get_or_create("s1", "ns1", now=205.0)
        self.assertIn("paper.txt", retained.manifest)

    def test_postgres_store_get_or_create_and_init_schema(self):
        cursor = _FakeCursor(one=("ns1", "sk-123", {"doc.pdf": {"chunks": 3}}, 500.0))
        conn = _FakeConnection(cursor)
        store = PostgresSessionStore("postgresql://unused", pool=_FakePool(conn))

        store.init_schema()
        self.assertTrue(any("CREATE TABLE IF NOT EXISTS sessions" in sql for sql, _ in cursor.executed))

        state = store.get_or_create("s1", "ns1", now=500.0)
        self.assertIsInstance(state, SessionState)
        self.assertEqual(state.namespace, "ns1")
        self.assertEqual(state.api_key, "sk-123")
        self.assertEqual(state.manifest, {"doc.pdf": {"chunks": 3}})
        self.assertEqual(conn.commits, 2)

    def test_postgres_store_cleanup_keeps_row_if_on_expire_fails(self):
        cursor = _FakeCursor(rows=[("s1", "ns1", None, {"doc.pdf": {"chunks": 1}}, 10.0)])
        conn = _FakeConnection(cursor)
        store = PostgresSessionStore("postgresql://unused", pool=_FakePool(conn))

        def fail(_state):
            raise RuntimeError("Pinecone down")

        store.cleanup_expired(ttl_seconds=60, on_expire=fail, now=200.0)
        sqls = [sql for sql, _ in cursor.executed]
        self.assertTrue(any(sql.startswith("UPDATE sessions SET last_seen") for sql in sqls))
        self.assertFalse(any(sql.startswith("DELETE FROM sessions") for sql in sqls))

