# Too Fresh To Waste (TFTW) — Full Changes & Audit Report

**Date:** 2026-12-24  
**Scope:** Security & Bug Fixes (Part 1), New Marketplace Features (Part 2), Migrations, Automated Tests, and Local Admin Setup.  
**Note on Git:** No state-changing git commands were run (only read-only `git status` and `git diff`).  
**Note on Secrets:** No real passwords, API keys, or the generated local admin password are written in this file.

---

## 1. Database Backup

Before any migrations were created or applied, the existing local SQLite database was backed up without deleting or resetting anything:

- Original DB: `backend/db.sqlite3` (376,832 bytes)
- Backup copy: `backend/db.sqlite3.backup_20261223_231357` (376,832 bytes)

---

## 2. Part 1 — Security Fixes & Bugs (All Confirmed First)

Every issue listed below was verified in the codebase before changing code:

### 2.1 Removed Hardcoded Passwords & Blocked Production Seeding
- **`backend/apps/marketplace/management/commands/seed_tftw_data.py`**
  - Removed hardcoded passwords (`AdminPass123!`, `Customer123!`, `Partner123!`).
  - Command now raises `CommandError` and refuses to run when `DEBUG=False` so demo data cannot be seeded in production.
  - Reads optional `SEED_ADMIN_EMAIL`, `SEED_ADMIN_PASSWORD`, `SEED_CUSTOMER_EMAIL`, `SEED_CUSTOMER_PASSWORD`, and `SEED_PARTNER_PASSWORD` environment variables; otherwise generates random passwords using Python's `secrets` module.
  - **Never** overwrites the password of an existing user or admin account.
  - Also added realistic Chandigarh lat/lng coordinates to dev seed restaurants and switched seeded booking pickup code generation to `secrets.randbelow(9000) + 1000` with `payment_status='PAYMENT_PENDING'`.
- **`docker-compose.yml`**
  - Removed hardcoded fallback `DB_PASSWORD`/`POSTGRES_PASSWORD` and `DJANGO_SECRET_KEY`; replaced with required `${VAR:?...}` env syntax.
  - Removed `DJANGO_ALLOWED_HOSTS: "*"` (defaults to `localhost,127.0.0.1`).
  - Removed `python manage.py seed_tftw_data` from container startup command.
  - Added env-driven `SITE_DOMAIN`, `FRONTEND_URL`, and `CORS_ALLOWED_ORIGINS`.
- **`render.yaml`**
  - Removed `python manage.py seed_tftw_data` from `buildCommand`.
  - Removed `DJANGO_ALLOWED_HOSTS: "*"` and hardcoded `CORS_ALLOWED_ORIGINS: "https://toofreshtowaste.com"` — switched to `sync: false` so you set them in Render's dashboard.
  - Added placeholders for `SITE_DOMAIN`, `FRONTEND_URL`, `RAZORPAY_KEY_ID`, `RAZORPAY_KEY_SECRET`, `RAZORPAY_WEBHOOK_SECRET`, `RAZORPAY_MOCK_MODE`, and `PLATFORM_COMMISSION_PERCENT`.
- **`backend/apps/payments/tests.py`**
  - Replaced hardcoded test passwords with `secrets.token_urlsafe(16)`.
- **`test_e2e_flow.py`**
  - Replaced hardcoded credentials with environment variables (`E2E_BASE_URL`, `E2E_ADMIN_EMAIL`, `E2E_ADMIN_PASSWORD`, `E2E_PARTNER_EMAIL`, `E2E_PARTNER_PASSWORD`, `E2E_OTHER_PARTNER_EMAIL`, `E2E_OTHER_PARTNER_PASSWORD`, `E2E_CUSTOMER_EMAIL`, `E2E_CUSTOMER_PASSWORD`). Exits clearly if any are missing.
- **`admin-dashboard.html`**
  - Removed hardcoded `admin@tftw.dev` placeholder text from the sidebar.

### 2.2 JWT Authentication & Role-Scoped WebSockets
- **New file: `backend/apps/marketplace/ws_auth.py`**
  - Added `JWTAuthMiddleware` for Django Channels. Reads SimpleJWT access tokens from `?token=<access_token>` (browser WebSockets) or `Authorization: Bearer <token>` header.
  - Loads only active users; invalid or missing tokens attach `AnonymousUser`.
