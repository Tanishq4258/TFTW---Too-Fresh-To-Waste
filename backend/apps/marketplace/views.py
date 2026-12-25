"""
Marketplace views for Too Fresh To Waste.
Provides endpoints for Customer, Restaurant, and Admin panels.
"""

import math
import re
import secrets
from decimal import Decimal
from django.core.cache import cache
from django.db import transaction
from django.db.models import Sum, Count, Q, F
from django.utils import timezone
from datetime import timedelta

from rest_framework import status
from rest_framework.views import APIView
from rest_framework.response import Response
from rest_framework.permissions import AllowAny, IsAuthenticated

from .models import Restaurant, FoodListing, Booking, Notification
from .serializers import (
    RestaurantSerializer,
    FoodListingSerializer,
    BookingSerializer,
    CreateBookingSerializer,
    NotificationSerializer,
)
from .permissions import IsAdminRole, IsRestaurantRole
from .realtime import broadcast_marketplace_event, send_booking_event
from .cache_utils import (
    NS_LISTINGS,
    NS_RESTAURANTS,
    STATS_CACHE_KEY,
    safe_cache_get,
    safe_cache_set,
    make_cache_key,
    invalidate_listings_cache,
    invalidate_restaurants_cache,
    invalidate_stats_cache,
    listings_ttl,
    restaurants_ttl,
    stats_ttl,
)
from django.contrib.auth import get_user_model

User = get_user_model()
import re

def _haversine_km(lat1, lng1, lat2, lng2):
    """Great-circle distance between two lat/lng points in kilometres."""
    r = 6371.0
    phi1, phi2 = math.radians(float(lat1)), math.radians(float(lat2))
    dphi = math.radians(float(lat2) - float(lat1))
    dlambda = math.radians(float(lng2) - float(lng1))
    a = math.sin(dphi / 2) ** 2 + math.cos(phi1) * math.cos(phi2) * math.sin(dlambda / 2) ** 2
    return 2 * r * math.atan2(math.sqrt(a), math.sqrt(1 - a))


def _expire_stale_listings():
    """
    Finds active listings that were created on a previous day OR whose 
    pickup time has finished today, and marks them as 'expired'.
    """
    now = timezone.localtime(timezone.now())
    today_date = now.date()
    current_hour = now.hour
    current_min = now.minute

    active_listings = FoodListing.objects.filter(status='active')
    to_update = []
    
    for listing in active_listings:
        listing_date = timezone.localtime(listing.created_at).date()
        expired = False
        
        if listing_date < today_date:
            expired = True
        else:
            match = re.search(r'(\d{1,2}):(\d{2})\s*(AM|PM|am|pm)?', str(listing.pickup_end))
            if match:
                h = int(match.group(1))
                m = int(match.group(2))
                meridiem = match.group(3)
                if meridiem:
                    meridiem = meridiem.lower()
                    if meridiem == 'pm' and h < 12:
                        h += 12
                    elif meridiem == 'am' and h == 12:
                        h = 0
                if current_hour > h or (current_hour == h and current_min > m):
                    expired = True
                    
        if expired:
            listing.status = 'expired'
            to_update.append(listing)
    
    if to_update:
        FoodListing.objects.bulk_update(to_update, ['status'])
        invalidate_listings_cache()


# ─── RESTAURANT PROFILE VIEWS ──────────────────────────────────────────────────

class RestaurantListCreateView(APIView):
    """
    GET: Public list of active restaurants
    POST: Create a restaurant profile for current business/restaurant user
    """
    def get_permissions(self):
        if self.request.method == 'GET':
            return [AllowAny()]
        return [IsAuthenticated()]

    def get(self, request):
        city = (request.query_params.get('city') or '').strip()
        search = (request.query_params.get('search') or '').strip()
        cache_key = make_cache_key(NS_RESTAURANTS, {'city': city.lower(), 'search': search.lower()})
        cached = safe_cache_get(cache_key)
        if cached is not None:
            resp = Response(cached, status=status.HTTP_200_OK)
            resp['X-Cache'] = 'HIT'
            return resp

        qs = Restaurant.objects.filter(status='active')
        if city:
            qs = qs.filter(city__iexact=city)
        if search:
            qs = qs.filter(Q(business_name__icontains=search) | Q(description__icontains=search))
        data = RestaurantSerializer(qs, many=True).data
        safe_cache_set(cache_key, data, timeout=restaurants_ttl())
        resp = Response(data, status=status.HTTP_200_OK)
        resp['X-Cache'] = 'MISS'
        return resp

    def post(self, request):
        user = request.user
        # Check if restaurant profile already exists
        if hasattr(user, 'restaurant_profile'):
            return Response(
                {"error": "Restaurant profile already exists for this account."},
                status=status.HTTP_400_BAD_REQUEST,
            )

        data = request.data.copy()
        data.pop('status', None)
        serializer = RestaurantSerializer(data=data)
        if serializer.is_valid():
            # Always start new restaurants as 'pending' until an admin approves them
            restaurant = serializer.save(owner=user, status='pending')
            # Ensure user account_type is set to restaurant
            if user.account_type != 'restaurant' and not (user.is_staff or user.is_superuser):
                user.account_type = 'restaurant'
                user.save(update_fields=['account_type'])
            invalidate_restaurants_cache(restaurant.id)
            return Response(RestaurantSerializer(restaurant).data, status=status.HTTP_201_CREATED)
        return Response(serializer.errors, status=status.HTTP_400_BAD_REQUEST)


