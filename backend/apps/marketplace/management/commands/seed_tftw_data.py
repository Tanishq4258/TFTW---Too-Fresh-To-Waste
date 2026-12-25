"""
Management command to seed sample TFTW data for LOCAL DEVELOPMENT ONLY.

Safety guarantees:
  - Refuses to run when DEBUG is False (production protection).
  - Never uses hardcoded passwords.
  - Never resets the password of an existing user or admin account.

Optional environment variables for new demo accounts:
  SEED_ADMIN_EMAIL / SEED_ADMIN_PASSWORD
  SEED_CUSTOMER_EMAIL / SEED_CUSTOMER_PASSWORD
  SEED_PARTNER_PASSWORD
"""

import os
import secrets
from decimal import Decimal
from django.conf import settings
from django.core.management.base import BaseCommand, CommandError
from django.contrib.auth import get_user_model
from apps.marketplace.models import Restaurant, FoodListing, Booking, Notification

User = get_user_model()


class Command(BaseCommand):
    help = "Seeds sample TFTW records for local development only (blocked when DEBUG=False)."

    def handle(self, *args, **options):
        if not settings.DEBUG:
            raise CommandError(
                "Refusing to run seed_tftw_data when DEBUG is False. "
                "Demo data must never be seeded in production."
            )

        self.stdout.write("Seeding TFTW development database...")

        # 1. Optional dev admin account (NEVER overwrites an existing admin's password)
        admin_email = os.getenv('SEED_ADMIN_EMAIL', '').strip().lower()
        admin_password = os.getenv('SEED_ADMIN_PASSWORD', '').strip()
        if admin_email:
            admin_user, created = User.objects.get_or_create(
                email=admin_email,
                defaults={
                    'first_name': 'TFTW',
                    'last_name': 'Administrator',
                    'account_type': 'admin',
                    'phone': '',
                    'email_verified': True,
                    'is_staff': True,
                    'is_superuser': True,
                }
            )
            if created:
                admin_user.set_password(admin_password or secrets.token_urlsafe(24))
                admin_user.save(update_fields=['password'])
                self.stdout.write(f"Created dev admin account: {admin_email}")
            else:
                self.stdout.write(f"Dev admin already exists (password left untouched): {admin_email}")
        else:
            self.stdout.write("Skipping admin seed (set SEED_ADMIN_EMAIL to create one, or use createsuperuser).")

        # 2. Test Customer (NEVER overwrites an existing user's password)
        customer_email = os.getenv('SEED_CUSTOMER_EMAIL', 'customer@tftw.local').strip().lower()
        customer_password = os.getenv('SEED_CUSTOMER_PASSWORD', '').strip()
        customer_user, created = User.objects.get_or_create(
            email=customer_email,
            defaults={
                'first_name': 'Aarav',
                'last_name': 'Sharma',
                'account_type': 'customer',
                'phone': '+91 98888 12345',
                'email_verified': True,
            }
        )
        if created:
            customer_user.set_password(customer_password or secrets.token_urlsafe(18))
            customer_user.save(update_fields=['password'])
            self.stdout.write(f"Created dev customer: {customer_email}")
        else:
            self.stdout.write(f"Dev customer already exists (password left untouched): {customer_email}")

        # 3. Restaurant Partners (NEVER overwrites an existing user's password)
        partner_password = os.getenv('SEED_PARTNER_PASSWORD', '').strip()
        partners_data = [
            {
                'email': 'morningoven@tftw.local',
                'first_name': 'Priya',
                'last_name': 'Sharma',
                'business_name': 'The Morning Oven',
                'description': 'Artisan European bakery known for sourdough, butter croissants, and fresh Danish pastries.',
                'category': 'Bakery & Patisserie',
                'address': 'SCO 45, Sector 17',
                'city': 'Chandigarh',
                'phone': '+91 98140 11223',
                'banner_image': 'assets/images/bakery_box.jpg',
                'latitude': Decimal('30.739800'),
                'longitude': Decimal('76.782700'),
            },
            {
                'email': 'brewandbite@tftw.local',
                'first_name': 'Rohan',
                'last_name': 'Verma',
                'business_name': 'Brew & Bite Café',
                'description': 'Specialty coffee bar and wholesome bistro serving gourmet sandwiches, wraps, and seasonal salads.',
                'category': 'Cafe & Bistro',
                'address': 'SCO 112, Sector 35-C',
                'city': 'Chandigarh',
                'phone': '+91 98720 33445',
                'banner_image': 'assets/images/cafe_box.jpg',
                'latitude': Decimal('30.722900'),
                'longitude': Decimal('76.760400'),
            },
            {
                'email': 'sweetspot@tftw.local',
                'first_name': 'Ananya',
                'last_name': 'Mehta',
                'business_name': 'Sweet Spot Patisserie',
                'description': 'Boutique French dessert shop crafting delicate macarons, chocolate tarts, and velvet brownies.',
                'category': 'Desserts & Sweets',
                'address': 'Booth 89, Sector 22',
                'city': 'Chandigarh',
                'phone': '+91 98880 55667',
                'banner_image': 'assets/images/dessert_box.jpg',
                'latitude': Decimal('30.733300'),
                'longitude': Decimal('76.779400'),
            },
        ]

        restaurants = {}
        for p in partners_data:
            user, u_created = User.objects.get_or_create(
                email=p['email'],
                defaults={
                    'first_name': p['first_name'],
                    'last_name': p['last_name'],
                    'account_type': 'restaurant',
                    'phone': p['phone'],
                    'email_verified': True,
                }
            )
            if u_created:
                user.set_password(partner_password or secrets.token_urlsafe(18))
                user.save(update_fields=['password'])
                self.stdout.write(f"Created dev restaurant partner: {p['email']} ({p['business_name']})")
            else:
                self.stdout.write(f"Partner already exists (password left untouched): {p['email']}")

            rest, _ = Restaurant.objects.get_or_create(
                owner=user,
                defaults={
                    'business_name': p['business_name'],
                    'description': p['description'],
                    'category': p['category'],
                    'address': p['address'],
                    'city': p['city'],
                    'phone': p['phone'],
                    'banner_image': p['banner_image'],
                    'latitude': p['latitude'],
                    'longitude': p['longitude'],
                    'status': 'active',
                }
            )
            restaurants[p['business_name']] = rest

        # 4. Food Listings
        listings_data = [
            {
                'restaurant': restaurants['The Morning Oven'],
                'name': 'Bakery Surprise Box',
                'description': 'Assortment of freshly baked croissants, pain au chocolat, Danish swirls and breakfast muffins baked today.',
                'category': 'bakery',
                'image': 'assets/images/bakery_box.jpg',
                'original_price': Decimal('399.00'),
                'discounted_price': Decimal('149.00'),
                'quantity': 5,
                'quantity_available': 4,
                'pickup_start': '7:30 PM',
                'pickup_end': '9:00 PM',
                'pickup_instructions': 'Visit the main bakery counter. Mention your Too Fresh To Waste reservation ID.',
                'status': 'active',
            },
            {
                'restaurant': restaurants['Brew & Bite Café'],
                'name': 'Evening Café Box',
                'description': 'Delicious grilled sourdough sandwiches, fresh pesto focaccia slices, and house dips from today’s lunch run.',
                'category': 'meals',
                'image': 'assets/images/cafe_box.jpg',
                'original_price': Decimal('450.00'),
                'discounted_price': Decimal('199.00'),
                'quantity': 4,
                'quantity_available': 3,
                'pickup_start': '6:00 PM',
                'pickup_end': '8:00 PM',
                'pickup_instructions': 'Pick up directly at the barista counter. Freshly packed kraft box.',
                'status': 'active',
            },
            {
                'restaurant': restaurants['Sweet Spot Patisserie'],
                'name': 'Fresh Dessert Box',
                'description': 'Parisian macarons (4 pcs), dark chocolate fudge brownie slice, and lemon curd fruit tartlet.',
                'category': 'desserts',
                'image': 'assets/images/dessert_box.jpg',
                'original_price': Decimal('300.00'),
                'discounted_price': Decimal('129.00'),
                'quantity': 3,
                'quantity_available': 2,
                'pickup_start': '8:00 PM',
                'pickup_end': '9:30 PM',
                'pickup_instructions': 'Show booking code at the dessert display counter.',
                'status': 'active',
            },
            {
                'restaurant': restaurants['The Morning Oven'],
                'name': 'Artisan Sourdough & Croissant Loaf',
                'description': 'Whole rustic wild sourdough boule and a 2-pack of golden butter croissants.',
                'category': 'bakery',
                'image': 'assets/images/hero_food.jpg',
                'original_price': Decimal('280.00'),
                'discounted_price': Decimal('99.00'),
                'quantity': 6,
                'quantity_available': 6,
                'pickup_start': '7:00 PM',
                'pickup_end': '8:30 PM',
                'pickup_instructions': 'Collection at side pickup window.',
                'status': 'active',
            },
        ]

        created_listings = []
        for l_data in listings_data:
            listing, _ = FoodListing.objects.get_or_create(
                restaurant=l_data['restaurant'],
                name=l_data['name'],
                defaults=l_data,
            )
            created_listings.append(listing)

        # 5. Create 1 sample booking for dev customer (with random pickup code)
        if created_listings:
            first_listing = created_listings[0]
            booking, _ = Booking.objects.get_or_create(
                booking_number='TFTW-782104',
                defaults={
                    'customer': customer_user,
                    'restaurant': first_listing.restaurant,
                    'listing': first_listing,
                    'quantity': 1,
                    'unit_price': first_listing.discounted_price,
                    'total_amount': first_listing.discounted_price,
                    'status': 'CONFIRMED',
                    'payment_status': 'PAYMENT_PENDING',
                    'payment_method': 'CASH_ON_PICKUP',
                    'pickup_start': first_listing.pickup_start,
                    'pickup_end': first_listing.pickup_end,
                    'pickup_code': str(secrets.randbelow(9000) + 1000),
                }
            )
            Notification.objects.get_or_create(
                user=first_listing.restaurant.owner,
                related_booking=booking,
                defaults={
                    'title': 'New Booking Received!',
                    'message': f"Order #{booking.booking_number}: 1x {first_listing.name} reserved by {customer_user.get_full_name()}.",
                    'type': 'new_booking',
                }
            )

        self.stdout.write(self.style.SUCCESS("TFTW dev database seeded safely."))
