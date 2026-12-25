"""
Real-time notification and event broadcasting helpers for TFTW.
Pushes strictly scoped events to authorized WebSocket groups via Django Channels.

Security guarantees:
  - Public listing updates never contain customer emails, phones, or pickup codes.
  - Booking events are delivered ONLY to:
      * The customer who owns the booking (includes their pickup code)
      * The restaurant owner for that booking (NO pickup code!)
      * Platform admins
  - All other users receive ONLY the updated stock count for the listing.
"""

import logging
from asgiref.sync import async_to_sync
from channels.layers import get_channel_layer

logger = logging.getLogger(__name__)

# Fields that must NEVER appear on public broadcasts
_PRIVATE_KEYS = {
    'pickup_code',
    'customer_email',
    'customer_phone',
    'owner_email',
    'phone',
    'restaurant_phone',
    'razorpay_signature',
    'email',
}


def _strip_private(data):
    """Recursively remove sensitive keys from a dict/list before public broadcast."""
    if isinstance(data, dict):
        return {k: _strip_private(v) for k, v in data.items() if k not in _PRIVATE_KEYS}
    if isinstance(data, list):
        return [_strip_private(item) for item in data]
    return data


def _push(group_name: str, event_type: str, data: dict):
    channel_layer = get_channel_layer()
    if not channel_layer:
        return
    async_to_sync(channel_layer.group_send)(
        group_name,
        {
            "type": "marketplace_broadcast",
            "payload": {
                "event": event_type,
                "data": data,
            },
        },
    )


def broadcast_marketplace_event(event_type: str, data: dict):
    """
    Broadcast a safe, non-PII listing event to authenticated clients in tftw_listings.
    Never sends booking details, pickup codes, emails, or phone numbers.
    """
    try:
        safe_data = _strip_private(data)
        _push("tftw_listings", event_type, safe_data)
    except Exception as exc:
        logger.warning(f"Failed to broadcast real-time event '{event_type}': {exc}")


def send_booking_event(event_type: str, booking, extra_stock_only: bool = True):
    """
    Send role-appropriate booking event payloads ONLY to authorized recipients.
      - Customer: sees their own order incl. pickup_code
      - Restaurant owner: sees their order WITHOUT pickup_code
      - Admins: see full order details
      - Everyone else (tftw_listings): receives ONLY stock count update
    """
    try:
        from .serializers import BookingSerializer

        # 1. Admin payload (full)
        admin_booking = BookingSerializer(booking, context={'role': 'admin'}).data
        _push("tftw_admins", event_type, {
            "booking": admin_booking,
            "listing_id": booking.listing_id,
            "quantity_available": booking.listing.quantity_available,
            "listing_status": booking.listing.status,
            "restaurant_id": booking.restaurant_id,
            "new_status": booking.status,
        })

        # 2. Customer payload (only their own booking, includes pickup_code)
        customer_booking = BookingSerializer(booking, context={'role': 'customer'}).data
        _push(f"user_{booking.customer_id}", event_type, {
            "booking": customer_booking,
            "listing_id": booking.listing_id,
            "quantity_available": booking.listing.quantity_available,
            "listing_status": booking.listing.status,
            "new_status": booking.status,
        })

        # 3. Restaurant owner payload (NO pickup_code, NO email)
        restaurant_booking = BookingSerializer(booking, context={'role': 'restaurant'}).data
        restaurant_booking.pop('pickup_code', None)
        restaurant_booking.pop('customer_email', None)
        restaurant_booking.pop('customer_phone', None)
        _push(f"restaurant_{booking.restaurant_id}", event_type, {
            "booking": restaurant_booking,
            "listing_id": booking.listing_id,
            "quantity_available": booking.listing.quantity_available,
            "listing_status": booking.listing.status,
            "restaurant_id": booking.restaurant_id,
            "new_status": booking.status,
        })

        # 4. Public stock-only update (zero PII, zero pickup code)
        if extra_stock_only:
            _push("tftw_listings", "stock_updated", {
                "listing_id": booking.listing_id,
                "quantity_available": booking.listing.quantity_available,
                "listing_status": booking.listing.status,
            })
    except Exception as exc:
        logger.warning(f"Failed to send scoped booking event '{event_type}': {exc}")