class RestaurantDetailView(APIView):
    """
    GET: Details of a single restaurant + their active listings
    PATCH: Update restaurant profile (Owner or Admin)
    """
    def get_permissions(self):
        if self.request.method == 'GET':
            return [AllowAny()]
        return [IsAuthenticated()]

    def get(self, request, pk):
        user = request.user
        is_anon = not user.is_authenticated
        cache_key = f"tftw:restaurant:{pk}"

        # Fast cached path for anonymous public visitors (active restaurants only)
        if is_anon:
            cached = safe_cache_get(cache_key)
            if cached is not None:
                resp = Response(cached, status=status.HTTP_200_OK)
                resp['X-Cache'] = 'HIT'
                return resp

        try:
            restaurant = Restaurant.objects.get(pk=pk)
        except Restaurant.DoesNotExist:
            return Response({"error": "Restaurant not found."}, status=status.HTTP_404_NOT_FOUND)

        is_owner_or_admin = bool(
            user.is_authenticated and (
                restaurant.owner_id == user.id
                or getattr(user, 'account_type', '') == 'admin'
                or user.is_staff
                or user.is_superuser
            )
        )
        if restaurant.status != 'active' and not is_owner_or_admin:
            return Response({"error": "Restaurant not found."}, status=status.HTTP_404_NOT_FOUND)

        _expire_stale_listings()
        serializer = RestaurantSerializer(restaurant)
        data = serializer.data
        # Include active listings
        listings = restaurant.listings.filter(status='active')
        data['listings'] = FoodListingSerializer(listings, many=True).data

        if restaurant.status == 'active':
            safe_cache_set(cache_key, data, timeout=restaurants_ttl())
        resp = Response(data, status=status.HTTP_200_OK)
        resp['X-Cache'] = 'MISS'
        return resp

    def patch(self, request, pk):
        try:
            restaurant = Restaurant.objects.get(pk=pk)
        except Restaurant.DoesNotExist:
            return Response({"error": "Restaurant not found."}, status=status.HTTP_404_NOT_FOUND)

        # Check permissions: owner or admin
        user = request.user
        is_admin = user.account_type == 'admin' or user.is_staff or user.is_superuser
        if restaurant.owner != user and not is_admin:
            return Response({"error": "You do not have permission to modify this restaurant."}, status=status.HTTP_403_FORBIDDEN)

        # Restaurants must NEVER change their own approval status
        if 'status' in request.data and not is_admin:
            return Response(
                {"error": "Only an administrator can change a restaurant's approval status."},
                status=status.HTTP_403_FORBIDDEN,
            )

        serializer = RestaurantSerializer(restaurant, data=request.data, partial=True)
        if serializer.is_valid():
            serializer.save()
            invalidate_restaurants_cache(restaurant.id)
            return Response(serializer.data, status=status.HTTP_200_OK)
        return Response(serializer.errors, status=status.HTTP_400_BAD_REQUEST)


class MyRestaurantProfileView(APIView):
    """
    GET /api/restaurants/me/
    Returns the restaurant profile of the currently logged-in business user,
    or auto-creates a starter profile if they registered as 'business' or 'restaurant'.
    """
    permission_classes = [IsAuthenticated]

    def get(self, request):
        user = request.user
        if not (user.account_type in ('restaurant', 'business') or user.is_staff or user.is_superuser):
            return Response({"error": "Account is not a restaurant partner."}, status=status.HTTP_403_FORBIDDEN)

        restaurant, created = Restaurant.objects.get_or_create(
            owner=user,
            defaults={
                'business_name': f"{user.first_name}'s Kitchen",
                'description': 'Delicious freshly prepared surplus food.',
                'category': 'Cafe & Bakery',
                'address': 'Pending address',
                'city': 'Chandigarh',
                'phone': user.phone or '',
                'banner_image': 'assets/images/hero_food.jpg',
                'status': 'pending',
            }
        )
        serializer = RestaurantSerializer(restaurant)
        return Response(serializer.data, status=status.HTTP_200_OK)

    def patch(self, request):
        user = request.user
        if not (user.account_type in ('restaurant', 'business') or user.is_staff or user.is_superuser):
            return Response({"error": "Account is not a restaurant partner."}, status=status.HTTP_403_FORBIDDEN)

        restaurant = getattr(user, 'restaurant_profile', None)
        if not restaurant:
            return Response({"error": "Restaurant profile not found."}, status=status.HTTP_404_NOT_FOUND)

        is_admin = user.account_type == 'admin' or user.is_staff or user.is_superuser
        if ('status' in request.data or 'fssai_verified' in request.data) and not is_admin:
            return Response(
                {"error": "Only an administrator can change approval or FSSAI verification status."},
                status=status.HTTP_403_FORBIDDEN,
            )

        serializer = RestaurantSerializer(restaurant, data=request.data, partial=True)
        if serializer.is_valid():
            serializer.save()
            invalidate_restaurants_cache(restaurant.id)
            return Response(serializer.data, status=status.HTTP_200_OK)
        return Response(serializer.errors, status=status.HTTP_400_BAD_REQUEST)


# ─── FOOD LISTING VIEWS ────────────────────────────────────────────────────────

