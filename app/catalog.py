"""Small transactional manifest/job catalog; vectors live in Qdrant."""
import json
import sqlite3
from datetime import datetime
from pathlib import Path
import uuid


class Catalog:
    def __init__(self, path):
        self.path = Path(path)
        self.path.parent.mkdir(parents=True, exist_ok=True)
        with sqlite3.connect(self.path) as c:
            c.executescript('''CREATE TABLE IF NOT EXISTS jobs(id TEXT PRIMARY KEY,started TEXT,finished TEXT,status TEXT,details TEXT);
                CREATE TABLE IF NOT EXISTS snapshots(snapshot TEXT PRIMARY KEY,created TEXT,metadata TEXT);
                CREATE TABLE IF NOT EXISTS documents(snapshot TEXT,doc_id TEXT,metadata TEXT,PRIMARY KEY(snapshot,doc_id));''')

    def begin(self):
        identity = uuid.uuid4().hex
        with sqlite3.connect(self.path) as c:
            c.execute('INSERT INTO jobs VALUES(?,?,NULL,?,?)',(identity,datetime.now().astimezone().isoformat(),'running','{}'))
        return identity

    def finish(self, job, status, details, manifest=None, index_meta=None):
        with sqlite3.connect(self.path) as c:
            c.execute('UPDATE jobs SET finished=?,status=?,details=? WHERE id=?',
                      (datetime.now().astimezone().isoformat(),status,json.dumps(details,ensure_ascii=False),job))
            if manifest and index_meta:
                snapshot = index_meta['snapshot']
                c.execute('INSERT OR REPLACE INTO snapshots VALUES(?,?,?)',(snapshot,datetime.now().astimezone().isoformat(),json.dumps(index_meta,ensure_ascii=False)))
                for doc in manifest['documents']:
                    c.execute('INSERT OR REPLACE INTO documents VALUES(?,?,?)',(snapshot,doc['doc_id'],json.dumps(doc,ensure_ascii=False)))

    def jobs(self, limit=20):
        with sqlite3.connect(self.path) as c:
            c.row_factory = sqlite3.Row
            return [dict(r) for r in c.execute('SELECT * FROM jobs ORDER BY started DESC LIMIT ?', (limit,))]
