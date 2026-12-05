#!/usr/bin/env python3
"""Verify the deployed Supabase RLS policy state (CI/security check).

Reads ``pg_policies``, grants, ``pg_class`` (including FORCE RLS) and
``pg_proc``/``routine_privileges`` from Postgres using ``SUPABASE_DB_URL``
and FAILS if any of these hold:

  * a ``dev_all_*`` or ``shared_all_*`` policy still exists;
  * an unreviewed public table exists, or ``baseline_as_of_review`` (the
    default-deny review queue) has a policy for anon/authenticated/public;
   * a shared config table allows anon/authenticated/PUBLIC writes (policy,
     table grant, TRUNCATE or column-level grant), or has no SELECT policy;
   * any application table grants a write/TRUNCATE/ALL privilege to PUBLIC,
     which role_table_grants cannot report and is read from table_privileges;
     explicit column grants are read from pg_attribute.attacl so privileges
     merely implied by a legitimate table-level grant are not misreported;

  * a user-owned table lacks an ownership-scoped policy, or any applicable
    policy is permissive / uses a tautology;
  * a policy expression is anything other than the exact ownership check
    ``auth.uid() = <owner column>`` (this rejects ``OR true``, ``IS NOT NULL``,
    ``true``, and other tautologies that a substring check would accept);
   * a custom role with write/TRIGGER privileges is inherited by anon or
     authenticated (``pg_auth_members``), or a policy applies to such a role;
   * anon/authenticated/PUBLIC has CREATE on the public schema, or UPDATE/ALL
     on a sequence (neither is protected by RLS);
   * a public SECURITY DEFINER function lacks a pinned ``search_path`` or is
     executable by anon/authenticated/public; FUNCTION EXECUTE grants are
     read per function oid via ``aclexplode`` so overloads cannot be conflated;
   * a user-owned table lacks FORCE ROW LEVEL SECURITY;
   * RLS is disabled on any application table (008's review queue is optional:
     the API never reads it, so its absence is accepted; if present it must be
     RLS-enabled and default-deny);
   * 010/012 final-state objects are missing: attendance_records.session_count
     (INTEGER NOT NULL DEFAULT 1), attendance_records_session_count_bounds
     CHECK (session_count BETWEEN 1 AND 4), both 012 SECURITY DEFINER trigger
     functions, and all three 012 guard triggers;
   * service_role lacks BYPASSRLS (FAIL) or postgres is neither superuser nor
     BYPASSRLS (WARNING).


The table set is discovered from ``pg_class`` (``relkind IN ('r', 'p')``,
schema public) rather than hardcoded: every discovered table must be in the
reviewed allowlist. The DSN and query results are never printed. Run anywhere:

    SUPABASE_DB_URL='postgresql://...' python backend/scripts/verify_rls_policies.py

``verify_state()`` stays pure and backwards compatible: its three original
positional arguments behave exactly as before. Function and FORCE-RLS
findings are supplied through optional trailing arguments.
"""

from __future__ import annotations

import argparse
import os
import re
import sys
from collections import defaultdict

