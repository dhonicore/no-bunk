"""Tests for the CI RLS policy verifier, including adversarial bypasses."""

import pytest

from scripts.verify_rls_policies import (
    ALL_TABLES,
    DEFAULT_DENY_TABLES,
    REQUIRED_FUNCTIONS,
    REQUIRED_TRIGGERS,
    SHARED_TABLES,
    USER_TABLES,
    fetch_final_state,
    fetch_security_context,
    fetch_state,
    verify_state,
)


def _policy(table, name, cmd, roles=("anon", "authenticated"), qual="false", with_check=None):
    return {
        "tablename": table,
        "policyname": name,
        "cmd": cmd,
        "roles": list(roles),
        "qual": qual,
        "with_check": with_check,
    }


def _clean_state():
    """A policy set equivalent to 005 + 009 + 011 (the intended state)."""
    policies = []
    for table in sorted(SHARED_TABLES):
        policies.append(_policy(table, f"shared_read_{table}", "SELECT"))
    for table, (column, cmds) in sorted(USER_TABLES.items()):
        for cmd in sorted(cmds):
            qual = f"auth.uid() = {column}" if cmd != "INSERT" else None
            with_check = f"auth.uid() = {column}" if cmd in ("INSERT", "UPDATE") else None
            policies.append(
                _policy(table, f"{table}_{cmd.lower()}_own", cmd, qual=qual, with_check=with_check)
            )
    grants = []
    rls = {table: True for table in ALL_TABLES}
    return policies, grants, rls


def test_clean_production_state_passes():
    assert verify_state(*_clean_state()) == []


def test_parenthesised_ownership_expression_passes():
    policies, grants, rls = _clean_state()
    for p in policies:
        if p["tablename"] == "users" and p["cmd"] == "SELECT":
            p["qual"] = "( auth.uid() = id )"
    assert verify_state(policies, grants, rls) == []


def test_dev_all_users_policy_fails():
    policies, grants, rls = _clean_state()
    policies.append(_policy("users", "dev_all_users", "ALL", qual="true"))
    problems = verify_state(policies, grants, rls)
    assert any("dev_all_users" in p for p in problems)


def test_dev_all_baselines_and_records_policies_fail():
    policies, grants, rls = _clean_state()
    for table, name in (("attendance_baselines", "dev_all_baselines"),
                        ("attendance_records", "dev_all_records")):
        policies.append(_policy(table, name, "ALL", qual="true"))
    problems = verify_state(policies, grants, rls)
    assert any("dev_all_baselines" in p for p in problems)
    assert any("dev_all_records" in p for p in problems)


def test_shared_all_policy_fails():
    policies, grants, rls = _clean_state()
    policies.append(_policy("phases", "shared_all_phases", "ALL", qual="true"))
    problems = verify_state(policies, grants, rls)
    assert any("shared_all_phases" in p for p in problems)


def test_shared_table_write_policy_fails():
    policies, grants, rls = _clean_state()
    policies.append(_policy("events", "events_write", "INSERT"))
    problems = verify_state(policies, grants, rls)
    assert any("events_write" in p for p in problems)


def test_service_role_write_policy_on_shared_table_is_allowed():
    """Admin-only write policy must not be mistaken for a public write."""
    policies, grants, rls = _clean_state()
    policies.append(_policy("events", "admin_write", "ALL",
                            roles=("service_role",), qual="true"))
    assert verify_state(policies, grants, rls) == []


def test_shared_table_write_grant_fails_including_uppercase_public():
    policies, grants, rls = _clean_state()
    grants.append({"table_name": "holidays", "grantee": "PUBLIC",
                   "privilege_type": "DELETE"})
    problems = verify_state(policies, grants, rls)
    assert any("holidays" in p and "DELETE" in p for p in problems)


def test_shared_table_without_authenticated_select_fails():
    policies, grants, rls = _clean_state()
    policies = [p for p in policies if not (
        p["tablename"] == "subjects" and p["policyname"] == "shared_read_subjects"
    )]
    problems = verify_state(policies, grants, rls)
    assert any("subjects: no SELECT policy for authenticated role" in p for p in problems)


def test_missing_user_policy_fails():
    policies, grants, rls = _clean_state()
    policies = [p for p in policies if not (
        p["tablename"] == "attendance_records" and p["cmd"] == "DELETE"
    )]
    problems = verify_state(policies, grants, rls)
    assert any("attendance_records: missing DELETE policy" in p for p in problems)


