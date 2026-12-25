"""
Security and core regression tests for Too Fresh To Waste (Part 1).
"""

import asyncio
import os
import secrets
from decimal import Decimal
from io import StringIO
from unittest.mock import patch

from asgiref.sync import async_to_sync
from channels.testing import WebsocketCommunicator
from django.core.cache import cache
from django.core.management import call_command
from django.core.management.base import CommandError
from django.test import TestCase, TransactionTestCase, override_settings
from rest_framework import status
from rest_framework.test import APIClient
from rest_framework_simplejwt.tokens import AccessToken

from apps.accounts.models import User
from apps.marketplace.models import Restaurant, FoodListing, Booking
from apps.marketplace.realtime import send_booking_event, broadcast_marketplace_event
from tftw_project.asgi import application


class Part1SecurityTests(TestCase):
    def setUp(self):
        cache.clear()
        self.admin_pw = secrets.token_urlsafe(18)
        self.admin = User.objects.create_superuser(
            email="sec_admin@example.local",
            password=self.admin_pw,
            first_name="Admin",
            last_name="Sec",
        )
        self.owner = User.objects.create_user(
            email="sec_owner@example.local",
            password=secrets.token_urlsafe(16),
            first_name="Owner",
            last_name="One",
            account_type="restaurant",
            email_verified=True,
        )
        self.other_customer = User.objects.create_user(
            email="sec_other@example.local",
            password=secrets.token_urlsafe(16),
            first_name="Other",
            last_name="User",
            account_type="customer",
            email_verified=True,
        )
        self.customer = User.objects.create_user(
            email="sec_cust@example.local",
            password=secrets.token_urlsafe(16),
            first_name="Cust",
            last_name="One",
            account_type="customer",
            email_verified=True,
            phone="+919999900000",
        )
        self.restaurant = Restaurant.objects.create(
            owner=self.owner,
            business_name="Approved Bakery",
            description="Fresh",
            category="Bakery",
            address="Sector 17",
            city="Chandigarh",
            status="active",
        )
        self.listing = FoodListing.objects.create(
            restaurant=self.restaurant,
            name="Evening Box",
            description="Assorted pastries",
            category="bakery",
            original_price=Decimal("300.00"),
            discounted_price=Decimal("100.00"),
            quantity=5,
            quantity_available=5,
            pickup_start="11:00 PM",
            pickup_end="11:59 PM",
            status="active",
        )

        self.anon = APIClient()
        self.cust_client = APIClient()
        self.cust_client.force_authenticate(user=self.customer)
        self.owner_client = APIClient()
        self.owner_client.force_authenticate(user=self.owner)
        self.other_client = APIClient()
        self.other_client.force_authenticate(user=self.other_customer)
        self.admin_client = APIClient()
        self.admin_client.force_authenticate(user=self.admin)

    # ── 1. Seeding safety ──────────────────────────────────────────────────────

    @override_settings(DEBUG=False)
    def test_seed_command_blocked_when_debug_false(self):
        with self.assertRaises(CommandError):
            call_command("seed_tftw_data", stdout=StringIO())

    @override_settings(DEBUG=True)
    def test_seed_command_never_resets_existing_admin_password(self):
        with patch.dict(os.environ, {"SEED_ADMIN_EMAIL": self.admin.email, "SEED_ADMIN_PASSWORD": "ShouldNotOverwrite123!"}):
            call_command("seed_tftw_data", stdout=StringIO())
        self.admin.refresh_from_db()
        self.assertTrue(self.admin.check_password(self.admin_pw))

    # ── 2. Pending restaurant & status lock ───────────────────────────────────

    @patch("apps.accounts.views.send_verification_email", return_value=True)
    def test_new_restaurant_signup_starts_pending(self, _mock_email):
        pw = secrets.token_urlsafe(16)
        resp = self.anon.post("/api/auth/register/", {
            "first_name": "New",
            "last_name": "Bakery",
            "email": "newbakery@example.local",
            "password": pw,
            "confirm_password": pw,
            "account_type": "business",
            "phone": "+919811111111",
            "fssai_number": "12345678901234",
        }, format="json")
        self.assertEqual(resp.status_code, status.HTTP_201_CREATED)
        user = User.objects.get(email="newbakery@example.local")
        rest = Restaurant.objects.get(owner=user)
        self.assertEqual(rest.status, "pending")

        # Hidden from public list and detail
        pub_list = self.anon.get("/api/restaurants/")
        self.assertFalse(any(r["id"] == rest.id for r in pub_list.json()))
        pub_detail = self.anon.get(f"/api/restaurants/{rest.id}/")
        self.assertEqual(pub_detail.status_code, status.HTTP_404_NOT_FOUND)

        # Visible to admin
        admin_list = self.admin_client.get("/api/admin/restaurants/")
        self.assertEqual(admin_list.status_code, status.HTTP_200_OK)
        self.assertTrue(any(r["id"] == rest.id and r["status"] == "pending" for r in admin_list.json()))

    def test_restaurant_cannot_change_own_status(self):
        new_owner = User.objects.create_user(
            email="pending_owner@example.local",
            password=secrets.token_urlsafe(16),
            first_name="Pend",
            last_name="Owner",
            account_type="restaurant",
        )
        pending_rest = Restaurant.objects.create(
            owner=new_owner,
            business_name="Pending Cafe",
            description="Pending",
            category="Cafe",
            address="Sector 22",
            city="Chandigarh",
            status="pending",
        )
        client = APIClient()
        client.force_authenticate(user=new_owner)

        resp = client.patch(f"/api/restaurants/{pending_rest.id}/", {"status": "active"}, format="json")
        self.assertEqual(resp.status_code, status.HTTP_403_FORBIDDEN)
        pending_rest.refresh_from_db()
        self.assertEqual(pending_rest.status, "pending")

    # ── 3. BookingSerializer strips pickup_code & email from seller ───────────

    def test_booking_serializer_hides_pickup_code_from_restaurant(self):
        booking = Booking.objects.create(
            customer=self.customer,
            restaurant=self.restaurant,
            listing=self.listing,
            quantity=1,
            unit_price=Decimal("100.00"),
            total_amount=Decimal("100.00"),
            status="CONFIRMED",
            payment_status="PAYMENT_PENDING",
            payment_method="CASH_ON_PICKUP",
            pickup_code="4829",
        )
        # Restaurant does NOT see pickup_code or customer_email
        rest_resp = self.owner_client.get(f"/api/bookings/{booking.id}/")
        self.assertEqual(rest_resp.status_code, status.HTTP_200_OK)
        self.assertNotIn("pickup_code", rest_resp.json())
        self.assertNotIn("customer_email", rest_resp.json())

        # Customer DOES see their own pickup_code
        cust_resp = self.cust_client.get(f"/api/bookings/{booking.id}/")
        self.assertEqual(cust_resp.status_code, status.HTTP_200_OK)
        self.assertEqual(cust_resp.json().get("pickup_code"), "4829")

    # ── 4. Public stats & admin payments search bug fix ──────────────────────

    def test_public_stats_endpoint_uses_real_db_counts(self):
        resp = self.anon.get("/api/stats/")
        self.assertEqual(resp.status_code, status.HTTP_200_OK)
        data = resp.json()
        self.assertEqual(data["meals_rescued"], 0)
        self.assertEqual(data["active_partners"], 1)
        self.assertEqual(data["active_listings"], 1)

    def test_admin_payments_search_does_not_crash(self):
        resp = self.admin_client.get("/api/payments/admin/all/?search=order_xyz")
        self.assertEqual(resp.status_code, status.HTTP_200_OK)


