"""
JWT authentication middleware for Django Channels WebSockets.

Reads a SimpleJWT access token from:
  1. Query string: ws://host/ws/marketplace/?token=<access_token>
  2. Authorization header: Authorization: Bearer <access_token>

Unauthenticated or invalid connections get AnonymousUser and are closed by the consumer.
"""

from urllib.parse import parse_qs

from channels.db import database_sync_to_async
from channels.middleware import BaseMiddleware
from django.contrib.auth import get_user_model
from django.contrib.auth.models import AnonymousUser
from rest_framework_simplejwt.exceptions import InvalidToken, TokenError
from rest_framework_simplejwt.tokens import AccessToken

User = get_user_model()


@database_sync_to_async
def _get_user_from_token(token_str: str):
    """Validate a JWT access token and return the matching active User or AnonymousUser."""
    if not token_str:
        return AnonymousUser()
    try:
        token = AccessToken(token_str)
        user_id = token.get('user_id')
        if not user_id:
            return AnonymousUser()
        user = User.objects.filter(pk=user_id, is_active=True).first()
        return user if user is not None else AnonymousUser()
    except (InvalidToken, TokenError, Exception):
        return AnonymousUser()


def _extract_token(scope) -> str:
    """Pull JWT token from query string or Authorization header."""
    query_string = scope.get('query_string', b'').decode('utf-8', errors='ignore')
    if query_string:
        params = parse_qs(query_string)
        token_list = params.get('token')
        if token_list and token_list[0].strip():
            return token_list[0].strip()

    for header_name, header_value in scope.get('headers', []):
        if header_name.lower() == b'authorization':
            value = header_value.decode('utf-8', errors='ignore').strip()
            if value.lower().startswith('bearer '):
                return value[7:].strip()

    return ''


class JWTAuthMiddleware(BaseMiddleware):
    """Attach the authenticated JWT user to scope['user'] for WebSocket connections."""

    async def __call__(self, scope, receive, send):
        token_str = _extract_token(scope)
        scope['user'] = await _get_user_from_token(token_str)
        return await super().__call__(scope, receive, send)