def test_service_role_only_user_policy_fails():
    """The original verifier accepted this; authenticated users had no access."""
    policies, grants, rls = _clean_state()
    policies = [p for p in policies if not (
        p["tablename"] == "users" and p["cmd"] == "SELECT"
    )]
    policies.append(_policy("users", "service_only_select", "SELECT",
                            roles=("service_role",), qual="auth.uid() = id"))
    problems = verify_state(policies, grants, rls)
    assert any("users: missing SELECT policy for authenticated" in p for p in problems)


def test_anon_only_user_policy_fails():
    policies, grants, rls = _clean_state()
    for p in policies:
        if p["tablename"] == "users" and p["cmd"] == "SELECT":
            p["roles"] = ["anon"]
    problems = verify_state(policies, grants, rls)
    assert any("users: missing SELECT policy for authenticated" in p for p in problems)


def test_tautological_ownership_expression_fails():
    """The original verifier accepted `auth.uid() = id OR true`."""
    policies, grants, rls = _clean_state()
    for p in policies:
        if p["tablename"] == "users" and p["cmd"] == "SELECT":
            p["qual"] = "auth.uid() = id OR true"
    problems = verify_state(policies, grants, rls)
    assert any("users" in p and "auth.uid()" in p for p in problems)


def test_true_or_ownership_expression_fails():
    policies, grants, rls = _clean_state()
    for p in policies:
        if p["tablename"] == "attendance_records" and p["cmd"] == "DELETE":
            p["qual"] = "true OR auth.uid() = user_id"
    problems = verify_state(policies, grants, rls)
    assert any("attendance_records" in p and "permissive" in p for p in problems)


def test_missing_with_check_on_update_fails():
    policies, grants, rls = _clean_state()
    for p in policies:
        if p["tablename"] == "users" and p["cmd"] == "UPDATE":
            p["with_check"] = None
    problems = verify_state(policies, grants, rls)
    assert any("users" in p and "WITH CHECK" in p for p in problems)


def test_missing_using_on_select_fails():
    policies, grants, rls = _clean_state()
    for p in policies:
        if p["tablename"] == "attendance_baselines" and p["cmd"] == "SELECT":
            p["qual"] = None
    problems = verify_state(policies, grants, rls)
    assert any("attendance_baselines" in p and "USING" in p for p in problems)


def test_unscoped_user_policy_fails():
    policies, grants, rls = _clean_state()
    for p in policies:
        if p["tablename"] == "users" and p["cmd"] == "UPDATE":
            p["qual"] = "true"
            p["with_check"] = "true"
    problems = verify_state(policies, grants, rls)
    assert any("users" in p and "auth.uid()" in p for p in problems)


def test_permissive_all_policy_on_user_table_fails():
    policies, grants, rls = _clean_state()
    policies.append(_policy("users", "admin_all", "ALL", roles=("service_role",), qual="true"))
    problems = verify_state(policies, grants, rls)
    assert any("admin_all" in p for p in problems)


def test_rls_disabled_fails():
    policies, grants, rls = _clean_state()
    rls["subjects"] = False
    problems = verify_state(policies, grants, rls)
    assert any("subjects: row level security is not enabled" in p for p in problems)


# ── Blind spot 1: allowlist omissions / baseline_as_of_review ──────────


def test_every_expected_table_is_in_the_reviewed_allowlist():
    assert "baseline_as_of_review" in DEFAULT_DENY_TABLES
    assert DEFAULT_DENY_TABLES <= ALL_TABLES


def test_unreviewed_public_table_with_all_policy_is_flagged():
    """A table missing from the allowlist used to pass with zero findings."""
    policies, grants, rls = _clean_state()
    policies.append(_policy("hidden_backdoor", "hidden_all", "ALL",
                            qual="true", with_check="true"))
    rls["hidden_backdoor"] = True
    problems = verify_state(policies, grants, rls)
    assert any("hidden_backdoor" in p and "unreviewed" in p for p in problems)


def test_baseline_as_of_review_default_deny_backdoor_fails():
    """Migration 008's table had no expectations, so FOR ALL true passed."""
    policies, grants, rls = _clean_state()
    policies.append(_policy("baseline_as_of_review", "review_all", "ALL",
                            qual="true", with_check="true"))
    problems = verify_state(policies, grants, rls)
    assert any("baseline_as_of_review" in p and "default-deny" in p
               for p in problems)


