"""
WebSocket consumers for real-time event distribution.

Security rules:
  - Requires valid JWT authentication (closes unauthenticated sockets with 4401).
  - Subscribes each user ONLY to the channel groups they are allowed to receive:
      * tftw_listings       -> Public listing & stock-count updates only (no PII)
      * user_<id>           -> User's own booking updates
      * restaurant_<id>     -> Restaurant owner's own orders (no pickup codes)
      * tftw_admins         -> Admin-only platform events
"""

from channels.db import database_sync_to_async
from channels.generic.websocket import AsyncJsonWebsocketConsumer


def _is_admin(user) -> bool:
    return bool(
        getattr(user, 'account_type', '') == 'admin'
        or getattr(user, 'is_staff', False)
        or getattr(user, 'is_superuser', False)
    )


@database_sync_to_async
def _get_restaurant_id(user):
    profile = getattr(user, 'restaurant_profile', None)
    if profile is not None:
        return profile.id
    # Query safely in case relation isn't cached
    from apps.marketplace.models import Restaurant
    return Restaurant.objects.filter(owner=user).values_list('id', flat=True).first()


class MarketplaceConsumer(AsyncJsonWebsocketConsumer):
    """JWT-authenticated, role-scoped WebSocket consumer."""

    async def connect(self):
        user = self.scope.get("user")
        if not user or not user.is_authenticated:
            await self.close(code=4401)
            return

        self.groups_joined = []

        # 1. Public listing & stock-only feed (never contains PII or pickup codes)
        await self._join_group("tftw_listings")

        # 2. Personal user group (for their own bookings & notifications)
        await self._join_group(f"user_{user.id}")

        # 3. Restaurant owner group (only for their own restaurant)
        restaurant_id = await _get_restaurant_id(user)
        if restaurant_id:
            await self._join_group(f"restaurant_{restaurant_id}")

        # 4. Admin operations group
        if _is_admin(user):
            await self._join_group("tftw_admins")

        await self.accept()

        await self.send_json({
            "type": "connection_established",
            "message": "Connected to TFTW Real-Time Marketplace",
        })

    async def _join_group(self, group_name: str):
        await self.channel_layer.group_add(group_name, self.channel_name)
        self.groups_joined.append(group_name)

    async def disconnect(self, close_code):
        for group_name in getattr(self, 'groups_joined', []):
            await self.channel_layer.group_discard(group_name, self.channel_name)

    async def receive_json(self, content):
        """Handle ping / heartbeat messages from clients."""
        msg_type = content.get("type", "")
        if msg_type == "ping":
            await self.send_json({"type": "pong"})

    async def marketplace_broadcast(self, event):
        """Send a scoped event payload down to this authorized WebSocket client."""
        await self.send_json(event["payload"])