SHARED_TABLES = {
    "semester_config", "subjects", "phases", "timetable_entries",
    "timetable_overrides", "events", "holidays", "schema_capabilities",
}
USER_TABLES = {
    "users": ("id", {"SELECT", "INSERT", "UPDATE"}),
    "attendance_records": ("user_id", {"SELECT", "INSERT", "UPDATE", "DELETE"}),
    "attendance_baselines": ("user_id", {"SELECT", "INSERT", "UPDATE"}),
}
# Migration 008 created this table with RLS enabled and deliberately no
# policies: it is admin/backfill-script only (default deny for public roles).
DEFAULT_DENY_TABLES = {"baseline_as_of_review"}
ALL_TABLES = SHARED_TABLES | set(USER_TABLES) | DEFAULT_DENY_TABLES
PUBLIC_ROLES = {"anon", "authenticated", "public"}
WRITE_CMDS = {"INSERT", "UPDATE", "DELETE", "ALL"}
WRITE_PRIVS = {"INSERT", "UPDATE", "DELETE", "TRUNCATE", "ALL"}
BYPASS_PRIVS = {"TRUNCATE", "ALL", "TRIGGER"}
COLUMN_WRITE_PRIVS = {"INSERT", "UPDATE", "ALL"}
INHERITABLE_WRITE_PRIVS = WRITE_PRIVS | {"REFERENCES", "TRIGGER"}
SCHEMA_DANGEROUS_PRIVS = {"CREATE", "ALL"}
# 010 adds this column; 012 replaces 010's lower-bound constraint with the
# stricter named constraint below. Only the 012 end state is required here.
REQUIRED_COLUMN = {
    "table": "attendance_records",
    "column": "session_count",
    "data_type": "integer",
}
REQUIRED_CONSTRAINT = {
    "table": "attendance_records",
    "name": "attendance_records_session_count_bounds",
    "expected": ("session_count", "between 1 and 4"),
    # pg_get_constraintdef() normalizes BETWEEN 1 AND 4 into >= 1 AND <= 4,
    # so a correctly applied constraint must also be accepted in that form.
    "normalized_expected": ("session_count", ">= 1", "<= 4"),
}
REQUIRED_FUNCTIONS = {
    "assert_subject_matches_user_semester",
    "prevent_client_semester_change",
}
# trigger name -> (table, function that the trigger must execute)
REQUIRED_TRIGGERS = {
    "trg_baselines_subject_semester": (
        "attendance_baselines", "assert_subject_matches_user_semester"),
    "trg_records_subject_semester": (
        "attendance_records", "assert_subject_matches_user_semester"),
    "trg_users_semester_immutable": (
        "users", "prevent_client_semester_change"),
}
# 014 database-boundary rules. Optional for rolling compatibility: a
# pre-014 database still serves the API (application validation remains),
# but direct PostgREST writes are not fully constrained. CI's full-migration
# job passes --require-014.
REQUIRED_BOUNDARY_FUNCTIONS = {
    "nobunk_session_count",
    "nobunk_scheduled_count_through",
    "validate_attendance_record",
    "validate_attendance_baseline",
    "validate_user_profile",
}
REQUIRED_BOUNDARY_TRIGGERS = {
    "trg_records_validate",
    "trg_baselines_validate",
    "trg_users_validate_profile",
}
REQUIRED_BOUNDARY_CONSTRAINTS = {
    "users_attendance_target_allowed",
    "attendance_records_status_not_cancelled",
}
# 008's review queue is a one-off backfill output; the API never reads it.
# Absence is accepted; presence must still be RLS-enabled and default-deny.
# schema_capabilities is created by 014; absence is the pre-014 state.
OPTIONAL_TABLES = {"baseline_as_of_review", "schema_capabilities"}
# USAGE/SELECT on sequences is commonly granted by Supabase defaults; UPDATE
# and ALL let a public caller change sequence state (setval) and are never safe.
SEQUENCE_DANGEROUS_PRIVS = {"UPDATE", "ALL"}
AUTH_ROLES = {"authenticated", "public"}
ANON_ROLES = {"anon", "public"}


def _roles(row: dict) -> set[str]:
    return {str(r).strip().lower() for r in (row.get("roles") or [])}


def _covers(row: dict, roles: set[str]) -> bool:
    return bool(_roles(row) & roles)


def _is_public_grantee(grantee: object) -> bool:
    return str(grantee).strip().lower() in PUBLIC_ROLES


def _strip_comments(expr: str) -> str:
    return re.sub(r"/\*.*?\*/|--[^\n]*", " ", expr, flags=re.DOTALL)


def _normalize(expr: str | None) -> str:
    value = re.sub(r"\s+", " ", _strip_comments((expr or "").strip()).strip()).lower()
    # Strip redundant outer parentheses so "(auth.uid() = id)" is accepted.
    while value.startswith("(") and value.endswith(")"):
        value = value[1:-1].strip()
    return value


def _is_exact_ownership(expr: str | None, column: str) -> bool:
    """Strict: only 'auth.uid() = <column>' may guard a user-owned row."""
    return _normalize(expr) == f"auth.uid() = {column}"


_LITERAL = r"(?:-?\d+(?:\.\d+)?|'(?:[^']|'')*')"
_COMPARE_RE = re.compile(
    rf"(?<![\w'\"`])(?P<left>{_LITERAL})\s*"
    r"(?P<op>=|==|<>|!=|>|<|>=|<=)\s*"
    rf"(?P<right>{_LITERAL})(?![\w'\"`])"
)
_TRUE_PATTERNS = (
    re.compile(r"\btrue\b"),
    re.compile(r"\bnot\s+(?:\(\s*)?false\b"),
    re.compile(r"\b(?:auth\.uid\(\)|current_user|session_user|user)\s+is\s+not\s+null\b"),
    re.compile(r"\bexists\s*\(\s*select\b"),
)


def _literal_value(token: str) -> object:
    token = token.strip()
    if token.startswith("'"):
        return token[1:-1].replace("''", "'")
    try:
        return float(token) if "." in token else int(token)
    except ValueError:
        return token


def _comparison_is_true(match: re.Match) -> bool:
    left = _literal_value(match.group("left"))
    right = _literal_value(match.group("right"))
    op = match.group("op")
    try:
        if op in {"=", "=="}:
            return left == right
        if op in {"<>", "!="}:
            return left != right
        if op == ">":
            return left > right
        if op == "<":
            return left < right
        if op == ">=":
            return left >= right
        if op == "<=":
            return left <= right
    except TypeError:
        return False
    return False


def _is_tautology(value: str) -> bool:
    """True for expressions that are unconditionally true."""
    if not value:
        return True
    for pattern in _TRUE_PATTERNS:
        if pattern.search(value):
            return True
    return any(_comparison_is_true(m) for m in _COMPARE_RE.finditer(value))


