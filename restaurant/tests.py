import datetime
from decimal import Decimal

from django.test import TestCase, RequestFactory
from django.urls import reverse
from django.utils import timezone
from django.contrib.auth import get_user_model
from django.core.exceptions import ValidationError
from django.db import IntegrityError, transaction
from django.db.models import ProtectedError

from .models import (
    Category, Menu, Ingredient, MenuItemIngredient,
    Table, Reservation, Order, OrderItem,
    Marche, MarcheDepense, MarcheReste, Vente, CourseItem,
)

User = get_user_model()


def make_menu(name="Ndolé", price=5000, category=None):
    return Menu.objects.create(name=name, price=Decimal(price), category=category)


def add_recipe(menu, ingredient, qty):
    return MenuItemIngredient.objects.create(
        menu_item=menu, ingredient=ingredient, quantity_required=Decimal(qty)
    )


# ---------------------------------------------------------------------------
# Modèles
# ---------------------------------------------------------------------------

class StockModelTests(TestCase):
    def setUp(self):
        self.ing = Ingredient.objects.create(name="Crevettes", stock_quantity=Decimal("10"), unit="kg")
        self.menu = make_menu()
        add_recipe(self.menu, self.ing, "4")

    def test_in_stock_when_enough(self):
        self.assertTrue(self.menu.is_in_stock(2))   # 4*2 = 8 <= 10

    def test_not_in_stock_when_insufficient(self):
        self.assertFalse(self.menu.is_in_stock(3))  # 4*3 = 12 > 10

    def test_item_without_recipe_always_in_stock(self):
        plain = make_menu(name="Eau")
        self.assertTrue(plain.is_in_stock(99))

    def test_order_total_price(self):
        order = Order.objects.create()
        OrderItem.objects.create(order=order, menu_item=self.menu, quantity=2, price_at_purchase=Decimal("5000"))
        OrderItem.objects.create(order=order, menu_item=make_menu("Achu", 3000), quantity=1, price_at_purchase=Decimal("3000"))
        self.assertEqual(order.total_price, Decimal("13000"))


class ReservationOverlapTests(TestCase):
    def setUp(self):
        self.table = Table.objects.create(number=1, capacity=4)
        self.date = timezone.localdate() + datetime.timedelta(days=1)

    def _res(self, hour, minute=0, status='PENDING'):
        return Reservation(table=self.table, date=self.date,
                           time=datetime.time(hour, minute), status=status)

    def test_exact_duplicate_rejected(self):
        self._res(12).save()
        with self.assertRaises(ValidationError):
            self._res(12).save()

    def test_overlap_within_hour_rejected(self):
        self._res(12, 0).save()
        with self.assertRaises(ValidationError):
            self._res(12, 30).save()   # [12:30,13:30) chevauche [12:00,13:00)

    def test_non_overlapping_allowed(self):
        self._res(12, 0).save()
        self._res(13, 30).save()       # pas de chevauchement
        self.assertEqual(Reservation.objects.count(), 2)

    def test_cancelled_reservation_frees_the_slot(self):
        self._res(12, 0, status='CANCELLED').save()
        self._res(12, 30).save()       # autorisé car l'autre est annulée
        self.assertEqual(Reservation.objects.filter(status='PENDING').count(), 1)


# ---------------------------------------------------------------------------
# Checkout : déduction & verrouillage du stock
# ---------------------------------------------------------------------------

class CheckoutTests(TestCase):
    def setUp(self):
        self.table = Table.objects.create(number=1, capacity=4)
        self.ing = Ingredient.objects.create(name="Poisson", stock_quantity=Decimal("10"), unit="kg")
        self.menu_a = make_menu("Plat A")
        self.menu_b = make_menu("Plat B")
        add_recipe(self.menu_a, self.ing, "6")
        add_recipe(self.menu_b, self.ing, "6")

    def _set_cart(self, items):
        session = self.client.session
        session['cart'] = {
            str(m.id): {'name': m.name, 'price': str(m.price), 'quantity': q}
            for m, q in items
        }
        session.save()

    def test_empty_cart_redirects_to_menu(self):
        resp = self.client.get(reverse('checkout'))
        self.assertRedirects(resp, reverse('menu'))

    def test_checkout_creates_order_and_deducts_stock(self):
        self._set_cart([(self.menu_a, 1)])
        resp = self.client.post(reverse('checkout'), {'table': self.table.id})
        self.assertRedirects(resp, reverse('home'))
        self.assertEqual(Order.objects.count(), 1)
        self.ing.refresh_from_db()
        self.assertEqual(self.ing.stock_quantity, Decimal("4"))
        self.assertEqual(self.client.session['cart'], {})

    def test_checkout_blocks_when_single_item_exceeds_stock(self):
        self.ing.stock_quantity = Decimal("3")
        self.ing.save()
        self._set_cart([(self.menu_a, 1)])   # besoin 6 > 3
        resp = self.client.post(reverse('checkout'), {'table': self.table.id})
        self.assertRedirects(resp, reverse('view_cart'))
        self.assertEqual(Order.objects.count(), 0)
        self.ing.refresh_from_db()
        self.assertEqual(self.ing.stock_quantity, Decimal("3"))

    def test_checkout_aggregates_shared_ingredient(self):
        # Deux plats partagent l'ingrédient : 6 + 6 = 12 > 10 -> doit bloquer.
        self._set_cart([(self.menu_a, 1), (self.menu_b, 1)])
        resp = self.client.post(reverse('checkout'), {'table': self.table.id})
        self.assertRedirects(resp, reverse('view_cart'))
        self.assertEqual(Order.objects.count(), 0)
        self.ing.refresh_from_db()
        self.assertEqual(self.ing.stock_quantity, Decimal("10"))


