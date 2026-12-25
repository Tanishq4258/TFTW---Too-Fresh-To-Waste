from django.contrib import admin
from .models import Restaurant, FoodListing, Booking, Notification


@admin.register(Restaurant)
class RestaurantAdmin(admin.ModelAdmin):
    list_display = ('business_name', 'city', 'category', 'owner', 'fssai_number', 'fssai_verified', 'status', 'created_at')
    list_filter = ('status', 'fssai_verified', 'city', 'category')
    search_fields = ('business_name', 'owner__email', 'address', 'fssai_number')


@admin.register(FoodListing)
class FoodListingAdmin(admin.ModelAdmin):
    list_display = ('name', 'restaurant', 'category', 'dietary_type', 'is_surprise_box', 'original_price', 'discounted_price', 'quantity_available', 'status')
    list_filter = ('status', 'category', 'dietary_type', 'is_surprise_box', 'restaurant')
    search_fields = ('name', 'description', 'allergens', 'restaurant__business_name')


@admin.register(Booking)
class BookingAdmin(admin.ModelAdmin):
    list_display = ('booking_number', 'customer', 'restaurant', 'listing', 'quantity', 'total_amount', 'commission_amount', 'restaurant_payout_amount', 'status', 'payment_status', 'created_at')
    list_filter = ('status', 'payment_status', 'payment_method')
    search_fields = ('booking_number', 'customer__email', 'restaurant__business_name')


@admin.register(Notification)
class NotificationAdmin(admin.ModelAdmin):
    list_display = ('user', 'title', 'type', 'is_read', 'created_at')
    list_filter = ('is_read', 'type')
