import datetime
from collections import defaultdict
from decimal import Decimal

from django.shortcuts import render, redirect, get_object_or_404
from django.contrib.auth import login as auth_login
from django.contrib.auth.decorators import login_required
from django.contrib import messages
from django.core.exceptions import ValidationError
from django.conf import settings
from django.db import transaction, IntegrityError
from django.db.models import F, Sum, Count, DecimalField
from django.db.models.functions import TruncDate
from django.http import JsonResponse, HttpResponse
from django.utils import timezone
from django.utils.translation import gettext_lazy as _
from django.views.decorators.http import require_POST

from .models import (
    Menu, Category, Reservation, Order, Table, OrderItem, Ingredient,
    Marche, MarcheDepense, MarcheReste, Vente, CourseItem,
)
from .forms import ClientSignupForm

# Heures d'ouverture de la cuisine.
OPENING_TIME = datetime.time(8, 0)
CLOSING_TIME = datetime.time(22, 30)


class _InsufficientStock(Exception):
    """Levée pour annuler (rollback) un checkout quand un ingrédient manque."""

    def __init__(self, ingredient_name):
        super().__init__(ingredient_name)
        self.ingredient_name = ingredient_name


def home(request):
    return render(request, 'restaurant/home.html')


def register(request):
    """Inscription publique d'un client, puis connexion automatique."""
    if request.user.is_authenticated:
        return redirect('home')

    if request.method == "POST":
        form = ClientSignupForm(request.POST)
        if form.is_valid():
            user = form.save()
            auth_login(request, user)
            messages.success(request, _("Bienvenue ! Votre compte a été créé."))
            return redirect('home')
    else:
        form = ClientSignupForm()

    return render(request, 'registration/register.html', {'form': form})


def menu_view(request):
    categories = Category.objects.all()
    menu_items = Menu.objects.filter(is_available=True)
    return render(request, 'restaurant/menu.html', {'categories': categories, 'menu_items': menu_items})


# ---------------------------------------------------------------------------
# Panier (session)
# ---------------------------------------------------------------------------

def _add_to_session_cart(request, menu_item):
    """Ajoute un article au panier de session et renvoie le panier mis à jour."""
    cart = request.session.get('cart', {})
    key = str(menu_item.id)
    if key in cart:
        cart[key]['quantity'] += 1
    else:
        cart[key] = {'name': menu_item.name, 'price': str(menu_item.price), 'quantity': 1}
    request.session['cart'] = cart
    return cart


@require_POST
def add_to_cart_ajax(request, item_id):
    menu_item = get_object_or_404(Menu, id=item_id)
    cart = _add_to_session_cart(request, menu_item)
    total_items = sum(item['quantity'] for item in cart.values())
    return JsonResponse({
        'status': 'success',
        'message': f"{menu_item.name} ajouté à ma commande.",
        'total_items': total_items,
        'item_name': menu_item.name,
    })


@require_POST
def add_to_cart(request, item_id):
    # Variante classique (sans AJAX) : ajoute puis redirige vers le menu.
    menu_item = get_object_or_404(Menu, id=item_id)
    _add_to_session_cart(request, menu_item)
    messages.success(request, f"{menu_item.name} ajouté au panier.")
    return redirect('menu')


def cart_status(request):
    """Petit endpoint JSON utilisé par le menu pour afficher le compteur du panier."""
    cart = request.session.get('cart', {})
    total_items = sum(item['quantity'] for item in cart.values())
    return JsonResponse({'total_items': total_items})


def view_cart(request):
    cart = request.session.get('cart', {})
    display = {}
    total = Decimal('0')
    for item_id, item in cart.items():
        unit_price = Decimal(item['price'])
        line_total = unit_price * item['quantity']
        total += line_total
        # On rend le prix unitaire en Decimal pour qu'il soit localisé (séparateur
        # de milliers) comme les totaux et le menu, au lieu d'une string brute.
        display[item_id] = {**item, 'price': unit_price, 'total_price': line_total}
    return render(request, 'restaurant/cart.html', {'cart': display, 'total': total})