class Part1WebSocketSecurityTests(TransactionTestCase):
    """Uses TransactionTestCase so worker threads in Channels see committed rows."""

    def setUp(self):
        self.owner = User.objects.create_user(
            email="ws_owner@example.local",
            password=secrets.token_urlsafe(16),
            first_name="Owner",
            last_name="WS",
            account_type="restaurant",
            email_verified=True,
        )
        self.customer = User.objects.create_user(
            email="ws_cust@example.local",
            password=secrets.token_urlsafe(16),
            first_name="Cust",
            last_name="WS",
            account_type="customer",
            email_verified=True,
            phone="+919999900000",
        )
        self.other_customer = User.objects.create_user(
            email="ws_other@example.local",
            password=secrets.token_urlsafe(16),
            first_name="Other",
            last_name="WS",
            account_type="customer",
            email_verified=True,
        )
        self.restaurant = Restaurant.objects.create(
            owner=self.owner,
            business_name="WS Bakery",
            description="Fresh",
            category="Bakery",
            address="Sector 17",
            city="Chandigarh",
            status="active",
        )
        self.listing = FoodListing.objects.create(
            restaurant=self.restaurant,
            name="WS Box",
            description="Assorted",
            category="bakery",
            original_price=Decimal("300.00"),
            discounted_price=Decimal("100.00"),
            quantity=5,
            quantity_available=5,
            pickup_start="11:00 PM",
            pickup_end="11:59 PM",
            status="active",
        )

    def test_websocket_rejects_unauthenticated_and_invalid_token(self):
        async def check():
            c1 = WebsocketCommunicator(application, "/ws/marketplace/")
            connected, close_code = await c1.connect()
            self.assertFalse(connected)
            self.assertEqual(close_code, 4401)

            c2 = WebsocketCommunicator(application, "/ws/marketplace/?token=not-a-valid-jwt")
            connected2, close_code2 = await c2.connect()
            self.assertFalse(connected2)
            self.assertEqual(close_code2, 4401)

        asyncio.run(check())

    def test_websocket_scopes_booking_events_and_hides_secrets(self):
        booking = Booking.objects.create(
            customer=self.customer,
            restaurant=self.restaurant,
            listing=self.listing,
            quantity=1,
            unit_price=Decimal("100.00"),
            total_amount=Decimal("100.00"),
            status="CONFIRMED",
            payment_status="PAYMENT_PENDING",
            payment_method="CASH_ON_PICKUP",
            pickup_code="7391",
        )

        cust_token = str(AccessToken.for_user(self.customer))
        other_token = str(AccessToken.for_user(self.other_customer))
        owner_token = str(AccessToken.for_user(self.owner))

        async def check():
            c_cust = WebsocketCommunicator(application, f"/ws/marketplace/?token={cust_token}")
            c_other = WebsocketCommunicator(application, f"/ws/marketplace/?token={other_token}")
            c_owner = WebsocketCommunicator(application, f"/ws/marketplace/?token={owner_token}")

            ok1, _ = await c_cust.connect()
            ok2, _ = await c_other.connect()
            ok3, _ = await c_owner.connect()
            self.assertTrue(ok1 and ok2 and ok3)

            await c_cust.receive_json_from()
            await c_other.receive_json_from()
            await c_owner.receive_json_from()

            await asyncio.to_thread(send_booking_event, "booking_created", booking)

            msg_cust = await c_cust.receive_json_from(timeout=2)
            self.assertEqual(msg_cust["event"], "booking_created")
            self.assertEqual(msg_cust["data"]["booking"]["pickup_code"], "7391")

            msg_owner = await c_owner.receive_json_from(timeout=2)
            self.assertEqual(msg_owner["event"], "booking_created")
            self.assertNotIn("pickup_code", msg_owner["data"]["booking"])
            self.assertNotIn("customer_email", msg_owner["data"]["booking"])
            self.assertNotIn("customer_phone", msg_owner["data"]["booking"])

            msg_other = await c_other.receive_json_from(timeout=2)
            self.assertEqual(msg_other["event"], "stock_updated")
            self.assertNotIn("booking", msg_other["data"])
            self.assertNotIn("7391", str(msg_other))
            self.assertNotIn(self.customer.email, str(msg_other))
            self.assertNotIn(self.customer.phone, str(msg_other))

            await c_cust.disconnect()
            await c_other.disconnect()
            await c_owner.disconnect()

        asyncio.run(check())

    def test_public_broadcast_strips_private_fields(self):
        token = str(AccessToken.for_user(self.other_customer))

        async def check():
            c = WebsocketCommunicator(application, f"/ws/marketplace/?token={token}")
            ok, _ = await c.connect()
            self.assertTrue(ok)
            await c.receive_json_from()

            await asyncio.to_thread(broadcast_marketplace_event, "listing_created", {
                "id": 1,
                "name": "Safe Box",
                "pickup_code": "9999",
                "customer_email": "leak@example.com",
                "phone": "1234567890",
            })
            msg = await c.receive_json_from(timeout=2)
            self.assertNotIn("pickup_code", msg["data"])
            self.assertNotIn("customer_email", msg["data"])
            self.assertNotIn("phone", msg["data"])
            await c.disconnect()

        asyncio.run(check())