# ---------------------------------------------------------------------------
# Signaux : READY déduit, CANCELLED restaure
# ---------------------------------------------------------------------------

class StockSignalTests(TestCase):
    def setUp(self):
        self.ing = Ingredient.objects.create(name="Plantain", stock_quantity=Decimal("100"), unit="kg")
        self.menu = make_menu("Poulet DG")
        add_recipe(self.menu, self.ing, "5")

    def _order_with_item(self, qty=2, deducted=False, status='PENDING'):
        order = Order.objects.create(status=status, stock_deducted=deducted)
        OrderItem.objects.create(order=order, menu_item=self.menu, quantity=qty, price_at_purchase=Decimal("5000"))
        return order

    def test_ready_deducts_stock_once(self):
        order = self._order_with_item(qty=2, deducted=False)
        order.status = 'READY'
        order.save()
        self.ing.refresh_from_db()
        self.assertEqual(self.ing.stock_quantity, Decimal("90"))   # 100 - 5*2
        order.refresh_from_db()
        self.assertTrue(order.stock_deducted)

    def test_cancel_restores_stock(self):
        # Simule une commande dont le stock a déjà été déduit (stock à 90).
        self.ing.stock_quantity = Decimal("90")
        self.ing.save()
        order = self._order_with_item(qty=2, deducted=True)
        order.status = 'CANCELLED'
        order.save()
        self.ing.refresh_from_db()
        self.assertEqual(self.ing.stock_quantity, Decimal("100"))  # 90 + 5*2
        order.refresh_from_db()
        self.assertFalse(order.stock_deducted)


# ---------------------------------------------------------------------------
# Panier & accès cuisine
# ---------------------------------------------------------------------------

class CartAndAccessTests(TestCase):
    def setUp(self):
        self.menu = make_menu()
        self.staff = User.objects.create_user("chef", password="x", is_staff=True)
        self.client_user = User.objects.create_user("alice", password="x")

    def test_cart_status_counts_items(self):
        session = self.client.session
        session['cart'] = {str(self.menu.id): {'name': 'X', 'price': '5000', 'quantity': 3}}
        session.save()
        resp = self.client.get(reverse('cart_status'))
        self.assertEqual(resp.json()['total_items'], 3)

    def test_add_to_cart_ajax(self):
        resp = self.client.post(reverse('add_to_cart_ajax', args=[self.menu.id]))
        data = resp.json()
        self.assertEqual(data['status'], 'success')
        self.assertEqual(data['total_items'], 1)

    def test_add_to_cart_ajax_rejects_get(self):
        resp = self.client.get(reverse('add_to_cart_ajax', args=[self.menu.id]))
        self.assertEqual(resp.status_code, 405)  # GET ne doit pas muter la session

    def test_cancelled_order_is_terminal(self):
        # Empêche la re-déduction du stock via CANCELLED -> READY.
        self.client.force_login(self.staff)
        order = Order.objects.create(status='CANCELLED')
        self.client.get(reverse('update_order_status', args=[order.id, 'READY']))
        order.refresh_from_db()
        self.assertEqual(order.status, 'CANCELLED')

    def test_kitchen_forbidden_for_non_staff(self):
        self.client.force_login(self.client_user)
        resp = self.client.get(reverse('kitchen_dashboard'))
        self.assertRedirects(resp, reverse('home'))

    def test_kitchen_ok_for_staff(self):
        self.client.force_login(self.staff)
        resp = self.client.get(reverse('kitchen_dashboard'))
        self.assertEqual(resp.status_code, 200)

    def test_check_new_orders_403_for_non_staff(self):
        self.client.force_login(self.client_user)
        resp = self.client.get(reverse('check_new_orders'))
        self.assertEqual(resp.status_code, 403)

    def test_check_new_orders_counts_active_only(self):
        # Doit refléter les commandes affichées (PENDING + COOKING), pas seulement
        # PENDING — sinon le dashboard se recharge en boucle.
        self.client.force_login(self.staff)
        Order.objects.create(status='PENDING')
        Order.objects.create(status='COOKING')
        Order.objects.create(status='READY')  # ne compte pas
        resp = self.client.get(reverse('check_new_orders'))
        self.assertEqual(resp.json()['count'], 2)

    def test_update_status_rejects_invalid(self):
        self.client.force_login(self.staff)
        order = Order.objects.create(status='PENDING')
        self.client.get(reverse('update_order_status', args=[order.id, 'BOGUS']))
        order.refresh_from_db()
        self.assertEqual(order.status, 'PENDING')


# ---------------------------------------------------------------------------
# Vue de réservation
# ---------------------------------------------------------------------------