def checkout(request):
    cart = request.session.get('cart', {})
    if not cart:
        return redirect('menu')

    if request.method == "POST":
        table_id = request.POST.get('table')
        try:
            with transaction.atomic():
                table = Table.objects.get(id=table_id)

                # Charger les plats du panier en une requête.
                menu_ids = [int(i) for i in cart.keys()]
                menu_map = {m.id: m for m in Menu.objects.filter(id__in=menu_ids)}
                if any(i not in menu_map for i in menu_ids):
                    messages.error(request, "Un article de votre panier n'existe plus.")
                    return redirect('view_cart')

                # Agréger les besoins par ingrédient sur TOUT le panier
                # (plusieurs plats peuvent partager un même ingrédient).
                required = defaultdict(Decimal)
                for item_id, details in cart.items():
                    menu_item = menu_map[int(item_id)]
                    yield_ = menu_item.recipe_yield or 1
                    for recipe in menu_item.ingredients_needed.all():
                        per_plate = recipe.quantity_required / yield_
                        required[recipe.ingredient_id] += per_plate * details['quantity']

                # Déduction atomique et CONDITIONNELLE au niveau SQL : un seul
                # UPDATE par ingrédient, qui n'agit que si le stock couvre le
                # besoin (stock_quantity__gte). Contrairement à select_for_update
                # (inopérant sur SQLite), ceci empêche réellement la survente :
                # deux checkouts concurrents ne peuvent pas déduire le même stock
                # deux fois. Si un UPDATE ne touche aucune ligne -> stock
                # insuffisant -> on lève pour annuler toute la transaction.
                for ingredient_id, needed in required.items():
                    updated = Ingredient.objects.filter(
                        id=ingredient_id, stock_quantity__gte=needed,
                    ).update(stock_quantity=F('stock_quantity') - needed)
                    if not updated:
                        name = Ingredient.objects.values_list('name', flat=True).get(pk=ingredient_id)
                        raise _InsufficientStock(name)

                # Stock réservé : créer la commande et ses lignes.
                order = Order.objects.create(
                    client=request.user if request.user.is_authenticated else None,
                    table=table,
                    status='PENDING',
                    stock_deducted=True,
                )
                for item_id, details in cart.items():
                    menu_item = menu_map[int(item_id)]
                    OrderItem.objects.create(
                        order=order,
                        menu_item=menu_item,
                        quantity=details['quantity'],
                        price_at_purchase=menu_item.price,
                        recipe_yield_at_purchase=menu_item.recipe_yield or 1,
                    )

                request.session['cart'] = {}
                messages.success(
                    request,
                    f"Votre commande pour la Table {table.number} a été validée et les stocks mis à jour !",
                )
                return redirect('home')

        except _InsufficientStock as exc:
            messages.error(
                request,
                f"Désolé, nous n'avons plus assez de {exc.ingredient_name} pour votre commande.",
            )
            return redirect('view_cart')
        except (Table.DoesNotExist, ValueError):
            messages.error(request, "Table invalide.")

    tables = Table.objects.all()
    return render(request, 'restaurant/checkout.html', {'cart': cart, 'tables': tables})


# ---------------------------------------------------------------------------
# Réservations
# ---------------------------------------------------------------------------

