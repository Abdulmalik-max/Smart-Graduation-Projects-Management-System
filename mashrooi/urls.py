from django.conf import settings
from django.conf.urls.static import static
from django.contrib import admin
from django.urls import path, include
from django.views.generic import TemplateView
from projects.views import landing_page_view

urlpatterns = [
    path('admin/', admin.site.urls),
    path('i18n/', include('django.conf.urls.i18n')),
    path(
        'sw.js',
        TemplateView.as_view(
            template_name='pwa/sw.js',
            content_type='application/javascript',
        ),
        name='service_worker',
    ),
    path(
        'offline/',
        TemplateView.as_view(template_name='pwa/offline.html'),
        name='offline',
    ),
    path('', landing_page_view, name='landing'),
    path('', include('accounts.urls')),
    path('', include('projects.urls')),
]

if settings.DEBUG:
    urlpatterns += static(settings.MEDIA_URL, document_root=settings.MEDIA_ROOT)
