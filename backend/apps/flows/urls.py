from django.urls import path

from .views import FlowTopView

urlpatterns = [path("flows/top/", FlowTopView.as_view(), name="flows-top")]