def book_table(request):
    if request.method == "POST":
        table_id = request.POST.get('table')
        date_str = request.POST.get('date')
        time_str = request.POST.get('time')

        try:
            booking_date = datetime.datetime.strptime(date_str or '', '%Y-%m-%d').date()
        except (ValueError, TypeError):
            messages.error(request, _("Date invalide."))
            return redirect('book_table')

        try:
            booking_time = datetime.datetime.strptime(time_str or '', '%H:%M').time()
        except (ValueError, TypeError):
            messages.error(request, _("Heure invalide."))
            return redirect('book_table')

        if booking_date < timezone.localdate():
            messages.error(request, _("Vous ne pouvez pas réserver dans le passé."))
            return redirect('book_table')

        if booking_time < OPENING_TIME or booking_time > CLOSING_TIME:
            messages.error(request, _("Nos cuisines sont ouvertes de 08:00 à 22:30. Veuillez ajuster votre heure."))
            return redirect('book_table')

        try:
            table = Table.objects.get(id=table_id)
        except (Table.DoesNotExist, ValueError):
            messages.error(request, _("Table invalide."))
            return redirect('book_table')

        reservation = Reservation(
            client=request.user if request.user.is_authenticated else None,
            table=table,
            date=booking_date,
            time=booking_time,
        )
        try:
            reservation.save()  # déclenche full_clean() -> validation du chevauchement
        except ValidationError as exc:
            messages.error(request, " ".join(exc.messages))
            return redirect('book_table')

        messages.success(request, _("Votre réservation a été enregistrée avec succès !"))
        return redirect('profile_view') if request.user.is_authenticated else redirect('home')

    tables = Table.objects.all()
    today = timezone.localdate()
    return render(request, 'restaurant/book_table.html', {'tables': tables, 'today': today})


@login_required
def profile_view(request):
    user_orders = Order.objects.filter(client=request.user).order_by('-created_at')
    user_reservations = Reservation.objects.filter(client=request.user).order_by('-date', '-time')
    return render(request, 'restaurant/profile.html', {
        'orders': user_orders,
        'reservations': user_reservations,
    })


# ---------------------------------------------------------------------------
# Cuisine (staff)
# ---------------------------------------------------------------------------

@login_required
def kitchen_dashboard(request):
    if not request.user.is_staff:
        messages.error(request, "Accès réservé au personnel.")
        return redirect('home')

    orders = Order.objects.filter(status__in=['PENDING', 'COOKING']).order_by('created_at')
    return render(request, 'restaurant/kitchen.html', {'orders': orders})


@login_required
def update_order_status(request, order_id, new_status):
    if not request.user.is_staff:
        return redirect('home')

    valid_statuses = {choice[0] for choice in Order.STATUS_CHOICES}
    if new_status not in valid_statuses:
        messages.error(request, "Statut invalide.")
        return redirect('kitchen_dashboard')

    try:
        order = Order.objects.get(id=order_id)
        # Une commande annulée est définitive : interdire d'en sortir, sinon
        # repasser en READY re-déduirait le stock déjà restitué.
        if order.status == 'CANCELLED' and new_status != 'CANCELLED':
            messages.error(request, "Une commande annulée est définitive et ne peut plus changer de statut.")
            return redirect('kitchen_dashboard')
        order.status = new_status
        order.save()
        messages.success(request, f"Commande #{order.id} mise à jour : {order.get_status_display()}")
    except Order.DoesNotExist:
        messages.error(request, "Commande introuvable.")

    return redirect('kitchen_dashboard')


def _items_revenue(items_qs):
    """Somme du CA (prix figé × quantité) d'un queryset d'OrderItem."""
    agg = items_qs.aggregate(
        r=Sum(F('price_at_purchase') * F('quantity'), output_field=DecimalField())
    )
    return agg['r'] or Decimal('0')