def _has_permissive_expression(expr: str | None) -> bool:
    """Catch tautologies even if the expression is reused somewhere else.

    Comments are stripped and operands around AND/OR are inspected, so
    ``... OR /* harmless */ true`` and ``... OR 2 > 1`` can no longer hide a
    bypass. Exact ownership checks are still enforced separately (and
    strictly) by ``_is_exact_ownership``.
    """
    value = _normalize(expr)
    if not value or _is_tautology(value):
        return True
    for match in re.finditer(r"\b(?:or|and)\b", value):
        for part in (value[:match.start()], value[match.end():]):
            part = part.strip()
            clause = part
            while clause.startswith("(") and clause.endswith(")"):
                clause = clause[1:-1].strip()
            if _is_tautology(clause):
                return True
            inner = part.rsplit("(", 1)[-1].split(")", 1)[0].strip()
            if inner != part and _is_tautology(inner):
                return True
    return False


def _function_has_pinned_search_path(proconfig: object) -> bool:
    """A pinned search_path is an explicit proconfig entry ('' is the best pin)."""
    if isinstance(proconfig, dict):
        items = [f"{key}={value}" for key, value in proconfig.items()]
    elif isinstance(proconfig, str):
        text = proconfig.strip()
        if text.startswith("{") and text.endswith("}"):
            text = text[1:-1]
        items = [item.strip() for item in text.split(",")] if text else []
    else:
        items = [str(item) for item in (proconfig or [])]
    for item in items:
        name, sep, value = item.partition("=")
        if not sep or name.strip().lower() != "search_path":
            continue
        if value.strip() == "*":
            continue
        return True
    return False


def _public_effective_roles(role_members: dict[str, set[str]]) -> set[str]:
    """Roles that anon/authenticated/PUBLIC can exercise via inheritance."""
    effective: set[str] = set()
    frontier = ["anon", "authenticated", "public"]
    while frontier:
        role = frontier.pop()
        if role in effective:
            continue
        effective.add(role)
        frontier.extend(sorted(role_members.get(role, ())))
    return effective