def test_baseline_as_of_review_select_policy_for_anon_fails():
    policies, grants, rls = _clean_state()
    policies.append(_policy("baseline_as_of_review", "review_read", "SELECT",
                            roles=("anon",), qual="true"))
    problems = verify_state(policies, grants, rls)
    assert any("baseline_as_of_review" in p and "default-deny" in p
               for p in problems)


def test_baseline_as_of_review_requires_rls():
    policies, grants, rls = _clean_state()
    rls["baseline_as_of_review"] = False
    problems = verify_state(policies, grants, rls)
    assert any("baseline_as_of_review: row level security is not enabled" in p
               for p in problems)


def test_baseline_as_of_review_service_role_policy_is_allowed():
    """Default-deny blocks public roles, not admin/backfill scripts."""
    policies, grants, rls = _clean_state()
    policies.append(_policy("baseline_as_of_review", "admin_only", "ALL",
                            roles=("service_role",), qual="true"))
    assert verify_state(policies, grants, rls) == []


# ── Blind spot 2: SECURITY DEFINER functions ──────────────────────────


def _function(name="admin_helper", *, security_definer=True, proconfig=None,
              execute_grantees=(), schema="public"):
    return {
        "schema": schema,
        "name": name,
        "security_definer": security_definer,
        "proconfig": [] if proconfig is None else proconfig,
        "execute_grantees": list(execute_grantees),
    }


def test_security_definer_without_pinned_search_path_fails():
    policies, grants, rls = _clean_state()
    problems = verify_state(policies, grants, rls, functions=[_function()])
    assert any("admin_helper" in p and "search_path" in p for p in problems)


def test_security_definer_with_wildcard_search_path_fails():
    policies, grants, rls = _clean_state()
    fn = _function(proconfig=["search_path=*"])
    problems = verify_state(policies, grants, rls, functions=[fn])
    assert any("admin_helper" in p and "search_path" in p for p in problems)


@pytest.mark.parametrize("grantee", ["anon", "authenticated", "public"])
def test_security_definer_executable_by_public_role_fails(grantee):
    policies, grants, rls = _clean_state()
    fn = _function(proconfig=["search_path="], execute_grantees=[grantee])
    problems = verify_state(policies, grants, rls, functions=[fn])
    assert any("admin_helper" in p and "EXECUTE" in p and grantee in p
               for p in problems)


def test_pinned_security_definer_with_only_admin_execute_passes():
    policies, grants, rls = _clean_state()
    fn = _function(proconfig=["search_path="], execute_grantees=["service_role"])
    assert verify_state(policies, grants, rls, functions=[fn]) == []


def test_empty_search_path_pin_in_mapping_form_passes():
    """psycopg may return proconfig as a mapping-like object."""
    policies, grants, rls = _clean_state()
    fn = _function(proconfig={"search_path": ""})
    assert verify_state(policies, grants, rls, functions=[fn]) == []


def test_security_invoker_with_public_execute_is_allowed():
    policies, grants, rls = _clean_state()
    fn = _function(security_definer=False, execute_grantees=["anon"])
    assert verify_state(policies, grants, rls, functions=[fn]) == []


def test_security_definer_outside_public_schema_is_ignored():
    policies, grants, rls = _clean_state()
    fn = _function(schema="private", execute_grantees=["anon"])
    assert verify_state(policies, grants, rls, functions=[fn]) == []


# ── Blind spot 3: grants, TRUNCATE, column privileges, FORCE RLS ──────


def test_truncate_grant_on_shared_table_fails():
    policies, grants, rls = _clean_state()
    grants.append({"table_name": "subjects", "grantee": "anon",
                   "privilege_type": "TRUNCATE"})
    problems = verify_state(policies, grants, rls)
    assert any("subjects" in p and "TRUNCATE" in p for p in problems)


def test_truncate_grant_on_user_table_fails():
    policies, grants, rls = _clean_state()
    grants.append({"table_name": "users", "grantee": "authenticated",
                   "privilege_type": "TRUNCATE"})
    problems = verify_state(policies, grants, rls)
    assert any("users" in p and "TRUNCATE" in p for p in problems)