@login_required
def finances_dashboard(request):
    if not request.user.is_staff:
        messages.error(request, "Accès réservé au personnel.")
        return redirect('home')

    today = timezone.localdate()

    # Périmètre : ventes réelles = commandes NON annulées.
    orders = (
        Order.objects.exclude(status='CANCELLED')
        .prefetch_related('items__menu_item__ingredients_needed__ingredient')
    )

    # Totaux CA / coût / marge, et stats par plat (en Python car le coût dépend
    # de la recette). NB : le coût utilise le prix de revient ACTUEL des
    # ingrédients (le coût historique n'est pas figé à la commande).
    revenue = Decimal('0')
    cost = Decimal('0')
    dish_stats = {}
    for order in orders:
        for item in order.items.all():
            line_revenue = item.price_at_purchase * item.quantity
            line_cost = item.menu_item.cost_price * item.quantity
            revenue += line_revenue
            cost += line_cost
            d = dish_stats.setdefault(item.menu_item.name, {'qty': 0, 'revenue': Decimal('0'), 'cost': Decimal('0')})
            d['qty'] += item.quantity
            d['revenue'] += line_revenue
            d['cost'] += line_cost

    profit = revenue - cost
    margin_pct = (profit / revenue * 100) if revenue else Decimal('0')
    order_count = orders.count()
    avg_basket = (revenue / order_count) if order_count else Decimal('0')

    top_dishes = sorted(
        ({'name': name, 'profit': s['revenue'] - s['cost'], **s} for name, s in dish_stats.items()),
        key=lambda d: d['revenue'], reverse=True,
    )[:8]

    # CA par période (revenus uniquement, hors annulées).
    paid_items = OrderItem.objects.exclude(order__status='CANCELLED')
    revenue_today = _items_revenue(paid_items.filter(order__created_at__date=today))
    revenue_7d = _items_revenue(paid_items.filter(order__created_at__date__gte=today - datetime.timedelta(days=6)))
    revenue_30d = _items_revenue(paid_items.filter(order__created_at__date__gte=today - datetime.timedelta(days=29)))

    # Graphe : CA des 30 derniers jours.
    by_day = {
        row['day']: row['rev'] or Decimal('0')
        for row in (
            paid_items.filter(order__created_at__date__gte=today - datetime.timedelta(days=29))
            .annotate(day=TruncDate('order__created_at'))
            .values('day')
            .annotate(rev=Sum(F('price_at_purchase') * F('quantity'), output_field=DecimalField()))
        )
    }
    max_rev = max(by_day.values()) if by_day else Decimal('0')
    chart = []
    for i in range(29, -1, -1):
        day = today - datetime.timedelta(days=i)
        rev = by_day.get(day, Decimal('0'))
        pct = int(rev / max_rev * 100) if max_rev else 0
        chart.append({'date': day, 'rev': rev, 'pct': pct})

    # Répartition des commandes par statut (toutes).
    counts = {row['status']: row['n'] for row in Order.objects.values('status').annotate(n=Count('id'))}
    status_counts = [{'label': label, 'count': counts.get(code, 0)} for code, label in Order.STATUS_CHOICES]

    # Projection : marge POTENTIELLE selon le stock actuel (plats réalisables × marge unitaire).
    potential = []
    potential_total = Decimal('0')
    for menu in Menu.objects.filter(is_available=True).prefetch_related('ingredients_needed__ingredient'):
        makeable = menu.max_plates_from_stock
        if makeable is None:
            continue  # pas de recette définie
        margin = menu.margin
        potential.append({
            'name': menu.name,
            'makeable': makeable,
            'unit_margin': margin,
            'potential_margin': makeable * margin,
        })
        potential_total += makeable * margin
    potential.sort(key=lambda d: d['potential_margin'], reverse=True)

    return render(request, 'restaurant/finances.html', {
        'revenue': revenue, 'cost': cost, 'profit': profit, 'margin_pct': margin_pct,
        'order_count': order_count, 'avg_basket': avg_basket,
        'revenue_today': revenue_today, 'revenue_7d': revenue_7d, 'revenue_30d': revenue_30d,
        'top_dishes': top_dishes, 'chart': chart, 'status_counts': status_counts,
        'potential': potential, 'potential_total': potential_total,
    })


# ---------------------------------------------------------------------------
# Module simple « Marché & Bénéfice » (staff)
# ---------------------------------------------------------------------------