- **`backend/tftw_project/asgi.py`**
  - Replaced session-only `AuthMiddlewareStack` with `JWTAuthMiddleware`.
- **`backend/apps/marketplace/consumers.py`**
  - Rejects unauthenticated WebSocket connections immediately with close code `4401`.
  - Subscribes connected clients only to the groups they are allowed to access:
    - `tftw_listings`: public listing and stock-count updates only (zero PII, zero pickup codes).
    - `user_<id>`: that user's own booking events.
    - `restaurant_<id>`: that restaurant owner's own orders only.
    - `tftw_admins`: admin-only platform events.
- **`backend/apps/marketplace/realtime.py`**
  - `broadcast_marketplace_event()` recursively strips private keys (`pickup_code`, `customer_email`, `customer_phone`, `owner_email`, `phone`, `restaurant_phone`, `razorpay_signature`, `email`) before sending to `tftw_listings`.
  - Added `send_booking_event()` which sends separate filtered payloads per role:
    - **Customer**: own booking including `pickup_code`.
    - **Restaurant owner**: own order **without** `pickup_code`, `customer_email`, or `customer_phone`.
    - **Admin**: full booking payload.
    - **Everyone else (`tftw_listings`)**: `stock_updated` containing only `listing_id`, `quantity_available`, and `listing_status`.
- **`assets/js/realtime.js`**
  - Attaches the JWT access token as `?token=...`.
  - Does not connect when logged out, and stops reconnecting if the server closes with `4401`.
  - Escapes toast titles and messages before inserting into the DOM.

### 2.3 PostgreSQL `DATABASE_URL` Support
- **`backend/tftw_project/settings.py`**
  - Added `DATABASE_URL` parsing using Python's standard-library `urllib.parse` (no new package dependency).
  - Supports `postgres://`, `postgresql://`, `pgsql://`, `sqlite://`, URL-encoded passwords, custom ports, `DB_CONN_MAX_AGE`, and query options like `?sslmode=require`.
  - Priority order: `DATABASE_URL` → individual `DB_NAME`/`DB_USER`/`DB_PASSWORD` vars → local SQLite fallback.

### 2.4 Configurable Frontend API URL
- **New file: `assets/js/config.js`**
  - Resolves `window.TFTW_API_URL` in this priority order:
    1. Already-defined `window.TFTW_API_URL`
    2. `<meta name="tftw-api-url" content="https://your-api-domain">`
    3. `localStorage.getItem('tftw_api_url')`
    4. `http://127.0.0.1:8000` only when running on `localhost`, `127.0.0.1`, or `file://`
    5. `window.location.origin` in production
  - Loaded before `auth.js` / `api.js` / `realtime.js` on all 9 HTML pages: `index.html`, `login.html`, `signup.html`, `verify-email.html`, `forgot-password.html`, `reset-password.html`, `google-callback.html`, `customer-bookings.html`, `restaurant-dashboard.html`, and `admin-dashboard.html`.
- **`assets/js/api.js`, `assets/js/auth.js`, `assets/js/realtime.js`** and inline scripts in **`verify-email.html`**, **`forgot-password.html`**, **`reset-password.html`** updated to use the resolved backend URL instead of hardcoded `http://127.0.0.1:8000`.

### 2.5 Restaurant Approval Gate (`pending` by Default)
- **`backend/apps/marketplace/models.py`**: Changed `Restaurant.status` default from `'active'` to `'pending'`. (Migration: `marketplace.0004_alter_restaurant_status`.)
- **`backend/apps/accounts/serializers.py`**: `RegisterSerializer` now creates new restaurant profiles with `status='pending'`.
- **`backend/apps/marketplace/serializers.py`**: Added `'status'` to `RestaurantSerializer.Meta.read_only_fields`.
- **`backend/apps/marketplace/views.py`**:
  - `RestaurantListCreateView.post`: strips any supplied `status` and forces `status='pending'`.
  - `RestaurantDetailView.get`: hides non-active restaurants from everyone except the owner or admin (`404`).
  - `RestaurantDetailView.patch`: returns `403` if a non-admin tries to change `status`.
  - `MyRestaurantProfileView.get`: auto-created starter profiles default to `'pending'`.
  - `FoodListingListCreateView.post`: blocks non-active restaurants (except admins) from creating listings (`403`).
  - Added `GET /api/admin/restaurants/` (`AdminRestaurantsListView`) so admins can see pending, active, and suspended restaurants.
  - Added `GET /api/admin/listings/` (`AdminListingsListView`) so admins can see inactive, sold-out, and expired listings.