@pytest.mark.parametrize("table", ["subjects", "users", "attendance_records"])
def test_public_truncate_grant_row_is_rejected(table):
    """PUBLIC TRUNCATE bypasses RLS and must fail on every application table."""
    policies, grants, rls = _clean_state()
    grants.append({"table_name": table, "grantee": "PUBLIC",
                   "privilege_type": "TRUNCATE"})
    problems = verify_state(policies, grants, rls)
    assert any(table in p and "TRUNCATE" in p for p in problems)


@pytest.mark.parametrize("table", sorted(USER_TABLES))
@pytest.mark.parametrize("privilege", ["INSERT", "UPDATE", "DELETE"])
def test_public_write_grant_on_user_table_is_rejected(table, privilege):
    """A PUBLIC write grant cannot be scoped by any role-aware RLS policy."""
    policies, grants, rls = _clean_state()
    grants.append({"table_name": table, "grantee": "PUBLIC",
                   "privilege_type": privilege})
    problems = verify_state(policies, grants, rls)
    assert any(table in p and privilege in p for p in problems)


def test_lowercase_public_insert_grant_on_user_table_is_rejected():
    policies, grants, rls = _clean_state()
    grants.append({"table_name": "attendance_baselines", "grantee": "public",
                   "privilege_type": "INSERT"})
    problems = verify_state(policies, grants, rls)
    assert any("attendance_baselines" in p and "INSERT" in p for p in problems)


def test_rls_scoped_insert_grant_on_user_table_is_allowed():
    policies, grants, rls = _clean_state()
    grants.append({"table_name": "attendance_records", "grantee": "authenticated",
                   "privilege_type": "INSERT"})
    assert verify_state(policies, grants, rls) == []


def test_column_level_update_grant_on_user_table_fails():
    policies, grants, rls = _clean_state()
    grants.append({"table_name": "attendance_records", "column_name": "status",
                   "grantee": "anon", "privilege_type": "UPDATE"})
    problems = verify_state(policies, grants, rls)
    assert any("attendance_records.status" in p and "column" in p
               for p in problems)


def test_column_level_update_grant_on_shared_table_fails():
    policies, grants, rls = _clean_state()
    grants.append({"table_name": "events", "column_name": "title",
                   "grantee": "authenticated", "privilege_type": "UPDATE"})
    problems = verify_state(policies, grants, rls)
    assert any("events.title" in p and "column" in p for p in problems)


def test_write_grant_on_default_deny_table_fails():
    policies, grants, rls = _clean_state()
    grants.append({"table_name": "baseline_as_of_review", "grantee": "anon",
                   "privilege_type": "INSERT"})
    problems = verify_state(policies, grants, rls)
    assert any("baseline_as_of_review" in p and "INSERT" in p for p in problems)


def test_missing_force_rls_on_user_table_fails():
    policies, grants, rls = _clean_state()
    force = {table: True for table in ALL_TABLES}
    force["attendance_baselines"] = False
    problems = verify_state(policies, grants, rls, force_rls=force)
    assert any("attendance_baselines" in p and "FORCE ROW LEVEL SECURITY" in p
               for p in problems)


def test_force_rls_present_everywhere_passes():
    policies, grants, rls = _clean_state()
    force = {table: True for table in ALL_TABLES}
    assert verify_state(policies, grants, rls, force_rls=force) == []


# ── Blind spot 4: obfuscated permissive expressions ───────────────────


@pytest.mark.parametrize("expr", [
    "auth.uid() = id OR /* harmless */ true",
    "true OR auth.uid() = id",
    "auth.uid() = id OR 2 > 1",
    "auth.uid() = id OR (1 = 1)",
    "auth.uid() = id OR 'x' = 'x'",
    "auth.uid() = id OR NOT false",
    "auth.uid() IS NOT NULL",
    "EXISTS (SELECT 1)",
])
def test_obfuscated_tautology_on_user_table_fails(expr):
    policies, grants, rls = _clean_state()
    for policy in policies:
        if policy["tablename"] == "users" and policy["cmd"] == "SELECT":
            policy["qual"] = expr
    problems = verify_state(policies, grants, rls)
    assert any("users" in p and "permissive" in p for p in problems), expr


