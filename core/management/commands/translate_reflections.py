"""Fill the missing language of stored graveyard reflections and patterns.

Texts written before both languages were kept exist in one language only. This
calls the model (two short calls per text), so it is run deliberately and for
one user at a time, never from a migration.

    python manage.py translate_reflections <user_id> --dry-run
    python manage.py translate_reflections <user_id>
"""

from __future__ import annotations

import uuid

from django.core.management.base import BaseCommand

from core.models import GraveyardInsight, Project
from core.services.autopsy import translate_existing


class Command(BaseCommand):
    help = "Translate one user's stored graveyard reflections into every app language."

    def add_arguments(self, parser):
        parser.add_argument("user_id", type=uuid.UUID)
        parser.add_argument("--dry-run", action="store_true", help="Only count the texts.")

    def handle(self, *args, **options):
        uid = options["user_id"]
        if options["dry_run"]:
            n = Project.objects.filter(user_id=uid).exclude(killed_ai_reflection="").count()
            n += GraveyardInsight.objects.filter(user_id=uid).exclude(body="").count()
            self.stdout.write(f"{n} stored text(s). Dry run: nothing written.")
            return
        self.stdout.write(f"{translate_existing(uid)} text(s) updated.")