def verify_state(
    policies: list[dict],
    grants: list[dict],
    rls_enabled: dict[str, bool],
    functions: list[dict] | None = None,
    force_rls: dict[str, bool] | None = None,
    *,
    role_members: dict[str, set[str]] | None = None,
    schema_privileges: list[dict] | None = None,
    sequence_privileges: list[dict] | None = None,
    columns: list[dict] | None = None,
    constraints: list[dict] | None = None,
    triggers: list[dict] | None = None,
    role_attributes: dict[str, dict] | None = None,
    require_final_state: bool = False,
    require_boundary_rules: bool = False,
) -> list[str]:
    """Return human-readable policy violations (empty = state is secure).

    The first three positional arguments are unchanged from the original
    implementation. ``grants`` may contain rows from ``column_privileges``
    with an extra ``column_name`` key; ``functions`` and ``force_rls`` are
    optional so older callers keep their previous behaviour. The keyword-only
    catalog dimensions (role inheritance, schema/sequence privileges, columns,
    constraints, triggers and role attributes) are likewise optional so
    existing tests and callers remain compatible. Findings prefixed with
    ``WARNING:`` are advisory; all other findings are failures.
    """
    problems: list[str] = []
    # Roles that anon/authenticated can exercise through pg_auth_members.
    # Grants/policies naming these roles are not covered by the literal-role
    # checks and must be inspected explicitly below.
    effective_roles = _public_effective_roles(role_members or {})
    indirect_roles = effective_roles - {"anon", "authenticated", "public"}
    by_table: dict[str, list[dict]] = defaultdict(list)
    for row in policies:
        by_table[row["tablename"]].append(row)

    discovered_tables = (
        set(rls_enabled)
        | {row["tablename"] for row in policies}
        | {grant["table_name"] for grant in grants}
    )

    # 1. Forbidden legacy policies, anywhere.
    for row in policies:
        name = row["policyname"]
        if name.startswith("dev_all_") or name.startswith("shared_all_"):
            problems.append(f"{row['tablename']}: dangerous legacy policy '{name}' still exists")

    # 2. Every public table must be reviewed. An allowlist omission is itself
    #    a finding: a hidden table with FOR ALL USING(true) used to pass.
    for table in sorted(discovered_tables - ALL_TABLES):
        problems.append(f"{table}: unreviewed public table (not in the reviewed allowlist)")

    # 3. Default-deny tables (baseline_as_of_review) must have zero policies
    #    for public roles, and RLS enabled (checked in step 8).
    for table in sorted(DEFAULT_DENY_TABLES):
        for row in by_table.get(table, []):
            if _covers(row, PUBLIC_ROLES):
                problems.append(
                    f"{table}: default-deny table must have no policies for "
                    f"anon/authenticated/public (found '{row['policyname']}')"
                )

    # 4. Shared tables: SELECT-only for anon/authenticated, no write grants.
    for table in sorted(SHARED_TABLES):
        if table in OPTIONAL_TABLES and table not in rls_enabled:
            continue  # 014 not applied
        for row in by_table.get(table, []):
            if row["cmd"] in WRITE_CMDS and _covers(row, PUBLIC_ROLES):
                problems.append(
                    f"{table}: policy '{row['policyname']}' permits {row['cmd']} for public roles"
                )
        # Both public roles must actually be able to read shared config.
        select_rows = [r for r in by_table.get(table, []) if r["cmd"] == "SELECT"]
        if not any(_covers(r, ANON_ROLES) for r in select_rows):
            problems.append(f"{table}: no SELECT policy for anon/public role")
        if not any(_covers(r, AUTH_ROLES) for r in select_rows):
            problems.append(f"{table}: no SELECT policy for authenticated role")

    # 5. Table-level grants. Shared tables may only be read; user-owned tables
    #    keep their RLS-scoped INSERT/UPDATE grants but must never grant
    #    TRUNCATE (which bypasses RLS entirely) or any write privilege to
    #    PUBLIC (which no role-aware policy can scope); default-deny get none.
    for table in sorted(ALL_TABLES):
        for grant in grants:
            if grant["table_name"] != table or grant.get("column_name"):
                continue
            grantee = grant["grantee"]
            if not _is_public_grantee(grantee):
                continue
            privilege = str(grant["privilege_type"]).upper()
            if table in SHARED_TABLES or table in DEFAULT_DENY_TABLES:
                if privilege in INHERITABLE_WRITE_PRIVS:
                    problems.append(
                        f"{table}: {privilege} grant to {grantee} must be revoked"
                    )
            elif privilege in BYPASS_PRIVS:
                problems.append(
                    f"{table}: {privilege} grant to {grantee} bypasses RLS and must be revoked"
                )
            elif (str(grantee).strip().lower() == "public"
                  and privilege in INHERITABLE_WRITE_PRIVS):
                problems.append(
                    f"{table}: {privilege} grant to {grantee} must be revoked "
                    f"(PUBLIC grants are never RLS-scoped)"
                )

    # 6. Column-level grants: explicit column INSERT/UPDATE/ALL to a public
    #    role is a write path that must be asserted in the allowlist review.
    for grant in grants:
        column = grant.get("column_name")
        if not column or grant["table_name"] not in ALL_TABLES:
            continue
        grantee = grant["grantee"]
        if not _is_public_grantee(grantee):
            continue
        privilege = str(grant["privilege_type"]).upper()
        if privilege in COLUMN_WRITE_PRIVS:
            problems.append(
                f"{grant['table_name']}.{column}: column {privilege} grant to "
                f"{grantee} must be revoked"
            )

    # 7. User-owned tables: exact, role-aware ownership checks.
    for table, (column, required_cmds) in sorted(USER_TABLES.items()):
        rows = by_table.get(table, [])
        for cmd in sorted(required_cmds):
            applicable = [r for r in rows if r["cmd"] == cmd and _covers(r, AUTH_ROLES)]
            if not applicable:
                problems.append(
                    f"{table}: missing {cmd} policy for authenticated/public role"
                )
                continue
            for row in applicable:
                required_exprs = []
                if cmd in {"SELECT", "DELETE", "UPDATE"}:
                    required_exprs.append(("USING", row.get("qual")))
                if cmd in {"INSERT", "UPDATE"}:
                    required_exprs.append(("WITH CHECK", row.get("with_check")))
                for label, expr in required_exprs:
                    if not _is_exact_ownership(expr, column):
                        problems.append(
                            f"{table}: policy '{row['policyname']}' ({cmd}) {label} "
                            f"is not exactly 'auth.uid() = {column}'"
                        )

        # Every other applicable policy must also be strictly scoped; a
        # permissive duplicate would override the protections above.
        for row in rows:
            if row["cmd"] == "ALL" and _covers(row, PUBLIC_ROLES):
                problems.append(
                    f"{table}: permissive ALL policy '{row['policyname']}' must be removed"
                )
            for expr in (row.get("qual"), row.get("with_check")):
                if expr and (_has_permissive_expression(expr)
                             or (_covers(row, PUBLIC_ROLES)
                                 and not _is_exact_ownership(expr, column))):
                    problems.append(
                        f"{table}: policy '{row['policyname']}' contains a permissive "
                        f"or non-ownership expression"
                    )
                    break

    # 8. RLS must actually be enabled, and user-owned tables must FORCE it
    #    (otherwise the table owner can read every user's rows).
    for table in sorted(ALL_TABLES):
        enabled = rls_enabled.get(table)
        if enabled is None and table in OPTIONAL_TABLES:
            continue  # 008 not applied: review queue absent is acceptable
        if not enabled:
            problems.append(f"{table}: row level security is not enabled")
    if force_rls is not None:
        for table in sorted(USER_TABLES):
            if not force_rls.get(table, False):
                problems.append(
                    f"{table}: FORCE ROW LEVEL SECURITY is required on user-owned tables"
                )

    # 9. SECURITY DEFINER functions in public must pin search_path and must
    #    never be executable by public roles.
    for func in functions or []:
        if str(func.get("schema", "public")).strip().lower() != "public":
            continue
        if not (func.get("security_definer") or func.get("prosecdef")):
            continue
        name = func.get("name") or func.get("proname") or "<unknown>"
        if not _function_has_pinned_search_path(func.get("proconfig")):
            problems.append(
                f"function public.{name}: SECURITY DEFINER requires a pinned search_path"
            )
        for grantee in func.get("execute_grantees") or []:
            grantee_lc = str(grantee).strip().lower()
            if _is_public_grantee(grantee) or grantee_lc in indirect_roles:
                problems.append(
                    f"function public.{name}: EXECUTE granted to {grantee} must be revoked "
                    f"from public roles (or from an inherited role)"
                )

    # 10. Role inheritance: pg_auth_members can give anon/authenticated the
    # privileges of a custom role without any literal grant to a public role.
    # Such grants/policies are invisible to the checks above, so inspect the
    # effective role set explicitly.
    if role_members:
        effective = effective_roles
        indirect = indirect_roles
        for grant in grants:
            grantee = str(grant["grantee"]).strip().lower()
            privilege = str(grant["privilege_type"]).upper()
            if (grantee in indirect and grantee in effective
                    and privilege in INHERITABLE_WRITE_PRIVS):
                problems.append(
                    f"{grant['table_name']}: {privilege} granted to role '{grantee}' "
                    f"inherited by a public role must be revoked"
                )
        for row in policies:
            row_roles = _roles(row)
            inherited_here = (row_roles & indirect)
            if inherited_here and row["cmd"] in WRITE_CMDS:
                problems.append(
                    f"{row['tablename']}: policy '{row['policyname']}' applies to "
                    f"role(s) {sorted(inherited_here)} inherited by a public role"
                )

    # 11. Schema privileges: CREATE on public lets a public role create objects
    # (including SECURITY DEFINER functions) that bypass table-level controls.
    for row in schema_privileges or []:
        grantee_lc = str(row["grantee"]).strip().lower()
        if str(row["privilege_type"]).upper() in SCHEMA_DANGEROUS_PRIVS:
            if _is_public_grantee(row["grantee"]) or grantee_lc in indirect_roles:
                problems.append(
                    f"schema public: {row['privilege_type']} granted to "
                    f"{row['grantee']} must be revoked"
                )

    # 12. Sequences are not covered by RLS; privileges on them must not be
    # granted to public roles.
    for row in sequence_privileges or []:
        grantee_lc = str(row["grantee"]).strip().lower()
        if str(row["privilege_type"]).upper() in SEQUENCE_DANGEROUS_PRIVS:
            if _is_public_grantee(row["grantee"]) or grantee_lc in indirect_roles:
                problems.append(
                    f"sequence {row['sequence_name']}: {row['privilege_type']} "
                    f"granted to {row['grantee']} must be revoked"
                )

    # 13. 010/012 schema objects: session_count column (INTEGER NOT NULL)
    # and the final 012 bounds constraint. 010's intermediate
    # attendance_records_session_count_positive is deliberately replaced by
    # 012 and is therefore NOT required here.
    if columns is not None:
        wanted = (REQUIRED_COLUMN["table"], REQUIRED_COLUMN["column"])
        column = next(
            (c for c in columns
             if c.get("table_name") == wanted[0] and c.get("column_name") == wanted[1]),
            None,
        )
        if column is None:
            problems.append(
                f"{wanted[0]}.{wanted[1]}: required column is missing (010 not applied)"
            )
        else:
            data_type = str(column.get("data_type", "")).strip().lower()
            if data_type not in {"integer", "int4"}:
                problems.append(
                    f"{wanted[0]}.{wanted[1]}: expected integer, "
                    f"found {data_type or '<none>'}"
                )
            if str(column.get("is_nullable", "")).strip().upper() == "YES":
                problems.append(f"{wanted[0]}.{wanted[1]}: column must be NOT NULL")
            if not str(column.get("column_default") or "").strip():
                problems.append(f"{wanted[0]}.{wanted[1]}: column must have DEFAULT 1")

    # 13b. Migration 013 slot column. Aggregate attendance remains
    # compatible without it (the API falls back to the legacy key), but
    # per-slot records are disabled. Surface the drift as a warning so a
    # green CI run cannot imply 013 is applied.
    if columns is not None:
        slot_column = next(
            (c for c in columns
             if c.get("table_name") == "attendance_records"
             and c.get("column_name") == "session_index"),
            None,
        )
        if slot_column is None:
            problems.append(
                "WARNING: attendance_records.session_index is missing "
                "(013 not applied); per-slot attendance is disabled while "
                "aggregate attendance remains compatible"
            )

    if constraints is not None:
        wanted = REQUIRED_CONSTRAINT
        constraint = next(
            (c for c in constraints
             if c.get("table_name") == wanted["table"] and c.get("name") == wanted["name"]),
            None,
        )
        if constraint is None:
            problems.append(
                f"{wanted['table']}: required constraint {wanted['name']} is missing"
            )
        else:
            definition = str(constraint.get("definition") or "").lower()
            # Accept PostgreSQL's normalized >= / <= rendering as equivalent
            # to BETWEEN 1 AND 4; both enforce the same inclusive bounds.
            tokensets = (wanted["expected"], wanted["normalized_expected"])
            if not any(
                all(token in definition for token in tokenset)
                for tokenset in tokensets
            ):
                problems.append(
                    f"{wanted['table']}: constraint {wanted['name']} "
                    f"does not enforce session_count between 1 and 4"
                )

    # 14. 012 SECURITY DEFINER functions must exist; hardening of those that
    # do exist is enforced by step 9 above. Gated on require_final_state so
    # callers that pass a single test function keep their previous behaviour.
    if require_final_state and functions is not None:
        present = {
            f["name"] for f in functions
            if str(f.get("schema", "public")).strip().lower() == "public"
        }
        for name in sorted(REQUIRED_FUNCTIONS - present):
            problems.append(
                f"function public.{name}: required 012 guard function is missing"
            )

    # 15. 012 guard triggers must be attached to the right tables and invoke
    # the right function. Formatting from pg_get_triggerdef() varies, so the
    # checks look for required tokens rather than exact text.
    if triggers is not None:
        for name, (table, function) in sorted(REQUIRED_TRIGGERS.items()):
            trigger = next(
                (t for t in triggers
                 if t.get("name") == name and t.get("table_name") == table),
                None,
            )
            if trigger is None:
                problems.append(f"{table}: required trigger {name} is missing")
                continue
            definition = str(trigger.get("definition") or "").lower()
            if function not in definition:
                problems.append(f"{table}: trigger {name} does not execute {function}")
            if name == "trg_users_semester_immutable" and "semester_id" not in definition:
                problems.append(f"{table}: trigger {name} must be UPDATE OF semester_id")
            if name in {"trg_records_subject_semester", "trg_baselines_subject_semester"}:
                if "insert" not in definition or "user_id" not in definition:
                    problems.append(
                        f"{table}: trigger {name} must check INSERT and user_id"
                    )

    # 15b. 014 database-boundary rules. Optional by default so a pre-014
    # database can still deploy; the full-migration CI job requires them.
    boundary_present = {
        f["name"] for f in (functions or [])
        if str(f.get("schema", "public")).strip().lower() == "public"
    }
    boundary_triggers = {t.get("name") for t in (triggers or [])}
    boundary_constraints = {c.get("name") for c in (constraints or [])}
    missing_boundary = []
    missing_boundary.extend(
        f"function public.{name}" for name in sorted(
            REQUIRED_BOUNDARY_FUNCTIONS - boundary_present)
    )
    missing_boundary.extend(
        f"trigger {name}" for name in sorted(
            REQUIRED_BOUNDARY_TRIGGERS - boundary_triggers)
    )
    missing_boundary.extend(
        f"constraint {name}" for name in sorted(
            REQUIRED_BOUNDARY_CONSTRAINTS - boundary_constraints)
    )
    if missing_boundary:
        if require_boundary_rules:
            problems.extend(
                f"014 database-boundary rule missing: {item}"
                for item in missing_boundary
            )
        elif (
            boundary_present & REQUIRED_BOUNDARY_FUNCTIONS
            or boundary_triggers & REQUIRED_BOUNDARY_TRIGGERS
            or boundary_constraints & REQUIRED_BOUNDARY_CONSTRAINTS
        ):
            # Only warn on a PARTIAL 014 application. A completely pre-014
            # database is a supported rolling-deploy state; the full-migration
            # CI job and check_schema_readiness.py report it explicitly.
            problems.append(
                "WARNING: 014 database-boundary rules are partially applied: "
                + ", ".join(missing_boundary)
            )

    # 16. Privileged role attributes. service_role BYPASSRLS is a documented
    # Supabase invariant that backfill scripts depend on. postgres is advisory:
    # app requests are scoped by RLS policies either way, but SQL-editor
    # visibility and service-side maintenance depend on it.
    if role_attributes:
        service = role_attributes.get("service_role")
        if not service or not (
            service.get("rolbypassrls") or service.get("rolsuper")
        ):
            problems.append(
                "role service_role: BYPASSRLS is required "
                "(BYPASSRLS/superuser attribute missing)"
            )
        postgres = role_attributes.get("postgres")
        if not postgres or not (
            postgres.get("rolbypassrls") or postgres.get("rolsuper")
        ):
            problems.append(
                "WARNING: role postgres: neither BYPASSRLS nor superuser; "
                "SQL-editor reads of user tables and service-side maintenance "
                "may be RLS-filtered after FORCE"
            )

    return problems



