import os
import django

# Configuration de l'environnement Django
os.environ.setdefault('DJANGO_SETTINGS_MODULE', 'config.settings')
django.setup()

from restaurant.models import Category, Menu, Ingredient, MenuItemIngredient, Table

def seed_more_data():
    print("Ajout d'entrées et de boissons au menu...")

    # Récupération des catégories
    cat_dentree, _ = Category.objects.get_or_create(name="Entrées")
    cat_plat, _ = Category.objects.get_or_create(name="Plats de Résistance")
    cat_boisson, _ = Category.objects.get_or_create(name="Boissons & Jus")

    # 1. Entrées
    accras, created = Menu.objects.get_or_create(
        name="Accras de Morue",
        defaults={
            'description': "Beignets de morue croustillants et épicés, servis avec une sauce chien.",
            'price': 2500,
            'category': cat_dentree,
            'is_available': True
        }
    )
    
    salade_avocat, created = Menu.objects.get_or_create(
        name="Salade d'Avocat du Pays",
        defaults={
            'description': "Avocat onctueux, crevettes de Douala et vinaigrette locale.",
            'price': 3000,
            'category': cat_dentree,
            'is_available': True
        }
    )

    # 2. Boissons & Jus
    jus_folere, created = Menu.objects.get_or_create(
        name="Jus de Foléré (Bissap)",
        defaults={
            'description': "Infusion de fleurs d'hibiscus rouge, menthe fraîche et sucre bio.",
            'price': 1000,
            'category': cat_boisson,
            'is_available': True
        }
    )

    jus_gingembre, created = Menu.objects.get_or_create(
        name="Jus de Gingembre Maison",
        defaults={
            'description': "Pur jus de gingembre pressé, citron vert et miel du Nord.",
            'price': 1500,
            'category': cat_boisson,
            'is_available': True
        }
    )

    pamplemousse, created = Menu.objects.get_or_create(
        name="Pamplemousse Pressé",
        defaults={
            'description': "Jus de pamplemousse frais des vergers du Moungo.",
            'price': 1200,
            'category': cat_boisson,
            'is_available': True
        }
    )

    print("Entrées et boissons ajoutées avec succès !")

if __name__ == "__main__":
    seed_more_data()
