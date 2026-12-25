"""
WhatsApp alert service for Too Fresh To Waste (MOCK MODE ONLY).

Only sends to users who have explicitly opted in (user.whatsapp_opt_in=True).
Does NOT call any paid external WhatsApp API yet — records messages in
WhatsAppMessageLog and logs them so the flow is ready for a real provider later.
"""

import logging
from django.conf import settings
from .models import WhatsAppMessageLog

logger = logging.getLogger(__name__)


def send_whatsapp_alert(user, message: str, event_type: str = 'order_update'):
    """
    Send a mock WhatsApp alert if the user has opted in and has a phone number.
    Returns the WhatsAppMessageLog instance or None if skipped.
    """
    if not user or not getattr(user, 'whatsapp_opt_in', False):
        return None

    phone = (getattr(user, 'whatsapp_phone', '') or getattr(user, 'phone', '') or '').strip()
    if not phone:
        return None

    provider = getattr(settings, 'WHATSAPP_PROVIDER', 'mock') or 'mock'
    status = 'mock_sent' if provider == 'mock' else 'pending_provider'

    log = WhatsAppMessageLog.objects.create(
        user=user,
        phone=phone,
        event_type=event_type,
        message=message,
        provider=provider,
        status=status,
    )
    logger.info(f"[WhatsApp {provider}] queued for {phone} ({event_type})")
    return log