def fetch_state(dsn: str) -> tuple[list[dict], list[dict], dict[str, bool],
                                 dict[str, bool], list[dict]]:
    """Fetch policy/grant/table/function state from Postgres. Never logs the DSN."""
    import psycopg  # imported lazily so pure checks need no DB driver

    with psycopg.connect(dsn, connect_timeout=10) as conn:
        with conn.cursor(row_factory=psycopg.rows.dict_row) as cur:
            cur.execute(
                """
                SELECT tablename, policyname, cmd, roles::text[] AS roles,
                       qual, with_check, permissive
                FROM pg_policies WHERE schemaname = 'public'
                ORDER BY tablename, policyname
                """
            )
            policies = [dict(r) for r in cur.fetchall()]
            cur.execute(
                """
                SELECT DISTINCT table_name, NULL::text AS column_name, grantee, privilege_type
                FROM information_schema.table_privileges
                WHERE table_schema = 'public'
                  -- All grantees are fetched: a custom role inherited by anon
                  -- or authenticated is checked separately in step 10.
                  AND privilege_type IN (
                      'INSERT', 'UPDATE', 'DELETE', 'TRUNCATE', 'REFERENCES',
                      'TRIGGER', 'ALL'
                  )
                UNION ALL
                -- Explicit column grants only. The information_schema view of
                -- column privileges also reports privileges IMPLIED by a
                -- table-level grant, which would flag the RLS-scoped
                -- INSERT/UPDATE that the API requires. pg_attribute.attacl is
                -- non-null only when a column ACL was granted directly;
                -- aclexplode(NULL) yields no rows.
                SELECT c.relname AS table_name, a.attname AS column_name,
                       CASE WHEN acl.grantee = 0 THEN 'PUBLIC'
                            ELSE COALESCE(ar.rolname, 'PUBLIC') END AS grantee,
                       acl.privilege_type
                FROM pg_class c
                JOIN pg_namespace n ON n.oid = c.relnamespace
                JOIN pg_attribute a ON a.attrelid = c.oid
                     AND a.attnum > 0 AND NOT a.attisdropped
                LEFT JOIN LATERAL aclexplode(a.attacl) acl ON true
                LEFT JOIN pg_roles ar ON ar.oid = acl.grantee
                WHERE n.nspname = 'public' AND c.relkind IN ('r', 'p')
                  AND acl.privilege_type IN ('INSERT', 'UPDATE', 'ALL')
                ORDER BY table_name, grantee, privilege_type
                """
            )
            grants = [dict(r) for r in cur.fetchall()]
            cur.execute(
                """
                SELECT c.relname AS tablename,
                       c.relrowsecurity AS rls_enabled,
                       c.relforcerowsecurity AS force_rls
                FROM pg_class c
                JOIN pg_namespace n ON n.oid = c.relnamespace
                WHERE n.nspname = 'public' AND c.relkind IN ('r', 'p')
                ORDER BY c.relname
                """
            )
            table_rows = [dict(r) for r in cur.fetchall()]
            rls_enabled = {r["tablename"]: bool(r["rls_enabled"]) for r in table_rows}
            force_rls = {r["tablename"]: bool(r["force_rls"]) for r in table_rows}
            cur.execute(
                """
                SELECT n.nspname AS schema,
                       p.proname AS name,
                       p.prosecdef AS security_definer,
                       p.prokind AS kind,
                       p.proconfig AS proconfig,
                       pg_get_userbyid(p.proowner) AS owner,
                       COALESCE(r.rolbypassrls, false) AS owner_bypassrls,
                       COALESCE(
                           array_agg(DISTINCT CASE
                               WHEN acl.grantee = 0 THEN 'PUBLIC'
                               ELSE COALESCE(ar.rolname, 'PUBLIC') END)
                               FILTER (WHERE acl.privilege_type = 'EXECUTE'),
                           ARRAY[]::text[]
                       ) AS execute_grantees
                FROM pg_proc p
                JOIN pg_namespace n ON n.oid = p.pronamespace
                LEFT JOIN pg_roles r ON r.oid = p.proowner
                -- aclexplode is keyed by function oid, so overloaded functions
                -- no longer share each other's EXECUTE grants.
                LEFT JOIN LATERAL aclexplode(
                    COALESCE(p.proacl, acldefault('f', p.proowner))
                ) acl ON true
                LEFT JOIN pg_roles ar ON ar.oid = acl.grantee
                WHERE n.nspname = 'public'
                GROUP BY p.oid, n.nspname, p.proname, p.prosecdef, p.prokind,
                         p.proconfig, p.proowner, r.rolbypassrls
                ORDER BY p.proname
                """
            )
            functions = [dict(r) for r in cur.fetchall()]
    return policies, grants, rls_enabled, force_rls, functions


