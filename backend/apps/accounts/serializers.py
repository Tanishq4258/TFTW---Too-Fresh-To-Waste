"""
Serializers for user authentication and profile data.
"""

from django.contrib.auth import get_user_model
from django.contrib.auth.password_validation import validate_password
from rest_framework import serializers
from rest_framework_simplejwt.serializers import TokenObtainPairSerializer

User = get_user_model()


# ─── Registration ──────────────────────────────────────────────────────────────

class RegisterSerializer(serializers.ModelSerializer):
    """
    Maps to the signup form fields:
      first_name, last_name, email, password, confirm_password, account_type, phone

    NOTE: 'admin' is NOT an allowed choice here — admins are created via management command.
    """
    password = serializers.CharField(write_only=True, min_length=8)
    confirm_password = serializers.CharField(write_only=True)
    phone = serializers.CharField(required=False, allow_blank=True, default='')
    fssai_number = serializers.CharField(required=False, allow_blank=True, default='')
    business_name = serializers.CharField(required=False, allow_blank=True, default='')
    address = serializers.CharField(required=False, allow_blank=True, default='')
    city = serializers.CharField(required=False, allow_blank=True, default='')
    whatsapp_opt_in = serializers.BooleanField(required=False, default=False)
    account_type = serializers.ChoiceField(
        choices=['customer', 'business', 'restaurant'],  # admin NOT allowed via signup
        default='customer',
    )

    class Meta:
        model = User
        fields = (
            'first_name', 'last_name', 'email', 'password', 'confirm_password',
            'account_type', 'phone', 'fssai_number', 'business_name', 'address', 'city',
            'whatsapp_opt_in',
        )

    def validate_email(self, value):
        email = value.lower().strip()
        if User.objects.filter(email=email).exists():
            raise serializers.ValidationError(
                'An account with this email already exists.'
            )
        return email

    def validate_password(self, value):
        validate_password(value)
        return value

    def validate(self, attrs):
        if attrs['password'] != attrs['confirm_password']:
            raise serializers.ValidationError({'confirm_password': 'Passwords do not match.'})

        # Business/restaurant partners must submit a valid 14-digit FSSAI number
        account_type = attrs.get('account_type', 'customer')
        fssai = (attrs.get('fssai_number') or '').strip()
        if account_type in ('business', 'restaurant'):
            if not (fssai.isdigit() and len(fssai) == 14):
                raise serializers.ValidationError({
                    'fssai_number': 'A valid 14-digit FSSAI license number is required for food partners.'
                })
        elif fssai and not (fssai.isdigit() and len(fssai) == 14):
            raise serializers.ValidationError({
                'fssai_number': 'FSSAI number must be exactly 14 digits.'
            })
        attrs['fssai_number'] = fssai
        return attrs

    def create(self, validated_data):
        validated_data.pop('confirm_password')
        fssai_number = validated_data.pop('fssai_number', '').strip()
        business_name = validated_data.pop('business_name', '').strip()
        address = validated_data.pop('address', '').strip()
        city = validated_data.pop('city', '').strip()
        whatsapp_opt_in = bool(validated_data.pop('whatsapp_opt_in', False))
        account_type = validated_data.get('account_type', 'customer')
        # Normalize 'business' to 'restaurant'
        if account_type == 'business':
            account_type = 'restaurant'

        user = User.objects.create_user(
            email=validated_data['email'],
            password=validated_data['password'],
            first_name=validated_data['first_name'],
            last_name=validated_data['last_name'],
            phone=validated_data.get('phone', ''),
            whatsapp_opt_in=whatsapp_opt_in,
            whatsapp_phone=validated_data.get('phone', '') if whatsapp_opt_in else '',
            account_type=account_type,
            email_verified=False,  # Must verify via email
        )

        # If restaurant, auto-create their initial Restaurant profile as 'pending'
        if account_type == 'restaurant':
            from apps.marketplace.models import Restaurant
            Restaurant.objects.get_or_create(
                owner=user,
                defaults={
                    'business_name': business_name or f"{user.first_name}'s Food Partner",
                    'description': 'Local food partner fighting food waste.',
                    'category': 'Bakery & Cafe',
                    'address': address or 'Pending address',
                    'city': city or 'Chandigarh',
                    'phone': user.phone or '',
                    'banner_image': 'assets/images/hero_food.jpg',
                    'fssai_number': fssai_number,
                    'fssai_verified': False,
                    'status': 'pending',
                }
            )

        return user


# ─── JWT customisation ────────────────────────────────────────────────────────

class CustomTokenObtainPairSerializer(TokenObtainPairSerializer):
    """Adds user info to the token response payload."""

    @classmethod
    def get_token(cls, user):
        token = super().get_token(user)
        # Extra claims embedded in the JWT
        token['first_name'] = user.first_name
        token['last_name'] = user.last_name
        token['email'] = user.email
        token['account_type'] = user.account_type
        token['is_staff'] = user.is_staff
        token['is_superuser'] = user.is_superuser
        token['email_verified'] = user.email_verified
        return token

    def validate(self, attrs):
        data = super().validate(attrs)
        # Add user profile data alongside tokens
        data['user'] = UserSerializer(self.user).data
        return data


# ─── User profile ─────────────────────────────────────────────────────────────

class UserSerializer(serializers.ModelSerializer):
    """Safe, read-only representation of the logged-in user."""

    full_name = serializers.SerializerMethodField()
    restaurant_id = serializers.SerializerMethodField()

    class Meta:
        model = User
        fields = (
            'id',
            'email',
            'first_name',
            'last_name',
            'full_name',
            'phone',
            'account_type',
            'is_staff',
            'is_superuser',
            'email_verified',
            'whatsapp_opt_in',
            'whatsapp_phone',
            'restaurant_id',
            'date_joined',
            'last_login',
        )
        read_only_fields = fields

    def get_full_name(self, obj):
        return obj.get_full_name()

    def get_restaurant_id(self, obj):
        if hasattr(obj, 'restaurant_profile'):
            return obj.restaurant_profile.id
        return None


# ─── Password Reset ────────────────────────────────────────────────────────────

class ForgotPasswordSerializer(serializers.Serializer):
    email = serializers.EmailField()


class ResetPasswordSerializer(serializers.Serializer):
    token = serializers.CharField()
    password = serializers.CharField(min_length=8, write_only=True)
    confirm_password = serializers.CharField(write_only=True)

    def validate(self, attrs):
        if attrs['password'] != attrs['confirm_password']:
            raise serializers.ValidationError({'confirm_password': 'Passwords do not match.'})
        validate_password(attrs['password'])
        return attrs


# ─── Email Verification ────────────────────────────────────────────────────────

class VerifyEmailSerializer(serializers.Serializer):
    token = serializers.CharField()


class ResendVerificationSerializer(serializers.Serializer):
    email = serializers.EmailField()
