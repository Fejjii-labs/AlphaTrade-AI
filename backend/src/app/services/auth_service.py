"""Authentication and token lifecycle service."""

from __future__ import annotations

import hashlib
import secrets
import uuid
from datetime import UTC, datetime, timedelta

import structlog
from sqlalchemy.orm import Session

from app.core.config import Settings
from app.core.errors import AuthError, ForbiddenError, ValidationAppError
from app.db.models import Membership as MembershipModel
from app.db.models import Organization as OrganizationModel
from app.db.models import RefreshToken as RefreshTokenModel
from app.db.models import User as UserModel
from app.repositories.memberships import MembershipRepository
from app.repositories.organizations import OrganizationRepository
from app.repositories.refresh_tokens import RefreshTokenRepository
from app.repositories.users import UserRepository
from app.schemas.audit import AuditRecordCreate
from app.schemas.auth import AuthResponse, LoginRequest, RegisterRequest, TokenPair
from app.schemas.common import ActorType, AuditEventType, AuditResult, AuditSeverity, MembershipRole
from app.schemas.two_factor import (
    TwoFactorChallengeResponse,
    TwoFactorLoginRequest,
    TwoFactorLoginResponse,
)
from app.security.passwords import hash_password, validate_password, verify_password
from app.security.tenant import TenantContext
from app.security.token_denylist import AccessTokenDenylist, get_access_token_denylist
from app.security.tokens import (
    GUEST_CLAIM,
    create_access_token,
    create_two_factor_pending_token,
    decode_access_token,
    decode_two_factor_pending_token,
)
from app.services.account_service import AccountService
from app.services.audit_service import AuditService
from app.services.two_factor_service import TwoFactorService

logger = structlog.get_logger(__name__)

REGISTRATION_CLOSED_MESSAGE = "Registration is closed."


def _hash_refresh_token(token: str) -> str:
    return hashlib.sha256(token.encode("utf-8")).hexdigest()