### 2.6 XSS Protection Across Frontend & Email Templates
- **`assets/js/config.js`**: Added global `window.escapeHtml()` (escapes `&`, `<`, `>`, `"`, `'`) and `window.safeUrl()` (allows only `assets/`, relative `/`, `http://`, and `https://` — blocks `javascript:`, `data:`, etc.).
- Escaped all user/DB-provided text inserted via `innerHTML` in:
  - `assets/js/main.js` (navbar greeting, listing cards, confirmation modal, payment error modal)
  - `assets/js/realtime.js` (toast notifications)
  - `customer-bookings.html` (booking cards)
  - `restaurant-dashboard.html` (listings table, orders tables, verify pickup dropdown)
  - `admin-dashboard.html` (recent orders, analytics chart tooltips/labels, all orders table, refund button data attributes, restaurants table, listings table, users table)
- **`backend/apps/accounts/email_service.py`**: Escaped `name` and URLs with `html.escape()` in verification and password-reset HTML emails.

### 2.7 Secure Defaults & Environment-Driven Domain
- **`backend/tftw_project/settings.py`**:
  - `DEBUG` now defaults to `False` (`os.getenv('DJANGO_DEBUG', 'False')`).
  - Strips whitespace, drops empty entries, and removes wildcard `'*'` from `ALLOWED_HOSTS` when `DEBUG=False`.
  - Added `SITE_DOMAIN`, `FRONTEND_URL`, and `CSRF_TRUSTED_ORIGINS` env vars.
  - Localhost origins are only auto-added to `CORS_ALLOWED_ORIGINS` when `DEBUG=True`.
  - `DEFAULT_FROM_EMAIL` derives from `EMAIL_FROM` / `SITE_DOMAIN` instead of hardcoded `toofreshtowaste.in`.
- **`backend/apps/accounts/email_service.py`** & **`backend/apps/accounts/google_oauth.py`**: Replaced hardcoded `toofreshtowaste.in` / `toofreshtowaste.com` references with `SITE_DOMAIN` / `FRONTEND_URL` (and generic doc placeholders).
- **`.env.example`** & **`backend/.env.example`**: Updated with clean placeholders and all new Part 1 & Part 2 env vars.

### 2.8 Removed Made-Up Stats & Testimonials
- **`index.html`**:
  - Removed `"2,400+ meals rescued this month"` and fake hero avatars.
  - Replaced floating card `"Meals Rescued: 12,450+"` with `"Fresh Daily: Up to 70% off / Local pickup"`.
  - Replaced hardcoded impact stats (`12,450+`, `8,200 kg`, `₹18.4L`) with live counters loaded from the backend (`GET /api/stats/`).
  - Removed all 3 fabricated testimonials (`Aarav R.`, `Mehak K.`, `Priya S.`).
- **`signup.html`**:
  - Removed hardcoded `"12,450+ Meals Rescued"` and `"8,200 kg Food Saved"` stats from the left visual panel.
- **`backend/apps/marketplace/views.py`** & **`urls.py`**:
  - Added public `GET /api/stats/` (`PublicStatsView`) returning real DB counts (`meals_rescued`, `estimated_kg_saved`, `value_recovered`, `active_partners`, `active_listings`).
- **`assets/js/main.js`**:
  - Added `loadRealImpactStats()` to populate the landing page counters from `/api/stats/`.

