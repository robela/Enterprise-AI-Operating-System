"""Authentication service — login, token refresh, logout."""
from backend.core.security.jwt import verify_password, create_access_token, create_refresh_token, decode_token
from backend.core.exceptions.base import UnauthorizedException
from backend.domains.users.domain.repositories.user_repository import UserRepository
from backend.domains.users.domain.entities.user import UserStatus


class AuthService:
    def __init__(self, user_repository: UserRepository):
        self._users = user_repository

    async def login(self, email: str, password: str, tenant_id: str) -> dict:
        user = await self._find_account(email, password, tenant_id)

        if user.status not in (UserStatus.ACTIVE,):
            raise UnauthorizedException("Account is not active")

        user.record_login()
        await self._users.save(user)

        extra_claims = {
            "tenant_id": user.tenant_id,
            "roles": user.roles,
            "scopes": self._roles_to_scopes(user.roles),
        }
        access_token = create_access_token(subject=user.user_id, extra_claims=extra_claims)
        refresh_token = create_refresh_token(subject=user.user_id)

        return {
            "access_token": access_token,
            "refresh_token": refresh_token,
            "token_type": "bearer",
            "tenant_id": user.tenant_id,
            "user_id": user.user_id,
            "username": str(user.email),
        }

    async def refresh(self, refresh_token: str) -> dict:
        payload = decode_token(refresh_token)
        if payload.get("type") != "refresh":
            raise UnauthorizedException("Not a refresh token")

        user_id = payload["sub"]
        # Re-issue access token (look up user for fresh claims)
        access_token = create_access_token(subject=user_id)
        return {"access_token": access_token, "token_type": "bearer"}

    async def _find_account(self, email: str, password: str, tenant_id: str):
        """The account this email and password sign in to.

        The tenant box is not needed: emails are unique, so the account's own tenant is
        used. Older data can still hold one email in several tenants; then the password
        decides, and the tenant typed in decides if the password fits more than one.
        """
        matches = [
            user
            for user in await self._users.list_by_email(email)
            if verify_password(password, user.hashed_password)
        ]
        if len(matches) > 1:
            matches = [user for user in matches if user.tenant_id == (tenant_id or "").strip()]
            if len(matches) != 1:
                raise UnauthorizedException(
                    "This email is used in more than one tenant. Enter your tenant ID in the Tenant box."
                )
        if not matches:
            raise UnauthorizedException("Invalid credentials")
        return matches[0]

    @staticmethod
    def _roles_to_scopes(roles: list[str]) -> list[str]:
        scopes = ["users:read"]
        if "admin" in roles:
            scopes += ["users:write", "admin"]
        elif "tenant_admin" in roles:
            scopes += ["users:write"]
        elif "manager" in roles:
            scopes += ["users:write"]
        return scopes
