"""AuthService (Class Diagram 3) and account management (SRS 4.8).

Keywords and short forms used in this file
------------------------------------------
RBAC                                  : role-based access control - permissions come from the user's
                                        role
lockout                               : temporary account lock after repeated failed sign-ins
                                        (SEC-3)
scrypt                                : memory-hard password hashing algorithm (SEC-2)
audit log                             : append-only record of security and plan events (SEC-6)
SEC-n / PER-n / QUA-n / SAF-n / OTH-n : security, performance, quality, safety and other non-
                                        functional requirements
(Full list: GLOSSARY.md at the repository root.)
"""

from __future__ import annotations

import re
from datetime import timedelta

from sqlalchemy.orm import Session

from route_optimizer.core import audit
from route_optimizer.core.config import Settings
from route_optimizer.core.security import hash_password, verify_password
from route_optimizer.models import Driver, RecordStatus, RoleType, User, utcnow
from route_optimizer.repositories import DriverRepository, UserRepository
from route_optimizer.services.errors import Conflict, Forbidden, NotFound, ServiceError

A, D, OM, DR = RoleType.ADMINISTRATOR, RoleType.DISPATCHER, RoleType.OPERATIONS_MANAGER, RoleType.DRIVER

# Action -> roles allowed (REQ-50 to REQ-54). Enforced on the server for
# every request (SEC-5); hiding a button in the page is not the control.
PERMISSIONS: dict[str, tuple[RoleType, ...]] = {
    "orders.view": (A, D, OM),
    "orders.edit": (A, D),
    "fleet.view": (A, D, OM),
    "fleet.edit": (A,),  # REQ-8: administrators maintain depot and fleet
    "drivers.assign": (A, D),  # REQ-10 assignment happens while planning
    "plan.view": (A, D, OM),
    "plan.edit": (A, D),  # REQ-52: create, optimise, adjust, approve, dispatch, recall
    "reports.view": (A, D, OM),  # REQ-48
    "users.manage": (A,),  # REQ-51
    "audit.view": (A,),
    "stops.execute": (DR, A),  # REQ-53, BR-6 (administrator on a driver's behalf)
    "pod.view": (A, D, OM, DR),
    "pod.delete": (A,),  # REQ-42
}

EMAIL_RE = re.compile(r"^[^@\s]+@[^@\s]+\.[^@\s]+$")