def test_obfuscated_tautology_in_admin_only_policy_is_flagged():
    """Non-public roles are not exact-checked, so this used to pass silently."""
    policies, grants, rls = _clean_state()
    policies.append(_policy(
        "users", "admin_select", "SELECT", roles=("service_role",),
        qual="auth.uid() = id OR /* harmless */ true",
    ))
    problems = verify_state(policies, grants, rls)
    assert any("admin_select" in p and "permissive" in p for p in problems)


def test_false_literal_comparison_is_not_a_tautology():
    """1 = 2 is not permissive; the strict ownership check still rejects it."""
    policies, grants, rls = _clean_state()
    for policy in policies:
        if policy["tablename"] == "users" and policy["cmd"] == "SELECT":
            policy["qual"] = "auth.uid() = id OR 1 = 2"
    problems = verify_state(policies, grants, rls)
    assert any("not exactly" in p for p in problems)


# ── Blind spot 5: PUBLIC grants are invisible to role_table_grants ─────


class _FakeCursor:
    def __init__(self, statements):
        self._statements = statements

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        return False

    def execute(self, statement):
        self._statements.append(statement)

    def fetchall(self):
        return []


class _FakeConnection:
    def __init__(self, statements):
        self._statements = statements

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        return False

    def cursor(self, row_factory=None):
        return _FakeCursor(self._statements)


def test_fetch_state_reads_public_grants_from_table_privileges(monkeypatch):
    """role_table_grants silently omits PUBLIC grants; the query must not use it."""
    import psycopg

    statements = []
    monkeypatch.setattr(
        psycopg, "connect", lambda dsn, **kwargs: _FakeConnection(statements)
    )
    fetch_state("postgresql://unused")

    assert not any("role_table_grants" in sql for sql in statements)
    table_sql = next(sql for sql in statements if "information_schema.table_privileges" in sql)
    # All grantees must be fetched, otherwise inherited custom-role grants
    # would be invisible to the inheritance check.
    assert "UPPER(grantee) IN" not in table_sql
    # Column findings must come from explicit per-column ACLs only. The old
    # information_schema.column_privileges view also reported privileges
    # implied by table-level grants, falsely flagging the RLS-scoped writes
    # the API needs. pg_attribute.attacl is non-null only for explicit grants.
    joined = " ".join(statements)
    assert "information_schema.column_privileges" not in joined
    assert "pg_attribute" in joined and "attacl" in joined
    assert "aclexplode(a.attacl)" in joined


# ── Catalog dimensions beyond the original verifier (H3) ──────────────


def test_inherited_write_role_is_detected():
    policies, grants, rls = _clean_state()
    grants.append({
        "table_name": "subjects", "column_name": None,
        "grantee": "backoffice", "privilege_type": "UPDATE",
    })
    problems = verify_state(
        policies, grants, rls,
        role_members={"anon": {"backoffice"}},
    )
    assert any("inherited by a public role" in p for p in problems)


def test_policy_for_inherited_role_is_detected():
    policies, grants, rls = _clean_state()
    policies.append(
        _policy("users", "backoffice_all", "ALL", roles=("backoffice",), qual="true")
    )
    problems = verify_state(
        policies, grants, rls,
        role_members={"authenticated": {"backoffice"}},
    )
    assert any("inherited by a public role" in p for p in problems)


def test_schema_create_grant_to_public_is_detected():
    policies, grants, rls = _clean_state()
    problems = verify_state(
        policies, grants, rls,
        schema_privileges=[{
            "schema_name": "public", "grantee": "anon", "privilege_type": "CREATE",
        }],
    )
    assert any("schema public: CREATE" in p for p in problems)


def test_sequence_update_grant_to_public_is_detected():
    policies, grants, rls = _clean_state()
    problems = verify_state(
        policies, grants, rls,
        sequence_privileges=[{
            "sequence_name": "users_id_seq", "grantee": "authenticated",
            "privilege_type": "UPDATE",
        }],
    )
    assert any("sequence users_id_seq" in p for p in problems)


def test_references_and_trigger_grants_on_shared_tables_are_detected():
    policies, grants, rls = _clean_state()
    grants.extend([
        {"table_name": "subjects", "column_name": None,
         "grantee": "anon", "privilege_type": "REFERENCES"},
        {"table_name": "subjects", "column_name": None,
         "grantee": "anon", "privilege_type": "TRIGGER"},
    ])
    problems = verify_state(policies, grants, rls)
    assert any("REFERENCES grant" in p for p in problems)
    assert any("TRIGGER grant" in p for p in problems)


