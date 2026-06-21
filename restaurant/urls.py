from django.urls import path
from django.contrib.auth import views as auth_views
from . import views
from .forms import StyledAuthenticationForm

urlpatterns = [
    path('', views.home, name='home'),
    # Authentification publique (client).
    path('login/', auth_views.LoginView.as_view(
        template_name='registration/login.html',
        authentication_form=StyledAuthenticationForm,
        redirect_authenticated_user=True,
    ), name='login'),
    path('logout/', auth_views.LogoutView.as_view(), name='logout'),
    path('register/', views.register, name='register'),
    path('menu/', views.menu_view, name='menu'),
    path('book/', views.book_table, name='book_table'),
    path('cart/', views.view_cart, name='view_cart'),
    path('cart/status/', views.cart_status, name='cart_status'),
    path('cart/add/<int:item_id>/', views.add_to_cart, name='add_to_cart'),
    path('cart/add-ajax/<int:item_id>/', views.add_to_cart_ajax, name='add_to_cart_ajax'),
    path('checkout/', views.checkout, name='checkout'),
    path('profile/', views.profile_view, name='profile_view'),
    path('kitchen/', views.kitchen_dashboard, name='kitchen_dashboard'),
    path('finances/', views.finances_dashboard, name='finances_dashboard'),
    path('marche/', views.marche_dashboard, name='marche_dashboard'),
    path('marche/demarrer/', views.marche_start, name='marche_start'),
    path('marche/depenses/', views.marche_depenses, name='marche_depenses'),
    path('marche/vente/', views.marche_vente_add, name='marche_vente_add'),
    path('marche/vente/<int:vente_id>/modifier/', views.marche_vente_edit, name='marche_vente_edit'),
    path('marche/vente/<int:vente_id>/supprimer/', views.marche_vente_delete, name='marche_vente_delete'),
    path('marche/vente/sync/', views.marche_vente_sync, name='marche_vente_sync'),
    path('marche/vente/<int:vente_id>/edit-sync/', views.marche_vente_edit_sync, name='marche_vente_edit_sync'),
    path('marche/vente/<int:vente_id>/delete-sync/', views.marche_vente_delete_sync, name='marche_vente_delete_sync'),
    path('marche/depense/<int:depense_id>/modifier/', views.marche_depense_edit, name='marche_depense_edit'),
    path('marche/depense/<int:depense_id>/supprimer/', views.marche_depense_delete, name='marche_depense_delete'),
    path('marche/cloturer/', views.marche_close, name='marche_close'),
    path('courses/', views.courses, name='courses'),
    path('courses/<int:item_id>/toggle/', views.course_toggle, name='course_toggle'),
    path('courses/<int:item_id>/supprimer/', views.course_delete, name='course_delete'),
    path('courses/vider/', views.course_clear_done, name='course_clear_done'),
    path('aide/', views.aide, name='aide'),
    path('sw.js', views.service_worker, name='service_worker'),
    path('kitchen/update/<int:order_id>/<str:new_status>/', views.update_order_status, name='update_order_status'),
    path('kitchen/check-new-orders/', views.check_new_orders, name='check_new_orders'),
]