class AuthTests(TestCase):
    STRONG_PWD = "Sup3rSecret!42"

    def _signup_data(self, **overrides):
        data = {
            'username': 'newclient',
            'email': 'new@example.com',
            'phone_number': '0600000000',
            'password1': self.STRONG_PWD,
            'password2': self.STRONG_PWD,
        }
        data.update(overrides)
        return data

    def test_register_page_renders(self):
        self.assertEqual(self.client.get(reverse('register')).status_code, 200)

    def test_register_creates_and_logs_in(self):
        resp = self.client.post(reverse('register'), self._signup_data())
        self.assertRedirects(resp, reverse('home'))
        self.assertTrue(User.objects.filter(username='newclient').exists())
        self.assertIn('_auth_user_id', self.client.session)  # connecté automatiquement
        u = User.objects.get(username='newclient')
        self.assertFalse(u.is_staff)  # un client n'est pas staff

    def test_register_rejects_duplicate_username(self):
        User.objects.create_user('newclient', password=self.STRONG_PWD)
        resp = self.client.post(reverse('register'), self._signup_data())
        self.assertEqual(resp.status_code, 200)  # ré-affiche le formulaire
        self.assertEqual(User.objects.filter(username='newclient').count(), 1)

    def test_register_rejects_duplicate_email(self):
        User.objects.create_user('other', email='new@example.com', password=self.STRONG_PWD)
        resp = self.client.post(reverse('register'), self._signup_data())
        self.assertEqual(resp.status_code, 200)
        self.assertFalse(User.objects.filter(username='newclient').exists())

    def test_register_rejects_password_mismatch(self):
        resp = self.client.post(reverse('register'), self._signup_data(password2='different!42'))
        self.assertEqual(resp.status_code, 200)
        self.assertFalse(User.objects.filter(username='newclient').exists())

    def test_authenticated_user_redirected_from_register(self):
        u = User.objects.create_user('bob', password=self.STRONG_PWD)
        self.client.force_login(u)
        self.assertRedirects(self.client.get(reverse('register')), reverse('home'))

    def test_login_and_logout(self):
        User.objects.create_user('bob', password=self.STRONG_PWD)
        ok = self.client.post(reverse('login'), {'username': 'bob', 'password': self.STRONG_PWD})
        self.assertRedirects(ok, reverse('home'))
        self.assertIn('_auth_user_id', self.client.session)
        self.client.post(reverse('logout'))
        self.assertNotIn('_auth_user_id', self.client.session)

    def test_login_rejects_bad_password(self):
        User.objects.create_user('bob', password=self.STRONG_PWD)
        resp = self.client.post(reverse('login'), {'username': 'bob', 'password': 'wrong'})
        self.assertEqual(resp.status_code, 200)
        self.assertNotIn('_auth_user_id', self.client.session)

    def test_protected_view_redirects_to_login_not_404(self):
        resp = self.client.get(reverse('profile_view'))
        self.assertRedirects(resp, f"{reverse('login')}?next={reverse('profile_view')}")


class FinancesTests(TestCase):
    def setUp(self):
        self.staff = User.objects.create_user('chef', password='x', is_staff=True)
        self.user = User.objects.create_user('bob', password='x')
        self.ing = Ingredient.objects.create(
            name='Tomate', stock_quantity=Decimal('1000'), unit='kg', cost_price=Decimal('100'))
        self.menu = make_menu('Plat', 1000)
        add_recipe(self.menu, self.ing, '2')  # coût plat = 2×100 = 200, marge = 800

    def _order(self, qty, status='PENDING'):
        order = Order.objects.create(status=status, stock_deducted=True)
        OrderItem.objects.create(order=order, menu_item=self.menu, quantity=qty, price_at_purchase=Decimal('1000'))
        return order

    def test_menu_cost_and_margin(self):
        self.assertEqual(self.menu.cost_price, Decimal('200'))
        self.assertEqual(self.menu.margin, Decimal('800'))

    def test_requires_staff(self):
        self.client.force_login(self.user)
        self.assertRedirects(self.client.get(reverse('finances_dashboard')), reverse('home'))

    def test_anonymous_redirected_to_login(self):
        resp = self.client.get(reverse('finances_dashboard'))
        self.assertRedirects(resp, f"{reverse('login')}?next={reverse('finances_dashboard')}")

    def test_totals_exclude_cancelled(self):
        self._order(3, status='PENDING')     # CA 3000, coût 600, bénéfice 2400
        self._order(5, status='CANCELLED')   # ignorée
        self.client.force_login(self.staff)
        ctx = self.client.get(reverse('finances_dashboard')).context
        self.assertEqual(ctx['revenue'], Decimal('3000'))
        self.assertEqual(ctx['cost'], Decimal('600'))
        self.assertEqual(ctx['profit'], Decimal('2400'))
        self.assertEqual(ctx['order_count'], 1)
        self.assertEqual(ctx['avg_basket'], Decimal('3000'))
        self.assertEqual(round(ctx['margin_pct']), 80)


class BookTableViewTests(TestCase):
    def setUp(self):
        self.table = Table.objects.create(number=1, capacity=2)

    def _post(self, date, time):
        return self.client.post(reverse('book_table'),
                                {'table': self.table.id, 'date': date, 'time': time})

    def test_past_date_rejected(self):
        self._post('2000-01-01', '12:00')
        self.assertEqual(Reservation.objects.count(), 0)

    def test_out_of_hours_rejected(self):
        tomorrow = (timezone.localdate() + datetime.timedelta(days=1)).strftime('%Y-%m-%d')
        self._post(tomorrow, '23:00')
        self.assertEqual(Reservation.objects.count(), 0)

    def test_valid_booking_created(self):
        tomorrow = (timezone.localdate() + datetime.timedelta(days=1)).strftime('%Y-%m-%d')
        self._post(tomorrow, '12:00')
        self.assertEqual(Reservation.objects.count(), 1)


