# -*- coding: utf-8 -*-
"""V1.404 离线验收：今天就得交的那一句，自己说得出口。"""

import os
import tempfile
from datetime import datetime

from freeagent.app import build_app
from freeagent.services.clock import FrozenClock
from freeagent.services.upfront import upfront_line

db = os.path.join(tempfile.mkdtemp(), "agent.db")
clock = FrozenClock(datetime(2026, 12, 18, 9, 0))
app = build_app(db, clock=clock)
role = app.roles.create("工作")

print("空书 ->", repr(upfront_line(app)))

task = app.tasks.create("把报价单发给财务", [role.id])
app.tasks.set_due_time(task.id, datetime(2026, 12, 18, 23, 59))
print("今天要交 ->", upfront_line(app))

print("同一天第二遍 ->", repr(upfront_line(app)))

clock.advance(days=1)
print("第二天（晚了）->", upfront_line(app))
app.close()