from fastapi import Depends, Query

from app.rbac import (
    Role,
    require_account_context,
    require_account_role,
    require_principal,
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

NOTIFICATION_SEND_DEPENDENCIES = [
    Depends(
        require_principal(
            roles=(Role.ADMIN,),
            scopes=frozenset({"notifications:send", "notifications:broadcast"}),
        )
    )
]
NOTIFICATION_PREVIEW_DEPENDENCIES = [
    Depends(
        require_principal(
            roles=(Role.ADMIN,), scopes=frozenset({"notifications:preview"})
        )
    )
]
NOTIFICATION_READ_DEPENDENCIES = [
    Depends(require_principal(scopes=frozenset({"notifications:read"})))
]
NOTIFICATION_CANCEL_DEPENDENCIES = [
    Depends(
        require_principal(
            roles=(Role.ADMIN,), scopes=frozenset({"notifications:cancel"})
        )
    )
]

LIST_READ_DEPENDENCIES = [
    Depends(require_principal(roles=(Role.ADMIN,), scopes=frozenset({"lists:read"})))
]
LIST_WRITE_DEPENDENCIES = [
    Depends(require_principal(roles=(Role.ADMIN,), scopes=frozenset({"lists:write"})))
]
LIST_IMPORT_DEPENDENCIES = [
    Depends(require_principal(roles=(Role.ADMIN,), scopes=frozenset({"lists:import"})))
]
CONTACT_READ_DEPENDENCIES = [
    Depends(
        require_principal(roles=(Role.ADMIN,), scopes=frozenset({"contacts:read"}))
    )
]

PREDICTION_MARKET_REAL_ORDER_STATUS_QUERY = Query(default=None, alias="status")
PREDICTION_MARKET_POSITION_STATUS_QUERY = Query(default=None, alias="status")