class FoodListingListCreateView(APIView):
    """
    GET: Public browsing of surplus food listings with filters (search, category, city, max_price).
    POST: Restaurant creates a surplus food listing. Broadcasts listing_created.
    """
    def get_permissions(self):
        if self.request.method == 'GET':
            return [AllowAny()]
        return [IsAuthenticated()]

    def get(self, request):
        # Filters (lat/lng are applied AFTER reading the cache so all nearby users share hits)
        category = (request.query_params.get('category') or '').strip()
        search = (request.query_params.get('search') or '').strip()
        city = (request.query_params.get('city') or '').strip()
        max_price = (request.query_params.get('max_price') or '').strip()
        dietary_type = (request.query_params.get('dietary_type') or '').strip()
        is_surprise_box = (request.query_params.get('is_surprise_box') or '').strip().lower()
        allergen_exclude = (request.query_params.get('allergen_exclude') or '').strip().lower()
        sort = (request.query_params.get('sort') or 'newest').strip()
        lat_param = request.query_params.get('lat')
        lng_param = request.query_params.get('lng')

        base_sort = 'newest' if sort == 'distance' else sort
        cache_key = make_cache_key(NS_LISTINGS, {
            'category': category,
            'search': search.lower(),
            'city': city.lower(),
            'max_price': max_price,
            'dietary_type': dietary_type,
            'is_surprise_box': is_surprise_box in ('true', '1', 'yes'),
            'allergen_exclude': allergen_exclude,
            'sort': base_sort,
        })

        base_data = safe_cache_get(cache_key)
        cache_status = 'HIT'

        if base_data is None:
            cache_status = 'MISS'
            _expire_stale_listings()
            qs = FoodListing.objects.filter(status='active', restaurant__status='active')

            if category and category != 'all':
                qs = qs.filter(category=category)
            if dietary_type and dietary_type != 'all':
                qs = qs.filter(dietary_type=dietary_type)
            if is_surprise_box in ('true', '1', 'yes'):
                qs = qs.filter(is_surprise_box=True)
            if search:
                qs = qs.filter(
                    Q(name__icontains=search) |
                    Q(description__icontains=search) |
                    Q(restaurant__business_name__icontains=search)
                )
            if city:
                qs = qs.filter(restaurant__city__iexact=city)
            if max_price:
                try:
                    qs = qs.filter(discounted_price__lte=Decimal(max_price))
                except Exception:
                    pass
            if allergen_exclude:
                for alg in [a.strip() for a in allergen_exclude.split(',') if a.strip()]:
                    qs = qs.exclude(allergens__icontains=alg)

            qs = qs.select_related('restaurant')

            if base_sort == 'price_low':
                qs = qs.order_by('discounted_price')
            elif base_sort == 'price_high':
                qs = qs.order_by('-discounted_price')
            elif base_sort == 'discount':
                qs = qs.order_by(F('original_price') - F('discounted_price')).reverse()
            else:
                qs = qs.order_by('-created_at')

            base_data = FoodListingSerializer(list(qs), many=True).data
            safe_cache_set(cache_key, base_data, timeout=listings_ttl())

        # Compute per-user Haversine distance in memory without fragmenting the cache
        if lat_param and lng_param:
            try:
                user_lat = float(lat_param)
                user_lng = float(lng_param)
                items = []
                for row in base_data:
                    item = dict(row)
                    rlat = item.get('restaurant_latitude')
                    rlng = item.get('restaurant_longitude')
                    if rlat is not None and rlng is not None:
                        item['distance_km'] = round(_haversine_km(user_lat, user_lng, rlat, rlng), 2)
                    items.append(item)
                if sort == 'distance':
                    items.sort(key=lambda x: x['distance_km'] if x.get('distance_km') is not None else float('inf'))
                resp = Response(items, status=status.HTTP_200_OK)
                resp['X-Cache'] = cache_status
                return resp
            except (ValueError, TypeError):
                pass

        resp = Response(base_data, status=status.HTTP_200_OK)
        resp['X-Cache'] = cache_status
        return resp

    def post(self, request):
        user = request.user
        if not (user.account_type in ('restaurant', 'business') or user.is_staff or user.is_superuser):
            return Response({"error": "Only restaurant accounts can create listings."}, status=status.HTTP_403_FORBIDDEN)

        # Get or create restaurant profile (new profiles start as 'pending')
        restaurant, _ = Restaurant.objects.get_or_create(
            owner=user,
            defaults={
                'business_name': f"{user.first_name}'s Kitchen",
                'description': 'Surplus food partner.',
                'category': 'Bakery & Cafe',
                'address': 'Pending address',
                'city': 'Chandigarh',
                'status': 'pending',
            }
        )

        is_admin = user.account_type == 'admin' or user.is_staff or user.is_superuser
        if restaurant.status != 'active' and not is_admin:
            return Response(
                {"error": "Your restaurant account is pending admin approval. You can publish listings once approved."},
                status=status.HTTP_403_FORBIDDEN,
            )

        data = request.data.copy()
        # Default quantity_available to quantity if not supplied
        if 'quantity' in data and 'quantity_available' not in data:
            data['quantity_available'] = data['quantity']

        serializer = FoodListingSerializer(data=data)
        if serializer.is_valid():
            listing = serializer.save(restaurant=restaurant)
            listing_data = FoodListingSerializer(listing).data
            invalidate_listings_cache(listing.id)

            # Broadcast safe public listing event to authenticated clients
            if restaurant.status == 'active' and listing.status == 'active':
                broadcast_marketplace_event("listing_created", listing_data)

            return Response(listing_data, status=status.HTTP_201_CREATED)
        return Response(serializer.errors, status=status.HTTP_400_BAD_REQUEST)


