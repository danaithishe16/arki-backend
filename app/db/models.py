"""Import every module's models so Alembic autogenerate and the test database see them."""

from app.core import models as core_models  # noqa: F401
from app.modules.ai import models as ai_models  # noqa: F401
from app.modules.cms import models as cms_models  # noqa: F401
from app.modules.customers import models as customers_models  # noqa: F401
from app.modules.finance import models as finance_models  # noqa: F401
from app.modules.identity import models as identity_models  # noqa: F401
from app.modules.lab import models as lab_models  # noqa: F401
from app.modules.notifications import models as notifications_models  # noqa: F401
from app.modules.reports import models as reports_models  # noqa: F401
from app.modules.requests import models as requests_models  # noqa: F401
from app.modules.services import models as services_models  # noqa: F401
