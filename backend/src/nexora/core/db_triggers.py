"""PostgreSQL trigger statements enforcing ledger balance, currency, completeness, and immutability invariants."""

PG_INVARIANT_STATEMENTS: list[str] = [
    """
    CREATE OR REPLACE FUNCTION fn_verify_balanced_ledger_tx()
    RETURNS TRIGGER AS $$
    DECLARE
        v_debits BIGINT;
        v_credits BIGINT;
        v_count INTEGER;
        v_currency_count INTEGER;
        v_acct_currency VARCHAR(3);
        v_tx_currency VARCHAR(3);
    BEGIN
        SELECT currency INTO v_acct_currency FROM ledger_accounts WHERE id = NEW.account_id;
        IF v_acct_currency IS DISTINCT FROM NEW.currency THEN
            RAISE EXCEPTION 'Ledger entry currency (%) does not match account currency (%)', NEW.currency, v_acct_currency;
        END IF;

        SELECT currency INTO v_tx_currency FROM ledger_transactions WHERE id = NEW.transaction_id;
        IF v_tx_currency IS DISTINCT FROM NEW.currency THEN
            RAISE EXCEPTION 'Ledger entry currency (%) does not match transaction currency (%)', NEW.currency, v_tx_currency;
        END IF;

        SELECT
            COALESCE(SUM(CASE WHEN entry_type = 'DEBIT' THEN amount_minor ELSE 0 END), 0),
            COALESCE(SUM(CASE WHEN entry_type = 'CREDIT' THEN amount_minor ELSE 0 END), 0),
            COUNT(*),
            COUNT(DISTINCT currency)
        INTO v_debits, v_credits, v_count, v_currency_count
        FROM ledger_entries
        WHERE transaction_id = NEW.transaction_id;

        IF v_count < 2 THEN
            RAISE EXCEPTION 'Ledger transaction % must have at least 2 entries (found %)', NEW.transaction_id, v_count;
        END IF;
        IF v_currency_count <> 1 THEN
            RAISE EXCEPTION 'Ledger transaction % entries must share one currency', NEW.transaction_id;
        END IF;
        IF v_debits <> v_credits THEN
            RAISE EXCEPTION 'Ledger transaction % is unbalanced: debits=% credits=%', NEW.transaction_id, v_debits, v_credits;
        END IF;
        RETURN NULL;
    END;
    $$ LANGUAGE plpgsql;
    """,
    "DROP TRIGGER IF EXISTS trg_verify_balanced_ledger_tx ON ledger_entries;",
    """
    CREATE CONSTRAINT TRIGGER trg_verify_balanced_ledger_tx
    AFTER INSERT ON ledger_entries
    DEFERRABLE INITIALLY DEFERRED
    FOR EACH ROW
    EXECUTE FUNCTION fn_verify_balanced_ledger_tx();
    """,
    """
    CREATE OR REPLACE FUNCTION fn_verify_posted_tx_has_entries()
    RETURNS TRIGGER AS $$
    DECLARE
        v_count INTEGER;
        v_debits BIGINT;
        v_credits BIGINT;
    BEGIN
        IF NEW.status IN ('SUCCEEDED', 'PARTIALLY_REFUNDED', 'REFUNDED', 'REVERSED') THEN
            SELECT
                COUNT(*),
                COALESCE(SUM(CASE WHEN entry_type = 'DEBIT' THEN amount_minor ELSE 0 END), 0),
                COALESCE(SUM(CASE WHEN entry_type = 'CREDIT' THEN amount_minor ELSE 0 END), 0)
            INTO v_count, v_debits, v_credits
            FROM ledger_entries
            WHERE transaction_id = NEW.id;

            IF v_count < 2 THEN
                RAISE EXCEPTION 'Posted ledger transaction % (status=%) must have >= 2 balanced ledger entries (found %)', NEW.id, NEW.status, v_count;
            END IF;
            IF v_debits <> v_credits THEN
                RAISE EXCEPTION 'Posted ledger transaction % (status=%) is unbalanced: debits=% credits=%', NEW.id, NEW.status, v_debits, v_credits;
            END IF;
        END IF;
        RETURN NULL;
    END;
    $$ LANGUAGE plpgsql;
    """,
    "DROP TRIGGER IF EXISTS trg_verify_posted_tx_has_entries ON ledger_transactions;",
    """
    CREATE CONSTRAINT TRIGGER trg_verify_posted_tx_has_entries
    AFTER INSERT OR UPDATE OF status ON ledger_transactions
    DEFERRABLE INITIALLY DEFERRED
    FOR EACH ROW
    EXECUTE FUNCTION fn_verify_posted_tx_has_entries();
    """,
    """
    CREATE OR REPLACE FUNCTION fn_immutable_ledger_entries()
    RETURNS TRIGGER AS $$
    BEGIN
        RAISE EXCEPTION 'ledger_entries are immutable and cannot be updated or deleted; create a reversal or compensating transaction instead';
    END;
    $$ LANGUAGE plpgsql;
    """,
    "DROP TRIGGER IF EXISTS trg_immutable_ledger_entries ON ledger_entries;",
    """
    CREATE TRIGGER trg_immutable_ledger_entries
    BEFORE UPDATE OR DELETE ON ledger_entries
    FOR EACH ROW
    EXECUTE FUNCTION fn_immutable_ledger_entries();
    """,
    """
    CREATE OR REPLACE FUNCTION fn_immutable_audit_logs()
    RETURNS TRIGGER AS $$
    BEGIN
        RAISE EXCEPTION 'audit_logs are append-only and cannot be updated or deleted';
    END;
    $$ LANGUAGE plpgsql;
    """,
    "DROP TRIGGER IF EXISTS trg_immutable_audit_logs ON audit_logs;",
    """
    CREATE TRIGGER trg_immutable_audit_logs
    BEFORE UPDATE OR DELETE ON audit_logs
    FOR EACH ROW
    EXECUTE FUNCTION fn_immutable_audit_logs();
    """,
    """
    CREATE OR REPLACE FUNCTION fn_forbid_truncate()
    RETURNS TRIGGER AS $$
    BEGIN
        RAISE EXCEPTION 'TRUNCATE is forbidden on immutable financial audit table %', TG_TABLE_NAME;
    END;
    $$ LANGUAGE plpgsql;
    """,
    "DROP TRIGGER IF EXISTS trg_no_truncate_ledger_entries ON ledger_entries;",
    """
    CREATE TRIGGER trg_no_truncate_ledger_entries
    BEFORE TRUNCATE ON ledger_entries
    FOR EACH STATEMENT
    EXECUTE FUNCTION fn_forbid_truncate();
    """,
    "DROP TRIGGER IF EXISTS trg_no_truncate_audit_logs ON audit_logs;",
    """
    CREATE TRIGGER trg_no_truncate_audit_logs
    BEFORE TRUNCATE ON audit_logs
    FOR EACH STATEMENT
    EXECUTE FUNCTION fn_forbid_truncate();
    """,
    "REVOKE UPDATE, DELETE, TRUNCATE ON ledger_entries, audit_logs FROM PUBLIC;",
]

PG_DROP_INVARIANT_STATEMENTS: list[str] = [
    "DROP TRIGGER IF EXISTS trg_no_truncate_audit_logs ON audit_logs;",
    "DROP TRIGGER IF EXISTS trg_no_truncate_ledger_entries ON ledger_entries;",
    "DROP FUNCTION IF EXISTS fn_forbid_truncate();",
    "DROP TRIGGER IF EXISTS trg_immutable_audit_logs ON audit_logs;",
    "DROP FUNCTION IF EXISTS fn_immutable_audit_logs();",
    "DROP TRIGGER IF EXISTS trg_immutable_ledger_entries ON ledger_entries;",
    "DROP FUNCTION IF EXISTS fn_immutable_ledger_entries();",
    "DROP TRIGGER IF EXISTS trg_verify_posted_tx_has_entries ON ledger_transactions;",
    "DROP FUNCTION IF EXISTS fn_verify_posted_tx_has_entries();",
    "DROP TRIGGER IF EXISTS trg_verify_balanced_ledger_tx ON ledger_entries;",
    "DROP FUNCTION IF EXISTS fn_verify_balanced_ledger_tx();",
]