### 2.9 Extra Real Bugs Found & Fixed
- **`backend/apps/payments/views.py`**: Fixed `NameError` in `AdminPaymentsListView` where `models.Q(...)` was called without importing `Q`.
- **`admin-dashboard.html`**: Fixed refund callback calling non-existent `loadDashboardMetrics()` (changed to `loadDashboardStats()`).
- **`admin-dashboard.html`**: Switched `loadAdminRestaurants()` to `/api/admin/restaurants/` and `loadAdminListings()` to `/api/admin/listings/` so admins can view all records regardless of status.
- **`backend/apps/marketplace/views.py`**: Fixed `BookingStatusUpdateView` unconditionally marking cancelled orders as `REFUNDED` even when unpaid (now marks `REFUND_PENDING` for paid orders and `CANCELLED` for unpaid/cash orders).
- **`backend/apps/marketplace/serializers.py`**: Blocked creating fake `UPI`/`CARD` orders through `POST /api/bookings/` so online payments must go through Razorpay order creation & signature verification.

---

## 3. Part 2 — New Marketplace Features

### 3.1 Razorpay Test/Mock Mode, Commission Tracking & Route Split Prep
- **`backend/tftw_project/settings.py`**:
  - `PLATFORM_COMMISSION_PERCENT` (default `15`)
  - `RAZORPAY_MOCK_MODE` (default `False`)
  - `RAZORPAY_ROUTE_ENABLED` (default `False`)
  - `WHATSAPP_PROVIDER` (default `'mock'`), `WHATSAPP_API_KEY`
- **`backend/apps/payments/pricing.py`**:
  - Added `calculate_commission(total_amount, rate_percent=None)` computing `commission_rate`, `commission_amount`, `restaurant_payout_amount`, and `payout_paise` server-side.
- **`backend/apps/payments/services.py`**:
  - Added `is_mock_mode()` so `create_razorpay_order()` and `create_razorpay_refund()` generate mock IDs (`order_mock_*`, `rfnd_mock_*`) when `RAZORPAY_MOCK_MODE=True`, while keeping HMAC-SHA256 signature verification intact.
  - Added `build_route_transfers(restaurant, payout_paise, booking_number)` to prepare Razorpay Route `transfers` when `RAZORPAY_ROUTE_ENABLED=True` and the seller has a `razorpay_account_id`.
- **`backend/apps/marketplace/models.py`** & **`backend/apps/payments/models.py`**:
  - Added `commission_rate`, `commission_amount`, `restaurant_payout_amount` on both `Booking` and `Payment`.
  - Added `razorpay_account_id` on `Restaurant` and `razorpay_transfer_id`, `transfer_status` on `Payment`.
- **`backend/apps/payments/views.py`**:
  - `PaymentConfigView` returns `mock_mode`, `commission_percent`, and `route_enabled` (never exposes secrets).
  - `CreatePaymentOrderView` stores commission/payout splits and passes Route `transfers` if enabled.
- **`backend/apps/marketplace/views.py`** & **`admin-dashboard.html`**:
  - Added `total_commission` metric to `AdminDashboardStatsView` and a **Commission Earned** KPI card to the admin overview.
- **Cash-on-pickup orders**: Always start as `PAYMENT_PENDING` (unpaid) and only flip to `PAID` when pickup code verification completes the order.

### 3.2 Seller Pickup Code Verification Screen
- Switched pickup code generation to `secrets.randbelow(9000) + 1000` in both `CreateBookingSerializer` and `CreatePaymentOrderView`.
- `BookingSerializer.to_representation()` hides `pickup_code` and `customer_email` from restaurant owners (customers see their own code; admins see all).
- Added **`POST /api/bookings/<id>/verify-pickup/`** (`VerifyPickupView`):
  - Only the order's restaurant owner or an admin can call it.
  - Uses constant-time `secrets.compare_digest()` to check the 4-digit code.
  - Rate-limits wrong attempts (max 5 failed attempts per booking per 15 minutes via Django cache).
  - Marks order `COMPLETED`, marks unpaid `CASH_ON_PICKUP` orders as `PAID` with `payment_timestamp`, creates notification, triggers mock WhatsApp alert (if opted in), and sends role-scoped WebSocket updates.
- `BookingStatusUpdateView` (`PATCH /api/bookings/<id>/status/`) also blocks a restaurant owner from setting `COMPLETED` without supplying the valid `pickup_code`.
- **`restaurant-dashboard.html`**:
  - Removed the PIN column from both order tables.
  - Added a **Verify Pickup Code** sidebar tab with order dropdown, 4-digit PIN input, and inline feedback.
  - Changed the `READY_FOR_PICKUP` action button to **Verify PIN & Complete**, which opens that order in the verification screen.