def test_function_execute_query_is_keyed_by_function_oid(monkeypatch):
    """Overloaded functions must not inherit each other's EXECUTE grants."""
    statements = []

    class _Cursor:
        def __enter__(self):
            return self

        def __exit__(self, *exc):
            return False

        def execute(self, sql):
            statements.append(sql)

        def fetchall(self):
            return []

    class _Conn:
        def __enter__(self):
            return self

        def __exit__(self, *exc):
            return False

        def cursor(self, row_factory=None):
            return _Cursor()

    import psycopg

    monkeypatch.setattr(psycopg, "connect", lambda dsn, **kwargs: _Conn())
    from scripts.verify_rls_policies import fetch_state

    fetch_state("postgresql://unused")
    # Several queries now use aclexplode (column ACLs, schema/sequence ACLs),
    # so select the function query by its distinctive pg_proc marker.
    function_sql = next(sql for sql in statements if "GROUP BY p.oid" in sql)
    assert "acldefault('f', p.proowner)" in function_sql
    assert "routine_privileges" not in function_sql
    assert "GROUP BY p.oid" in function_sql


def test_sequence_acl_uses_lowercase_s_object_type(monkeypatch):
    statements = []

    class _Cursor:
        def __enter__(self):
            return self

        def __exit__(self, *exc):
            return False

        def execute(self, sql):
            statements.append(sql)

        def fetchall(self):
            return []

    class _Conn:
        def __enter__(self):
            return self

        def __exit__(self, *exc):
            return False

        def cursor(self, row_factory=None):
            return _Cursor()

    import psycopg

    monkeypatch.setattr(psycopg, "connect", lambda dsn, **kwargs: _Conn())
    from scripts.verify_rls_policies import fetch_security_context

    fetch_security_context("postgresql://unused")
    sequence_sql = next(sql for sql in statements if "relkind = 'S'" in sql)
    assert "acldefault('s', c.relowner)" in sequence_sql


def test_inherited_role_execute_and_schema_grants_are_detected():
    policies, grants, rls = _clean_state()
    fn = {
        "schema": "public", "name": "helper", "security_definer": True,
        "proconfig": ["search_path="], "execute_grantees": ["backoffice"],
    }
    problems = verify_state(
        policies, grants, rls, functions=[fn],
        role_members={"anon": {"backoffice"}},
        schema_privileges=[{
            "schema_name": "public", "grantee": "backoffice",
            "privilege_type": "CREATE",
        }],
    )
    assert any("function public.helper" in p for p in problems)
    assert any("schema public: CREATE" in p for p in problems)


# ── Q1/Q10/Q11 + role attributes: 010/012 final state ─────────────────


def _clean_final_dimensions():
    """Catalog state produced by applying 008+009+010+011+012."""
    columns = [
        {
            "table_name": "attendance_records", "column_name": "session_count",
            "data_type": "integer", "is_nullable": "NO", "column_default": "1",
        },
        {
            "table_name": "attendance_records", "column_name": "session_index",
            "data_type": "integer", "is_nullable": "NO", "column_default": "0",
        },
    ]
    constraints = [{
        "table_name": "attendance_records",
        "name": "attendance_records_session_count_bounds",
        "definition": "CHECK (session_count BETWEEN 1 AND 4) NOT VALID",
    }]
    functions = [
        {"schema": "public", "name": name, "security_definer": True,
         "proconfig": ["search_path="], "execute_grantees": []}
        for name in sorted(REQUIRED_FUNCTIONS)
    ]
    triggers = [
        {"table_name": table, "name": name,
         "definition": f"BEFORE {('UPDATE OF semester_id' if name == 'trg_users_semester_immutable' else 'INSERT OR UPDATE OF user_id, subject_id')} "
                       f"ON {table} FOR EACH ROW EXECUTE FUNCTION public.{function}()"}
        for name, (table, function) in sorted(REQUIRED_TRIGGERS.items())
    ]
    role_attributes = {
        "postgres": {"rolname": "postgres", "rolsuper": True, "rolbypassrls": True},
        "service_role": {"rolname": "service_role", "rolsuper": False, "rolbypassrls": True},
    }
    return columns, constraints, functions, triggers, role_attributes