def _parse_date(raw):
    """Parse une date 'YYYY-MM-DD' du formulaire ; aujourd'hui par défaut."""
    raw = (raw or '').strip()
    if not raw:
        return timezone.localdate()
    try:
        return datetime.datetime.strptime(raw, '%Y-%m-%d').date()
    except (ValueError, TypeError):
        return timezone.localdate()


@login_required
def marche_dashboard(request):
    if not request.user.is_staff:
        messages.error(request, "Accès réservé au personnel.")
        return redirect('home')

    marche = Marche.objects.filter(status='OPEN').first()
    derniers = Marche.objects.filter(status='CLOSED')[:5]

    today = timezone.localdate()
    recette_jour = Decimal('0')
    ventes = []
    ventes_map = {}
    progress_pct = 0
    if marche:
        recette_jour = marche.ventes_lignes.filter(date=today).aggregate(s=Sum('amount'))['s'] or Decimal('0')
        ventes = list(marche.ventes_lignes.all()[:8])
        # Carte de TOUTES les ventes du cycle (pas seulement les 8 affichées) : permet au
        # JS hors-ligne d'ajuster Vendu/Recette même pour une vente corrigée hors de la liste.
        ventes_map = {
            str(v.id): {'amount': int(v.amount), 'date': v.date.isoformat()}
            for v in marche.ventes_lignes.all()
        }
        if marche.cout_engage > 0:
            progress_pct = int(min(marche.ventes, marche.cout_engage) / marche.cout_engage * 100)

    return render(request, 'restaurant/marche_dashboard.html', {
        'marche': marche,
        'recette_jour': recette_jour,
        'ventes': ventes,
        'ventes_map': ventes_map,
        'derniers': derniers,
        'progress_pct': progress_pct,
        'today': today,
    })


@login_required
@require_POST
def marche_start(request):
    if not request.user.is_staff:
        return redirect('home')
    if Marche.objects.filter(status='OPEN').exists():
        messages.error(request, "Un marché est déjà en cours. Clôture-le d'abord.")
        return redirect('marche_dashboard')
    last_closed = Marche.objects.filter(status='CLOSED').order_by('-closed_at', '-id').first()
    opening = last_closed.total_reste if last_closed else Decimal('0')
    started_at = _parse_date(request.POST.get('started_at'))   # modifiable -> antidatage
    try:
        Marche.objects.create(opening_value=opening, started_at=started_at)
    except IntegrityError:
        messages.error(request, "Un marché est déjà en cours.")
        return redirect('marche_dashboard')
    if opening:
        messages.success(request, f"Nouveau marché démarré (reste reporté : {opening:.0f} FCFA).")
    else:
        messages.success(request, "Nouveau marché démarré.")
    return redirect('marche_depenses')


@login_required
def marche_vente_add(request):
    if not request.user.is_staff:
        messages.error(request, "Accès réservé au personnel.")
        return redirect('home')

    marche = Marche.objects.filter(status='OPEN').first()
    if not marche:
        messages.error(request, "Aucun marché en cours. Démarre un marché d'abord.")
        return redirect('marche_dashboard')

    if request.method == "POST":
        date = _parse_date(request.POST.get('date'))           # modifiable -> ventes passées
        client = (request.POST.get('client') or '').strip()
        try:
            amount = Decimal((request.POST.get('amount') or '').strip())
        except (ValueError, ArithmeticError):
            amount = Decimal('0')
        if not amount.is_finite():
            amount = Decimal('0')
        if amount > 0:
            Vente.objects.create(marche=marche, date=date, amount=amount, client=client)
            messages.success(request, f"Vente de {amount:.0f} FCFA enregistrée.")
        else:
            messages.error(request, "Entre un montant.")
        return redirect('marche_vente_add')                    # rester pour la livraison suivante

    recentes = marche.ventes_lignes.all()[:10]
    return render(request, 'restaurant/marche_vente.html', {
        'marche': marche, 'today': timezone.localdate(), 'recentes': recentes,
    })