class FoodListingDetailView(APIView):
    """
    GET: Details of a food listing
    PATCH: Update listing (Owner restaurant or Admin). Broadcasts listing_updated.
    DELETE: Soft-delete/deactivate listing. Broadcasts listing_deleted.
    """
    def get_permissions(self):
        if self.request.method == 'GET':
            return [AllowAny()]
        return [IsAuthenticated()]

    def get(self, request, pk):
        cache_key = f"tftw:listing:{pk}"
        cached = safe_cache_get(cache_key)
        if cached is not None:
            resp = Response(cached, status=status.HTTP_200_OK)
            resp['X-Cache'] = 'HIT'
            return resp

        try:
            listing = FoodListing.objects.select_related('restaurant').get(pk=pk)
        except FoodListing.DoesNotExist:
            return Response({"error": "Listing not found."}, status=status.HTTP_404_NOT_FOUND)
        data = FoodListingSerializer(listing).data
        safe_cache_set(cache_key, data, timeout=listings_ttl())
        resp = Response(data, status=status.HTTP_200_OK)
        resp['X-Cache'] = 'MISS'
        return resp

    def patch(self, request, pk):
        try:
            listing = FoodListing.objects.get(pk=pk)
        except FoodListing.DoesNotExist:
            return Response({"error": "Listing not found."}, status=status.HTTP_404_NOT_FOUND)

        user = request.user
        is_admin = user.account_type == 'admin' or user.is_staff or user.is_superuser
        if listing.restaurant.owner != user and not is_admin:
            return Response({"error": "Permission denied."}, status=status.HTTP_403_FORBIDDEN)

        serializer = FoodListingSerializer(listing, data=request.data, partial=True)
        if serializer.is_valid():
            updated = serializer.save()
            # If quantity_available becomes 0, mark sold_out automatically
            if updated.quantity_available == 0 and updated.status == 'active':
                updated.status = 'sold_out'
                updated.save(update_fields=['status'])
            elif updated.quantity_available > 0 and updated.status == 'sold_out':
                updated.status = 'active'
                updated.save(update_fields=['status'])

            updated_data = FoodListingSerializer(updated).data
            invalidate_listings_cache(updated.id)
            broadcast_marketplace_event("listing_updated", updated_data)
            return Response(updated_data, status=status.HTTP_200_OK)
        return Response(serializer.errors, status=status.HTTP_400_BAD_REQUEST)

    def delete(self, request, pk):
        try:
            listing = FoodListing.objects.get(pk=pk)
        except FoodListing.DoesNotExist:
            return Response({"error": "Listing not found."}, status=status.HTTP_404_NOT_FOUND)

        user = request.user
        is_admin = user.account_type == 'admin' or user.is_staff or user.is_superuser
        if listing.restaurant.owner != user and not is_admin:
            return Response({"error": "Permission denied."}, status=status.HTTP_403_FORBIDDEN)

        listing.status = 'inactive'
        listing.save(update_fields=['status'])
        invalidate_listings_cache(listing.id)
        broadcast_marketplace_event("listing_deleted", {"id": listing.id})
        return Response({"message": "Listing deactivated successfully."}, status=status.HTTP_200_OK)


class QuickSurpriseBoxView(APIView):
    """
    POST /api/listings/surprise-box/
    Lets an approved restaurant publish a Surprise Box in seconds with sensible defaults.
    """
    permission_classes = [IsAuthenticated]

    DEFAULT_IMAGES = {
        'bakery': 'assets/images/bakery_box.jpg',
        'meals': 'assets/images/cafe_box.jpg',
        'desserts': 'assets/images/dessert_box.jpg',
    }

    def post(self, request):
        user = request.user
        if not (user.account_type in ('restaurant', 'business') or user.is_staff or user.is_superuser):
            return Response({"error": "Only restaurant accounts can create Surprise Boxes."}, status=status.HTTP_403_FORBIDDEN)

        restaurant = getattr(user, 'restaurant_profile', None)
        if not restaurant:
            return Response({"error": "Restaurant profile not found."}, status=status.HTTP_404_NOT_FOUND)

        is_admin = user.account_type == 'admin' or user.is_staff or user.is_superuser
        if restaurant.status != 'active' and not is_admin:
            return Response(
                {"error": "Your restaurant account is pending admin approval."},
                status=status.HTTP_403_FORBIDDEN,
            )

        category = request.data.get('category', 'bakery')
        qty = request.data.get('quantity', 3)
        payload = {
            'name': (request.data.get('name') or f"{restaurant.business_name} Surprise Box").strip()[:150],
            'description': (request.data.get('description') or "A fresh surprise assortment of today's surplus items packed right before pickup.").strip(),
            'category': category,
            'dietary_type': request.data.get('dietary_type', 'veg'),
            'allergens': (request.data.get('allergens') or '').strip(),
            'is_surprise_box': True,
            'image': request.data.get('image') or self.DEFAULT_IMAGES.get(category, 'assets/images/bakery_box.jpg'),
            'original_price': request.data.get('original_price', '350.00'),
            'discounted_price': request.data.get('discounted_price', '129.00'),
            'quantity': qty,
            'quantity_available': qty,
            'pickup_start': request.data.get('pickup_start', '7:30 PM'),
            'pickup_end': request.data.get('pickup_end', '9:00 PM'),
            'pickup_instructions': request.data.get('pickup_instructions', 'Show your TFTW pickup code at the counter.'),
        }

        serializer = FoodListingSerializer(data=payload)
        if serializer.is_valid():
            listing = serializer.save(restaurant=restaurant, is_surprise_box=True)
            listing_data = FoodListingSerializer(listing).data
            invalidate_listings_cache(listing.id)
            if restaurant.status == 'active' and listing.status == 'active':
                broadcast_marketplace_event("listing_created", listing_data)
            return Response(listing_data, status=status.HTTP_201_CREATED)
        return Response(serializer.errors, status=status.HTTP_400_BAD_REQUEST)


class MyRestaurantListingsView(APIView):
    """
    GET: Listings belonging to the logged-in restaurant owner.
    """
    permission_classes = [IsAuthenticated]

    def get(self, request):
        user = request.user
        if not hasattr(user, 'restaurant_profile'):
            return Response([], status=status.HTTP_200_OK)

        _expire_stale_listings()
        listings = user.restaurant_profile.listings.all().order_by('-created_at')
        serializer = FoodListingSerializer(listings, many=True)
        return Response(serializer.data, status=status.HTTP_200_OK)


# ─── BOOKINGS / ORDERS VIEWS ──────────────────────────────────────────────────

