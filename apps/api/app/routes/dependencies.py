from fastapi import Depends, Query

from app.rbac import (
    Role,
    require_account_context,
    require_account_role,
)

ACCOUNT_READ_DEPENDENCIES = [Depends(require_account_context)]
ACCOUNT_ADMIN_DEPENDENCIES = [Depends(require_account_role(Role.ADMIN))]
ACCOUNT_OPERATOR_DEPENDENCIES = [Depends(require_account_role(Role.OPERATOR))]
ACCOUNT_REVIEWER_DEPENDENCIES = [Depends(require_account_role(Role.REVIEWER))]
ACCOUNT_STRATEGY_AUTHOR_DEPENDENCIES = [
    Depends(require_account_role(Role.STRATEGY_AUTHOR))
]
ACCOUNT_TRADER_APPROVER_DEPENDENCIES = [
    Depends(require_account_role(Role.TRADER_APPROVER))
]
ACCOUNT_AUDITOR_DEPENDENCIES = [Depends(require_account_role(Role.AUDITOR))]

PREDICTION_MARKET_REAL_ORDER_STATUS_QUERY = Query(default=None, alias="status")
PREDICTION_MARKET_POSITION_STATUS_QUERY = Query(default=None, alias="status")