def fetch_security_context(dsn: str) -> tuple[dict[str, set[str]], list[dict], list[dict]]:
    """Fetch role inheritance, schema and sequence privileges from pg_catalog."""
    import psycopg  # imported lazily so pure checks need no DB driver

    role_members: dict[str, set[str]] = defaultdict(set)
    with psycopg.connect(dsn, connect_timeout=10) as conn:
        with conn.cursor(row_factory=psycopg.rows.dict_row) as cur:
            cur.execute(
                """
                SELECT m.rolname AS member, r.rolname AS inherited_role
                FROM pg_auth_members am
                JOIN pg_roles m ON m.oid = am.member
                JOIN pg_roles r ON r.oid = am.roleid
                """
            )
            for row in cur.fetchall():
                role_members[str(row["member"]).lower()].add(
                    str(row["inherited_role"]).lower()
                )

            cur.execute(
                """
                SELECT n.nspname AS schema_name,
                       CASE WHEN acl.grantee = 0 THEN 'PUBLIC'
                            ELSE COALESCE(ar.rolname, 'PUBLIC') END AS grantee,
                       acl.privilege_type
                FROM pg_namespace n
                LEFT JOIN LATERAL aclexplode(
                    COALESCE(n.nspacl, acldefault('n', n.nspowner))
                ) acl ON true
                LEFT JOIN pg_roles ar ON ar.oid = acl.grantee
                WHERE n.nspname = 'public'
                """
            )
            schema_privileges = [dict(r) for r in cur.fetchall()]

            cur.execute(
                """
                SELECT c.relname AS sequence_name,
                       CASE WHEN acl.grantee = 0 THEN 'PUBLIC'
                            ELSE COALESCE(ar.rolname, 'PUBLIC') END AS grantee,
                       acl.privilege_type
                FROM pg_class c
                JOIN pg_namespace n ON n.oid = c.relnamespace
                LEFT JOIN LATERAL aclexplode(
                    COALESCE(c.relacl, acldefault('s', c.relowner))
                ) acl ON true
                LEFT JOIN pg_roles ar ON ar.oid = acl.grantee
                WHERE n.nspname = 'public' AND c.relkind = 'S'
                """
            )
            sequence_privileges = [dict(r) for r in cur.fetchall()]
    return dict(role_members), schema_privileges, sequence_privileges


