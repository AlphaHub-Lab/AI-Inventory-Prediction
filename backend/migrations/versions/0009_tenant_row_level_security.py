"""enforce tenant boundaries in PostgreSQL with row-level security

Revision ID: 0009_tenant_row_level_security
Revises: 0008_checkout_business_details
"""
from alembic import op

revision = "0009_tenant_row_level_security"
down_revision = "0008_checkout_business_details"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute("""
        DO $$
        DECLARE
            target record;
            tenant_policy text;
        BEGIN
            FOR target IN
                SELECT table_name
                FROM information_schema.columns
                WHERE table_schema = current_schema() AND column_name = 'business_id'
            LOOP
                tenant_policy := format(
                    'business_id::text = NULLIF(current_setting(''app.business_id'', true), '''') '
                    'OR current_setting(''app.super_admin'', true) = ''true'' '
                    'OR (left(current_database(), 7) = ''master_'' AND business_id IS NULL)%s',
                    CASE WHEN target.table_name = 'users'
                        THEN ' OR email = NULLIF(current_setting(''app.auth_email'', true), '''')'
                        ELSE '' END
                );
                EXECUTE format('ALTER TABLE %I ENABLE ROW LEVEL SECURITY', target.table_name);
                EXECUTE format('ALTER TABLE %I FORCE ROW LEVEL SECURITY', target.table_name);
                EXECUTE format('DROP POLICY IF EXISTS tenant_isolation ON %I', target.table_name);
                EXECUTE format(
                    'CREATE POLICY tenant_isolation ON %I USING (%s) WITH CHECK (%s)',
                    target.table_name, tenant_policy, tenant_policy
                );
            END LOOP;

            IF to_regclass(format('%I.%I', current_schema(), 'businesses')) IS NOT NULL THEN
                ALTER TABLE businesses ENABLE ROW LEVEL SECURITY;
                ALTER TABLE businesses FORCE ROW LEVEL SECURITY;
                DROP POLICY IF EXISTS tenant_business_lookup ON businesses;
                CREATE POLICY tenant_business_lookup ON businesses
                    USING (
                        id::text = NULLIF(current_setting('app.business_id', true), '')
                        OR current_setting('app.super_admin', true) = 'true'
                        OR id::text IN (
                            SELECT business_id::text FROM users
                            WHERE email = NULLIF(current_setting('app.auth_email', true), '')
                              AND business_id IS NOT NULL
                        )
                    )
                    WITH CHECK (current_setting('app.super_admin', true) = 'true');
            END IF;
        END $$;
    """)


def downgrade() -> None:
    op.execute("""
        DO $$
        DECLARE target record;
        BEGIN
            FOR target IN
                SELECT table_name
                FROM information_schema.columns
                WHERE table_schema = current_schema() AND column_name = 'business_id'
            LOOP
                EXECUTE format('DROP POLICY IF EXISTS tenant_isolation ON %I', target.table_name);
                EXECUTE format('ALTER TABLE %I NO FORCE ROW LEVEL SECURITY', target.table_name);
                EXECUTE format('ALTER TABLE %I DISABLE ROW LEVEL SECURITY', target.table_name);
            END LOOP;
            IF to_regclass(format('%I.%I', current_schema(), 'businesses')) IS NOT NULL THEN
                DROP POLICY IF EXISTS tenant_business_lookup ON businesses;
                ALTER TABLE businesses NO FORCE ROW LEVEL SECURITY;
                ALTER TABLE businesses DISABLE ROW LEVEL SECURITY;
            END IF;
        END $$;
    """)
