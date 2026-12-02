"""Role- and permission-based access control.

Evaluation order (mirrors HST EvaluateAuthorizationQueryHandler, without tenants or scopes):
1. valid token + active session        -> else 401
2. permission key exists in catalogue  -> else deny
3. client type allowed                 -> else deny
4. caller owns the resource and the permission allows owners -> allow
5. any active, non-expired role of the user grants the key  -> allow
6. otherwise deny (403) and log it
"""
from collections.abc import Callable

from fastapi import Depends

from app.core.deps import CurrentUser, get_current_user
from app.core.errors import PermissionDenied


def require_permission(key: str) -> Callable:
    """Use on every protected route: `user = Depends(require_permission("arki.customers.customer.read"))`."""

    async def checker(user: CurrentUser = Depends(get_current_user)) -> CurrentUser:
        if key not in user.permissions:
            raise PermissionDenied(key)
        return user

    return checker
