"""Crée un compte staff/superuser à partir des variables d'environnement
DJANGO_SUPERUSER_USERNAME / DJANGO_SUPERUSER_PASSWORD / DJANGO_SUPERUSER_EMAIL,
uniquement s'il n'existe pas déjà. Idempotent : ne réinitialise jamais un compte
existant, et ne casse jamais le démarrage (toute erreur est avalée)."""
import os

from django.contrib.auth import get_user_model
from django.core.management.base import BaseCommand


class Command(BaseCommand):
    help = "Crée le compte admin depuis DJANGO_SUPERUSER_* si absent (idempotent)."

    def handle(self, *args, **options):
        username = (os.environ.get("DJANGO_SUPERUSER_USERNAME") or "").strip()
        password = os.environ.get("DJANGO_SUPERUSER_PASSWORD") or ""
        email = (os.environ.get("DJANGO_SUPERUSER_EMAIL") or "").strip()

        if not username or not password:
            self.stdout.write("ensure_admin: DJANGO_SUPERUSER_USERNAME/PASSWORD non définis — rien à faire.")
            return

        try:
            User = get_user_model()
            user, created = User.objects.get_or_create(
                username=username,
                defaults={"email": email, "is_staff": True, "is_superuser": True},
            )
            if created:
                user.set_password(password)
                user.save()
                self.stdout.write(self.style.SUCCESS(f"ensure_admin: compte '{username}' créé."))
            else:
                self.stdout.write(f"ensure_admin: compte '{username}' existe déjà — inchangé.")
        except Exception as exc:  # ne jamais empêcher le démarrage du serveur
            self.stderr.write(f"ensure_admin: ignoré ({exc!r}).")