class IngredientArchiveTests(TestCase):
    def setUp(self):
        self.boss = User.objects.create_superuser('boss', 'boss@ex.com', 'BossPwd!42')
        self.client.force_login(self.boss)
        self.changelist = reverse('admin:restaurant_ingredient_changelist')

    def test_default_not_archived(self):
        ing = Ingredient.objects.create(name='Sel', stock_quantity=Decimal('5'), unit='kg')
        self.assertFalse(ing.is_archived)

    def test_archive_action_keeps_record(self):
        ing = Ingredient.objects.create(name='Poivre', stock_quantity=Decimal('0'), unit='kg')
        self.client.post(self.changelist, {'action': 'archiver', '_selected_action': [ing.pk], 'index': 0})
        ing.refresh_from_db()
        self.assertTrue(ing.is_archived)
        self.assertTrue(Ingredient.objects.filter(pk=ing.pk).exists())  # conservé, pas supprimé

    def test_unarchive_action(self):
        ing = Ingredient.objects.create(name='Cumin', stock_quantity=Decimal('0'), unit='kg', is_archived=True)
        # On désarchive depuis la vue « Archivés » (une action ne porte que sur
        # les lignes visibles dans le filtre courant).
        self.client.post(self.changelist + '?statut=archives',
                         {'action': 'desarchiver', '_selected_action': [ing.pk], 'index': 0})
        ing.refresh_from_db()
        self.assertFalse(ing.is_archived)

    def test_changelist_hides_archived_by_default(self):
        Ingredient.objects.create(name='PoivreActif', stock_quantity=Decimal('5'), unit='kg')
        Ingredient.objects.create(name='CardamomeArchivee', stock_quantity=Decimal('0'), unit='kg', is_archived=True)
        resp = self.client.get(self.changelist)
        self.assertContains(resp, 'PoivreActif')
        self.assertNotContains(resp, 'CardamomeArchivee')
        resp_arch = self.client.get(self.changelist + '?statut=archives')
        self.assertContains(resp_arch, 'CardamomeArchivee')
        self.assertNotContains(resp_arch, 'PoivreActif')

    def test_bulk_delete_action_removed(self):
        resp = self.client.get(self.changelist)
        self.assertNotContains(resp, 'delete_selected')

    def test_individual_delete_blocked(self):
        ing = Ingredient.objects.create(name='Truc', stock_quantity=Decimal('0'), unit='kg')
        resp = self.client.get(reverse('admin:restaurant_ingredient_delete', args=[ing.pk]))
        self.assertEqual(resp.status_code, 403)
        self.assertTrue(Ingredient.objects.filter(pk=ing.pk).exists())

    def test_deleting_ingredient_in_recipe_is_protected(self):
        ing = Ingredient.objects.create(name='Sauce', stock_quantity=Decimal('0'), unit='L')
        menu = make_menu('PlatX')
        add_recipe(menu, ing, '1')
        with self.assertRaises(ProtectedError):
            ing.delete()
        self.assertTrue(Ingredient.objects.filter(pk=ing.pk).exists())

    def test_archive_warns_when_used_in_recipe(self):
        ing = Ingredient.objects.create(name='Ail', stock_quantity=Decimal('0'), unit='kg')
        add_recipe(make_menu('PlatAil'), ing, '1')
        resp = self.client.post(
            self.changelist,
            {'action': 'archiver', '_selected_action': [ing.pk], 'index': 0},
            follow=True,
        )
        self.assertContains(resp, 'Encore utilisé')   # avertissement affiché
        ing.refresh_from_db()
        self.assertTrue(ing.is_archived)              # archivé quand même (pas bloqué)

    def test_recipe_dropdown_excludes_archived_unused(self):
        from restaurant.admin import MenuItemIngredientInline
        from django.contrib.admin.sites import site
        active = Ingredient.objects.create(name='ActiveIng', stock_quantity=Decimal('0'), unit='kg')
        arch_unused = Ingredient.objects.create(name='ArchUnused', stock_quantity=Decimal('0'), unit='kg', is_archived=True)
        arch_used = Ingredient.objects.create(name='ArchUsed', stock_quantity=Decimal('0'), unit='kg', is_archived=True)
        add_recipe(make_menu('PlatY'), arch_used, '1')

        request = RequestFactory().get('/')
        request.user = self.boss
        inline = MenuItemIngredientInline(Menu, site)
        field = MenuItemIngredient._meta.get_field('ingredient')
        qs = inline.formfield_for_foreignkey(field, request).queryset
        self.assertIn(active, qs)
        self.assertIn(arch_used, qs)        # archivé mais utilisé -> conservé
        self.assertNotIn(arch_unused, qs)   # archivé et inutilisé -> exclu