def _clean_with_final_state():
    policies, grants, rls = _clean_state()
    columns, constraints, functions, triggers, roles = _clean_final_dimensions()
    return verify_state(
        policies, grants, rls, functions=functions,
        columns=columns, constraints=constraints,
        triggers=triggers, role_attributes=roles, require_final_state=True,
    )


def test_clean_final_state_passes():
    assert _clean_with_final_state() == []


def test_missing_session_index_warns_without_failing():
    policies, grants, rls = _clean_state()
    columns, constraints, functions, triggers, roles = _clean_final_dimensions()
    columns = [c for c in columns if c["column_name"] != "session_index"]
    problems = verify_state(
        policies, grants, rls, functions=functions, columns=columns,
        constraints=constraints, triggers=triggers, role_attributes=roles, require_final_state=True,
    )
    warnings = [p for p in problems if p.startswith("WARNING:")]
    failures = [p for p in problems if not p.startswith("WARNING:")]
    assert failures == []
    assert any("session_index is missing" in p for p in warnings)


def test_missing_session_count_column_fails():
    policies, grants, rls = _clean_state()
    _, constraints, functions, triggers, roles = _clean_final_dimensions()
    problems = verify_state(
        policies, grants, rls, functions=functions, columns=[],
        constraints=constraints, triggers=triggers, role_attributes=roles, require_final_state=True,
    )
    assert any("session_count: required column is missing" in p for p in problems)


def test_session_count_column_must_be_not_null_integer_with_default():
    policies, grants, rls = _clean_state()
    columns, constraints, functions, triggers, roles = _clean_final_dimensions()
    columns[0].update(data_type="text", is_nullable="YES", column_default=None)
    problems = verify_state(
        policies, grants, rls, functions=functions, columns=columns,
        constraints=constraints, triggers=triggers, role_attributes=roles, require_final_state=True,
    )
    assert any("expected integer" in p for p in problems)
    assert any("must be NOT NULL" in p for p in problems)
    assert any("must have DEFAULT 1" in p for p in problems)


def test_missing_bounds_constraint_fails():
    policies, grants, rls = _clean_state()
    columns, _, functions, triggers, roles = _clean_final_dimensions()
    problems = verify_state(
        policies, grants, rls, functions=functions, columns=columns,
        constraints=[], triggers=triggers, role_attributes=roles, require_final_state=True,
    )
    assert any("attendance_records_session_count_bounds is missing" in p for p in problems)


def test_bounds_constraint_with_wrong_definition_fails():
    policies, grants, rls = _clean_state()
    columns, constraints, functions, triggers, roles = _clean_final_dimensions()
    constraints[0]["definition"] = "CHECK (session_count >= 1)"
    problems = verify_state(
        policies, grants, rls, functions=functions, columns=columns,
        constraints=constraints, triggers=triggers, role_attributes=roles, require_final_state=True,
    )
    assert any("does not enforce session_count between 1 and 4" in p for p in problems)


def test_normalized_bounds_constraint_is_accepted():
    """PostgreSQL renders BETWEEN 1 AND 4 as >= 1 AND <= 4; accept both."""
    policies, grants, rls = _clean_state()
    columns, constraints, functions, triggers, roles = _clean_final_dimensions()
    constraints[0]["definition"] = "CHECK (((session_count >= 1) AND (session_count <= 4))) NOT VALID"
    problems = verify_state(
        policies, grants, rls, functions=functions, columns=columns,
        constraints=constraints, triggers=triggers, role_attributes=roles, require_final_state=True,
    )
    assert problems == []


def test_missing_required_function_fails():
    policies, grants, rls = _clean_state()
    columns, constraints, _, triggers, roles = _clean_final_dimensions()
    problems = verify_state(
        policies, grants, rls, functions=[], columns=columns,
        constraints=constraints, triggers=triggers, role_attributes=roles, require_final_state=True,
    )
    for name in sorted(REQUIRED_FUNCTIONS):
        assert any(f"public.{name}: required 012 guard function is missing" in p
                   for p in problems)


def test_missing_required_trigger_fails():
    policies, grants, rls = _clean_state()
    columns, constraints, functions, _, roles = _clean_final_dimensions()
    problems = verify_state(
        policies, grants, rls, functions=functions, columns=columns,
        constraints=constraints, triggers=[], role_attributes=roles, require_final_state=True,
    )
    for name, (table, _) in sorted(REQUIRED_TRIGGERS.items()):
        assert any(f"{table}: required trigger {name} is missing" in p
                   for p in problems)


