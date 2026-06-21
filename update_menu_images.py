import os
import django
import urllib.request

# Setup Django
os.environ.setdefault('DJANGO_SETTINGS_MODULE', 'config.settings')
django.setup()

from restaurant.models import Menu

# Menu items to update with more reliable URLs
menu_updates = [
    {
        "name": "Ndolé Royal",
        "url": "https://kelianfood.com/wp-content/uploads/2023/07/IMG_5523.jpg",
        "filename": "ndole_royal.jpg"
    },
    {
        "name": "Poulet DG",
        "url": "https://www.camerdish.com/wp-content/uploads/2016/04/poulet-dg.jpg",
        "filename": "poulet_dg.jpg"
    },
    {
        "name": "Poisson Braisé de Kribi",
        "url": "https://kelianfood.com/wp-content/uploads/2023/11/IMG_6360.jpg",
        "filename": "poisson_kribi.jpg"
    },
    {
        "name": "Accras de Morue",
        "url": "https://iod.keplrstatic.com/api/ar_1,c_crop,g_north/c_fill,dpr_auto,f_auto,q_70,w_750/mon_marche/J074_Les_Accras_de_morue_280g.jpg",
        "filename": "accras_morue.jpg"
    },
    {
        "name": "Salade d'Avocat du Pays",
        "url": "https://www.cuisinemaison.net/wp-content/uploads/2014/11/salade-avocat-crevettes.jpg",
        "filename": "salade_avocat.jpg"
    },
    {
        "name": "Jus de Foléré (Bissap)",
        "url": "https://www.camerdish.com/wp-content/uploads/2016/04/jus-de-bissap-folere.jpg",
        "filename": "jus_folere.jpg"
    },
    {
        "name": "Jus de Gingembre Maison",
        "url": "https://www.epices-du-monde.fr/blog/wp-content/uploads/2019/12/jus-de-gingembre.jpg",
        "filename": "jus_gingembre.jpg"
    },
    {
        "name": "Pamplemousse Pressé",
        "url": "https://images.unsplash.com/photo-1546173159-315124a59239?q=80&w=800&auto=format&fit=crop",
        "filename": "pamplemousse.jpg"
    }
]

media_dir = os.path.join("media", "menu_images")
if not os.path.exists(media_dir):
    os.makedirs(media_dir)

def download_and_update():
    print("Starting Menu Image Update (urllib retry)...")
    opener = urllib.request.build_opener()
    opener.addheaders = [('User-agent', 'Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/91.0.4472.124 Safari/537.36')]
    urllib.request.install_opener(opener)

    for item in menu_updates:
        name = item["name"]
        url = item["url"]
        filename = item["filename"]
        target_path = os.path.join(media_dir, filename)
        
        try:
            print(f"Processing: {name}...")
            urllib.request.urlretrieve(url, target_path)
            
            # Check file size
            if os.path.getsize(target_path) < 1000:
                print(f"  [ERROR] File too small ({os.path.getsize(target_path)} bytes), likely a placeholder or failed download.")
                continue

            # Update DB
            menu_obj = Menu.objects.filter(name__icontains=name.split('(')[0].strip()).first()
            if menu_obj:
                menu_obj.image = f"menu_images/{filename}"
                menu_obj.save()
                print(f"  [SUCCESS] Downloaded and linked to {menu_obj.name}")
            else:
                print(f"  [WARNING] Menu item '{name}' not found in DB.")
        except Exception as e:
            print(f"  [ERROR] Failed to process {name}: {e}")

if __name__ == "__main__":
    download_and_update()
    print("Update process completed.")