class BookingListCreateView(APIView):
    """
    GET:
      - Customers get their bookings
      - Restaurants get bookings for their restaurant
      - Admins get all bookings
    POST:
      - Authenticated customer creates a booking (atomic transaction).
        Broadcasts booking_created immediately.
    """
    permission_classes = [IsAuthenticated]

    def get(self, request):
        user = request.user
        is_admin = user.account_type == 'admin' or user.is_staff or user.is_superuser

        if is_admin:
            qs = Booking.objects.all().select_related('customer', 'restaurant', 'listing')
        elif user.account_type in ('restaurant', 'business'):
            if hasattr(user, 'restaurant_profile'):
                qs = Booking.objects.filter(restaurant=user.restaurant_profile).select_related('customer', 'restaurant', 'listing')
            else:
                qs = Booking.objects.none()
        else:
            qs = Booking.objects.filter(customer=user).select_related('customer', 'restaurant', 'listing')

        # Status filter
        status_param = request.query_params.get('status')
        if status_param:
            qs = qs.filter(status__iexact=status_param)

        serializer = BookingSerializer(qs.order_by('-created_at'), many=True, context={'request': request})
        return Response(serializer.data, status=status.HTTP_200_OK)

    def post(self, request):
        serializer = CreateBookingSerializer(data=request.data, context={'request': request})
        if not serializer.is_valid():
            return Response(serializer.errors, status=status.HTTP_400_BAD_REQUEST)

        try:
            booking = serializer.save()
            booking_data = BookingSerializer(booking, context={'request': request}).data
            invalidate_listings_cache(booking.listing_id)

            # Send strictly role-scoped real-time events (never leaks pickup codes/PII)
            send_booking_event("booking_created", booking)

            return Response(booking_data, status=status.HTTP_201_CREATED)
        except Exception as exc:
            return Response({"error": str(exc)}, status=status.HTTP_400_BAD_REQUEST)


class BookingDetailView(APIView):
    """
    GET: Details of a single booking
    """
    permission_classes = [IsAuthenticated]

    def get(self, request, pk):
        try:
            booking = Booking.objects.select_related('customer', 'restaurant', 'listing').get(pk=pk)
        except Booking.DoesNotExist:
            return Response({"error": "Booking not found."}, status=status.HTTP_404_NOT_FOUND)

        user = request.user
        is_admin = user.account_type == 'admin' or user.is_staff or user.is_superuser
        is_restaurant_owner = (booking.restaurant.owner == user)
        is_customer = (booking.customer == user)

        if not (is_admin or is_restaurant_owner or is_customer):
            return Response({"error": "Access denied."}, status=status.HTTP_403_FORBIDDEN)

        return Response(BookingSerializer(booking, context={'request': request}).data, status=status.HTTP_200_OK)


class BookingStatusUpdateView(APIView):
    """
    PATCH /api/bookings/<id>/status/
    Updates booking status:
      PENDING -> CONFIRMED -> READY_FOR_PICKUP -> COMPLETED
      or CANCELLED (restores inventory atomically!)
    """
    permission_classes = [IsAuthenticated]

    VALID_TRANSITIONS = {
        'PENDING': ['CONFIRMED', 'CANCELLED'],
        'CONFIRMED': ['READY_FOR_PICKUP', 'CANCELLED'],
        'READY_FOR_PICKUP': ['COMPLETED', 'CANCELLED'],
        'COMPLETED': [],
        'CANCELLED': [],
    }

    def patch(self, request, pk):
        try:
            booking = Booking.objects.select_related('customer', 'restaurant', 'listing').get(pk=pk)
        except Booking.DoesNotExist:
            return Response({"error": "Booking not found."}, status=status.HTTP_404_NOT_FOUND)

        new_status = request.data.get('status')
        reason = request.data.get('cancellation_reason', '')

        if not new_status or new_status not in dict(Booking.STATUS_CHOICES):
            return Response({"error": f"Invalid status: {new_status}."}, status=status.HTTP_400_BAD_REQUEST)

        user = request.user
        is_admin = user.account_type == 'admin' or user.is_staff or user.is_superuser
        is_restaurant_owner = (booking.restaurant.owner == user)
        is_customer = (booking.customer == user)

        # Permission check
        if not (is_admin or is_restaurant_owner or (is_customer and new_status == 'CANCELLED')):
            return Response({"error": "You do not have permission to perform this status update."}, status=status.HTTP_403_FORBIDDEN)

        # Restaurant owners must verify the customer's pickup code to complete an order
        if new_status == 'COMPLETED' and is_restaurant_owner and not is_admin:
            supplied_code = str(request.data.get('pickup_code') or '').strip()
            if not supplied_code or not secrets.compare_digest(supplied_code, str(booking.pickup_code or '')):
                return Response(
                    {"error": "A valid customer pickup code is required to complete this order. Use /api/bookings/<id>/verify-pickup/."},
                    status=status.HTTP_400_BAD_REQUEST,
                )

        current_status = booking.status
        allowed_next = self.VALID_TRANSITIONS.get(current_status, [])

        if new_status not in allowed_next and not is_admin:
            return Response(
                {"error": f"Cannot transition from {current_status} to {new_status}. Allowed: {allowed_next}"},
                status=status.HTTP_400_BAD_REQUEST,
            )

        with transaction.atomic():
            booking.status = new_status
            if reason:
                booking.cancellation_reason = reason

            # Cash on pickup becomes PAID only when pickup is completed
            if new_status == 'COMPLETED' and booking.payment_method == 'CASH_ON_PICKUP' and booking.payment_status != 'PAID':
                booking.payment_status = 'PAID'
                booking.payment_timestamp = timezone.now()

            # If cancelled, atomically restore inventory back to listing
            if new_status == 'CANCELLED':
                listing = FoodListing.objects.select_for_update().get(pk=booking.listing.id)
                listing.quantity_available += booking.quantity
                if listing.status == 'sold_out':
                    listing.status = 'active'
                listing.save(update_fields=['quantity_available', 'status', 'updated_at'])
                if booking.payment_status in ('PAID', 'PAYMENT_SUCCESS'):
                    booking.payment_status = 'REFUND_PENDING'
                else:
                    booking.payment_status = 'CANCELLED'

            booking.save()

            # Create notification for affected party
            if is_restaurant_owner or is_admin:
                # Notify customer
                Notification.objects.create(
                    user=booking.customer,
                    title=f"Order Update: {new_status}",
                    message=f"Order #{booking.booking_number} is now {new_status}.",
                    type='status_update',
                    related_booking=booking,
                )
            if is_customer and new_status == 'CANCELLED':
                # Notify restaurant owner
                Notification.objects.create(
                    user=booking.restaurant.owner,
                    title="Order Cancelled by Customer",
                    message=f"Order #{booking.booking_number} for {booking.listing.name} was cancelled by {user.get_full_name()}.",
                    type='cancellation',
                    related_booking=booking,
                )

        updated_booking_data = BookingSerializer(booking, context={'request': request}).data
        invalidate_listings_cache(booking.listing_id)

        # Send role-scoped real-time status update
        send_booking_event("booking_status_changed", booking)

        return Response(updated_booking_data, status=status.HTTP_200_OK)