class RecipeYieldTests(TestCase):
    def setUp(self):
        # 10 unités de Riz (à 300) = 3000, et la recette fait 10 plats -> 300/plat.
        self.ing = Ingredient.objects.create(
            name='Riz', stock_quantity=Decimal('100'), unit='unités', cost_price=Decimal('300'))
        self.menu = make_menu('Riz sauce', 700)
        self.menu.recipe_yield = 10
        self.menu.save()
        add_recipe(self.menu, self.ing, '10')

    def test_cost_and_margin_use_yield(self):
        self.assertEqual(self.menu.batch_cost, Decimal('3000'))
        self.assertEqual(self.menu.cost_price, Decimal('300'))   # 3000 / 10
        self.assertEqual(self.menu.margin, Decimal('400'))       # 700 - 300

    def test_default_yield_is_one(self):
        m = make_menu('Simple', 500)
        add_recipe(m, self.ing, '2')
        self.assertEqual(m.recipe_yield, 1)
        self.assertEqual(m.cost_price, Decimal('600'))           # 2 × 300 / 1

    def test_is_in_stock_uses_yield(self):
        self.assertTrue(self.menu.is_in_stock(100))   # 100 × (10/10) = 100 ≤ 100
        self.assertFalse(self.menu.is_in_stock(101))

    def test_max_plates_and_potential_margin(self):
        self.assertEqual(self.menu.max_plates_from_stock, 100)
        self.assertEqual(self.menu.potential_margin, Decimal('40000'))  # 100 × 400

    def _checkout(self, quantity):
        table = Table.objects.create(number=1, capacity=2)
        session = self.client.session
        session['cart'] = {str(self.menu.id): {'name': self.menu.name, 'price': '700', 'quantity': quantity}}
        session.save()
        return self.client.post(reverse('checkout'), {'table': table.id})

    def test_checkout_deducts_per_plate_and_freezes_yield(self):
        resp = self._checkout(5)
        self.assertRedirects(resp, reverse('home'))
        self.ing.refresh_from_db()
        self.assertEqual(self.ing.stock_quantity, Decimal('95'))  # 100 - 5×(10/10)
        item = OrderItem.objects.get()
        self.assertEqual(item.recipe_yield_at_purchase, 10)       # rendement figé

    def test_cancel_after_yield_change_restores_exactly(self):
        self._checkout(5)                       # déduit 5 (yield 10), stock 95
        order = Order.objects.get()
        # Le rendement du plat change APRÈS la commande.
        self.menu.recipe_yield = 5
        self.menu.save(update_fields=['recipe_yield'])
        order.status = 'CANCELLED'
        order.save()                            # restitution au rendement FIGÉ (10)
        self.ing.refresh_from_db()
        self.assertEqual(self.ing.stock_quantity, Decimal('100'))  # exactement restitué, pas 105

    def test_finances_includes_potential_projection(self):
        staff = User.objects.create_user('chef', password='x', is_staff=True)
        self.client.force_login(staff)
        ctx = self.client.get(reverse('finances_dashboard')).context
        entry = next((p for p in ctx['potential'] if p['name'] == 'Riz sauce'), None)
        self.assertIsNotNone(entry)
        self.assertEqual(entry['makeable'], 100)
        self.assertEqual(entry['potential_margin'], Decimal('40000'))


