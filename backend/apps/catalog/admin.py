from django.contrib import admin

from .models import Committee, Condition, Location

admin.site.register(Committee)
admin.site.register(Location)
admin.site.register(Condition)
