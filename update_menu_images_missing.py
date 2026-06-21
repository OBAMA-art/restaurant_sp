import os
import django
import urllib.request

# Setup Django
os.environ.setdefault('DJANGO_SETTINGS_MODULE', 'config.settings')
django.setup()

from restaurant.models import Menu

# Missing items only
missing_updates = [
    {
        "name": "Salade d'Avocat du Pays",
        "url": "https://img.passeportsante.net/1200x675/2021-03-24/shutterstock-1701382435.jpg",
        "filename": "salade_avocat.jpg"
    },
    {
        "name": "Jus de Foléré (Bissap)",
        "url": "https://img.passeportsante.net/1200x675/2021-05-18/shutterstock-1772186831.jpg",
        "filename": "jus_folere.jpg"
    },
    {
        "name": "Jus de Gingembre Maison",
        "url": "https://img-3.journaldesfemmes.fr/m9X2e-UjGZ1V1G_643Jp9P9Q_m0=/1500x/smart/6c4493f0b2f54c1598ce473a21532f1a/ccmcms-jdf/32777122.jpg",
        "filename": "jus_gingembre.jpg"
    },
    {
        "name": "Pamplemousse Pressé",
        "url": "https://images.unsplash.com/photo-1546173159-315124a59239?q=80&w=800&auto=format&fit=crop",
        "filename": "pamplemousse.jpg"
    }
]

media_dir = os.path.join("media", "menu_images")

def download_and_update():
    print("Updating missing menu images...")
    opener = urllib.request.build_opener()
    opener.addheaders = [('User-agent', 'Mozilla/5.0')]
    urllib.request.install_opener(opener)

    for item in missing_updates:
        name = item["name"]
        url = item["url"]
        filename = item["filename"]
        target_path = os.path.join(media_dir, filename)
        
        try:
            print(f"Downloading {name}...")
            urllib.request.urlretrieve(url, target_path)
            
            # Update DB
            menu_obj = Menu.objects.filter(name__icontains=name.split('(')[0].strip()).first()
            if menu_obj:
                menu_obj.image = f"menu_images/{filename}"
                menu_obj.save()
                print(f"  [SUCCESS] Linked to {menu_obj.name}")
            else:
                print(f"  [WARNING] Menu item '{name}' not found.")
        except Exception as e:
            print(f"  [ERROR] Failed {name}: {e}")

if __name__ == "__main__":
    download_and_update()
