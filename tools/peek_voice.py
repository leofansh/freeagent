"""看一眼：现在这套话，读起来像人还是像报表（V1.336 的取材）。"""
import sys, tempfile, pathlib
sys.path.insert(0, "src")
from datetime import datetime, timedelta
from freeagent.app import build_app
from freeagent.domain import TaskKind, WaitingKind, WaitingOn
from freeagent.services.clock import FrozenClock

tmp = pathlib.Path(tempfile.mkdtemp())
clock = FrozenClock(datetime(2026, 12, 14, 8, 30))
app = build_app(tmp / "a.db", clock=clock)
work = app.roles.create("工作", note="客户 合同 周报")
home = app.roles.create("家庭", note="孩子 学校")

t1 = app.tasks.create("给张总回电话", [work.id])
app.tasks.schedule(t1.id, clock.today())
t2 = app.tasks.create("修窗户螺丝", [home.id])
app.tasks.schedule(t2.id, clock.today())

wait = app.tasks.create("等客户法务回复合同条款", [work.id], kind=TaskKind.WAIT,
                        waiting_on=WaitingOn(WaitingKind.PERSON, "客户法务",
                                             datetime(2026, 12, 8, 9, 0)))
app.tasks.schedule(wait.id, clock.today())

rem = app.tasks.create("交物业费", [home.id], kind=TaskKind.REMINDER,
                       reminder_time=datetime(2026, 12, 14, 20, 0))
app.tasks.schedule(rem.id, clock.today())

# 上周完成一条
clock.set(datetime(2026, 12, 8, 12, 0))
done = app.tasks.create("报销打车费", [work.id])
app.tasks.complete(done.id)
clock.set(datetime(2026, 12, 14, 8, 30))

report = app.tasks.create("销售周报", [work.id])
app.tasks.start(report.id)
app.artifacts.create_draft(report.id, "销售周报 v1", "# 周报\n结论：涨了")

for q in [
    "今天有什么安排",
    "我在等什么",
    "有什么提醒",
    "我上周完成了什么",
    "这周的周报呢",
    "销售周报的进展",
    "为什么这条排第一",
]:
    r = app.chat.respond(q)
    print("=" * 60)
    print("问：", q, "  [route=%s kind=%s]" % (r.route, r.kind.value))
    print(r.text)
    if r.suggestions:
        print("  按钮：", " / ".join(r.suggestions))