### 3.3 FSSAI Number at Signup & Admin Verification Gate
- **`backend/apps/marketplace/models.py`**: Added `fssai_number` (14-digit), `fssai_verified`, `fssai_verified_at`, and `fssai_verified_by` to `Restaurant`.
- **`backend/apps/accounts/serializers.py`**: `RegisterSerializer` now requires a valid 14-digit numeric `fssai_number` when registering as `business` or `restaurant`, and accepts optional `business_name`, `address`, and `city`.
- **`backend/apps/marketplace/serializers.py`**: `RestaurantSerializer` exposes FSSAI fields (`fssai_verified` and `fssai_verified_at` read-only) and validates 14-digit numeric format.
- **`backend/apps/marketplace/views.py`**:
  - `MyRestaurantProfileView.patch`: lets sellers edit their own profile details without changing `status` or `fssai_verified`.
  - `AdminRestaurantStatusToggleView.patch`: accepts `fssai_verified` (only if a valid 14-digit FSSAI number exists) and **refuses** to set `status='active'` unless `fssai_verified` is `True`.
- **`signup.html`** & **`assets/js/main.js`**: Added a conditional **Partner Verification Details** section (Business Name, 14-digit FSSAI License Number, Address, City) shown only when **Business** is selected.
- **`restaurant-dashboard.html`**: Added a **Pending Admin Approval** banner shown whenever `status !== 'active'`.
- **`admin-dashboard.html`**: Replaced the Phone column in Food Partners with **FSSAI License** (number + Verified/Unverified/Missing badge) and added a **Verify FSSAI & Approve** button.

### 3.4 Veg / Non-Veg / Egg / Vegan Labels & Allergen Info
- **`backend/apps/marketplace/models.py`**: Added `dietary_type` (`veg`, `non_veg`, `egg`, `vegan`, default `veg`) and `allergens` (comma-separated string) to `FoodListing`.
- **`backend/apps/marketplace/views.py`**: Added `?dietary_type=` and `?allergen_exclude=` filters to `GET /api/listings/`.
- **`index.html`** & **`assets/js/main.js`**: Added diet filter dropdown, colored dietary badges (Veg, Vegan, Egg, Non-Veg), and allergen tags on both marketplace cards and the reservation modal.
- **`restaurant-dashboard.html`**: Added Dietary Type dropdown and Allergens input to the listing creation modal.

### 3.5 Quick Surprise Box Listings
- **`backend/apps/marketplace/models.py`**: Added `is_surprise_box` boolean to `FoodListing`.
- **`backend/apps/marketplace/views.py`** & **`urls.py`**: Added `POST /api/listings/surprise-box/` (`QuickSurpriseBoxView`) with sensible defaults for name, description, image, and pickup window, plus `?is_surprise_box=true` filter on `GET /api/listings/`.
- **`restaurant-dashboard.html`**: Added a **Quick Surprise Box** header button, streamlined modal, and checkbox on the full listing form.
- **`index.html`** & **`assets/js/main.js`**: Added **Surprise Boxes** filter pill and `🎁 Surprise Box` badges on cards and modal.

### 3.6 Distance Sorting & WhatsApp Opt-In (Mock Sender Only)
- **Distance sorting**:
  - Added `_haversine_km()` in `backend/apps/marketplace/views.py`.
  - `GET /api/listings/?lat=...&lng=...&sort=distance` computes and returns `distance_km` on each listing and sorts nearest-first (works on both SQLite and PostgreSQL).
  - Added **Nearest First** sort option in `index.html` using browser geolocation (`navigator.geolocation`) with graceful fallback if permission is denied.
- **WhatsApp alerts (mock mode only)**:
  - **`backend/apps/accounts/models.py`**: Added `whatsapp_opt_in`, `whatsapp_phone` on `User`, and created `WhatsAppMessageLog` model.
  - **New file: `backend/apps/accounts/whatsapp_service.py`**: `send_whatsapp_alert()` checks opt-in and phone, logs a `mock_sent` row in `WhatsAppMessageLog`, and never calls any paid external API.
  - **`backend/apps/accounts/views.py`** & **`urls.py`**: Added `GET/PATCH /api/auth/preferences/`.
  - **`customer-bookings.html`**: Added a **WhatsApp Order Alerts (Preview / Mock Mode)** opt-in card.