class MarcheTests(TestCase):
    def setUp(self):
        self.staff = User.objects.create_user('chef', password='x', is_staff=True)
        self.user = User.objects.create_user('bob', password='x')

    def test_dashboard_requires_staff(self):
        self.client.force_login(self.user)
        self.assertRedirects(self.client.get(reverse('marche_dashboard')), reverse('home'))

    def test_start_creates_open_marche(self):
        self.client.force_login(self.staff)
        self.client.post(reverse('marche_start'))
        self.assertEqual(Marche.objects.filter(status='OPEN').count(), 1)

    def test_start_blocked_if_one_open(self):
        Marche.objects.create()
        self.client.force_login(self.staff)
        self.client.post(reverse('marche_start'))
        self.assertEqual(Marche.objects.count(), 1)

    def test_start_with_backdated_date(self):
        self.client.force_login(self.staff)
        past = timezone.localdate() - datetime.timedelta(days=7)
        self.client.post(reverse('marche_start'), {'started_at': past.strftime('%Y-%m-%d')})
        m = Marche.objects.get(status='OPEN')
        self.assertEqual(m.started_at, past)                 # marché antidaté

    def test_ventes_sum_linked_deliveries(self):
        marche = Marche.objects.create()
        Vente.objects.create(marche=marche, amount=Decimal('1400'), client='Mariam')
        Vente.objects.create(marche=marche, amount=Decimal('3000'))
        self.assertEqual(marche.ventes, Decimal('4400'))

    def test_benefice_formula(self):
        marche = Marche.objects.create(opening_value=Decimal('0'))
        MarcheDepense.objects.create(marche=marche, label='Poisson', amount=Decimal('3000'))
        Vente.objects.create(marche=marche, amount=Decimal('7000'))
        self.assertEqual(marche.benefice, Decimal('4000'))   # 7000 − (3000 − 0)
        MarcheReste.objects.create(marche=marche, label='Poisson', value=Decimal('500'))
        self.assertEqual(marche.benefice, Decimal('4500'))   # 7000 − (3000 − 500)

    def test_add_vente_view_backdated(self):
        self.client.force_login(self.staff)
        marche = Marche.objects.create()
        past = (timezone.localdate() - datetime.timedelta(days=3)).strftime('%Y-%m-%d')
        self.client.post(reverse('marche_vente_add'),
                         {'date': past, 'amount': '2500', 'client': 'Mariam'})
        vente = marche.ventes_lignes.get()
        self.assertEqual(vente.amount, Decimal('2500'))
        self.assertEqual(vente.client, 'Mariam')
        self.assertEqual(vente.date.strftime('%Y-%m-%d'), past)   # vente passée saisie

    def test_recette_du_jour_counts_today_only(self):
        self.client.force_login(self.staff)
        marche = Marche.objects.create()
        Vente.objects.create(marche=marche, amount=Decimal('7000'), date=timezone.localdate())
        Vente.objects.create(marche=marche, amount=Decimal('5000'),
                             date=timezone.localdate() - datetime.timedelta(days=1))
        ctx = self.client.get(reverse('marche_dashboard')).context
        self.assertEqual(ctx['recette_jour'], Decimal('7000'))    # seulement aujourd'hui
        self.assertEqual(ctx['marche'].ventes, Decimal('12000'))  # total du cycle

    def test_opening_value_carries_over(self):
        self.client.force_login(self.staff)
        m1 = Marche.objects.create()
        MarcheDepense.objects.create(marche=m1, label='Riz', amount=Decimal('5000'))
        MarcheReste.objects.create(marche=m1, label='Riz', value=Decimal('800'))
        m1.status = 'CLOSED'
        m1.closed_at = timezone.localdate()
        m1.save()
        self.client.post(reverse('marche_start'))
        m2 = Marche.objects.filter(status='OPEN').first()
        self.assertEqual(m2.opening_value, Decimal('800'))

    def test_close_sets_status_and_restes(self):
        self.client.force_login(self.staff)
        marche = Marche.objects.create()
        MarcheDepense.objects.create(marche=marche, label='Tomate', amount=Decimal('5000'))
        self.client.post(reverse('marche_close'), {'reste_0': '1200'})  # labels = ['Tomate']
        marche.refresh_from_db()
        self.assertEqual(marche.status, 'CLOSED')
        self.assertIsNotNone(marche.closed_at)
        self.assertEqual(marche.total_reste, Decimal('1200'))

    def test_add_depense_from_ingredient(self):
        self.client.force_login(self.staff)
        marche = Marche.objects.create()
        ing = Ingredient.objects.create(name='Sel', stock_quantity=Decimal('0'), unit='kg')
        self.client.post(reverse('marche_depenses'), {f'amount_{ing.id}': '2500'})
        self.assertEqual(marche.depenses.count(), 1)
        self.assertEqual(marche.depenses.first().amount, Decimal('2500'))

    def test_only_one_open_marche_enforced(self):
        Marche.objects.create()
        with self.assertRaises(IntegrityError):
            with transaction.atomic():
                Marche.objects.create()   # deuxième « ouvert » interdit par la contrainte

    def test_edit_vente(self):
        self.client.force_login(self.staff)
        marche = Marche.objects.create()
        v = Vente.objects.create(marche=marche, amount=Decimal('1000'), client='X')
        new_date = (timezone.localdate() - datetime.timedelta(days=2)).strftime('%Y-%m-%d')
        self.client.post(reverse('marche_vente_edit', args=[v.id]),
                         {'date': new_date, 'amount': '2500', 'client': 'Mariam'})
        v.refresh_from_db()
        self.assertEqual(v.amount, Decimal('2500'))
        self.assertEqual(v.client, 'Mariam')
        self.assertEqual(v.date.strftime('%Y-%m-%d'), new_date)

    def test_delete_vente(self):
        self.client.force_login(self.staff)
        marche = Marche.objects.create()
        v = Vente.objects.create(marche=marche, amount=Decimal('1000'))
        self.client.post(reverse('marche_vente_delete', args=[v.id]))
        self.assertFalse(Vente.objects.filter(id=v.id).exists())

    def test_edit_vente_requires_staff(self):
        marche = Marche.objects.create()
        v = Vente.objects.create(marche=marche, amount=Decimal('1000'))
        self.client.force_login(self.user)
        self.assertRedirects(self.client.get(reverse('marche_vente_edit', args=[v.id])), reverse('home'))

    def test_cannot_edit_vente_of_closed_cycle(self):
        self.client.force_login(self.staff)
        marche = Marche.objects.create(status='CLOSED', closed_at=timezone.localdate())
        v = Vente.objects.create(marche=marche, amount=Decimal('1000'))
        resp = self.client.get(reverse('marche_vente_edit', args=[v.id]))
        self.assertEqual(resp.status_code, 404)   # un cycle clôturé est figé

    def test_edit_depense(self):
        self.client.force_login(self.staff)
        m = Marche.objects.create()
        d = MarcheDepense.objects.create(marche=m, label='Poisson', amount=Decimal('5000'))
        self.client.post(reverse('marche_depense_edit', args=[d.id]), {'label': 'Poisson frais', 'amount': '6000'})
        d.refresh_from_db()
        self.assertEqual(d.amount, Decimal('6000'))
        self.assertEqual(d.label, 'Poisson frais')

    def test_delete_depense(self):
        self.client.force_login(self.staff)
        m = Marche.objects.create()
        d = MarcheDepense.objects.create(marche=m, label='Sel', amount=Decimal('1000'))
        self.client.post(reverse('marche_depense_delete', args=[d.id]))
        self.assertFalse(MarcheDepense.objects.filter(id=d.id).exists())

    def test_cannot_edit_depense_of_closed_cycle(self):
        self.client.force_login(self.staff)
        m = Marche.objects.create(status='CLOSED', closed_at=timezone.localdate())
        d = MarcheDepense.objects.create(marche=m, label='X', amount=Decimal('1000'))
        self.assertEqual(self.client.get(reverse('marche_depense_edit', args=[d.id])).status_code, 404)