class Part2FeatureTests(TestCase):
    def setUp(self):
        cache.clear()
        self.admin = User.objects.create_superuser(
            email="p2_admin@example.local",
            password=secrets.token_urlsafe(16),
            first_name="Admin",
            last_name="P2",
        )
        self.owner = User.objects.create_user(
            email="p2_owner@example.local",
            password=secrets.token_urlsafe(16),
            first_name="Chef",
            last_name="P2",
            account_type="restaurant",
            email_verified=True,
        )
        self.customer = User.objects.create_user(
            email="p2_cust@example.local",
            password=secrets.token_urlsafe(16),
            first_name="Cust",
            last_name="P2",
            account_type="customer",
            email_verified=True,
            phone="+919876543210",
            whatsapp_opt_in=True,
        )
        self.restaurant = Restaurant.objects.create(
            owner=self.owner,
            business_name="Near Bakery",
            description="Close by",
            category="Bakery",
            address="Sector 17",
            city="Chandigarh",
            latitude=Decimal("30.740000"),
            longitude=Decimal("76.780000"),
            fssai_number="12345678901234",
            fssai_verified=True,
            razorpay_account_id="acc_test_seller_1",
            status="active",
        )
        self.far_owner = User.objects.create_user(
            email="p2_far@example.local",
            password=secrets.token_urlsafe(16),
            first_name="Far",
            last_name="Chef",
            account_type="restaurant",
            email_verified=True,
        )
        self.far_restaurant = Restaurant.objects.create(
            owner=self.far_owner,
            business_name="Far Cafe",
            description="Further away",
            category="Cafe",
            address="Mohali",
            city="Mohali",
            latitude=Decimal("30.700000"),
            longitude=Decimal("76.700000"),
            fssai_number="98765432109876",
            fssai_verified=True,
            status="active",
        )
        self.listing = FoodListing.objects.create(
            restaurant=self.restaurant,
            name="Veg Croissant Box",
            description="Fresh veg pastries",
            category="bakery",
            dietary_type="veg",
            allergens="gluten,dairy",
            is_surprise_box=False,
            original_price=Decimal("400.00"),
            discounted_price=Decimal("200.00"),
            quantity=5,
            quantity_available=5,
            pickup_start="11:00 PM",
            pickup_end="11:59 PM",
            status="active",
        )
        self.far_listing = FoodListing.objects.create(
            restaurant=self.far_restaurant,
            name="Non-Veg Wrap Box",
            description="Chicken wraps",
            category="meals",
            dietary_type="non_veg",
            allergens="nuts",
            is_surprise_box=True,
            original_price=Decimal("300.00"),
            discounted_price=Decimal("150.00"),
            quantity=4,
            quantity_available=4,
            pickup_start="11:00 PM",
            pickup_end="11:59 PM",
            status="active",
        )

        self.anon = APIClient()
        self.cust_client = APIClient()
        self.cust_client.force_authenticate(user=self.customer)
        self.owner_client = APIClient()
        self.owner_client.force_authenticate(user=self.owner)
        self.admin_client = APIClient()
        self.admin_client.force_authenticate(user=self.admin)

    def test_cash_order_stays_unpaid_and_records_commission_until_pickup_code_verified(self):
        # Cannot fake online UPI payment via /api/bookings/
        bypass = self.cust_client.post("/api/bookings/", {
            "listing_id": self.listing.id,
            "quantity": 1,
            "payment_method": "UPI",
        }, format="json")
        self.assertEqual(bypass.status_code, status.HTTP_400_BAD_REQUEST)

        # Cash order succeeds with PAYMENT_PENDING & 15% commission (15% of 200 = 30.00)
        resp = self.cust_client.post("/api/bookings/", {
            "listing_id": self.listing.id,
            "quantity": 1,
            "payment_method": "CASH_ON_PICKUP",
        }, format="json")
        self.assertEqual(resp.status_code, status.HTTP_201_CREATED)
        data = resp.json()
        self.assertEqual(data["payment_status"], "PAYMENT_PENDING")
        self.assertEqual(Decimal(data["commission_rate"]), Decimal("15.00"))
        self.assertEqual(Decimal(data["commission_amount"]), Decimal("30.00"))
        self.assertEqual(Decimal(data["restaurant_payout_amount"]), Decimal("170.00"))
        pickup_code = data["pickup_code"]
        booking_id = data["id"]

        # Seller cannot see pickup code beforehand
        seller_view = self.owner_client.get(f"/api/bookings/{booking_id}/")
        self.assertNotIn("pickup_code", seller_view.json())

        # Seller cannot mark completed without pickup code
        bad_status = self.owner_client.patch(f"/api/bookings/{booking_id}/status/", {
            "status": "COMPLETED",
        }, format="json")
        self.assertEqual(bad_status.status_code, status.HTTP_400_BAD_REQUEST)

        # Wrong pickup code fails
        wrong = self.owner_client.post(f"/api/bookings/{booking_id}/verify-pickup/", {
            "pickup_code": "0000" if pickup_code != "0000" else "1111",
        }, format="json")
        self.assertEqual(wrong.status_code, status.HTTP_400_BAD_REQUEST)

        # Correct pickup code completes order AND marks cash order PAID + logs mock WhatsApp alert
        ok = self.owner_client.post(f"/api/bookings/{booking_id}/verify-pickup/", {
            "pickup_code": pickup_code,
        }, format="json")
        self.assertEqual(ok.status_code, status.HTTP_200_OK)
        booking = Booking.objects.get(pk=booking_id)
        self.assertEqual(booking.status, "COMPLETED")
        self.assertEqual(booking.payment_status, "PAID")
        from apps.accounts.models import WhatsAppMessageLog
        self.assertTrue(WhatsAppMessageLog.objects.filter(user=self.customer, status="mock_sent").exists())

    @override_settings(RAZORPAY_MOCK_MODE=True, RAZORPAY_ROUTE_ENABLED=True, PLATFORM_COMMISSION_PERCENT=Decimal("15"))
    def test_razorpay_mock_mode_and_route_split_preparation(self):
        resp = self.cust_client.post("/api/payments/create-order/", {
            "listing_id": self.listing.id,
            "quantity": 1,
        }, format="json")
        self.assertEqual(resp.status_code, status.HTTP_201_CREATED)
        data = resp.json()
        self.assertTrue(data["razorpay_order_id"].startswith("order_mock_"))
        booking = Booking.objects.get(pk=data["booking_id"])
        self.assertEqual(booking.commission_amount, Decimal("30.00"))
        self.assertEqual(booking.restaurant_payout_amount, Decimal("170.00"))
        from apps.payments.models import Payment
        payment = Payment.objects.get(booking=booking)
        self.assertEqual(payment.transfer_status, "pending_transfer")

    @patch("apps.accounts.views.send_verification_email", return_value=True)
    def test_fssai_required_on_business_signup_and_checked_before_approval(self, _mock_email):
        pw = secrets.token_urlsafe(16)
        # Missing FSSAI -> rejected
        bad = self.anon.post("/api/auth/register/", {
            "first_name": "No",
            "last_name": "Fssai",
            "email": "nofssai@example.local",
            "password": pw,
            "confirm_password": pw,
            "account_type": "business",
        }, format="json")
        self.assertEqual(bad.status_code, status.HTTP_400_BAD_REQUEST)

        # Valid 14-digit FSSAI -> pending
        good = self.anon.post("/api/auth/register/", {
            "first_name": "Has",
            "last_name": "Fssai",
            "email": "hasfssai@example.local",
            "password": pw,
            "confirm_password": pw,
            "account_type": "business",
            "fssai_number": "11223344556677",
        }, format="json")
        self.assertEqual(good.status_code, status.HTTP_201_CREATED)
        rest = Restaurant.objects.get(owner__email="hasfssai@example.local")
        self.assertEqual(rest.status, "pending")
        self.assertFalse(rest.fssai_verified)

        # Admin cannot approve without verifying FSSAI
        blocked = self.admin_client.patch(f"/api/admin/restaurants/{rest.id}/status/", {
            "status": "active",
        }, format="json")
        self.assertEqual(blocked.status_code, status.HTTP_400_BAD_REQUEST)

        # Admin verifies FSSAI and approves
        approved = self.admin_client.patch(f"/api/admin/restaurants/{rest.id}/status/", {
            "fssai_verified": True,
            "status": "active",
        }, format="json")
        self.assertEqual(approved.status_code, status.HTTP_200_OK)
        rest.refresh_from_db()
        self.assertTrue(rest.fssai_verified)
        self.assertEqual(rest.status, "active")

    def test_dietary_allergen_surprise_box_and_distance_sorting(self):
        # Dietary filter
        veg = self.anon.get("/api/listings/?dietary_type=veg")
        self.assertEqual(len(veg.json()), 1)
        self.assertEqual(veg.json()[0]["name"], "Veg Croissant Box")

        # Allergen exclusion
        no_nuts = self.anon.get("/api/listings/?allergen_exclude=nuts")
        self.assertEqual(len(no_nuts.json()), 1)
        self.assertEqual(no_nuts.json()[0]["name"], "Veg Croissant Box")

        # Quick Surprise Box creation
        sb = self.owner_client.post("/api/listings/surprise-box/", {
            "category": "bakery",
            "dietary_type": "vegan",
            "original_price": "350.00",
            "discounted_price": "120.00",
            "quantity": 3,
            "pickup_start": "11:00 PM",
            "pickup_end": "11:59 PM",
            "allergens": "gluten",
        }, format="json")
        self.assertEqual(sb.status_code, status.HTTP_201_CREATED)
        self.assertTrue(sb.json()["is_surprise_box"])

        # Distance sorting from near restaurant coords
        dist = self.anon.get("/api/listings/?lat=30.7400&lng=76.7800&sort=distance")
        self.assertEqual(dist.status_code, status.HTTP_200_OK)
        items = dist.json()
        self.assertLessEqual(items[0]["distance_km"], items[-1]["distance_km"])

    def test_whatsapp_preferences_endpoint(self):
        resp = self.cust_client.patch("/api/auth/preferences/", {
            "whatsapp_opt_in": True,
            "whatsapp_phone": "+919800000000",
        }, format="json")
        self.assertEqual(resp.status_code, status.HTTP_200_OK)
        self.assertTrue(resp.json()["whatsapp_opt_in"])
        self.assertEqual(resp.json()["whatsapp_phone"], "+919800000000")


