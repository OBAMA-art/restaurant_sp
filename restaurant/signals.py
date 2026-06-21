from django.db.models.signals import post_save
from django.dispatch import receiver
from django.db import transaction
from django.db.models import F
from .models import Order, Ingredient


def _apply_stock_delta(order, sign):
    """Ajoute (sign=+1) ou retire (sign=-1) du stock les ingrédients de la commande.

    Chaque ajustement est un UPDATE atomique avec F(), donc sans course
    read-modify-write et sans dépendre de select_for_update (inopérant sur SQLite).
    """
    for item in order.items.all():
        # Rendement FIGÉ à la commande : la restitution rend exactement ce qui a
        # été déduit, même si le rendement du plat a changé entre-temps.
        yield_ = item.recipe_yield_at_purchase or 1
        for recipe in item.menu_item.ingredients_needed.all():
            per_plate = recipe.quantity_required / yield_
            delta = per_plate * item.quantity * sign
            Ingredient.objects.filter(pk=recipe.ingredient_id).update(
                stock_quantity=F('stock_quantity') + delta
            )


@receiver(post_save, sender=Order)
def update_stock_on_order_ready(sender, instance, **kwargs):
    # Déduit le stock quand la commande passe en READY sans l'avoir déjà été
    # (ex. commande créée dans l'admin, hors checkout).
    if instance.status != 'READY' or instance.stock_deducted:
        return
    with transaction.atomic():
        # « Claim » atomique : un seul appel peut basculer le drapeau, ce qui
        # garantit une déduction unique même sans verrou de ligne. update() ne
        # déclenche pas de signal -> pas de récursion.
        claimed = Order.objects.filter(pk=instance.pk, stock_deducted=False).update(stock_deducted=True)
        if claimed:
            _apply_stock_delta(instance, sign=-1)


@receiver(post_save, sender=Order)
def restore_stock_on_cancel(sender, instance, **kwargs):
    # Restitue le stock quand la commande est annulée. Le drapeau repasse à False
    # via un claim atomique. La transition CANCELLED -> autre est interdite côté
    # vue (update_order_status), ce qui évite toute re-déduction ultérieure.
    if instance.status != 'CANCELLED' or not instance.stock_deducted:
        return
    with transaction.atomic():
        claimed = Order.objects.filter(
            pk=instance.pk, status='CANCELLED', stock_deducted=True,
        ).update(stock_deducted=False)
        if claimed:
            _apply_stock_delta(instance, sign=+1)


@receiver(post_save, sender=Order)
def notify_status_change(sender, instance, **kwargs):
    if not kwargs.get('created', False):
        print(f"NOTIFICATION: La commande #{instance.id} est maintenant: {instance.get_status_display()}")