class AuthService:
    def __init__(
        self,
        session: Session,
        settings: Settings,
        *,
        audit_service: AuditService | None = None,
        denylist: AccessTokenDenylist | None = None,
    ) -> None:
        self._session = session
        self._settings = settings
        self._users = UserRepository(session)
        self._orgs = OrganizationRepository(session)
        self._memberships = MembershipRepository(session)
        self._refresh_tokens = RefreshTokenRepository(session)
        self._audit = audit_service or AuditService(session)
        self._denylist = denylist if denylist is not None else get_access_token_denylist(settings)

    def register(self, data: RegisterRequest) -> AuthResponse:
        if not self._settings.registration_open:
            raise ForbiddenError(REGISTRATION_CLOSED_MESSAGE, code="registration_closed")
        validate_password(data.password, self._settings)
        if self._users.get_by_email(str(data.email)) is not None:
            raise ValidationAppError("An account with this email already exists.")

        org = OrganizationModel(name=data.organization_name)
        self._orgs.add(org)
        user = UserModel(
            email=str(data.email).lower(),
            hashed_password=hash_password(data.password, self._settings),
        )
        self._users.add(user)
        membership = MembershipModel(
            user_id=user.id,
            organization_id=org.id,
            role=MembershipRole.OWNER,
        )
        self._memberships.add(membership)
        account = AccountService(self._session, self._settings, audit_service=self._audit)
        account.issue_verification_for_user(user)
        if self._settings.email_auto_verify_local and self._settings.environment.value == "local":
            user.email_verified = True
        tokens = self._issue_tokens(user=user, organization_id=org.id)
        logger.info("user_registered", user_id=str(user.id), organization_id=str(org.id))
        return self._build_auth_response(user, org, tokens, MembershipRole.OWNER)

    def login(self, data: LoginRequest) -> AuthResponse | TwoFactorChallengeResponse:
        """Password step. With 2FA on, returns a challenge unless the device is remembered."""
        user = self._users.get_by_email(str(data.email).lower())
        if user is None or not verify_password(data.password, user.hashed_password, self._settings):
            raise AuthError("Invalid email or password.")
        if not user.is_active:
            raise AuthError("Account is inactive.")
        if self._settings.must_verify_email and not user.email_verified:
            raise AuthError("Email address is not verified.")
        membership = self._memberships.get_primary_for_user(user.id)
        if membership is None:
            raise AuthError("No organization membership found for this user.")
        org = self._orgs.get(membership.organization_id)
        if org is None:
            raise AuthError("Organization not found.")
        if org.is_guest_sandbox:
            # Guest sandboxes are entered through "Try the demo" only, never by password.
            raise AuthError("Invalid email or password.")
        two_factor = self._two_factor()
        if two_factor.is_enabled(user.id) and not two_factor.remembered_device_valid(
            user_id=user.id, organization_id=org.id, device_token=data.device_token
        ):
            pending_token, expires_in = create_two_factor_pending_token(
                user_id=user.id, organization_id=org.id, settings=self._settings
            )
            logger.info("user_login_two_factor_required", user_id=str(user.id))
            return TwoFactorChallengeResponse(pending_token=pending_token, expires_in=expires_in)
        tokens = self._issue_tokens(user=user, organization_id=org.id)
        logger.info("user_login", user_id=str(user.id), organization_id=str(org.id))
        return self._build_auth_response(user, org, tokens, membership.role)

    def complete_two_factor_login(self, data: TwoFactorLoginRequest) -> TwoFactorLoginResponse:
        """Second login step: redeem the pending token with a TOTP or recovery code."""
        payload = decode_two_factor_pending_token(data.pending_token, self._settings)
        jti = str(payload["jti"])
        pending_expires_at = datetime.fromtimestamp(int(payload["exp"]), UTC)
        user_id = uuid.UUID(str(payload["sub"]))
        organization_id = uuid.UUID(str(payload["org_id"]))
        user = self._users.get(user_id)
        if user is None or not user.is_active:
            raise AuthError("Account is unavailable.")
        if self._settings.must_verify_email and not user.email_verified:
            raise AuthError("Email address is not verified.")
        membership = self._memberships.get_for_user_and_org(user_id, organization_id)
        org = self._orgs.get(organization_id)
        if membership is None or org is None:
            raise AuthError("Organization membership not valid for this sign-in.")
        two_factor = self._two_factor()
        method = two_factor.verify_login(
            user_id=user_id,
            organization_id=organization_id,
            code=data.code,
            recovery_code=data.recovery_code,
            # Single use, recorded in this transaction (not the optional denylist).
            pending_jti=jti,
            pending_expires_at=pending_expires_at,
        )
        tokens = self._issue_tokens(user=user, organization_id=org.id)
        device_token, device_expires_at = (
            two_factor.remember_device(user_id=user_id) if data.remember_device else (None, None)
        )
        logger.info("user_login", user_id=str(user.id), organization_id=str(org.id), mfa=method)
        base = self._build_auth_response(user, org, tokens, membership.role)
        return TwoFactorLoginResponse(
            **base.model_dump(),
            device_token=device_token,
            device_token_expires_at=device_expires_at,
        )

    def refresh(self, refresh_token: str) -> TokenPair:
        token_hash = _hash_refresh_token(refresh_token)
        row = self._refresh_tokens.get_by_hash(token_hash)
        if row is None:
            self._record_auth_event(
                AuditEventType.AUTH_INVALID_TOKEN,
                metadata={"reason": "refresh_not_found"},
            )
            raise AuthError("Invalid refresh token.")
        if row.revoked_at is not None:
            if row.replaced_by_id is not None:
                membership = self._memberships.get_primary_for_user(row.user_id)
                revoked_count = self._refresh_tokens.revoke_all_active_for_user(row.user_id)
                # Persist revokes before raise; audit is durable-isolated.
                self._session.commit()
                self._record_auth_event(
                    AuditEventType.AUTH_REFRESH_REUSE,
                    user_id=row.user_id,
                    organization_id=membership.organization_id if membership else None,
                    metadata={"revoked_sessions": revoked_count},
                    severity=AuditSeverity.HIGH,
                )
                logger.warning(
                    "refresh_token_reuse_detected",
                    user_id=str(row.user_id),
                    revoked_sessions=revoked_count,
                )
                raise AuthError("Refresh token reuse detected.")
            self._record_auth_event(
                AuditEventType.AUTH_INVALID_TOKEN,
                user_id=row.user_id,
                metadata={"reason": "refresh_revoked"},
            )
            raise AuthError("Invalid refresh token.")
        expires_at = row.expires_at
        if expires_at.tzinfo is None:
            expires_at = expires_at.replace(tzinfo=UTC)
        if expires_at <= datetime.now(UTC):
            raise AuthError("Refresh token expired.")
        user = self._users.get(row.user_id)
        if user is None or not user.is_active:
            raise AuthError("Account is unavailable.")
        if self._settings.must_verify_email and not user.email_verified:
            # Same gate as login: an unverified account cannot extend a session.
            raise AuthError("Email address is not verified.")
        membership = self._memberships.get_primary_for_user(user.id)
        if membership is None:
            raise AuthError("No organization membership found for this user.")
        new_refresh = secrets.token_urlsafe(48)
        new_row = RefreshTokenModel(
            user_id=user.id,
            token_hash=_hash_refresh_token(new_refresh),
            expires_at=datetime.now(UTC) + timedelta(days=self._settings.refresh_token_expire_days),
        )
        self._refresh_tokens.add(new_row)
        self._refresh_tokens.revoke(row, replaced_by_id=new_row.id)
        refresh_org = self._orgs.get(membership.organization_id)
        if refresh_org is None:
            raise AuthError("Organization not found.")
        self._ensure_guest_sandbox_live(refresh_org)
        access_token, expires_in = create_access_token(
            user_id=user.id,
            organization_id=membership.organization_id,
            email=user.email,
            settings=self._settings,
            actor="user",
            guest_sandbox=refresh_org.is_guest_sandbox,
        )
        return TokenPair(
            access_token=access_token,
            refresh_token=new_refresh,
            expires_in=expires_in,
        )

    def logout(
        self,
        refresh_token: str | None,
        *,
        access_token: str | None = None,
    ) -> None:
        if refresh_token:
            token_hash = _hash_refresh_token(refresh_token)
            row = self._refresh_tokens.get_by_hash(token_hash)
            if row is not None and row.revoked_at is None:
                self._refresh_tokens.revoke(row)
        if access_token:
            self._denylist_access_token(access_token)
        logger.info("user_logout")

    def resolve_tenant(
        self,
        access_token: str,
        *,
        allow_unverified: bool = False,
    ) -> TenantContext:
        """Resolve the request tenant from a JWT, re-checked against the DB.

        The role comes from the membership matching the token's ``org_id``.
        When email verification is required, unverified users are refused
        unless ``allow_unverified`` (only ``/auth/me`` and the verification
        request route, so the verify page can work).
        """
        payload = decode_access_token(access_token, self._settings)
        jti = payload.get("jti")
        if jti and self._denylist.is_denied(str(jti)):
            self._record_auth_event(
                AuditEventType.AUTH_ACCESS_REVOKED,
                user_id=uuid.UUID(str(payload["sub"])) if payload.get("sub") else None,
                metadata={"reason": "access_denylisted"},
            )
            raise AuthError("Access token has been revoked.")
        user_id = uuid.UUID(str(payload["sub"]))
        organization_id = uuid.UUID(str(payload["org_id"]))
        # L-5: a password reset voids every access token issued before it.
        revoked_before = self._denylist.user_tokens_revoked_before(str(user_id))
        if revoked_before is not None and int(payload.get("iat", 0)) < revoked_before:
            self._record_auth_event(
                AuditEventType.AUTH_ACCESS_REVOKED,
                user_id=user_id,
                metadata={"reason": "user_tokens_revoked"},
            )
            raise AuthError("Access token has been revoked.")
        user = self._users.get(user_id)
        if user is None or not user.is_active:
            raise AuthError("Account is unavailable.")
        if not allow_unverified and self._settings.must_verify_email and not user.email_verified:
            raise AuthError("Email address is not verified.")
        membership = self._memberships.get_for_user_and_org(user_id, organization_id)
        if membership is None:
            raise AuthError("Organization membership not valid for this token.")
        org = self._orgs.get(organization_id)
        if org is None:
            raise AuthError("Organization not found.")
        self._ensure_guest_sandbox_live(org)
        if bool(payload.get(GUEST_CLAIM)) != org.is_guest_sandbox:
            # A guest token must carry the marker the global gate reads, and no other token may.
            raise AuthError("Access token does not match this organization.")
        return TenantContext(
            user_id=user.id,
            organization_id=organization_id,
            email=user.email,
            membership_role=membership.role,
            is_guest_sandbox=org.is_guest_sandbox,
        )

    def get_me(self, tenant: TenantContext) -> AuthResponse:
        user = self._users.get(tenant.user_id)
        org = self._orgs.get(tenant.organization_id)
        if user is None or org is None:
            raise AuthError("Account context is invalid.")
        return self._build_auth_response(
            user,
            org,
            TokenPair(access_token="", refresh_token="", expires_in=1),
            tenant.membership_role,
        )

    def sanitize_token_response(self, tokens: TokenPair) -> TokenPair:
        """Omit refresh token from JSON when httpOnly cookie mode is active."""
        cookie_mode = self._settings.auth_refresh_cookie_enabled
        omit_body = self._settings.auth_omit_refresh_from_body
        if cookie_mode and omit_body:
            return TokenPair(
                access_token=tokens.access_token,
                refresh_token="",
                expires_in=tokens.expires_in,
            )
        return tokens

    def issue_session_tokens(self, *, user_id: uuid.UUID, organization_id: uuid.UUID) -> TokenPair:
        """A fresh session for an already-authenticated user (after 2FA is turned on)."""
        user = self._users.get(user_id)
        if user is None or not user.is_active:
            raise AuthError("Account is unavailable.")
        return self._issue_tokens(user=user, organization_id=organization_id)

    def _two_factor(self) -> TwoFactorService:
        return TwoFactorService(self._session, self._settings, audit_service=self._audit)

    def _denylist_access_token(self, access_token: str) -> None:
        if not self._settings.access_token_denylist_enabled:
            return
        try:
            payload = decode_access_token(access_token, self._settings)
        except AuthError:
            return
        jti = payload.get("jti")
        exp = payload.get("exp")
        if not jti or not exp:
            return
        now = datetime.now(UTC).timestamp()
        ttl = max(int(exp - now), 1)
        self._denylist.add(str(jti), ttl_seconds=ttl)

    def _record_auth_event(
        self,
        event_type: AuditEventType,
        *,
        user_id: uuid.UUID | None = None,
        organization_id: uuid.UUID | None = None,
        metadata: dict[str, object] | None = None,
        severity: AuditSeverity = AuditSeverity.MEDIUM,
    ) -> None:
        self._audit.record_durable_isolated(
            AuditRecordCreate(
                request_id="auth",
                trace_id="auth",
                event_type=event_type,
                resource_type="auth",
                actor_type=ActorType.SYSTEM,
                user_id=user_id,
                organization_id=organization_id,
                result=AuditResult.BLOCKED,
                severity=severity,
                metadata=metadata or {},
            )
        )

    @staticmethod
    def _ensure_guest_sandbox_live(org: OrganizationModel) -> None:
        """An expired guest sandbox signs nobody in, even before the cleanup job removes it."""
        if not org.is_guest_sandbox:
            return
        expires_at = org.guest_expires_at
        if expires_at is not None and expires_at.tzinfo is None:
            expires_at = expires_at.replace(tzinfo=UTC)
        if expires_at is None or expires_at <= datetime.now(UTC):
            raise AuthError("This demo sandbox has expired. Start a new demo.")

    def issue_guest_tokens(self, *, user: UserModel, organization_id: uuid.UUID) -> TokenPair:
        """Tokens for a freshly created guest sandbox user (marked with the guest claim)."""
        return self._issue_tokens(user=user, organization_id=organization_id, guest_sandbox=True)

    def _issue_tokens(
        self, *, user: UserModel, organization_id: uuid.UUID, guest_sandbox: bool = False
    ) -> TokenPair:
        access_token, expires_in = create_access_token(
            user_id=user.id,
            organization_id=organization_id,
            email=user.email,
            settings=self._settings,
            actor="user",
            guest_sandbox=guest_sandbox,
        )
        refresh_token = secrets.token_urlsafe(48)
        self._refresh_tokens.add(
            RefreshTokenModel(
                user_id=user.id,
                token_hash=_hash_refresh_token(refresh_token),
                expires_at=datetime.now(UTC)
                + timedelta(days=self._settings.refresh_token_expire_days),
            )
        )
        return TokenPair(
            access_token=access_token,
            refresh_token=refresh_token,
            expires_in=expires_in,
        )

    @staticmethod
    def _build_auth_response(
        user: UserModel,
        org: OrganizationModel,
        tokens: TokenPair,
        membership_role: MembershipRole | None = None,
    ) -> AuthResponse:
        from app.schemas.auth import Organization, User

        return AuthResponse(
            membership_role=membership_role,
            user=User(
                id=user.id,
                email=user.email,
                role=user.role,
                risk_profile=user.risk_profile,
                timezone=user.timezone,
                is_active=user.is_active,
                email_verified=user.email_verified,
                created_at=user.created_at,
            ),
            organization=Organization(
                id=org.id,
                name=org.name,
                created_at=org.created_at,
                is_guest_sandbox=org.is_guest_sandbox,
                guest_expires_at=org.guest_expires_at,
            ),
            tokens=tokens,
        )