def fetch_final_state(dsn: str) -> tuple[list[dict], list[dict], list[dict], dict[str, dict]]:
    """Read 010/012 schema objects and role attributes. SELECT-only; never logs DSN."""
    import psycopg  # imported lazily so pure checks need no DB driver

    with psycopg.connect(dsn, connect_timeout=10) as conn:
        with conn.cursor(row_factory=psycopg.rows.dict_row) as cur:
            cur.execute(
                """
                SELECT table_name, column_name, data_type, is_nullable, column_default
                FROM information_schema.columns
                WHERE table_schema = 'public' AND table_name = 'attendance_records'
                """
            )
            columns = [dict(r) for r in cur.fetchall()]

            cur.execute(
                """
                SELECT c.relname AS table_name, con.conname AS name,
                       pg_get_constraintdef(con.oid) AS definition
                FROM pg_constraint con
                JOIN pg_class c ON c.oid = con.conrelid
                JOIN pg_namespace n ON n.oid = c.relnamespace
                WHERE n.nspname = 'public'
                """
            )
            constraints = [dict(r) for r in cur.fetchall()]

            cur.execute(
                """
                SELECT c.relname AS table_name, t.tgname AS name,
                       pg_get_triggerdef(t.oid) AS definition
                FROM pg_trigger t
                JOIN pg_class c ON c.oid = t.tgrelid
                JOIN pg_namespace n ON n.oid = c.relnamespace
                WHERE n.nspname = 'public' AND NOT t.tgisinternal
                """
            )
            triggers = [dict(r) for r in cur.fetchall()]

            cur.execute(
                """
                SELECT rolname, rolsuper, rolbypassrls
                FROM pg_roles
                WHERE rolname IN ('postgres','service_role','authenticator',
                                  'anon','authenticated')
                """
            )
            role_attributes = {r["rolname"]: dict(r) for r in cur.fetchall()}
    return columns, constraints, triggers, role_attributes


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument(
        "--require-014",
        action="store_true",
        help="fail when 014 database-boundary rules are not applied",
    )
    args = parser.parse_args()

    # Never fall back to a generic DATABASE_URL: that could silently verify a
    # different database than the Supabase project under audit.
    dsn = os.environ.get("SUPABASE_DB_URL")
    if not dsn:
        print("RLS verification FAILED: SUPABASE_DB_URL is not configured (fail closed).")
        return 1
    try:
        policies, grants, rls_enabled, force_rls, functions = fetch_state(dsn)
        role_members, schema_privileges, sequence_privileges = fetch_security_context(dsn)
        columns, constraints, triggers, role_attributes = fetch_final_state(dsn)
    except Exception as exc:
        print(f"RLS verification FAILED: could not inspect database state ({type(exc).__name__}).")
        return 1
    problems = verify_state(
        policies, grants, rls_enabled,
        force_rls=force_rls, functions=functions,
        role_members=role_members,
        schema_privileges=schema_privileges,
        sequence_privileges=sequence_privileges,
        columns=columns, constraints=constraints, triggers=triggers,
        role_attributes=role_attributes, require_final_state=True,
        require_boundary_rules=args.require_014,
    )
    failures = [p for p in problems if not p.startswith("WARNING:")]
    warnings = [p for p in problems if p.startswith("WARNING:")]
    if failures:
        print("RLS verification FAILED:")
        for problem in failures:
            print(f"  - {problem}")
        for problem in warnings:
            print(f"  - {problem}")
        return 1
    if warnings:
        print("RLS verification PASSED with warnings:")
        for problem in warnings:
            print(f"  - {problem}")
        return 0
    print("RLS verification passed: policies, grants, RLS/FORCE, 010/012 objects, "
          "guard triggers and role attributes all conform.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