def test_trigger_invoking_wrong_function_fails():
    policies, grants, rls = _clean_state()
    columns, constraints, functions, triggers, roles = _clean_final_dimensions()
    triggers[0]["definition"] = "BEFORE INSERT ON t FOR EACH ROW EXECUTE FUNCTION public.evil()"
    problems = verify_state(
        policies, grants, rls, functions=functions, columns=columns,
        constraints=constraints, triggers=triggers, role_attributes=roles, require_final_state=True,
    )
    assert any("does not execute" in p for p in problems)


def test_service_role_without_bypassrls_fails():
    policies, grants, rls = _clean_state()
    columns, constraints, functions, triggers, roles = _clean_final_dimensions()
    roles["service_role"]["rolbypassrls"] = False
    problems = verify_state(
        policies, grants, rls, functions=functions, columns=columns,
        constraints=constraints, triggers=triggers, role_attributes=roles, require_final_state=True,
    )
    assert any("service_role: BYPASSRLS is required" in p for p in problems)


def test_postgres_without_bypassrls_is_warning_only():
    policies, grants, rls = _clean_state()
    columns, constraints, functions, triggers, roles = _clean_final_dimensions()
    roles["postgres"].update(rolbypassrls=False, rolsuper=False)
    problems = verify_state(
        policies, grants, rls, functions=functions, columns=columns,
        constraints=constraints, triggers=triggers, role_attributes=roles, require_final_state=True,
    )
    assert len(problems) == 1
    assert problems[0].startswith("WARNING: role postgres:")
    assert verify_state(
        policies, grants, rls, functions=functions, columns=columns,
        constraints=constraints, triggers=triggers,
    ) == []  # callers that do not supply role attributes stay compatible


def test_missing_optional_review_table_is_accepted():
    policies, grants, rls = _clean_state()
    rls = {k: v for k, v in rls.items() if k != "baseline_as_of_review"}
    policies = [p for p in policies if p["tablename"] != "baseline_as_of_review"]
    assert verify_state(policies, grants, rls) == []


def test_baseline_as_of_review_rls_can_still_be_required_when_present():
    policies, grants, rls = _clean_state()
    rls["baseline_as_of_review"] = False
    problems = verify_state(policies, grants, rls)
    assert any("baseline_as_of_review: row level security is not enabled" in p
               for p in problems)


def test_fetch_final_state_queries_are_select_only(monkeypatch):
    statements = []

    class _Cursor:
        def __enter__(self):
            return self

        def __exit__(self, *exc):
            return False

        def execute(self, sql):
            statements.append(sql)

        def fetchall(self):
            return []

    class _Conn:
        def __enter__(self):
            return self

        def __exit__(self, *exc):
            return False

        def cursor(self, row_factory=None):
            return _Cursor()

    import psycopg

    monkeypatch.setattr(psycopg, "connect", lambda dsn, **kwargs: _Conn())
    result = fetch_final_state("postgresql://unused")
    assert result == ([], [], [], {})
    assert len(statements) == 4
    assert all(sql.lstrip().upper().startswith("SELECT") for sql in statements)
    joined = " ".join(statements)
    assert "information_schema.columns" in joined
    assert "pg_get_constraintdef" in joined
    assert "pg_get_triggerdef" in joined
    assert "rolbypassrls" in joined


def test_catalog_queries_use_supported_acl_grantee_column(monkeypatch):
    statements = []

    class _Cursor:
        def __enter__(self):
            return self

        def __exit__(self, *exc):
            return False

        def execute(self, sql):
            statements.append(sql)

        def fetchall(self):
            return []

    class _Conn:
        def __enter__(self):
            return self

        def __exit__(self, *exc):
            return False

        def cursor(self, row_factory=None):
            return _Cursor()

    import psycopg

    monkeypatch.setattr(psycopg, "connect", lambda dsn, **kwargs: _Conn())
    assert fetch_state("postgresql://unused") == ([], [], {}, {}, [])
    assert fetch_security_context("postgresql://unused") == ({}, [], [])
    assert statements
    assert all(sql.lstrip().upper().startswith("SELECT") for sql in statements)
    joined = " ".join(statements)
    assert "acl.grantee_id" not in joined
    assert "acl.grantee" in joined