class VerifyPickupView(APIView):
    """
    POST /api/bookings/<id>/verify-pickup/
    Seller enters the 4-digit pickup code read from the customer at handover.
    The seller NEVER sees this code beforehand.
    Marks the order COMPLETED (and marks CASH_ON_PICKUP orders as PAID).
    """
    permission_classes = [IsAuthenticated]

    def post(self, request, pk):
        try:
            booking = Booking.objects.select_related('customer', 'restaurant', 'listing').get(pk=pk)
        except Booking.DoesNotExist:
            return Response({"error": "Booking not found."}, status=status.HTTP_404_NOT_FOUND)

        user = request.user
        is_admin = user.account_type == 'admin' or user.is_staff or user.is_superuser
        is_restaurant_owner = booking.restaurant.owner_id == user.id
        if not (is_admin or is_restaurant_owner):
            return Response({"error": "Only the seller for this order or an admin can verify pickup."}, status=status.HTTP_403_FORBIDDEN)

        if booking.status == 'COMPLETED':
            return Response({"error": "This order has already been completed."}, status=status.HTTP_400_BAD_REQUEST)
        if booking.status == 'CANCELLED':
            return Response({"error": "Cancelled orders cannot be completed."}, status=status.HTTP_400_BAD_REQUEST)

        # Simple brute-force protection: max 5 wrong attempts per booking per 15 min
        attempts_key = f"pickup_attempts:{booking.id}"
        attempts = cache.get(attempts_key, 0)
        if attempts >= 5:
            return Response(
                {"error": "Too many incorrect pickup code attempts. Please wait 15 minutes."},
                status=status.HTTP_429_TOO_MANY_REQUESTS,
            )

        submitted_code = str(request.data.get('pickup_code') or '').strip()
        expected_code = str(booking.pickup_code or '').strip()
        if not submitted_code or not expected_code or not secrets.compare_digest(submitted_code, expected_code):
            cache.set(attempts_key, attempts + 1, 900)
            return Response({"error": "Incorrect pickup code. Please ask the customer to check their booking."}, status=status.HTTP_400_BAD_REQUEST)

        cache.delete(attempts_key)

        with transaction.atomic():
            booking.status = 'COMPLETED'
            if booking.payment_method == 'CASH_ON_PICKUP' and booking.payment_status not in ('PAID', 'PAYMENT_SUCCESS'):
                booking.payment_status = 'PAID'
                booking.payment_timestamp = timezone.now()
            booking.save()

            Notification.objects.create(
                user=booking.customer,
                title="Order Collected!",
                message=f"Order #{booking.booking_number} has been picked up. Enjoy your meal!",
                type='status_update',
                related_booking=booking,
            )

        # Send mock WhatsApp alert if the customer opted in
        try:
            from apps.accounts.whatsapp_service import send_whatsapp_alert
            send_whatsapp_alert(
                booking.customer,
                f"Your TFTW order #{booking.booking_number} has been picked up. Thanks for rescuing food!",
                event_type='order_completed',
            )
        except Exception:
            pass

        invalidate_stats_cache()
        send_booking_event("booking_status_changed", booking)
        return Response({
            "success": True,
            "message": "Pickup verified! Order marked as completed.",
            "booking": BookingSerializer(booking, context={'request': request}).data,
        }, status=status.HTTP_200_OK)


# ─── IN-APP NOTIFICATIONS VIEWS ───────────────────────────────────────────────

class NotificationListView(APIView):
    permission_classes = [IsAuthenticated]

    def get(self, request):
        notifications = Notification.objects.filter(user=request.user).order_by('-created_at')[:30]
        serializer = NotificationSerializer(notifications, many=True)
        return Response(serializer.data, status=status.HTTP_200_OK)


class NotificationMarkReadView(APIView):
    permission_classes = [IsAuthenticated]

    def patch(self, request, pk):
        try:
            notif = Notification.objects.get(pk=pk, user=request.user)
            notif.is_read = True
            notif.save(update_fields=['is_read'])
            return Response({"message": "Marked as read."}, status=status.HTTP_200_OK)
        except Notification.DoesNotExist:
            return Response({"error": "Notification not found."}, status=status.HTTP_404_NOT_FOUND)


class NotificationMarkAllReadView(APIView):
    permission_classes = [IsAuthenticated]

    def post(self, request):
        Notification.objects.filter(user=request.user, is_read=False).update(is_read=True)
        return Response({"message": "All marked as read."}, status=status.HTTP_200_OK)


# ─── ADMIN DASHBOARD & ANALYTICS VIEWS ────────────────────────────────────────