class AuthService:
    def __init__(self, session: Session, settings: Settings):
        """Bind repositories to the session."""
        self.s = session
        self.settings = settings
        self.users = UserRepository(session)
        self.drivers = DriverRepository(session)

    # --- Class Diagram 3 operations --------------------------------------
    def authenticate(self, email: str, password: str) -> User:
        """REQ-49 with lockout after repeated failures (SEC-3)."""
        user = self.users.find_by_email(email or "")
        # One message for every failure, so the page does not reveal which
        # accounts exist, are locked or are deactivated (the audit log does).
        generic = ServiceError(
            f"Email or password is incorrect, or the account is locked. After {self.settings.lockout_attempts} failed "
            f"attempts, wait {self.settings.lockout_minutes} minutes or ask an administrator."
        )
        if user is None:
            verify_password(password or "", "scrypt$16384$8$1$AAAA$AAAA")  # similar timing for unknown emails
            audit.record("sign_in_failed", email, reason="unknown email")
            raise generic
        now = utcnow()
        if user.locked_until is not None and _aware(user.locked_until) > now:
            audit.record("sign_in_failed", user.email, reason="locked")
            raise generic
        if user.status != RecordStatus.ACTIVE:
            audit.record("sign_in_failed", user.email, reason="inactive")
            raise generic
        if not verify_password(password or "", user.password_hash):
            user.failed_logins += 1
            if user.failed_logins >= self.settings.lockout_attempts:
                user.locked_until = now + timedelta(minutes=self.settings.lockout_minutes)
                user.failed_logins = 0
                audit.record("account_locked", user.email, minutes=self.settings.lockout_minutes)
            self.s.commit()
            audit.record("sign_in_failed", user.email, reason="bad password")
            raise generic
        user.failed_logins = 0
        user.locked_until = None
        self.s.commit()
        audit.record("sign_in", user.email, role=user.role.value)
        return user

    @staticmethod
    def authorize(u: User, act: str) -> bool:
        """True when the role grants the action (PERMISSIONS table)."""
        return u.status == RecordStatus.ACTIVE and u.role in PERMISSIONS.get(act, ())

    def require(self, u: User, act: str) -> None:
        """Raise Forbidden (and audit it) when the role lacks the action (REQ-55)."""
        if not self.authorize(u, act):
            audit.record("authorization_rejected", u.email, action=act, role=u.role.value)
            raise Forbidden("Your role does not allow this action.")

    # --- passwords -----------------------------------------------------------
    def check_password_policy(self, password: str) -> None:
        """Enforce the minimum length (SEC-2: 12 characters)."""
        if len(password or "") < self.settings.password_min_length:
            raise ServiceError(f"Password must be at least {self.settings.password_min_length} characters.")

    def change_password(self, user: User, current: str, new: str) -> None:
        """Verify the current password, store the new hash, end other sessions."""
        if not verify_password(current, user.password_hash):
            raise ServiceError("Current password is incorrect.")
        self.check_password_policy(new)
        user.password_hash = hash_password(new)
        user.password_changed_at = utcnow()  # ends other sessions (SEC-4)
        self.s.commit()
        audit.record("password_changed", user.email)

    # --- account administration (REQ-51) -----------------------------------
    def create_user(
        self,
        actor: User,
        email: str,
        full_name: str,
        role: RoleType,
        password: str,
        contact_number: str = "",
        license_no: str = "",
    ) -> User:
        """Create an account; driver accounts also get a Driver record."""
        self.require(actor, "users.manage")
        return self._create(actor.email, email, full_name, role, password, contact_number, license_no)

    def create_admin(self, email: str, password: str, full_name: str = "Administrator") -> User:
        """Create an administrator with no signed-in actor: the CLI path for the first account on a server."""
        return self._create("cli", email, full_name, RoleType.ADMINISTRATOR, password)

    def _create(self, actor_email, email, full_name, role, password, contact_number="", license_no="") -> User:
        """Validate and store a new account, then record it in the audit log."""
        email = (email or "").strip().lower()
        if not EMAIL_RE.match(email):
            raise ServiceError("Enter a valid email address.")
        if not full_name.strip():
            raise ServiceError("Full name is required.")
        if self.users.find_by_email(email):
            raise Conflict(f"An account for {email} already exists.")
        self.check_password_policy(password)
        username = email.split("@")[0]
        base, k = username, 1
        while self.users.find_by_username(username):
            k += 1
            username = f"{base}{k}"
        user = self.users.save(
            User(username=username, email=email, full_name=full_name.strip()[:120], password_hash=hash_password(password), role=role)
        )
        if role == RoleType.DRIVER:
            self.drivers.save(
                Driver(user_id=user.id, name=user.full_name, contact_number=contact_number[:32], license_no=license_no[:32])
            )
        self.s.commit()
        audit.record("account_created", actor_email, account=email, role=role.value)
        return user

    def update_user(self, actor: User, user_id: int, full_name: str, role: RoleType, status: RecordStatus) -> User:
        """Change name/role/status; an admin cannot demote or deactivate themselves."""
        self.require(actor, "users.manage")
        user = self.users.find_by_id(user_id)
        if user is None:
            raise NotFound("Account not found.")
        if user.id == actor.id and (role != user.role or status != RecordStatus.ACTIVE):
            raise ServiceError("You cannot change your own role or deactivate yourself.")
        changes = {}
        if role != user.role:
            if role == RoleType.DRIVER and user.driver is None:
                self.drivers.save(Driver(user_id=user.id, name=user.full_name))
            changes["role"] = f"{user.role.value}->{role.value}"
        if status != user.status:
            changes["status"] = f"{user.status.value}->{status.value}"
        user.full_name, user.role, user.status = full_name.strip()[:120] or user.full_name, role, status
        if user.driver is not None:
            user.driver.name = user.full_name
        self.s.commit()
        audit.record("account_changed", actor.email, account=user.email, **changes)
        return user

    def reset_password(self, actor: User, user_id: int, new_password: str) -> None:
        """Administrator sets a new password (SMTP invitations are out of scope)."""
        self.require(actor, "users.manage")
        user = self.users.find_by_id(user_id)
        if user is None:
            raise NotFound("Account not found.")
        self.check_password_policy(new_password)
        user.password_hash = hash_password(new_password)
        user.password_changed_at = utcnow()
        user.locked_until = None
        user.failed_logins = 0
        self.s.commit()
        audit.record("account_changed", actor.email, account=user.email, change="password reset")


def _aware(dt):
    """Treat a naive datetime from SQLite as UTC."""
    from datetime import timezone

    return dt if dt.tzinfo else dt.replace(tzinfo=timezone.utc)
