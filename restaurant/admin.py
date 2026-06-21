from django.contrib import admin, messages
from django.db.models import Q
from .models import (
    User, Category, Menu, Ingredient, MenuItemIngredient, Table, Reservation,
    Order, OrderItem, Marche, MarcheDepense, MarcheReste, Vente, CourseItem,
)

@admin.register(User)
class UserAdmin(admin.ModelAdmin):
    list_display = ('username', 'email', 'phone_number', 'is_staff')
    search_fields = ('username', 'email', 'phone_number')

@admin.register(Category)
class CategoryAdmin(admin.ModelAdmin):
    list_display = ('name', 'description')

class MenuItemIngredientInline(admin.TabularInline):
    model = MenuItemIngredient
    extra = 1

    def formfield_for_foreignkey(self, db_field, request, **kwargs):
        # Ne pas proposer les ingrédients archivés inutilisés dans une nouvelle
        # recette ; on garde ceux déjà liés pour ne pas casser l'édition.
        if db_field.name == 'ingredient':
            kwargs['queryset'] = Ingredient.objects.filter(
                Q(is_archived=False) | Q(used_in__isnull=False)
            ).distinct()
        return super().formfield_for_foreignkey(db_field, request, **kwargs)

@admin.register(Menu)
class MenuAdmin(admin.ModelAdmin):
    list_display = ('name', 'category', 'price', 'recipe_yield', 'cost_display', 'margin_display', 'is_available')
    list_filter = ('category', 'is_available')
    search_fields = ('name', 'description')
    inlines = [MenuItemIngredientInline]

    @admin.display(description="coût / plat")
    def cost_display(self, obj):
        return f"{obj.cost_price:.0f} FCFA"

    @admin.display(description="marge / plat")
    def margin_display(self, obj):
        return f"{obj.margin:.0f} FCFA"

class ArchiveStatusFilter(admin.SimpleListFilter):
    """Filtre du stock : Actifs par défaut, avec option Archivés / Tous."""
    title = "statut"
    parameter_name = "statut"

    def lookups(self, request, model_admin):
        return (('archives', 'Archivés'), ('tous', 'Tous'))

    def queryset(self, request, queryset):
        if self.value() == 'archives':
            return queryset.filter(is_archived=True)
        if self.value() == 'tous':
            return queryset
        return queryset.filter(is_archived=False)  # défaut : actifs seulement

    def choices(self, changelist):
        # 'Actifs' devient le choix par défaut (aucun paramètre dans l'URL).
        yield {
            'selected': self.value() is None,
            'query_string': changelist.get_query_string(remove=[self.parameter_name]),
            'display': 'Actifs',
        }
        for lookup, title in self.lookup_choices:
            yield {
                'selected': self.value() == str(lookup),
                'query_string': changelist.get_query_string({self.parameter_name: lookup}),
                'display': title,
            }


@admin.register(Ingredient)
class IngredientAdmin(admin.ModelAdmin):
    list_display = ('name', 'stock_quantity', 'unit', 'cost_price', 'is_archived')
    list_editable = ('cost_price', 'is_archived')
    list_filter = (ArchiveStatusFilter,)
    search_fields = ('name',)
    actions = ['archiver', 'desarchiver']

    def has_delete_permission(self, request, obj=None):
        # On archive au lieu de supprimer : la suppression (individuelle ET
        # groupée) est désactivée pour ne jamais perdre un ingrédient ni amputer
        # les recettes qui l'utilisent.
        return False

    @admin.action(description="Archiver les ingrédients sélectionnés")
    def archiver(self, request, queryset):
        used_names = list(
            queryset.filter(used_in__isnull=False).distinct().values_list('name', flat=True)
        )
        n = queryset.update(is_archived=True)
        self.message_user(request, f"{n} ingrédient(s) archivé(s) — conservés pour réutilisation.")
        if used_names:
            self.message_user(
                request,
                "Encore utilisé(s) dans des recettes : " + ", ".join(used_names)
                + ". Pensez à mettre à jour les plats concernés.",
                level=messages.WARNING,
            )

    @admin.action(description="Désarchiver (réactiver) les ingrédients sélectionnés")
    def desarchiver(self, request, queryset):
        n = queryset.update(is_archived=False)
        self.message_user(request, f"{n} ingrédient(s) réactivé(s).")

@admin.register(Table)
class TableAdmin(admin.ModelAdmin):
    list_display = ('number', 'capacity')

@admin.register(Reservation)
class ReservationAdmin(admin.ModelAdmin):
    list_display = ('client', 'table', 'date', 'time', 'status')
    list_filter = ('status', 'date')
    search_fields = ('client__username', 'table__number')

class OrderItemInline(admin.TabularInline):
    model = OrderItem
    extra = 1
    fields = ('menu_item', 'quantity', 'price_at_purchase')
    readonly_fields = ('price_at_purchase',)

@admin.register(Order)
class OrderAdmin(admin.ModelAdmin):
    list_display = ('id', 'client', 'table', 'status', 'created_at')
    list_filter = ('status', 'created_at')
    inlines = [OrderItemInline]

    def save_formset(self, request, form, formset, change):
        instances = formset.save(commit=False)
        for instance in instances:
            if isinstance(instance, OrderItem):
                if not instance.price_at_purchase:
                    # Figer le prix au moment de l'ajout dans l'admin si non défini
                    instance.price_at_purchase = instance.menu_item.price
                if not instance.pk:
                    # Figer le rendement courant à la création de la ligne
                    instance.recipe_yield_at_purchase = instance.menu_item.recipe_yield or 1
            instance.save()
        formset.save_m2m()


class MarcheDepenseInline(admin.TabularInline):
    model = MarcheDepense
    extra = 1


class MarcheResteInline(admin.TabularInline):
    model = MarcheReste
    extra = 0


class VenteInline(admin.TabularInline):
    model = Vente
    extra = 0
    fields = ('date', 'amount', 'client', 'note')


@admin.register(Marche)
class MarcheAdmin(admin.ModelAdmin):
    list_display = ('started_at', 'status', 'depense_display', 'ventes_display', 'benefice_display')
    list_filter = ('status',)
    inlines = [MarcheDepenseInline, VenteInline, MarcheResteInline]

    @admin.display(description="acheté")
    def depense_display(self, obj):
        return f"{obj.cout_engage:.0f} FCFA"

    @admin.display(description="vendu")
    def ventes_display(self, obj):
        return f"{obj.ventes:.0f} FCFA"

    @admin.display(description="bénéfice")
    def benefice_display(self, obj):
        return f"{obj.benefice:.0f} FCFA"


@admin.register(CourseItem)
class CourseItemAdmin(admin.ModelAdmin):
    list_display = ('label', 'is_done', 'created_at')
    list_filter = ('is_done',)
    list_editable = ('is_done',)