class AdminDashboardStatsView(APIView):
    """
    GET /api/admin/dashboard/
    Strictly protected for ADMIN role.
    Aggregates full platform operational stats.
    """
    permission_classes = [IsAdminRole]

    def get(self, request):
        now = timezone.now()
        today_start = now.replace(hour=0, minute=0, second=0, microsecond=0)

        # Users breakdown
        total_customers = User.objects.filter(account_type='customer').count()
        total_restaurants = Restaurant.objects.count()
        active_restaurants = Restaurant.objects.filter(status='active').count()

        # Listings breakdown
        total_listings = FoodListing.objects.count()
        active_listings = FoodListing.objects.filter(status='active').count()
        sold_out_listings = FoodListing.objects.filter(status='sold_out').count()

        # Bookings breakdown
        bookings_qs = Booking.objects.all()
        total_bookings = bookings_qs.count()
        today_bookings = bookings_qs.filter(created_at__gte=today_start).count()
        pending_bookings = bookings_qs.filter(status='PENDING').count()
        confirmed_bookings = bookings_qs.filter(status='CONFIRMED').count()
        ready_bookings = bookings_qs.filter(status='READY_FOR_PICKUP').count()
        completed_bookings = bookings_qs.filter(status='COMPLETED').count()
        cancelled_bookings = bookings_qs.filter(status='CANCELLED').count()

        # Revenue & commission calculation (non-cancelled orders)
        revenue_agg = bookings_qs.exclude(status='CANCELLED').aggregate(
            total_rev=Sum('total_amount'),
            total_comm=Sum('commission_amount'),
            items_sold=Sum('quantity'),
        )
        total_revenue = float(revenue_agg['total_rev'] or 0)
        total_commission = float(revenue_agg['total_comm'] or 0)
        food_items_sold = int(revenue_agg['items_sold'] or 0)

        # Active inventory remaining
        active_inventory = FoodListing.objects.filter(status='active').aggregate(
            rem=Sum('quantity_available')
        )['rem'] or 0

        # Estimated waste saved (approx 0.65 kg per meal / food box rescued)
        estimated_kg_saved = round(food_items_sold * 0.65, 1)

        # Recent activities
        recent_bookings = BookingSerializer(
            Booking.objects.all().select_related('customer', 'restaurant', 'listing').order_by('-created_at')[:8],
            many=True
        ).data

        recent_customers = [
            {
                "id": u.id,
                "name": u.get_full_name(),
                "email": u.email,
                "date_joined": u.date_joined,
                "is_active": u.is_active,
            }
            for u in User.objects.filter(account_type='customer').order_by('-date_joined')[:6]
        ]

        recent_restaurants = RestaurantSerializer(
            Restaurant.objects.all().order_by('-created_at')[:6],
            many=True
        ).data

        return Response({
            "metrics": {
                "total_customers": total_customers,
                "total_restaurants": total_restaurants,
                "active_restaurants": active_restaurants,
                "total_listings": total_listings,
                "active_listings": active_listings,
                "sold_out_listings": sold_out_listings,
                "total_bookings": total_bookings,
                "today_bookings": today_bookings,
                "pending_bookings": pending_bookings,
                "confirmed_bookings": confirmed_bookings,
                "ready_bookings": ready_bookings,
                "completed_bookings": completed_bookings,
                "cancelled_bookings": cancelled_bookings,
                "total_revenue": total_revenue,
                "total_commission": total_commission,
                "food_items_sold": food_items_sold,
                "active_inventory_remaining": active_inventory,
                "estimated_kg_saved": estimated_kg_saved,
            },
            "recent_bookings": recent_bookings,
            "recent_customers": recent_customers,
            "recent_restaurants": recent_restaurants,
        }, status=status.HTTP_200_OK)


class AdminUsersListView(APIView):
    """
    GET /api/admin/users/
    Admin can search & list all users, filter by role.
    """
    permission_classes = [IsAdminRole]

    def get(self, request):
        search = request.query_params.get('search')
        role = request.query_params.get('role')
        qs = User.objects.all().order_by('-date_joined')

        if role:
            qs = qs.filter(account_type=role)
        if search:
            qs = qs.filter(
                Q(first_name__icontains=search) |
                Q(last_name__icontains=search) |
                Q(email__icontains=search)
            )

        data = [
            {
                "id": u.id,
                "full_name": u.get_full_name(),
                "email": u.email,
                "phone": u.phone,
                "account_type": u.account_type,
                "is_active": u.is_active,
                "date_joined": u.date_joined,
                "last_login": u.last_login,
            }
            for u in qs
        ]
        return Response(data, status=status.HTTP_200_OK)


class AdminUserStatusToggleView(APIView):
    """
    PATCH /api/admin/users/<id>/status/
    Admin can enable/disable user accounts.
    """
    permission_classes = [IsAdminRole]

    def patch(self, request, pk):
        try:
            user = User.objects.get(pk=pk)
        except User.DoesNotExist:
            return Response({"error": "User not found."}, status=status.HTTP_404_NOT_FOUND)

        if user.is_superuser:
            return Response({"error": "Cannot modify superuser account."}, status=status.HTTP_400_BAD_REQUEST)

        is_active = request.data.get('is_active')
        if is_active is not None:
            user.is_active = bool(is_active)
            user.save(update_fields=['is_active'])

        return Response({
            "id": user.id,
            "email": user.email,
            "is_active": user.is_active,
            "message": f"User is now {'active' if user.is_active else 'disabled'}.",
        }, status=status.HTTP_200_OK)


class AdminRestaurantsListView(APIView):
    """
    GET /api/admin/restaurants/
    Returns ALL restaurants (pending, active, suspended) for admin review.
    """
    permission_classes = [IsAdminRole]

    def get(self, request):
        status_param = request.query_params.get('status')
        qs = Restaurant.objects.select_related('owner').all().order_by('-created_at')
        if status_param:
            qs = qs.filter(status__iexact=status_param)
        return Response(RestaurantSerializer(qs, many=True).data, status=status.HTTP_200_OK)


