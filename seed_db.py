import os
import django

# Configuration de l'environnement Django
os.environ.setdefault('DJANGO_SETTINGS_MODULE', 'config.settings')
django.setup()

from restaurant.models import Category, Menu, Ingredient, MenuItemIngredient, Table

def seed_data():
    print("Début du peuplement de la base de données...")

    # 1. Catégories
    cat_dentree, _ = Category.objects.get_or_create(name="Entrées", defaults={'description': "Mises en bouche et petites faims."})
    cat_plat, _ = Category.objects.get_or_create(name="Plats de Résistance", defaults={'description': "Le meilleur de la cuisine camerounaise."})
    cat_boisson, _ = Category.objects.get_or_create(name="Boissons & Jus", defaults={'description': "Rafraîchissements locaux."})

    # 2. Ingrédients (Stock initial)
    ing_ndole, _ = Ingredient.objects.get_or_create(name="Feuilles de Ndolé", defaults={'stock_quantity': 50, 'unit': 'kg'})
    ing_arachide, _ = Ingredient.objects.get_or_create(name="Pâte d'arachide", defaults={'stock_quantity': 20, 'unit': 'kg'})
    ing_viande, _ = Ingredient.objects.get_or_create(name="Viande de bœuf", defaults={'stock_quantity': 30, 'unit': 'kg'})
    ing_banane, _ = Ingredient.objects.get_or_create(name="Banane Plantain", defaults={'stock_quantity': 100, 'unit': 'unités'})
    ing_poulet, _ = Ingredient.objects.get_or_create(name="Poulet", defaults={'stock_quantity': 25, 'unit': 'unités'})
    ing_poisson, _ = Ingredient.objects.get_or_create(name="Poisson Bar", defaults={'stock_quantity': 15, 'unit': 'unités'})
    ing_huile, _ = Ingredient.objects.get_or_create(name="Huile de palme", defaults={'stock_quantity': 10, 'unit': 'L'})

    # 3. Tables (si non existantes)
    for i in range(1, 11):
        Table.objects.get_or_create(number=i, defaults={'capacity': 4 if i <= 5 else 2})

    # 4. Plats (Menu)
    # --- Plat 1: Ndolé Royal ---
    ndole_royal, created = Menu.objects.get_or_create(
        name="Ndolé Royal",
        defaults={
            'description': "Ndolé aux crevettes et viande de bœuf, servi avec miondo ou plantain frit.",
            'price': 4500,
            'category': cat_plat,
            'is_available': True
        }
    )
    if created:
        MenuItemIngredient.objects.create(menu_item=ndole_royal, ingredient=ing_ndole, quantity_required=0.5)
        MenuItemIngredient.objects.create(menu_item=ndole_royal, ingredient=ing_arachide, quantity_required=0.2)
        MenuItemIngredient.objects.create(menu_item=ndole_royal, ingredient=ing_viande, quantity_required=0.3)

    # --- Plat 2: Poulet DG ---
    poulet_dg, created = Menu.objects.get_or_create(
        name="Poulet DG",
        defaults={
            'description': "Poulet Directeur Général : un ragoût de poulet aux plantains frits et petits légumes.",
            'price': 5500,
            'category': cat_plat,
            'is_available': True
        }
    )
    if created:
        MenuItemIngredient.objects.create(menu_item=poulet_dg, ingredient=ing_poulet, quantity_required=0.25)
        MenuItemIngredient.objects.create(menu_item=poulet_dg, ingredient=ing_banane, quantity_required=3)

    # --- Plat 3: Poisson Braisé ---
    poisson_braise, created = Menu.objects.get_or_create(
        name="Poisson Braisé de Kribi",
        defaults={
            'description': "Poisson bar frais braisé au feu de bois, servi avec bobolo et piment.",
            'price': 6000,
            'category': cat_plat,
            'is_available': True
        }
    )
    if created:
        MenuItemIngredient.objects.create(menu_item=poisson_braise, ingredient=ing_poisson, quantity_required=1)

    print("Base de données peuplée avec succès !")

if __name__ == "__main__":
    seed_data()
