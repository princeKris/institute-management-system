"""Shared role names used to resolve global versus branch-scoped data access."""

SUPER_ADMINISTRATOR_GROUP = "Super Administrator"
BRANCH_RESTRICTED_GROUP = "Branch Restricted"
BUILT_IN_BRANCH_ROLE_GROUPS = frozenset(
    {
        "Branch Administrator",
        "Receptionist",
        "Trainer",
        "Accountant",
    }
)
BRANCH_SCOPED_GROUPS = BUILT_IN_BRANCH_ROLE_GROUPS | {BRANCH_RESTRICTED_GROUP}

