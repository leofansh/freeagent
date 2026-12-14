"""把真库（~/.freeagent/agent.db）里今天的对话流水打出来 —— 人工测试复盘用。"""
import os
import sqlite3
from pathlib import Path

path = Path(os.path.expanduser("~/.freeagent/agent.db"))
print("db:", path, path.exists())
conn = sqlite3.connect(f"file:{path}?mode=ro", uri=True)
cols = [r[1] for r in conn.execute("PRAGMA table_info(conversation_turns)")]
print("turns cols:", cols)
rows = conn.execute(
    "SELECT t.* FROM conversation_turns t JOIN conversations c ON t.conversation_id=c.id "
    "WHERE c.channel='feishu' ORDER BY t.seq DESC LIMIT 60"
).fetchall()
for row in reversed(rows):
    d = dict(zip(cols, row))
    who = d.get("role") or d.get("who")
    print(f"[{d.get('created_at') or d.get('ts')}] {who}: {(d.get('text') or '')[:400]}")