@login_required
def marche_vente_edit(request, vente_id):
    if not request.user.is_staff:
        messages.error(request, "Accès réservé au personnel.")
        return redirect('home')
    # On ne corrige que les ventes d'un marché EN COURS (un cycle clôturé est figé).
    vente = get_object_or_404(Vente, id=vente_id, marche__status='OPEN')

    if request.method == "POST":
        client = (request.POST.get('client') or '').strip()
        try:
            amount = Decimal((request.POST.get('amount') or '').strip())
        except (ValueError, ArithmeticError):
            amount = Decimal('0')
        if not amount.is_finite():
            amount = Decimal('0')
        if amount > 0:
            vente.date = _parse_date(request.POST.get('date'))
            vente.amount = amount
            vente.client = client
            vente.save()
            messages.success(request, "Vente modifiée.")
            return redirect('marche_vente_add')
        messages.error(request, "Entre un montant.")

    return render(request, 'restaurant/marche_vente_edit.html', {'vente': vente, 'today': timezone.localdate()})


@login_required
@require_POST
def marche_vente_delete(request, vente_id):
    if not request.user.is_staff:
        return redirect('home')
    vente = get_object_or_404(Vente, id=vente_id, marche__status='OPEN')
    vente.delete()
    messages.success(request, "Vente supprimée.")
    return redirect('marche_vente_add')


@login_required
@require_POST
def marche_vente_sync(request):
    """Endpoint JSON : envoie au serveur une vente saisie hors ligne. Renvoie
    {ok: true/false} pour que le téléphone sache avec certitude si c'est passé."""
    if not request.user.is_staff:
        return JsonResponse({'ok': False, 'error': 'unauthorized'}, status=403)
    # La vente porte l'id du cycle où elle a été saisie : on ne la rattache JAMAIS
    # à un autre cycle. Si ce cycle est clôturé/inexistant -> 410 (le téléphone lâche).
    marche_id = (request.POST.get('marche_id') or '').strip()
    if marche_id:
        marche = Marche.objects.filter(id=marche_id, status='OPEN').first()
        if not marche:
            return JsonResponse({'ok': False, 'error': 'gone'}, status=410)
    else:
        marche = Marche.objects.filter(status='OPEN').first()
        if not marche:
            return JsonResponse({'ok': False, 'error': 'no_open_marche'}, status=409)
    try:
        amount = Decimal((request.POST.get('amount') or '').strip())
    except (ValueError, ArithmeticError):
        amount = Decimal('0')
    if not amount.is_finite():
        amount = Decimal('0')
    if amount <= 0:
        return JsonResponse({'ok': False, 'error': 'invalid_amount'}, status=400)
    # Idempotent : un même client_uid rejoué (réessai réseau) ne crée pas de doublon.
    defaults = {
        'date': _parse_date(request.POST.get('date')),
        'amount': amount,
        'client': (request.POST.get('client') or '').strip(),
    }
    uid = (request.POST.get('client_uid') or '').strip()
    if uid:
        Vente.objects.get_or_create(marche=marche, client_uid=uid, defaults=defaults)
    else:
        Vente.objects.create(marche=marche, **defaults)
    return JsonResponse({'ok': True})


@login_required
@require_POST
def marche_vente_edit_sync(request, vente_id):
    """Endpoint JSON : rejoue une correction de vente faite hors ligne.
    410 si la vente n'existe plus / son cycle est clôturé (le téléphone lâche l'op)."""
    if not request.user.is_staff:
        return JsonResponse({'ok': False, 'error': 'unauthorized'}, status=403)
    vente = Vente.objects.filter(id=vente_id, marche__status='OPEN').first()
    if not vente:
        return JsonResponse({'ok': False, 'error': 'gone'}, status=410)
    try:
        amount = Decimal((request.POST.get('amount') or '').strip())
    except (ValueError, ArithmeticError):
        amount = Decimal('0')
    if not amount.is_finite():
        amount = Decimal('0')
    if amount <= 0:
        return JsonResponse({'ok': False, 'error': 'invalid_amount'}, status=400)
    vente.date = _parse_date(request.POST.get('date'))
    vente.amount = amount
    vente.client = (request.POST.get('client') or '').strip()
    vente.save()
    return JsonResponse({'ok': True})


