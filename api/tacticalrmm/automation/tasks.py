from tacticalrmm.celery import app


@app.task
def run_win_policy_autotasks_task(task: int) -> str:
    from autotasks.models import AutomatedTask

    try:
        policy_task = AutomatedTask.objects.get(pk=task)
    except AutomatedTask.DoesNotExist:
        return "AutomatedTask not found"

    if not policy_task.policy:
        return "AutomatedTask must be a policy"

    # get related agents from policy
    for agent in policy_task.policy.related_agents():
        policy_task.run_win_task(agent)

    return "ok"


@app.task(ignore_result=True)
def send_job(pk):
    from .jobs import dispatch

    dispatch(pk)


@app.task(ignore_result=True)
def advance_rotation(pk):
    import logging
    from datetime import timedelta

    from django.utils import timezone

    from agents.models import ManagedRotation
    from agents.rotation import advance

    try:
        advance(pk)
    except Exception as exc:
        # Never serialize transport payloads, exceptions or vault material.
        logging.getLogger(__name__).warning(
            "Rotation %s pending (%s)", pk, type(exc).__name__
        )
        ManagedRotation.objects.filter(pk=pk).exclude(phase="idle").update(
            retry_at=timezone.now() + timedelta(minutes=3)
        )


@app.task(ignore_result=True)
def process_due(agent_pk=None):
    from django.db.models import Q
    from django.utils import timezone

    from agents.models import ManagedRotation

    from .jobs import sweep

    now = timezone.now()
    due = ManagedRotation.objects.filter(Q(due__lte=now) | ~Q(phase="idle"))
    if agent_pk:
        due = due.filter(agent_id=agent_pk)
        due.update(retry_at=None)
    for pk in due.filter(Q(retry_at=None) | Q(retry_at__lte=now)).values_list(
        "pk", flat=True
    ):
        advance_rotation.apply_async(args=(pk,), expires=55)
    sweep(agent_pk)
