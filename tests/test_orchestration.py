from datetime import datetime
from shengshu_bot.orchestration.config import parse_automation_config
from shengshu_bot.orchestration.scheduler import Scheduler
from shengshu_bot.orchestration.arbiter import RuntimeArbiter
from shengshu_bot.runtime import PreemptionToken,TaskResult,TaskStatus

def test_once_order_disabled_failure_and_home_gate():
    profile=parse_automation_config({'schema_version':1,'profiles':{'default':{'mode':'once','routine':[{'task':'a','order':2},{'task':'b','order':1},{'task':'off','enabled':False}]}}}).profiles['default']
    seen=[]
    def run(task,deadline):
        seen.append(task)
        return TaskResult(TaskStatus.FAILED if task=='b' else TaskStatus.SUCCESS,'result',home_verified=True)
    scheduler=Scheduler(profile,run,RuntimeArbiter(PreemptionToken()))
    assert scheduler.run_once() and scheduler.run_once()
    assert not scheduler.run_once()
    assert seen==['b','a']
    broken=Scheduler(profile,lambda *_:TaskResult(TaskStatus.FAILED,'not home',home_verified=False),RuntimeArbiter(PreemptionToken()))
    assert broken.run_once()
    assert not broken.run_once()

def test_continuous_rounds_cooldown_and_legacy_success_compatibility():
    from shengshu_bot.orchestration.clock import FakeRuntimeClock
    base={'schema_version':1,'profiles':{'default':{'mode':'continuous','default_retry_seconds':10,'routine':[{'task':'a'},{'task':'b'}]}}}
    profile=parse_automation_config(base).profiles['default'];clock=FakeRuntimeClock(datetime(2026,8,31,7,0));seen=[]
    scheduler=Scheduler(profile,lambda task,_:(seen.append(task) or TaskResult(TaskStatus.FAILED if task=='a' else TaskStatus.SUCCESS,'',home_verified=True)),RuntimeArbiter(PreemptionToken()),clock=clock)
    assert scheduler.run_once() and scheduler.run_once() and not scheduler.run_once()
    clock.advance(10)
    assert scheduler.run_once() and scheduler.run_once()
    assert seen==['a','b','a','b']
    del base['profiles']['default']['mode']
    legacy=Scheduler(parse_automation_config(base).profiles['default'],lambda *_:TaskResult(TaskStatus.SUCCESS,''),RuntimeArbiter(PreemptionToken()),clock=clock)
    assert legacy.run_once() and legacy.run_once() and not legacy.run_once()

def test_scheduled_window_missed_at_boundary_without_preemption():
    from shengshu_bot.orchestration.clock import FakeRuntimeClock
    raw={'schema_version':1,'profiles':{'default':{'routine':[],'scheduled':[{'id':'timed','task':'task','windows':[{'start':'07:01','end':'07:02'}]}]}}}
    clock=FakeRuntimeClock(datetime(2026,8,31,7,0));token=PreemptionToken();seen=[]
    scheduler=Scheduler(parse_automation_config(raw).profiles['default'],lambda *args:seen.append(args),RuntimeArbiter(token),clock=clock)
    clock.advance(180)
    assert not scheduler.run_once() and not seen and not token.pending()
    assert any(e.kind=='schedule-missed' for e in scheduler.state.snapshot().events)