### 3.7 Django Admin Updates
- Updated `accounts/admin.py`, `marketplace/admin.py`, and `payments/admin.py` to show FSSAI status, dietary type, surprise box flag, commission/payout amounts, transfer status, WhatsApp preferences, and `WhatsAppMessageLog`.

---

## 4. Database Migrations Created & Applied

1. `backend/apps/accounts/migrations/0004_user_whatsapp_opt_in_user_whatsapp_phone_and_more.py`
2. `backend/apps/marketplace/migrations/0004_alter_restaurant_status.py`
3. `backend/apps/marketplace/migrations/0005_booking_commission_amount_booking_commission_rate_and_more.py`
4. `backend/apps/payments/migrations/0002_payment_commission_amount_payment_commission_rate_and_more.py`

All migrations applied cleanly to the local SQLite database after taking the backup.

---

## 5. Local Admin Account Actions

- Created local admin account: `admin@tftw.local` with a randomly generated 32-character password using Python's `secrets.token_urlsafe(24)`.
  - The password was displayed once in chat and is **intentionally omitted** from this file and all project files/logs.
- Disabled old local admin account: `admin@tftw.dev` (`is_active = False`) and blacklisted all of its existing JWT refresh tokens.

---

## 6. Testing & Verification Results

| Check | Result |
|---|---|
| `manage.py makemigrations` & `manage.py migrate` | Passed — all 4 new migrations applied cleanly |
| `settings.py` standalone check (`DEBUG`, `ALLOWED_HOSTS`, `DATABASE_URL`) | Passed — `DEBUG=False` by default, `*` stripped, `postgres://` URL parsed with `sslmode=require` |
| Hardcoded value / secret / fake stat scan | Passed — 0 remaining matches |
| Part 1 security test suite (`apps.marketplace`, 10 tests) | Passed — **10 / 10 OK** |
| Full test suite (`apps.marketplace` + `apps.payments`, 38 tests) | Passed — **38 / 38 OK**, `System check identified no issues (0 silenced)` |

### Tests Added in `backend/apps/marketplace/tests.py`
- `test_seed_command_blocked_when_debug_false`
- `test_seed_command_never_resets_existing_admin_password`
- `test_new_restaurant_signup_starts_pending`
- `test_restaurant_cannot_change_own_status`
- `test_booking_serializer_hides_pickup_code_from_restaurant`
- `test_public_stats_endpoint_uses_real_db_counts`
- `test_admin_payments_search_does_not_crash`
- `test_websocket_rejects_unauthenticated_and_invalid_token`
- `test_websocket_scopes_booking_events_and_hides_secrets`
- `test_public_broadcast_strips_private_fields`
- `test_cash_order_stays_unpaid_and_records_commission_until_pickup_code_verified`
- `test_razorpay_mock_mode_and_route_split_preparation`
- `test_fssai_required_on_business_signup_and_checked_before_approval`
- `test_dietary_allergen_surprise_box_and_distance_sorting`
- `test_whatsapp_preferences_endpoint`

*(Plus all 23 existing Razorpay tests in `backend/apps/payments/tests.py` passed with randomized test passwords.)*

---

## 7. Files Created & Modified

### New Files
- `assets/js/config.js`
- `backend/apps/accounts/whatsapp_service.py`
- `backend/apps/marketplace/ws_auth.py`
- `backend/apps/accounts/migrations/0004_user_whatsapp_opt_in_user_whatsapp_phone_and_more.py`
- `backend/apps/marketplace/migrations/0004_alter_restaurant_status.py`
- `backend/apps/marketplace/migrations/0005_booking_commission_amount_booking_commission_rate_and_more.py`
- `backend/apps/payments/migrations/0002_payment_commission_amount_payment_commission_rate_and_more.py`
- `backend/db.sqlite3.backup_20261223_231357`
- `CHANGES_REPORT.md` (this report)

