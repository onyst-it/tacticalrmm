from django.urls import path

from . import views

urlpatterns = [
    path("", views.GetSoftware.as_view()),
    path("<agent:agent_id>/", views.GetSoftware.as_view()),
    path("<agent:agent_id>/uninstall/", views.UninstallSoftware.as_view()),
]
