import os
import django
import urllib.request

# Setup Django
os.environ.setdefault('DJANGO_SETTINGS_MODULE', 'config.settings')
django.setup()

from restaurant.models import Menu

media_dir = os.path.join("media", "menu_images")
if not os.path.exists(media_dir):
    os.makedirs(media_dir)

# Map ID to (URL, Filename)
updates = {
    5: ("https://img.passeportsante.net/1200x675/2021-03-24/shutterstock-1701382435.jpg", "salade_avocat.jpg"),
    6: ("https://img.passeportsante.net/1200x675/2021-05-18/shutterstock-1772186831.jpg", "jus_folere.jpg"),
    7: ("https://img-3.journaldesfemmes.fr/m9X2e-UjGZ1V1G_643Jp9P9Q_m0=/1500x/smart/6c4493f0b2f54c1598ce473a21532f1a/ccmcms-jdf/32777122.jpg", "jus_gingembre.jpg"),
    8: ("https://cdn.pixabay.com/photo/2017/01/06/13/39/grapefruit-1957790_1280.jpg", "pamplemousse.jpg")
}

def final_sync():
    print("Finalizing Menu Image Sync...")
    opener = urllib.request.build_opener()
    opener.addheaders = [('User-agent', 'Mozilla/5.0')]
    urllib.request.install_opener(opener)

    for menu_id, (url, filename) in updates.items():
        try:
            print(f"Updating Menu ID {menu_id}...")
            target_path = os.path.join(media_dir, filename)
            urllib.request.urlretrieve(url, target_path)
            
            menu_obj = Menu.objects.get(id=menu_id)
            menu_obj.image = f"menu_images/{filename}"
            menu_obj.save()
            print(f"  [SUCCESS] Updated {menu_obj.name}")
        except Exception as e:
            print(f"  [ERROR] Failed ID {menu_id}: {e}")

if __name__ == "__main__":
    final_sync()
