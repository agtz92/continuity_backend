"""Aparca las fechas de tareas abiertas de proyectos ya cerrados.

`set_status` aparca (snapshot en `parked_due_*` + borra `due_*`) solo en el
cruce vivo -> pausado/matado/archivado. Las tareas que recibieron fecha DESPUÉS
de ese cruce (o de proyectos cerrados antes de la 0031) quedaron con fecha y se
leían como vencidas en el resumen de Loop y del conector MCP. Esto las aparca
una vez, igual que `park_project_tasks`; al reactivar el proyecto la app ya
ofrece restaurar las fechas.
"""

from django.db import migrations

PARKING_STATUSES = ["paused", "killed", "archived"]


def park(apps, schema_editor):
    Task = apps.get_model("core", "Task")
    qs = Task.objects.filter(
        done=False,
        due_date__isnull=False,
        project__status__in=PARKING_STATUSES,
    )
    for task in qs.iterator():
        task.parked_due_date = task.due_date
        task.parked_due_time = task.due_time
        task.due_date = None
        task.due_time = None
        task.calendar_event_id = ""
        task.save(
            update_fields=[
                "parked_due_date",
                "parked_due_time",
                "due_date",
                "due_time",
                "calendar_event_id",
            ]
        )


class Migration(migrations.Migration):
    dependencies = [("core", "0044_mcp_personal_token")]

    operations = [migrations.RunPython(park, migrations.RunPython.noop)]
