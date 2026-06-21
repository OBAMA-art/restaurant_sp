import datetime
from decimal import Decimal

from django.db import models
from django.db.models import Sum
from django.contrib.auth.models import AbstractUser
from django.core.exceptions import ValidationError
from django.core.validators import MinValueValidator
from django.utils import timezone

class User(AbstractUser):
    # Les rôles (Client/Staff) peuvent être gérés via `is_staff`.
    # On ajoute juste un champ de contact typique pour les réservations.
    phone_number = models.CharField("numéro de téléphone", max_length=20, blank=True, null=True)

class Category(models.Model):
    name = models.CharField("nom", max_length=100, unique=True)
    description = models.TextField("description", blank=True)

    def __str__(self):
        return self.name

    class Meta:
        verbose_name = "catégorie"
        verbose_name_plural = "catégories"

class Menu(models.Model):
    name = models.CharField("nom", max_length=100)
    description = models.TextField("description", blank=True)
    price = models.DecimalField("prix (FCFA)", max_digits=10, decimal_places=0, validators=[MinValueValidator(0)])
    image = models.ImageField("image", upload_to='menu_images/', blank=True, null=True)
    category = models.ForeignKey(Category, verbose_name="catégorie", related_name='items', on_delete=models.SET_NULL, null=True)
    is_available = models.BooleanField("disponible", default=True)
    recipe_yield = models.PositiveIntegerField(
        "rendement (plats par recette)", default=1,
        validators=[MinValueValidator(1)],
        help_text="Nombre de plats produits par les quantités d'ingrédients ci-dessous. "
                  "Ex : si les ingrédients font 10 plats, mettre 10.",
    )

    def is_in_stock(self, quantity=1):
        """Vérifie que le stock couvre `quantity` plats (consommation = recette ÷ rendement)."""
        yield_ = self.recipe_yield or 1
        for recipe in self.ingredients_needed.all():
            needed = (recipe.quantity_required / yield_) * quantity
            if recipe.ingredient.stock_quantity < needed:
                return False
        return True

    @property
    def batch_cost(self):
        """Coût total des ingrédients de la recette (pour `recipe_yield` plats)."""
        return sum(
            (r.quantity_required * r.ingredient.cost_price for r in self.ingredients_needed.all()),
            Decimal('0'),
        )

    @property
    def cost_price(self):
        """Coût de revient d'UN plat = coût du lot ÷ rendement."""
        return self.batch_cost / (self.recipe_yield or 1)

    @property
    def margin(self):
        """Marge unitaire = prix de vente − coût de revient (FCFA)."""
        return self.price - self.cost_price

    @property
    def max_plates_from_stock(self):
        """Nombre de plats réalisables avec le stock actuel, limité par l'ingrédient
        le plus rare. None si le plat n'a pas de recette."""
        recipes = list(self.ingredients_needed.all())
        if not recipes:
            return None
        yield_ = self.recipe_yield or 1
        counts = []
        for r in recipes:
            per_plate = r.quantity_required / yield_
            if per_plate > 0:
                counts.append(int(r.ingredient.stock_quantity // per_plate))
        return min(counts) if counts else None

    @property
    def potential_margin(self):
        """Marge projetée si l'on prépare et vend tout le stock réalisable.
        None si le plat n'a pas de recette."""
        n = self.max_plates_from_stock
        return None if n is None else n * self.margin

    def __str__(self):
        return self.name

    class Meta:
        verbose_name = "plat"
        verbose_name_plural = "plats"

class Ingredient(models.Model):
    name = models.CharField("nom", max_length=100, unique=True)
    stock_quantity = models.DecimalField("quantité en stock", max_digits=8, decimal_places=2, validators=[MinValueValidator(0)])
    unit = models.CharField("unité", max_length=20, help_text="ex : kg, g, L, ml, unités")
    cost_price = models.DecimalField(
        "prix de revient (FCFA/unité)", max_digits=10, decimal_places=0, default=0,
        validators=[MinValueValidator(0)],
        help_text="Coût d'achat par unité (FCFA, entier), utilisé pour calculer les marges",
    )
    is_archived = models.BooleanField(
        "archivé", default=False,
        help_text="Masque l'ingrédient du stock actif sans le supprimer (réactivable à tout moment)",
    )

    def __str__(self):
        suffix = " — archivé" if self.is_archived else ""
        return f"{self.name} ({self.stock_quantity} {self.unit}){suffix}"

    class Meta:
        verbose_name = "ingrédient"
        verbose_name_plural = "ingrédients"
        ordering = ('is_archived', 'name')

class MenuItemIngredient(models.Model):
    menu_item = models.ForeignKey(Menu, verbose_name="plat", related_name='ingredients_needed', on_delete=models.CASCADE)
    # PROTECT : on ne peut pas supprimer un ingrédient encore utilisé dans une
    # recette (sinon la recette serait silencieusement amputée). On archive.
    ingredient = models.ForeignKey(Ingredient, verbose_name="ingrédient", related_name='used_in', on_delete=models.PROTECT)
    quantity_required = models.DecimalField("quantité requise", max_digits=8, decimal_places=2, validators=[MinValueValidator(0.01)])

    class Meta:
        unique_together = ('menu_item', 'ingredient')
        verbose_name = "ingrédient du plat"
        verbose_name_plural = "ingrédients des plats"

    def __str__(self):
        return f"{self.quantity_required} {self.ingredient.unit} de {self.ingredient.name} pour {self.menu_item.name}"

class Table(models.Model):
    number = models.PositiveIntegerField("numéro", unique=True)
    capacity = models.PositiveIntegerField("capacité")

    def __str__(self):
        return f"Table {self.number} (Capacité : {self.capacity})"

    class Meta:
        verbose_name = "table"
        verbose_name_plural = "tables"

class Reservation(models.Model):
    STATUS_CHOICES = (
        ('PENDING', 'En attente'),
        ('CONFIRMED', 'Confirmée'),
        ('CANCELLED', 'Annulée'),
    )
    client = models.ForeignKey(User, verbose_name="client", related_name='reservations', on_delete=models.CASCADE, null=True, blank=True)
    table = models.ForeignKey(Table, verbose_name="table", related_name='reservations', on_delete=models.CASCADE)
    date = models.DateField("date")
    time = models.TimeField("heure")
    status = models.CharField("statut", max_length=15, choices=STATUS_CHOICES, default='PENDING')

    class Meta:
        # Empêcher le même client de réserver la même table à la même date/heure exactement (double clic).
        # La vraie logique de validation de disponibilité temporelle se fait dans clean().
        unique_together = ('table', 'date', 'time')
        verbose_name = "réservation"
        verbose_name_plural = "réservations"

    # Durée pendant laquelle une table est considérée comme occupée par une réservation.
    SLOT_DURATION = datetime.timedelta(hours=1)

    def clean(self):
        # Une réservation occupe la table pendant SLOT_DURATION. On refuse toute
        # autre réservation (non annulée) sur la même table/date dont le créneau
        # chevauche le nôtre, dans un sens comme dans l'autre.
        new_start = datetime.datetime.combine(self.date, self.time)
        new_end = new_start + self.SLOT_DURATION

        candidates = Reservation.objects.filter(
            table=self.table, date=self.date,
        ).exclude(pk=self.pk).exclude(status='CANCELLED')

        for other in candidates:
            other_start = datetime.datetime.combine(other.date, other.time)
            other_end = other_start + self.SLOT_DURATION
            # Deux intervalles [a, b) et [c, d) se chevauchent ssi a < d et c < b.
            if new_start < other_end and other_start < new_end:
                raise ValidationError(
                    f"La table {self.table.number} est déjà réservée pour ce créneau."
                )

    def save(self, *args, **kwargs):
        self.full_clean()
        super().save(*args, **kwargs)

    def __str__(self):
        client_name = self.client.username if self.client else "Client Anonyme"
        return f"Réservation {client_name} - Table {self.table.number} - {self.date} {self.time}"

class Order(models.Model):
    STATUS_CHOICES = (
        ('PENDING', 'En attente'),
        ('COOKING', 'En cuisine'),
        ('READY', 'Prête'),
        ('PAID', 'Payée'),
        ('CANCELLED', 'Annulée'),
    )
    client = models.ForeignKey(User, verbose_name="client", related_name='orders', on_delete=models.SET_NULL, null=True, blank=True)
    table = models.ForeignKey(Table, verbose_name="table", related_name='orders', on_delete=models.SET_NULL, null=True, blank=True)
    status = models.CharField("statut", max_length=15, choices=STATUS_CHOICES, default='PENDING')
    stock_deducted = models.BooleanField("stock déduit", default=False, help_text="Vrai si les ingrédients ont déjà été retirés du stock")
    created_at = models.DateTimeField("créée le", auto_now_add=True)
    updated_at = models.DateTimeField("mise à jour le", auto_now=True)

    @property
    def total_price(self):
        """Somme des lignes de la commande (prix figé × quantité), en FCFA."""
        return sum(
            (item.price_at_purchase * item.quantity for item in self.items.all()),
            Decimal('0'),
        )

    def __str__(self):
        client_name = self.client.username if self.client else "Anonyme"
        return f"Commande #{self.id} ({client_name}) - {self.get_status_display()}"

    class Meta:
        verbose_name = "commande"
        verbose_name_plural = "commandes"

class OrderItem(models.Model):
    order = models.ForeignKey(Order, verbose_name="commande", related_name='items', on_delete=models.CASCADE)
    menu_item = models.ForeignKey(Menu, verbose_name="plat", on_delete=models.PROTECT)
    quantity = models.PositiveIntegerField("quantité", default=1, validators=[MinValueValidator(1)])
    price_at_purchase = models.DecimalField("prix à l'achat (FCFA)", max_digits=10, decimal_places=0, help_text="Prix figé au moment de la commande (FCFA)")
    recipe_yield_at_purchase = models.PositiveIntegerField(
        "rendement figé", default=1,
        help_text="Rendement du plat figé à la commande, pour restituer EXACTEMENT le stock déduit même si le rendement change ensuite",
    )

    def __str__(self):
        return f"{self.quantity}x {self.menu_item.name} (Commande #{self.order.id})"

    class Meta:
        verbose_name = "ligne de commande"
        verbose_name_plural = "lignes de commande"


# ---------------------------------------------------------------------------
# Module simple « Marché & Bénéfice » (comptabilité par cycle d'approvisionnement)
# ---------------------------------------------------------------------------

class Marche(models.Model):
    """Un cycle d'approvisionnement : des dépenses d'ingrédients sur une période,
    puis un reste estimé à la clôture. Bénéfice = ventes − ingrédients consommés.
    Pensé pour un petit vendeur (pas de recette, pas de coût à l'unité)."""
    STATUS_CHOICES = (('OPEN', 'En cours'), ('CLOSED', 'Clôturé'))
    # Dates (modifiables) : permettent de saisir un marché passé (antidatage).
    started_at = models.DateField("ouvert le", default=timezone.localdate)
    closed_at = models.DateField("clôturé le", null=True, blank=True)
    status = models.CharField("statut", max_length=10, choices=STATUS_CHOICES, default='OPEN')
    opening_value = models.DecimalField(
        "reste reporté (FCFA)", max_digits=10, decimal_places=0, default=0,
        help_text="Valeur des ingrédients restants du marché précédent (déjà payés)",
    )

    class Meta:
        verbose_name = "marché"
        verbose_name_plural = "marchés"
        ordering = ('-started_at', '-id')
        constraints = [
            # Un seul marché « en cours » à la fois (garde-fou niveau base, SQLite OK).
            models.UniqueConstraint(
                fields=['status'], condition=models.Q(status='OPEN'),
                name='un_seul_marche_ouvert',
            ),
        ]

    def __str__(self):
        return f"Marché du {self.started_at:%d/%m/%Y} ({self.get_status_display()})"

    @property
    def total_depense(self):
        return self.depenses.aggregate(s=Sum('amount'))['s'] or Decimal('0')

    @property
    def total_reste(self):
        return self.restes.aggregate(s=Sum('value'))['s'] or Decimal('0')

    @property
    def cout_engage(self):
        """Argent ingrédients en jeu sur le cycle = reste reporté + achats."""
        return self.opening_value + self.total_depense

    @property
    def ventes(self):
        """Total des ventes (livraisons) saisies pour ce cycle."""
        return self.ventes_lignes.aggregate(s=Sum('amount'))['s'] or Decimal('0')

    @property
    def consomme(self):
        """Ingrédients réellement utilisés = engagé − reste."""
        return self.cout_engage - self.total_reste

    @property
    def benefice(self):
        """Bénéfice du cycle = ventes − ingrédients consommés."""
        return self.ventes - self.consomme

    @property
    def reste_a_rembourser(self):
        """Combien de ventes manquent encore pour couvrir le coût engagé (0 si dépassé)."""
        return max(Decimal('0'), self.cout_engage - self.ventes)

    @property
    def benefice_provisoire(self):
        """Bénéfice si tous les ingrédients étaient consommés (borne basse, avant clôture)."""
        return self.ventes - self.cout_engage

    @property
    def labels(self):
        """Noms distincts d'ingrédients achetés ce cycle (pour la clôture), dans l'ordre."""
        seen = []
        for label in self.depenses.values_list('label', flat=True):
            if label not in seen:
                seen.append(label)
        return seen


class MarcheDepense(models.Model):
    marche = models.ForeignKey(Marche, verbose_name="marché", related_name='depenses', on_delete=models.CASCADE)
    label = models.CharField("ingrédient", max_length=100)
    amount = models.DecimalField("montant (FCFA)", max_digits=10, decimal_places=0, validators=[MinValueValidator(0)])
    created_at = models.DateTimeField("ajouté le", auto_now_add=True)

    class Meta:
        verbose_name = "dépense de marché"
        verbose_name_plural = "dépenses de marché"

    def __str__(self):
        return f"{self.label} — {self.amount} FCFA"


class MarcheReste(models.Model):
    marche = models.ForeignKey(Marche, verbose_name="marché", related_name='restes', on_delete=models.CASCADE)
    label = models.CharField("ingrédient", max_length=100)
    value = models.DecimalField("reste (FCFA)", max_digits=10, decimal_places=0, default=0, validators=[MinValueValidator(0)])

    class Meta:
        verbose_name = "reste de marché"
        verbose_name_plural = "restes de marché"

    def __str__(self):
        return f"{self.label} reste {self.value} FCFA"


class Vente(models.Model):
    """Une vente / livraison saisie à la main, rattachée à un cycle de marché.
    La date est modifiable -> permet de saisir des ventes passées (carnet)."""
    marche = models.ForeignKey(Marche, verbose_name="marché", related_name='ventes_lignes', on_delete=models.CASCADE)
    date = models.DateField("date", default=timezone.localdate)
    amount = models.DecimalField("montant (FCFA)", max_digits=10, decimal_places=0, validators=[MinValueValidator(0)])
    client = models.CharField("client", max_length=100, blank=True)
    note = models.CharField("note", max_length=200, blank=True)
    created_at = models.DateTimeField("saisie le", auto_now_add=True)
    # Identifiant local généré par le téléphone (file hors ligne) : rend la synchro
    # idempotente — un même POST rejoué ne crée pas de doublon de vente.
    client_uid = models.CharField("id local", max_length=64, blank=True, db_index=True)

    class Meta:
        verbose_name = "vente"
        verbose_name_plural = "ventes"
        ordering = ('-date', '-id')

    def __str__(self):
        who = self.client or "client"
        return f"{self.amount} FCFA — {who} ({self.date})"


class CourseItem(models.Model):
    """Article de la liste de courses (pense-bête, sans calcul) : à acheter, puis coché."""
    label = models.CharField("article", max_length=100)
    is_done = models.BooleanField("acheté", default=False)
    created_at = models.DateTimeField("ajouté le", auto_now_add=True)

    class Meta:
        verbose_name = "article à acheter"
        verbose_name_plural = "liste de courses"
        ordering = ('is_done', '-id')

    def __str__(self):
        return self.label