class RedisCachingTests(TestCase):
    """Tests response caching, instant invalidation, and graceful Redis outage fallback."""

    def setUp(self):
        cache.clear()
        self.owner = User.objects.create_user(
            email="cache_owner@example.local",
            password=secrets.token_urlsafe(16),
            first_name="Cache",
            last_name="Owner",
            account_type="restaurant",
            email_verified=True,
        )
        self.customer = User.objects.create_user(
            email="cache_cust@example.local",
            password=secrets.token_urlsafe(16),
            first_name="Cache",
            last_name="Cust",
            account_type="customer",
            email_verified=True,
        )
        self.restaurant = Restaurant.objects.create(
            owner=self.owner,
            business_name="Fast Bakery",
            description="Cached fresh food",
            category="Bakery",
            address="Sector 17",
            city="Chandigarh",
            latitude=Decimal("30.740000"),
            longitude=Decimal("76.780000"),
            fssai_number="12345678901234",
            fssai_verified=True,
            status="active",
        )
        self.listing = FoodListing.objects.create(
            restaurant=self.restaurant,
            name="Fast Box",
            description="Warm box",
            category="bakery",
            original_price=Decimal("300.00"),
            discounted_price=Decimal("100.00"),
            quantity=5,
            quantity_available=5,
            pickup_start="11:00 PM",
            pickup_end="11:59 PM",
            status="active",
        )
        self.anon = APIClient()
        self.owner_client = APIClient()
        self.owner_client.force_authenticate(user=self.owner)
        self.cust_client = APIClient()
        self.cust_client.force_authenticate(user=self.customer)

    def test_listings_cache_hit_shared_across_coords_and_invalidated_on_booking(self):
        r1 = self.anon.get("/api/listings/?lat=30.74&lng=76.78&sort=distance")
        self.assertEqual(r1.status_code, status.HTTP_200_OK)
        self.assertEqual(r1["X-Cache"], "MISS")
        self.assertEqual(r1.json()[0]["quantity_available"], 5)

        # Different coordinates still reuse cached base listing data
        r2 = self.anon.get("/api/listings/?lat=30.70&lng=76.70&sort=distance")
        self.assertEqual(r2.status_code, status.HTTP_200_OK)
        self.assertEqual(r2["X-Cache"], "HIT")
        self.assertNotEqual(r1.json()[0]["distance_km"], r2.json()[0]["distance_km"])

        # Booking immediately invalidates the listings cache
        b = self.cust_client.post("/api/bookings/", {
            "listing_id": self.listing.id,
            "quantity": 2,
            "payment_method": "CASH_ON_PICKUP",
        }, format="json")
        self.assertEqual(b.status_code, status.HTTP_201_CREATED)

        r3 = self.anon.get("/api/listings/")
        self.assertEqual(r3["X-Cache"], "MISS")
        self.assertEqual(r3.json()[0]["quantity_available"], 3)

    def test_restaurants_and_stats_cache_hit_and_invalidation(self):
        # Restaurants
        r1 = self.anon.get("/api/restaurants/")
        r2 = self.anon.get("/api/restaurants/")
        self.assertEqual(r1["X-Cache"], "MISS")
        self.assertEqual(r2["X-Cache"], "HIT")

        self.owner_client.patch(f"/api/restaurants/{self.restaurant.id}/", {"description": "Updated"}, format="json")
        r3 = self.anon.get("/api/restaurants/")
        self.assertEqual(r3["X-Cache"], "MISS")
        self.assertEqual(r3.json()[0]["description"], "Updated")

        # Stats
        s1 = self.anon.get("/api/stats/")
        s2 = self.anon.get("/api/stats/")
        self.assertEqual(s1["X-Cache"], "MISS")
        self.assertEqual(s2["X-Cache"], "HIT")

    def test_api_keeps_working_if_redis_cache_errors(self):
        with patch("apps.marketplace.cache_utils.cache.get", side_effect=ConnectionError("Redis down")):
            with patch("apps.marketplace.cache_utils.cache.set", side_effect=ConnectionError("Redis down")):
                resp = self.anon.get("/api/listings/")
                self.assertEqual(resp.status_code, status.HTTP_200_OK)
                self.assertEqual(len(resp.json()), 1)
                self.assertEqual(resp["X-Cache"], "MISS")