class AdminListingsListView(APIView):
    """
    GET /api/admin/listings/
    Returns ALL listings (active, inactive, sold_out, expired) for admin supervision.
    """
    permission_classes = [IsAdminRole]

    def get(self, request):
        qs = FoodListing.objects.select_related('restaurant').all().order_by('-created_at')
        return Response(FoodListingSerializer(qs, many=True).data, status=status.HTTP_200_OK)


class PublicStatsView(APIView):
    """
    GET /api/stats/
    Returns real, live marketplace stats from the database (no fabricated numbers).
    """
    permission_classes = [AllowAny]

    def get(self, request):
        cached = safe_cache_get(STATS_CACHE_KEY)
        if cached is not None:
            resp = Response(cached, status=status.HTTP_200_OK)
            resp['X-Cache'] = 'HIT'
            return resp

        _expire_stale_listings()
        completed_agg = Booking.objects.filter(status='COMPLETED').aggregate(
            meals=Sum('quantity'),
            value=Sum('total_amount'),
        )
        meals_rescued = int(completed_agg['meals'] or 0)
        value_recovered = float(completed_agg['value'] or 0)
        active_partners = Restaurant.objects.filter(status='active').count()
        active_listings = FoodListing.objects.filter(status='active', restaurant__status='active').count()
        data = {
            'meals_rescued': meals_rescued,
            'estimated_kg_saved': round(meals_rescued * 0.65, 1),
            'value_recovered': round(value_recovered, 2),
            'active_partners': active_partners,
            'active_listings': active_listings,
        }
        safe_cache_set(STATS_CACHE_KEY, data, timeout=stats_ttl())
        resp = Response(data, status=status.HTTP_200_OK)
        resp['X-Cache'] = 'MISS'
        return resp


class AdminRestaurantStatusToggleView(APIView):
    """
    PATCH /api/admin/restaurants/<id>/status/
    Admin can approve or suspend a restaurant partner.
    """
    permission_classes = [IsAdminRole]

    def patch(self, request, pk):
        try:
            restaurant = Restaurant.objects.get(pk=pk)
        except Restaurant.DoesNotExist:
            return Response({"error": "Restaurant not found."}, status=status.HTTP_404_NOT_FOUND)

        update_fields = []
        if 'fssai_number' in request.data:
            fssai = str(request.data.get('fssai_number') or '').strip()
            if fssai and not (fssai.isdigit() and len(fssai) == 14):
                return Response({"error": "FSSAI number must be exactly 14 digits."}, status=status.HTTP_400_BAD_REQUEST)
            restaurant.fssai_number = fssai
            update_fields.append('fssai_number')

        if 'fssai_verified' in request.data:
            verified = bool(request.data.get('fssai_verified'))
            if verified and not (restaurant.fssai_number and restaurant.fssai_number.isdigit() and len(restaurant.fssai_number) == 14):
                return Response(
                    {"error": "Cannot verify FSSAI without a valid 14-digit FSSAI number."},
                    status=status.HTTP_400_BAD_REQUEST,
                )
            restaurant.fssai_verified = verified
            restaurant.fssai_verified_at = timezone.now() if verified else None
            restaurant.fssai_verified_by = request.user if verified else None
            update_fields.extend(['fssai_verified', 'fssai_verified_at', 'fssai_verified_by'])

        new_status = request.data.get('status')
        if new_status is not None:
            if new_status not in ('active', 'suspended', 'pending'):
                return Response({"error": "Invalid status."}, status=status.HTTP_400_BAD_REQUEST)
            if new_status == 'active' and not restaurant.fssai_verified:
                return Response(
                    {"error": "Verify the partner's 14-digit FSSAI number before approving them."},
                    status=status.HTTP_400_BAD_REQUEST,
                )
            restaurant.status = new_status
            update_fields.append('status')

        if update_fields:
            restaurant.save(update_fields=list(dict.fromkeys(update_fields)))
            invalidate_restaurants_cache(restaurant.id)
        return Response(RestaurantSerializer(restaurant).data, status=status.HTTP_200_OK)


class AdminAnalyticsView(APIView):
    """
    GET /api/admin/analytics/
    Returns daily booking trends, top selling restaurants, top food items.
    """
    permission_classes = [IsAdminRole]

    def get(self, request):
        now = timezone.now()
        seven_days_ago = now - timedelta(days=7)

        # Daily bookings for the last 7 days
        daily_trends = []
        for i in range(7):
            day = (seven_days_ago + timedelta(days=i)).date()
            count = Booking.objects.filter(
                created_at__date=day
            ).count()
            rev = Booking.objects.filter(
                created_at__date=day
            ).exclude(status='CANCELLED').aggregate(s=Sum('total_amount'))['s'] or 0
            daily_trends.append({
                "date": day.strftime("%b %d"),
                "bookings": count,
                "revenue": float(rev),
            })

        # Top restaurants by completed/confirmed sales
        top_restaurants = (
            Booking.objects.exclude(status='CANCELLED')
            .values('restaurant__id', 'restaurant__business_name')
            .annotate(
                total_orders=Count('id'),
                total_revenue=Sum('total_amount'),
                items_sold=Sum('quantity'),
            )
            .order_by('-total_revenue')[:5]
        )

        # Top items sold
        top_items = (
            Booking.objects.exclude(status='CANCELLED')
            .values('listing__id', 'listing__name')
            .annotate(
                orders_count=Count('id'),
                units_sold=Sum('quantity'),
                revenue=Sum('total_amount'),
            )
            .order_by('-units_sold')[:5]
        )

        return Response({
            "daily_trends": daily_trends,
            "top_restaurants": list(top_restaurants),
            "top_items": list(top_items),
        }, status=status.HTTP_200_OK)
