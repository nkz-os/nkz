"""Realm roles that register sensors and dataloggers."""

INSTALLER_ROLES = frozenset({"PlatformAdmin", "TenantAdmin", "TechnicalConsultant"})


def is_installer(roles) -> bool:
    """True when one of `roles` registers sensors; False for None or an empty list."""
    return bool(INSTALLER_ROLES.intersection(roles or ()))
