"""Python 3.11+, stdlib only. A single-host crash recovery experiment."""
import json
import sqlite3
import tempfile
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path


def connect(path):
    db = sqlite3.connect(path, timeout=10, isolation_level=None)
    db.row_factory = sqlite3.Row
    return db


def initialize(path):
    with connect(path) as db:
        db.executescript("""
        PRAGMA journal_mode=WAL;
        CREATE TABLE tasks (
          id TEXT PRIMARY KEY, state TEXT NOT NULL, version INTEGER NOT NULL,
          lease_until REAL, context TEXT NOT NULL
        );
        CREATE TABLE events (
          task_id TEXT NOT NULL, version INTEGER NOT NULL, kind TEXT NOT NULL,
          PRIMARY KEY(task_id, version)
        );
        CREATE TABLE effects (
          effect_key TEXT PRIMARY KEY, result TEXT NOT NULL
        );
        INSERT INTO tasks VALUES ('report-1', 'READY', 0, NULL,
          '{"schema_version":1,"goal":"write report","input_ref":"input:v1"}');
        """)


def claim(path, now, ttl=10):
    db = connect(path)
    try:
        db.execute("BEGIN IMMEDIATE")
        row = db.execute("""SELECT * FROM tasks WHERE state='READY'
          OR (state='RUNNING' AND lease_until <= ?) LIMIT 1""", (now,)).fetchone()
        if row is None:
            db.commit()
            return None
        token = row['version'] + 1
        db.execute("""UPDATE tasks SET state='RUNNING', version=?, lease_until=?
          WHERE id=?""", (token, now + ttl, row['id']))
        db.execute("INSERT INTO events VALUES (?, ?, 'CLAIMED')", (row['id'], token))
        db.commit()
        return row['id'], token, json.loads(row['context'])
    finally:
        db.close()


def external_tool(path, effect_key):
    # 模拟支持幂等键的接收端；真实服务必须在自己的事务中完成去重和副作用。
    with connect(path) as db:
        db.execute("INSERT OR IGNORE INTO effects VALUES (?, 'artifact:v1')", (effect_key,))
        return db.execute("SELECT result FROM effects WHERE effect_key=?", (effect_key,)).fetchone()[0]


def complete(path, task_id, token, now, result):
    db = connect(path)
    try:
        db.execute("BEGIN IMMEDIATE")
        row = db.execute("SELECT context FROM tasks WHERE id=?", (task_id,)).fetchone()
        context = json.loads(row['context'])
        context['output_ref'] = result
        changed = db.execute("""UPDATE tasks SET state='SUCCEEDED', version=version+1,
          lease_until=NULL, context=? WHERE id=? AND version=? AND state='RUNNING'
          AND lease_until > ?""", (json.dumps(context), task_id, token, now)).rowcount
        if changed:
            db.execute("INSERT INTO events VALUES (?, ?, 'SUCCEEDED')", (task_id, token + 1))
        db.commit()
        return changed == 1
    finally:
        db.close()


def main():
    with tempfile.TemporaryDirectory() as directory:
        path = str(Path(directory) / 'state.db')
        initialize(path)
        with ThreadPoolExecutor(max_workers=8) as pool:
            claims = list(pool.map(lambda _: claim(path, 100), range(8)))
        winners = [c for c in claims if c is not None]
        assert len(winners) == 1
        task_id, old_token, context = winners[0]
        assert context['schema_version'] == 1
        result = external_tool(path, f'{task_id}:publish:v1')
        # 故障注入：工具成功后 Worker 消失，未调用 complete。
        task_id, new_token, _ = claim(path, 111)
        assert new_token > old_token
        assert not complete(path, task_id, old_token, 112, result)
        result = external_tool(path, f'{task_id}:publish:v1')
        assert complete(path, task_id, new_token, 112, result)
        assert not complete(path, task_id, new_token, 113, result)
        with connect(path) as db:
            assert db.execute('SELECT COUNT(*) FROM effects').fetchone()[0] == 1
            assert db.execute('SELECT state FROM tasks').fetchone()[0] == 'SUCCEEDED'
            assert db.execute('SELECT COUNT(*) FROM events').fetchone()[0] == 3
        print('PASS: single claimant, recovery, stale write rejection, idempotent effect')


if __name__ == '__main__':
    main()