@login_required
@require_POST
def marche_vente_delete_sync(request, vente_id):
    """Endpoint JSON : rejoue une suppression de vente faite hors ligne.
    Idempotent : si la vente est déjà absente (ou son cycle clôturé), on répond ok
    pour que le téléphone lâche l'op (le but « cette vente n'existe plus » est atteint)."""
    if not request.user.is_staff:
        return JsonResponse({'ok': False, 'error': 'unauthorized'}, status=403)
    vente = Vente.objects.filter(id=vente_id, marche__status='OPEN').first()
    if vente:
        vente.delete()
    return JsonResponse({'ok': True})


@login_required
def marche_depense_edit(request, depense_id):
    if not request.user.is_staff:
        messages.error(request, "Accès réservé au personnel.")
        return redirect('home')
    depense = get_object_or_404(MarcheDepense, id=depense_id, marche__status='OPEN')

    if request.method == "POST":
        label = (request.POST.get('label') or '').strip()
        try:
            amount = Decimal((request.POST.get('amount') or '').strip())
        except (ValueError, ArithmeticError):
            amount = Decimal('0')
        if not amount.is_finite():
            amount = Decimal('0')
        if label and amount > 0:
            depense.label = label
            depense.amount = amount
            depense.save()
            messages.success(request, "Dépense modifiée.")
            return redirect('marche_dashboard')
        messages.error(request, "Indique un ingrédient et un montant.")

    return render(request, 'restaurant/marche_depense_edit.html', {'depense': depense})


@login_required
@require_POST
def marche_depense_delete(request, depense_id):
    if not request.user.is_staff:
        return redirect('home')
    depense = get_object_or_404(MarcheDepense, id=depense_id, marche__status='OPEN')
    depense.delete()
    messages.success(request, "Dépense supprimée.")
    return redirect('marche_dashboard')


# ---------------------------------------------------------------------------
# Liste de courses (pense-bête, sans calcul) — staff
# ---------------------------------------------------------------------------

@login_required
def courses(request):
    if not request.user.is_staff:
        messages.error(request, "Accès réservé au personnel.")
        return redirect('home')
    if request.method == "POST":
        label = (request.POST.get('label') or '').strip()
        if label:
            CourseItem.objects.create(label=label)
        return redirect('courses')
    return render(request, 'restaurant/courses.html', {'items': CourseItem.objects.all()})


@login_required
@require_POST
def course_toggle(request, item_id):
    if not request.user.is_staff:
        return redirect('home')
    item = get_object_or_404(CourseItem, id=item_id)
    item.is_done = not item.is_done
    item.save(update_fields=['is_done'])
    return redirect('courses')


@login_required
@require_POST
def course_delete(request, item_id):
    if not request.user.is_staff:
        return redirect('home')
    get_object_or_404(CourseItem, id=item_id).delete()
    return redirect('courses')


@login_required
@require_POST
def course_clear_done(request):
    if not request.user.is_staff:
        return redirect('home')
    CourseItem.objects.filter(is_done=True).delete()
    messages.success(request, "Articles achetés retirés de la liste.")
    return redirect('courses')


@login_required
def aide(request):
    """Page d'aide : explique le mode simple en langage clair (pour débutante)."""
    if not request.user.is_staff:
        messages.error(request, "Accès réservé au personnel.")
        return redirect('home')
    return render(request, 'restaurant/aide.html')


def service_worker(request):
    """Sert le service worker depuis la racine du site, pour qu'il ait une portée
    '/' et puisse mettre en cache les écrans (/marche/, /courses/…) pour le hors ligne."""
    content = (settings.BASE_DIR / 'static' / 'sw.js').read_text(encoding='utf-8')
    response = HttpResponse(content, content_type='application/javascript')
    response['Service-Worker-Allowed'] = '/'
    return response