class CoursesTests(TestCase):
    def setUp(self):
        self.staff = User.objects.create_user('chef', password='x', is_staff=True)
        self.user = User.objects.create_user('bob', password='x')

    def test_requires_staff(self):
        self.client.force_login(self.user)
        self.assertRedirects(self.client.get(reverse('courses')), reverse('home'))

    def test_add_item(self):
        self.client.force_login(self.staff)
        self.client.post(reverse('courses'), {'label': 'Tomate'})
        self.assertTrue(CourseItem.objects.filter(label='Tomate').exists())

    def test_toggle_item(self):
        self.client.force_login(self.staff)
        item = CourseItem.objects.create(label='Sel')
        self.client.post(reverse('course_toggle', args=[item.id]))
        item.refresh_from_db()
        self.assertTrue(item.is_done)
        self.client.post(reverse('course_toggle', args=[item.id]))
        item.refresh_from_db()
        self.assertFalse(item.is_done)

    def test_delete_item(self):
        self.client.force_login(self.staff)
        item = CourseItem.objects.create(label='X')
        self.client.post(reverse('course_delete', args=[item.id]))
        self.assertFalse(CourseItem.objects.filter(id=item.id).exists())

    def test_clear_done_only_removes_checked(self):
        self.client.force_login(self.staff)
        CourseItem.objects.create(label='A', is_done=True)
        CourseItem.objects.create(label='B', is_done=False)
        self.client.post(reverse('course_clear_done'))
        self.assertEqual(CourseItem.objects.count(), 1)
        self.assertEqual(CourseItem.objects.first().label, 'B')

    def test_aide_renders_for_staff(self):
        self.client.force_login(self.staff)
        resp = self.client.get(reverse('aide'))
        self.assertEqual(resp.status_code, 200)
        self.assertContains(resp, 'Comment ça marche')

    def test_aide_requires_staff(self):
        self.client.force_login(self.user)
        self.assertRedirects(self.client.get(reverse('aide')), reverse('home'))


class ServiceWorkerTests(TestCase):
    def test_sw_served_from_root_with_scope_header(self):
        resp = self.client.get('/sw.js')
        self.assertEqual(resp.status_code, 200)
        self.assertIn('javascript', resp['Content-Type'])
        self.assertEqual(resp['Service-Worker-Allowed'], '/')   # portée racine autorisée

    def test_sw_accessible_without_login(self):
        # Le navigateur doit pouvoir charger le SW même non connecté.
        resp = self.client.get(reverse('service_worker'))
        self.assertEqual(resp.status_code, 200)
        self.assertIn('saveurs-paradis-v3', resp.content.decode())


class VenteSyncTests(TestCase):
    def setUp(self):
        self.staff = User.objects.create_user('chef', password='x', is_staff=True)
        self.user = User.objects.create_user('bob', password='x')

    def test_sync_creates_vente(self):
        self.client.force_login(self.staff)
        marche = Marche.objects.create()
        resp = self.client.post(reverse('marche_vente_sync'),
                                {'date': '2026-06-20', 'amount': '7000', 'client': 'Mariam'})
        self.assertEqual(resp.status_code, 200)
        self.assertTrue(resp.json()['ok'])
        vente = marche.ventes_lignes.get()
        self.assertEqual(vente.amount, Decimal('7000'))
        self.assertEqual(vente.client, 'Mariam')
        self.assertEqual(vente.date.strftime('%Y-%m-%d'), '2026-06-20')

    def test_sync_no_open_marche_returns_409(self):
        self.client.force_login(self.staff)
        resp = self.client.post(reverse('marche_vente_sync'), {'amount': '5000'})
        self.assertEqual(resp.status_code, 409)
        self.assertFalse(resp.json()['ok'])    # le téléphone garde la vente en file

    def test_sync_requires_staff(self):
        self.client.force_login(self.user)
        resp = self.client.post(reverse('marche_vente_sync'), {'amount': '5000'})
        self.assertEqual(resp.status_code, 403)

    def test_sync_rejects_invalid_amount(self):
        self.client.force_login(self.staff)
        Marche.objects.create()
        resp = self.client.post(reverse('marche_vente_sync'), {'amount': '0'})
        self.assertEqual(resp.status_code, 400)

    def test_sync_rejects_get(self):
        self.client.force_login(self.staff)
        Marche.objects.create()
        self.assertEqual(self.client.get(reverse('marche_vente_sync')).status_code, 405)


