"""Tasks of closed projects never read as overdue.

Regression: a project paused before its tasks got dates (or before parking
existed) kept dated open tasks, and Loop / the MCP summary counted them as
"vencidas" even though Today hides them.
"""

from __future__ import annotations

import datetime as dt
import importlib
import uuid

import pytest
from django.apps import apps as django_apps
from django.utils import timezone

from core.analytics import AnalyticsRange, compute_analytics
from core.assistant.tools.read import _list_tasks
from core.models import Project, ProjectStatus, Task
from core.services.summary import get_dashboard_summary


@pytest.fixture
def user_id() -> uuid.UUID:
    return uuid.uuid4()


def _seed(user_id):
    past = timezone.now() - dt.timedelta(days=3)
    live = Project.objects.create(user_id=user_id, name="live", status=ProjectStatus.ACTIVE)
    paused = Project.objects.create(user_id=user_id, name="paused", status=ProjectStatus.PAUSED)
    Task.objects.create(user_id=user_id, project=live, title="live overdue", due_date=past)
    Task.objects.create(user_id=user_id, project=None, title="loose overdue", due_date=past)
    parked = Task.objects.create(
        user_id=user_id, project=paused, title="paused overdue", due_date=past
    )
    return parked, past


@pytest.mark.django_db
def test_summary_skips_closed_project_tasks(user_id):
    _seed(user_id)
    s = get_dashboard_summary(user_id)
    assert s.overdue_tasks == 2
    assert s.open_tasks == 3  # still open, just not on today's plate


@pytest.mark.django_db
def test_list_tasks_daily_view_drops_closed_projects(user_id):
    _seed(user_id)
    every = _list_tasks(user_id, {"done": False})
    daily = _list_tasks(user_id, {"done": False, "daily_view": True})
    assert len(every["tasks"]) == 3
    assert {t["title"] for t in daily["tasks"]} == {"live overdue", "loose overdue"}


@pytest.mark.django_db
def test_analytics_backlog_skips_closed_project_tasks(user_id):
    _seed(user_id)
    r = compute_analytics(user_id, AnalyticsRange.LAST_30_DAYS)
    assert r.backlog.overdue_tasks == 2


@pytest.mark.django_db
def test_backfill_parks_dated_tasks_of_closed_projects(user_id):
    parked, past = _seed(user_id)
    mod = importlib.import_module("core.migrations.0045_park_closed_project_tasks")
    mod.park(django_apps, None)
    parked.refresh_from_db()
    assert parked.due_date is None
    assert parked.parked_due_date == past
    # Live and loose tasks untouched.
    assert Task.objects.filter(user_id=user_id, due_date__isnull=False).count() == 2
