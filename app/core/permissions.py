"""Role- and permission-based access control (no tenants, no scopes, no branches).

How a request is evaluated (mirrors HST EvaluateAuthorizationQueryHandler, simplified):
1. valid access token + active session + active user          -> else 401 NOT_AUTHENTICATED  (deps.py)
2. any active, non-expired role of the user grants the key    -> allow
   (deprecated permission keys are never granted)
3. otherwise                                                  -> 403 PERMISSION_DENIED, logged

Planned (columns exist on `identity.permissions`, not enforced yet): `allowed_client_types` and
`is_allowed_for_owner`. See docs/identity.md.
"""

import logging
from collections.abc import Callable

from fastapi import Depends

from app.core.deps import CurrentUser, get_current_user
from app.core.errors import PermissionDenied

log = logging.getLogger("arki.permissions")


def require_permission(key: str) -> Callable:
    """Use on every protected route: `user: CurrentUser = Depends(require_permission("arki.x.y.read"))`."""

    async def checker(user: CurrentUser = Depends(get_current_user)) -> CurrentUser:
        if key not in user.permissions:
            log.warning("permission denied user=%s permission=%s", user.id, key)
            raise PermissionDenied(key)
        return user

    return checker