class VenteOpsSyncTests(TestCase):
    """Étape 5b : rejouer hors-ligne les corrections/suppressions de ventes serveur."""
    def setUp(self):
        self.staff = User.objects.create_user('chef', password='x', is_staff=True)
        self.user = User.objects.create_user('bob', password='x')
        self.marche = Marche.objects.create()
        self.vente = Vente.objects.create(
            marche=self.marche, date='2026-06-20', amount=Decimal('5000'), client='Aïcha')

    # --- edit-sync ---
    def test_edit_sync_updates_vente(self):
        self.client.force_login(self.staff)
        resp = self.client.post(reverse('marche_vente_edit_sync', args=[self.vente.id]),
                                {'date': '2026-06-21', 'amount': '9000', 'client': 'Aïcha B'})
        self.assertEqual(resp.status_code, 200)
        self.assertTrue(resp.json()['ok'])
        self.vente.refresh_from_db()
        self.assertEqual(self.vente.amount, Decimal('9000'))
        self.assertEqual(self.vente.client, 'Aïcha B')
        self.assertEqual(self.vente.date.strftime('%Y-%m-%d'), '2026-06-21')

    def test_edit_sync_gone_when_vente_absent(self):
        self.client.force_login(self.staff)
        resp = self.client.post(reverse('marche_vente_edit_sync', args=[999999]), {'amount': '9000'})
        self.assertEqual(resp.status_code, 410)   # le téléphone lâche l'op

    def test_edit_sync_gone_when_marche_closed(self):
        self.client.force_login(self.staff)
        self.marche.status = 'CLOSED'
        self.marche.save()
        resp = self.client.post(reverse('marche_vente_edit_sync', args=[self.vente.id]), {'amount': '9000'})
        self.assertEqual(resp.status_code, 410)   # cycle figé -> op lâchée
        self.vente.refresh_from_db()
        self.assertEqual(self.vente.amount, Decimal('5000'))   # inchangée

    def test_edit_sync_rejects_invalid_amount(self):
        self.client.force_login(self.staff)
        resp = self.client.post(reverse('marche_vente_edit_sync', args=[self.vente.id]), {'amount': '0'})
        self.assertEqual(resp.status_code, 400)

    def test_edit_sync_requires_staff(self):
        self.client.force_login(self.user)
        resp = self.client.post(reverse('marche_vente_edit_sync', args=[self.vente.id]), {'amount': '9000'})
        self.assertEqual(resp.status_code, 403)

    def test_edit_sync_rejects_get(self):
        self.client.force_login(self.staff)
        self.assertEqual(self.client.get(reverse('marche_vente_edit_sync', args=[self.vente.id])).status_code, 405)

    # --- delete-sync ---
    def test_delete_sync_removes_vente(self):
        self.client.force_login(self.staff)
        resp = self.client.post(reverse('marche_vente_delete_sync', args=[self.vente.id]))
        self.assertEqual(resp.status_code, 200)
        self.assertTrue(resp.json()['ok'])
        self.assertFalse(Vente.objects.filter(id=self.vente.id).exists())

    def test_delete_sync_idempotent_when_absent(self):
        self.client.force_login(self.staff)
        resp = self.client.post(reverse('marche_vente_delete_sync', args=[999999]))
        self.assertEqual(resp.status_code, 200)
        self.assertTrue(resp.json()['ok'])   # but atteint -> le téléphone lâche l'op

    def test_delete_sync_skips_closed_marche(self):
        self.client.force_login(self.staff)
        self.marche.status = 'CLOSED'
        self.marche.save()
        resp = self.client.post(reverse('marche_vente_delete_sync', args=[self.vente.id]))
        self.assertEqual(resp.status_code, 200)
        self.assertTrue(Vente.objects.filter(id=self.vente.id).exists())   # cycle figé, pas supprimée

    def test_delete_sync_requires_staff(self):
        self.client.force_login(self.user)
        resp = self.client.post(reverse('marche_vente_delete_sync', args=[self.vente.id]))
        self.assertEqual(resp.status_code, 403)

    def test_delete_sync_rejects_get(self):
        self.client.force_login(self.staff)
        self.assertEqual(self.client.get(reverse('marche_vente_delete_sync', args=[self.vente.id])).status_code, 405)


class OfflineHardeningTests(TestCase):
    """Correctifs issus de la revue adversariale étape 5 : idempotence, cycle, NaN."""
    def setUp(self):
        self.staff = User.objects.create_user('chef', password='x', is_staff=True)
        self.marche = Marche.objects.create()
        self.client.force_login(self.staff)

    def test_sync_idempotent_with_client_uid(self):
        # Un même client_uid rejoué (réessai réseau / double déclenchement) ne crée qu'UNE vente.
        data = {'amount': '5000', 'date': '2026-06-21', 'client': 'A',
                'client_uid': 'local-abc-1', 'marche_id': str(self.marche.id)}
        r1 = self.client.post(reverse('marche_vente_sync'), data)
        r2 = self.client.post(reverse('marche_vente_sync'), data)
        self.assertEqual(r1.status_code, 200)
        self.assertEqual(r2.status_code, 200)
        self.assertEqual(self.marche.ventes_lignes.filter(client_uid='local-abc-1').count(), 1)

    def test_sync_rejects_closed_marche_id(self):
        # Une vente saisie pour un cycle clôturé n'est PAS ré-attribuée à un autre cycle.
        closed = Marche.objects.create(status='CLOSED')
        r = self.client.post(reverse('marche_vente_sync'),
                             {'amount': '5000', 'marche_id': str(closed.id), 'client_uid': 'local-x'})
        self.assertEqual(r.status_code, 410)
        self.assertFalse(Vente.objects.filter(client_uid='local-x').exists())

    def test_sync_without_marche_id_falls_back_to_open(self):
        # Rétrocompatibilité : ancienne file sans marche_id -> rattachée au cycle ouvert.
        r = self.client.post(reverse('marche_vente_sync'), {'amount': '3000'})
        self.assertEqual(r.status_code, 200)
        self.assertEqual(self.marche.ventes_lignes.count(), 1)

    def test_sync_nan_amount_returns_400_not_500(self):
        r = self.client.post(reverse('marche_vente_sync'),
                             {'amount': 'NaN', 'marche_id': str(self.marche.id)})
        self.assertEqual(r.status_code, 400)

    def test_edit_sync_nan_amount_returns_400_not_500(self):
        v = Vente.objects.create(marche=self.marche, amount=Decimal('5000'))
        r = self.client.post(reverse('marche_vente_edit_sync', args=[v.id]), {'amount': 'NaN'})
        self.assertEqual(r.status_code, 400)

    def test_add_view_nan_amount_no_500(self):
        # Vue formulaire : un montant NaN forgé ne doit pas crasher (redirige, aucune vente).
        r = self.client.post(reverse('marche_vente_add'), {'amount': 'NaN', 'date': '2026-06-21'})
        self.assertEqual(r.status_code, 302)
        self.assertEqual(self.marche.ventes_lignes.count(), 0)

    def test_depenses_nan_amount_no_500(self):
        ing = Ingredient.objects.create(name='Tomate', stock_quantity=Decimal('0'), unit='kg')
        r = self.client.post(reverse('marche_depenses'), {f'amount_{ing.id}': 'NaN'})
        self.assertEqual(r.status_code, 302)
        self.assertEqual(self.marche.depenses.count(), 0)