@login_required
def marche_depenses(request):
    if not request.user.is_staff:
        messages.error(request, "Accès réservé au personnel.")
        return redirect('home')

    marche = Marche.objects.filter(status='OPEN').first()
    if not marche:
        messages.error(request, "Aucun marché en cours. Démarre un marché d'abord.")
        return redirect('marche_dashboard')

    if request.method == "POST":
        created = 0
        with transaction.atomic():
            for ing in Ingredient.objects.filter(is_archived=False):
                raw = (request.POST.get(f'amount_{ing.id}') or '').strip()
                if not raw:
                    continue
                try:
                    amount = Decimal(raw)
                except (ValueError, ArithmeticError):
                    continue
                if not amount.is_finite():
                    continue
                if amount > 0:
                    MarcheDepense.objects.create(marche=marche, label=ing.name, amount=amount)
                    created += 1

            autre_labels = request.POST.getlist('autre_label')
            autre_amounts = request.POST.getlist('autre_amount')
            for autre_label, autre_amount in zip(autre_labels, autre_amounts):
                autre_label = (autre_label or '').strip()
                autre_amount = (autre_amount or '').strip()
                if not (autre_label and autre_amount):
                    continue
                try:
                    amount = Decimal(autre_amount)
                except (ValueError, ArithmeticError):
                    continue
                if amount.is_finite() and amount > 0:
                    MarcheDepense.objects.create(marche=marche, label=autre_label, amount=amount)
                    created += 1

        if created:
            messages.success(request, f"{created} dépense(s) enregistrée(s).")
        else:
            messages.error(request, "Aucun montant saisi.")
        return redirect('marche_dashboard')

    ingredients = Ingredient.objects.filter(is_archived=False).order_by('name')
    return render(request, 'restaurant/marche_depenses.html', {'marche': marche, 'ingredients': ingredients})


@login_required
def marche_close(request):
    if not request.user.is_staff:
        messages.error(request, "Accès réservé au personnel.")
        return redirect('home')

    marche = Marche.objects.filter(status='OPEN').first()
    if not marche:
        messages.error(request, "Aucun marché en cours.")
        return redirect('marche_dashboard')

    labels = marche.labels
    if request.method == "POST":
        with transaction.atomic():
            marche.restes.all().delete()
            for index, label in enumerate(labels):
                raw = (request.POST.get(f'reste_{index}') or '').strip()
                if not raw:
                    continue
                try:
                    value = Decimal(raw)
                except (ValueError, ArithmeticError):
                    continue
                if not value.is_finite():
                    continue
                if value > 0:
                    MarcheReste.objects.create(marche=marche, label=label, value=value)
            marche.status = 'CLOSED'
            marche.closed_at = timezone.now()
            marche.save(update_fields=['status', 'closed_at'])
        messages.success(request, f"Marché clôturé. Bénéfice : {marche.benefice:.0f} FCFA.")
        return redirect('marche_dashboard')

    # Acheté agrégé par ingrédient, pour l'écran de clôture.
    achats = defaultdict(Decimal)
    for depense in marche.depenses.all():
        achats[depense.label] += depense.amount
    lignes = [{'index': i, 'label': label, 'achete': achats[label]} for i, label in enumerate(labels)]
    return render(request, 'restaurant/marche_close.html', {'marche': marche, 'lignes': lignes})


@login_required
def check_new_orders(request):
    if not request.user.is_staff:
        return JsonResponse({'error': 'Unauthorized'}, status=403)

    # Doit refléter EXACTEMENT les commandes affichées par le dashboard
    # (PENDING + COOKING), sinon le front recharge la page en boucle.
    active_count = Order.objects.filter(status__in=['PENDING', 'COOKING']).count()
    return JsonResponse({'count': active_count})
