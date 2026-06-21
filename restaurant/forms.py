from django import forms
from django.contrib.auth.forms import UserCreationForm, AuthenticationForm

from .models import User

# Classes Bootstrap pour coller au thème sombre/or du site.
_FIELD_CLASS = 'form-control bg-dark text-white border-gold-transparent py-3'


def _style_fields(fields):
    for field in fields.values():
        css = field.widget.attrs.get('class', '')
        field.widget.attrs['class'] = (css + ' ' + _FIELD_CLASS).strip()


class ClientSignupForm(UserCreationForm):
    """Inscription d'un client (modèle User personnalisé, avec téléphone)."""

    email = forms.EmailField(required=True, label="Email")
    phone_number = forms.CharField(max_length=20, required=False, label="Téléphone (optionnel)")

    class Meta:
        model = User
        fields = ('username', 'email', 'phone_number', 'password1', 'password2')

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        _style_fields(self.fields)

    def clean_email(self):
        email = self.cleaned_data.get('email', '').strip()
        if email and User.objects.filter(email__iexact=email).exists():
            raise forms.ValidationError("Un compte existe déjà avec cet email.")
        return email


class StyledAuthenticationForm(AuthenticationForm):
    """Formulaire de connexion stylé pour le thème premium."""

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        _style_fields(self.fields)
