"""Windows Task Scheduler integration (current user, no administrator rights, no stored password)."""
from __future__ import annotations

import getpass
import os
import subprocess
import sys
import tempfile
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path
from xml.sax.saxutils import escape

TASK_NAME = "EventUniverse-Scheduler"


class TaskError(RuntimeError):
    pass


@dataclass(frozen=True)
class TaskSpec:
    project_root: Path
    interval_minutes: int = 15
    task_name: str = TASK_NAME

    @property
    def launcher(self) -> Path:
        return self.project_root / "tools" / "scheduled_run.py"


def windowless_python() -> Path:
    """pythonw.exe next to the running interpreter (no console window every run)."""
    candidate = Path(sys.executable).with_name("pythonw.exe")
    if candidate.exists():
        return candidate
    alias = Path(os.environ.get("LOCALAPPDATA", "")) / "Microsoft" / "WindowsApps" / "pythonw.exe"
    if alias.exists():
        return alias
    raise TaskError("pythonw.exe not found next to the Python interpreter")


def task_xml(spec: TaskSpec, python: Path, user: str, start: datetime) -> str:
    if not 5 <= spec.interval_minutes <= 1440:
        raise TaskError("interval must be between 5 and 1440 minutes")
    return f"""<?xml version="1.0" encoding="UTF-16"?>
<Task version="1.2" xmlns="http://schemas.microsoft.com/windows/2004/02/mit/task">
  <RegistrationInfo>
    <Description>Event Universe local scheduler: one tick (ingestion jobs, watchdog, alerts). Shadow mode; no publishing.</Description>
  </RegistrationInfo>
  <Triggers>
    <TimeTrigger>
      <StartBoundary>{start.strftime('%Y-%m-%dT%H:%M:%S')}</StartBoundary>
      <Repetition><Interval>PT{spec.interval_minutes}M</Interval><StopAtDurationEnd>false</StopAtDurationEnd></Repetition>
      <Enabled>true</Enabled>
    </TimeTrigger>
    <LogonTrigger>
      <UserId>{escape(user)}</UserId>
      <Delay>PT2M</Delay>
      <Enabled>true</Enabled>
    </LogonTrigger>
  </Triggers>
  <Principals>
    <Principal id="Author">
      <UserId>{escape(user)}</UserId>
      <LogonType>InteractiveToken</LogonType>
      <RunLevel>LeastPrivilege</RunLevel>
    </Principal>
  </Principals>
  <Settings>
    <MultipleInstancesPolicy>IgnoreNew</MultipleInstancesPolicy>
    <DisallowStartIfOnBatteries>false</DisallowStartIfOnBatteries>
    <StopIfGoingOnBatteries>false</StopIfGoingOnBatteries>
    <StartWhenAvailable>true</StartWhenAvailable>
    <RunOnlyIfNetworkAvailable>false</RunOnlyIfNetworkAvailable>
    <AllowStartOnDemand>true</AllowStartOnDemand>
    <Enabled>true</Enabled>
    <Hidden>false</Hidden>
    <ExecutionTimeLimit>PT1H</ExecutionTimeLimit>
    <RestartOnFailure><Interval>PT5M</Interval><Count>3</Count></RestartOnFailure>
  </Settings>
  <Actions Context="Author">
    <Exec>
      <Command>{escape(str(python))}</Command>
      <Arguments>"{escape(str(spec.launcher))}"</Arguments>
      <WorkingDirectory>{escape(str(spec.project_root))}</WorkingDirectory>
    </Exec>
  </Actions>
</Task>
"""


def _schtasks(*args: str) -> str:
    completed = subprocess.run(["schtasks", *args], capture_output=True, text=True, errors="replace",
                               stdin=subprocess.DEVNULL, timeout=60)
    if completed.returncode != 0:
        raise TaskError((completed.stderr or completed.stdout).strip() or f"schtasks failed ({completed.returncode})")
    return completed.stdout


def install(spec: TaskSpec, *, start: datetime | None = None) -> str:
    if os.name != "nt":
        raise TaskError("Windows Task Scheduler is only available on Windows")
    if not spec.launcher.exists():
        raise TaskError(f"launcher missing: {spec.launcher}")
    user = os.environ.get("USERDOMAIN", "") + "\\" + getpass.getuser() if os.environ.get("USERDOMAIN") \
        else getpass.getuser()
    xml = task_xml(spec, windowless_python(), user, start or datetime.now())
    with tempfile.TemporaryDirectory() as tmp:
        path = Path(tmp) / "task.xml"
        path.write_text(xml, encoding="utf-16")
        return _schtasks("/Create", "/TN", spec.task_name, "/XML", str(path), "/F")


def uninstall(task_name: str = TASK_NAME) -> str:
    return _schtasks("/Delete", "/TN", task_name, "/F")


def set_enabled(enabled: bool, task_name: str = TASK_NAME) -> str:
    return _schtasks("/Change", "/TN", task_name, "/ENABLE" if enabled else "/DISABLE")


def run_now(task_name: str = TASK_NAME) -> str:
    return _schtasks("/Run", "/TN", task_name)


def query(task_name: str = TASK_NAME) -> dict[str, str]:
    """Key facts from `schtasks /Query /V /FO LIST` (field names depend on the Windows display language)."""
    output = _schtasks("/Query", "/TN", task_name, "/V", "/FO", "LIST")
    facts: dict[str, str] = {}
    for line in output.splitlines():
        if ":" in line:
            key, _, value = line.partition(":")
            facts.setdefault(key.strip(), value.strip())
    return facts