### Modified Files (44 files, `+2546 / -564` lines)
- Config & Deploy: `.env.example`, `backend/.env.example`, `docker-compose.yml`, `render.yaml`, `backend/tftw_project/settings.py`, `backend/tftw_project/asgi.py`
- Accounts app: `models.py`, `serializers.py`, `views.py`, `urls.py`, `admin.py`, `email_service.py`, `google_oauth.py`
- Marketplace app: `models.py`, `serializers.py`, `views.py`, `urls.py`, `admin.py`, `consumers.py`, `realtime.py`, `tests.py`, `management/commands/seed_tftw_data.py`
- Payments app: `models.py`, `pricing.py`, `serializers.py`, `services.py`, `views.py`, `admin.py`, `tests.py`
- Frontend JS: `assets/js/api.js`, `assets/js/auth.js`, `assets/js/main.js`, `assets/js/realtime.js`
- Frontend HTML: `index.html`, `login.html`, `signup.html`, `verify-email.html`, `forgot-password.html`, `reset-password.html`, `google-callback.html`, `customer-bookings.html`, `restaurant-dashboard.html`, `admin-dashboard.html`
- E2E script: `test_e2e_flow.py`

---

## 8. Unfinished Items & Production Checklist

- **Manual browser testing**: Backend APIs, migrations, and WebSockets are tested via automated suites, but the live UI and Razorpay Checkout modal were not clicked through in a browser.
- **Static frontend API URL**: On production deploys where the frontend is hosted separately from the backend, set `<meta name="tftw-api-url" content="https://your-backend-domain">` in the HTML `<head>` (or set `window.TFTW_API_URL` before `config.js`).
- **Razorpay Route payouts**: Code is ready (`RAZORPAY_ROUTE_ENABLED=True` + seller `razorpay_account_id`), but real split transfers require Route approval on your Razorpay account.
- **WhatsApp alerts**: Mock mode only (logs to `WhatsAppMessageLog`). Real delivery requires connecting a provider later.
- **Multi-worker WebSockets**: Currently uses `InMemoryChannelLayer` (works on a single Daphne worker). Install `channels-redis` and configure `REDIS_URL` before scaling to multiple workers.
- **Existing local `backend/.env`**: Note that `backend/.env` is gitignored and already existed locally — it was not overwritten. Make sure to set production values separately in Render/hosting rather than copying `.env`.

### Environment Variables to Configure
See `.env.example` and `backend/.env.example`:
- Django: `DJANGO_SECRET_KEY`, `DJANGO_DEBUG=False`, `DJANGO_ALLOWED_HOSTS`, `SITE_DOMAIN`, `FRONTEND_URL`, `CORS_ALLOWED_ORIGINS`, `CSRF_TRUSTED_ORIGINS`
- Database: `DATABASE_URL` (or `DB_NAME`, `DB_USER`, `DB_PASSWORD`, `DB_HOST`, `DB_PORT`)
- Razorpay: `RAZORPAY_KEY_ID`, `RAZORPAY_KEY_SECRET`, `RAZORPAY_WEBHOOK_SECRET`, `RAZORPAY_MOCK_MODE`, `PLATFORM_COMMISSION_PERCENT` (default `15`), `RAZORPAY_ROUTE_ENABLED`
- Email: `EMAIL_PROVIDER`, `EMAIL_API_KEY`, `EMAIL_FROM`, `DJANGO_EMAIL_BACKEND`
- Google OAuth (optional): `GOOGLE_CLIENT_ID`, `GOOGLE_CLIENT_SECRET`, `GOOGLE_REDIRECT_URI`
- WhatsApp (mock): `WHATSAPP_PROVIDER=mock`, `WHATSAPP_API_KEY`
- E2E script (optional): `E2E_BASE_URL`, `E2E_*_EMAIL`, `E2E_*_PASSWORD`

### Creating the Production Admin Securely
Run inside `backend/` on your production shell (never via `seed_tftw_data`):

```bash
python manage.py createsuperuser
```

Or generate a one-time random 32-character password printed once to your terminal:

```bash
python manage.py shell -c "import secrets; from apps.accounts.models import User; pw=secrets.token_urlsafe(24); u,_=User.objects.get_or_create(email='admin@yourdomain.com', defaults={'first_name':'TFTW','last_name':'Admin','account_type':'admin','email_verified':True,'is_staff':True,'is_superuser':True}); u.account_type='admin'; u.email_verified=True; u.is_active=True; u.is_staff=True; u.is_superuser=True; u.set_password(pw); u.save(); print(u.email, pw)"
```
