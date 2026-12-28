"""PostgreSQL trigger statements enforcing ledger posting batches, header immutability, balance, currency, and append-only invariants."""

PG_INVARIANT_STATEMENTS: list[str] = [
    """
    CREATE OR REPLACE FUNCTION fn_verify_posting_batch_phase()
    RETURNS TRIGGER AS $$
    DECLARE
        v_tx_type VARCHAR(32);
        v_tx_currency VARCHAR(3);
        v_tx_amount BIGINT;
        v_tx_fee BIGINT;
        v_has_hold BOOLEAN;
    BEGIN
        SELECT tx_type, currency, amount_minor, fee_minor
        INTO v_tx_type, v_tx_currency, v_tx_amount, v_tx_fee
        FROM ledger_transactions
        WHERE id = NEW.transaction_id;

        IF NOT FOUND THEN
            RAISE EXCEPTION 'Posting batch references nonexistent ledger_transaction %', NEW.transaction_id;
        END IF;

        IF NEW.currency IS DISTINCT FROM v_tx_currency THEN
            RAISE EXCEPTION 'Posting batch currency (%) does not match transaction currency (%)', NEW.currency, v_tx_currency;
        END IF;

        IF NEW.principal_minor <> v_tx_amount OR NEW.fee_minor <> v_tx_fee THEN
            RAISE EXCEPTION 'Posting batch principal/fee (%, %) must match transaction header (%, %)',
                NEW.principal_minor, NEW.fee_minor, v_tx_amount, v_tx_fee;
        END IF;

        IF (v_tx_type = 'FUNDING' AND NEW.posting_phase <> 'CREDIT')
           OR (v_tx_type = 'TRANSFER' AND NEW.posting_phase <> 'TRANSFER')
           OR (v_tx_type = 'WITHDRAWAL' AND NEW.posting_phase NOT IN ('HOLD','CAPTURE','RELEASE'))
           OR (v_tx_type = 'HOLD' AND NEW.posting_phase <> 'HOLD')
           OR (v_tx_type = 'HOLD_CAPTURE' AND NEW.posting_phase <> 'CAPTURE')
           OR (v_tx_type = 'HOLD_RELEASE' AND NEW.posting_phase <> 'RELEASE')
           OR (v_tx_type = 'MERCHANT_PAYMENT' AND NEW.posting_phase <> 'PAYMENT')
           OR (v_tx_type = 'MERCHANT_SETTLEMENT' AND NEW.posting_phase <> 'SETTLEMENT')
           OR (v_tx_type = 'REFUND' AND NEW.posting_phase <> 'REFUND')
           OR (v_tx_type = 'REVERSAL' AND NEW.posting_phase <> 'REVERSAL')
           OR (v_tx_type = 'FX_SELL' AND NEW.posting_phase <> 'FX_SELL')
           OR (v_tx_type = 'FX_BUY' AND NEW.posting_phase <> 'FX_BUY')
           OR (v_tx_type = 'ADJUSTMENT' AND NEW.posting_phase <> 'ADJUSTMENT') THEN
            RAISE EXCEPTION 'Posting phase % is invalid for transaction type %', NEW.posting_phase, v_tx_type;
        END IF;

        IF v_tx_type = 'WITHDRAWAL' AND NEW.posting_phase IN ('CAPTURE','RELEASE') THEN
            SELECT EXISTS(
                SELECT 1 FROM ledger_posting_batches
                WHERE transaction_id = NEW.transaction_id AND posting_phase = 'HOLD'
            ) INTO v_has_hold;
            IF NOT v_has_hold THEN
                RAISE EXCEPTION 'Withdrawal % requires an initial HOLD batch before %', NEW.transaction_id, NEW.posting_phase;
            END IF;
        END IF;

        RETURN NEW;
    END;
    $$ LANGUAGE plpgsql;
    """,
    "DROP TRIGGER IF EXISTS trg_verify_posting_batch_phase ON ledger_posting_batches;",
    """
    CREATE TRIGGER trg_verify_posting_batch_phase
    BEFORE INSERT ON ledger_posting_batches
    FOR EACH ROW
    EXECUTE FUNCTION fn_verify_posting_batch_phase();
    """,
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
        v_batch_tx_id UUID;
        v_batch_currency VARCHAR(3);
        v_batch_principal BIGINT;
        v_batch_fee BIGINT;
        v_expected_batch_total BIGINT;
    BEGIN
        SELECT currency INTO v_acct_currency FROM ledger_accounts WHERE id = NEW.account_id;
        IF v_acct_currency IS DISTINCT FROM NEW.currency THEN
            RAISE EXCEPTION 'Ledger entry currency (%) does not match account currency (%)', NEW.currency, v_acct_currency;
        END IF;

        SELECT currency INTO v_tx_currency FROM ledger_transactions WHERE id = NEW.transaction_id;
        IF v_tx_currency IS DISTINCT FROM NEW.currency THEN
            RAISE EXCEPTION 'Ledger entry currency (%) does not match transaction currency (%)', NEW.currency, v_tx_currency;
        END IF;

        SELECT transaction_id, currency, principal_minor, fee_minor
        INTO v_batch_tx_id, v_batch_currency, v_batch_principal, v_batch_fee
        FROM ledger_posting_batches
        WHERE id = NEW.posting_batch_id;

        IF NOT FOUND THEN
            RAISE EXCEPTION 'Ledger entry % references missing posting batch %', NEW.id, NEW.posting_batch_id;
        END IF;
        IF v_batch_tx_id IS DISTINCT FROM NEW.transaction_id THEN
            RAISE EXCEPTION 'Ledger entry posting batch % belongs to transaction %, not %', NEW.posting_batch_id, v_batch_tx_id, NEW.transaction_id;
        END IF;
        IF v_batch_currency IS DISTINCT FROM NEW.currency THEN
            RAISE EXCEPTION 'Ledger entry currency (%) does not match posting batch currency (%)', NEW.currency, v_batch_currency;
        END IF;

        v_expected_batch_total := v_batch_principal + v_batch_fee;

        SELECT
            COALESCE(SUM(CASE WHEN entry_type = 'DEBIT' THEN amount_minor ELSE 0 END), 0),
            COALESCE(SUM(CASE WHEN entry_type = 'CREDIT' THEN amount_minor ELSE 0 END), 0),
            COUNT(*),
            COUNT(DISTINCT currency)
        INTO v_debits, v_credits, v_count, v_currency_count
        FROM ledger_entries
        WHERE posting_batch_id = NEW.posting_batch_id;

        IF v_count < 2 THEN
            RAISE EXCEPTION 'Posting batch % must have at least 2 entries (found %)', NEW.posting_batch_id, v_count;
        END IF;
        IF v_currency_count <> 1 THEN
            RAISE EXCEPTION 'Posting batch % entries must share one currency', NEW.posting_batch_id;
        END IF;
        IF v_debits <> v_credits THEN
            RAISE EXCEPTION 'Posting batch % (tx %) is unbalanced: debits=% credits=%', NEW.posting_batch_id, NEW.transaction_id, v_debits, v_credits;
        END IF;
        IF v_debits <> v_expected_batch_total THEN
            RAISE EXCEPTION 'Posting batch % entry sum (%) must strictly equal batch total (%)', NEW.posting_batch_id, v_debits, v_expected_batch_total;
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
        v_batch_count INTEGER;
        v_debits BIGINT;
        v_credits BIGINT;
    BEGIN
        IF NEW.status IN ('SUCCEEDED', 'PARTIALLY_REFUNDED', 'REFUNDED', 'REVERSED') THEN
            SELECT COUNT(*) INTO v_batch_count
            FROM ledger_posting_batches
            WHERE transaction_id = NEW.id AND status = 'POSTED';

            SELECT
                COUNT(*),
                COALESCE(SUM(CASE WHEN entry_type = 'DEBIT' THEN amount_minor ELSE 0 END), 0),
                COALESCE(SUM(CASE WHEN entry_type = 'CREDIT' THEN amount_minor ELSE 0 END), 0)
            INTO v_count, v_debits, v_credits
            FROM ledger_entries
            WHERE transaction_id = NEW.id;

            IF v_batch_count < 1 OR v_count < 2 THEN
                RAISE EXCEPTION 'Posted ledger transaction % (status=%) must have >= 1 posting batch and >= 2 balanced ledger entries (found %)', NEW.id, NEW.status, v_count;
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
    CREATE OR REPLACE FUNCTION fn_protect_ledger_transaction_header()
    RETURNS TRIGGER AS $$
    DECLARE
        v_has_postings BOOLEAN;
        v_transition_ok BOOLEAN := FALSE;
    BEGIN
        SELECT EXISTS(SELECT 1 FROM ledger_posting_batches WHERE transaction_id = OLD.id)
               OR EXISTS(SELECT 1 FROM ledger_entries WHERE transaction_id = OLD.id)
        INTO v_has_postings;

        IF v_has_postings THEN
            IF NEW.id IS DISTINCT FROM OLD.id
               OR NEW.reference IS DISTINCT FROM OLD.reference
               OR NEW.tx_type IS DISTINCT FROM OLD.tx_type
               OR NEW.currency IS DISTINCT FROM OLD.currency
               OR NEW.amount_minor IS DISTINCT FROM OLD.amount_minor
               OR NEW.fee_minor IS DISTINCT FROM OLD.fee_minor
               OR NEW.initiator_user_id IS DISTINCT FROM OLD.initiator_user_id
               OR NEW.source_wallet_id IS DISTINCT FROM OLD.source_wallet_id
               OR NEW.destination_wallet_id IS DISTINCT FROM OLD.destination_wallet_id
               OR NEW.related_transaction_id IS DISTINCT FROM OLD.related_transaction_id
               OR NEW.created_at IS DISTINCT FROM OLD.created_at
               OR (OLD.external_reference IS NOT NULL AND NEW.external_reference IS DISTINCT FROM OLD.external_reference) THEN
                RAISE EXCEPTION 'Financial header identity of posted ledger_transaction % is immutable', OLD.id;
            END IF;
        END IF;

        IF NEW.refunded_amount_minor < OLD.refunded_amount_minor OR NEW.refunded_amount_minor > OLD.amount_minor THEN
            RAISE EXCEPTION 'Invalid refunded_amount_minor update on transaction % (% -> %, amount=%)',
                OLD.id, OLD.refunded_amount_minor, NEW.refunded_amount_minor, OLD.amount_minor;
        END IF;

        IF NEW.status IS DISTINCT FROM OLD.status THEN
            v_transition_ok := CASE OLD.status
                WHEN 'CREATED' THEN NEW.status IN ('PENDING','PROCESSING','SUCCEEDED','FAILED','CANCELLED')
                WHEN 'PENDING' THEN NEW.status IN ('REQUIRES_ACTION','PROCESSING','SUCCEEDED','FAILED','CANCELLED','EXPIRED','UNKNOWN')
                WHEN 'REQUIRES_ACTION' THEN NEW.status IN ('PROCESSING','SUCCEEDED','FAILED','CANCELLED','EXPIRED')
                WHEN 'PROCESSING' THEN NEW.status IN ('SUCCEEDED','FAILED','UNKNOWN')
                WHEN 'UNKNOWN' THEN NEW.status IN ('SUCCEEDED','FAILED','REVERSED')
                WHEN 'SUCCEEDED' THEN NEW.status IN ('PARTIALLY_REFUNDED','REFUNDED','REVERSED','DISPUTED')
                WHEN 'PARTIALLY_REFUNDED' THEN NEW.status IN ('PARTIALLY_REFUNDED','REFUNDED','DISPUTED')
                WHEN 'DISPUTED' THEN NEW.status IN ('SUCCEEDED','PARTIALLY_REFUNDED','REFUNDED','REVERSED')
                ELSE FALSE
            END;
            IF NOT v_transition_ok THEN
                RAISE EXCEPTION 'Illegal ledger_transaction status transition from % to % on %', OLD.status, NEW.status, OLD.id;
            END IF;
        END IF;

        RETURN NEW;
    END;
    $$ LANGUAGE plpgsql;
    """,
    "DROP TRIGGER IF EXISTS trg_protect_ledger_transaction_header ON ledger_transactions;",
    """
    CREATE TRIGGER trg_protect_ledger_transaction_header
    BEFORE UPDATE ON ledger_transactions
    FOR EACH ROW
    EXECUTE FUNCTION fn_protect_ledger_transaction_header();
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
    CREATE OR REPLACE FUNCTION fn_immutable_posting_batches()
    RETURNS TRIGGER AS $$
    BEGIN
        RAISE EXCEPTION 'ledger_posting_batches are append-only and cannot be updated or deleted';
    END;
    $$ LANGUAGE plpgsql;
    """,
    "DROP TRIGGER IF EXISTS trg_immutable_posting_batches ON ledger_posting_batches;",
    """
    CREATE TRIGGER trg_immutable_posting_batches
    BEFORE UPDATE OR DELETE ON ledger_posting_batches
    FOR EACH ROW
    EXECUTE FUNCTION fn_immutable_posting_batches();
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
    CREATE OR REPLACE FUNCTION fn_forbid_delete_transactions()
    RETURNS TRIGGER AS $$
    BEGIN
        RAISE EXCEPTION 'ledger_transactions cannot be deleted';
    END;
    $$ LANGUAGE plpgsql;
    """,
    "DROP TRIGGER IF EXISTS trg_no_delete_ledger_transactions ON ledger_transactions;",
    """
    CREATE TRIGGER trg_no_delete_ledger_transactions
    BEFORE DELETE ON ledger_transactions
    FOR EACH ROW
    EXECUTE FUNCTION fn_forbid_delete_transactions();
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
    "DROP TRIGGER IF EXISTS trg_no_truncate_posting_batches ON ledger_posting_batches;",
    """
    CREATE TRIGGER trg_no_truncate_posting_batches
    BEFORE TRUNCATE ON ledger_posting_batches
    FOR EACH STATEMENT
    EXECUTE FUNCTION fn_forbid_truncate();
    """,
    "DROP TRIGGER IF EXISTS trg_no_truncate_ledger_transactions ON ledger_transactions;",
    """
    CREATE TRIGGER trg_no_truncate_ledger_transactions
    BEFORE TRUNCATE ON ledger_transactions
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
    """
    CREATE OR REPLACE FUNCTION fn_verify_wb_ownership()
    RETURNS TRIGGER AS $$
    DECLARE
        v_acct_wallet_id UUID;
        v_acct_currency VARCHAR(3);
    BEGIN
        SELECT wallet_id, currency INTO v_acct_wallet_id, v_acct_currency
        FROM ledger_accounts WHERE id = NEW.account_id;
        IF v_acct_wallet_id IS DISTINCT FROM NEW.wallet_id OR v_acct_currency IS DISTINCT FROM NEW.currency THEN
            RAISE EXCEPTION 'wallet_balances (wallet_id=%, currency=%) does not match ledger_accounts (wallet_id=%, currency=%)',
                NEW.wallet_id, NEW.currency, v_acct_wallet_id, v_acct_currency;
        END IF;
        RETURN NEW;
    END;
    $$ LANGUAGE plpgsql;
    """,
    "DROP TRIGGER IF EXISTS trg_verify_wb_ownership ON wallet_balances;",
    """
    CREATE TRIGGER trg_verify_wb_ownership
    BEFORE INSERT OR UPDATE ON wallet_balances
    FOR EACH ROW
    EXECUTE FUNCTION fn_verify_wb_ownership();
    """,
    """
    CREATE OR REPLACE FUNCTION fn_protect_wallet_balances_projection()
    RETURNS TRIGGER AS $$
    BEGIN
        IF current_setting('nexora.allow_projection_write', true) IS DISTINCT FROM '1' THEN
            RAISE EXCEPTION 'wallet_balances projection can only be modified through the trusted ledger posting path';
        END IF;
        IF TG_OP = 'DELETE' THEN
            RETURN OLD;
        END IF;
        RETURN NEW;
    END;
    $$ LANGUAGE plpgsql;
    """,
    "DROP TRIGGER IF EXISTS trg_protect_wallet_balances_projection ON wallet_balances;",
    """
    CREATE TRIGGER trg_protect_wallet_balances_projection
    BEFORE INSERT OR UPDATE OR DELETE ON wallet_balances
    FOR EACH ROW
    EXECUTE FUNCTION fn_protect_wallet_balances_projection();
    """,
    "DROP TRIGGER IF EXISTS trg_no_truncate_wallet_balances ON wallet_balances;",
    """
    CREATE TRIGGER trg_no_truncate_wallet_balances
    BEFORE TRUNCATE ON wallet_balances
    FOR EACH STATEMENT
    EXECUTE FUNCTION fn_forbid_truncate();
    """,
    """
    CREATE OR REPLACE FUNCTION fn_verify_wb_matches_ledger()
    RETURNS TRIGGER AS $$
    DECLARE
        v_norm VARCHAR(16);
        v_wb_bal BIGINT;
        v_ledger_bal BIGINT;
    BEGIN
        SELECT normal_balance INTO v_norm
        FROM ledger_accounts
        WHERE id = NEW.account_id;

        IF NOT FOUND THEN
            RAISE EXCEPTION 'Ledger account % not found while verifying projection', NEW.account_id;
        END IF;

        SELECT balance_minor INTO v_wb_bal
        FROM wallet_balances
        WHERE account_id = NEW.account_id;

        SELECT COALESCE(SUM(
            CASE
                WHEN entry_type = (CASE WHEN v_norm = 'DEBIT' THEN 'DEBIT' ELSE 'CREDIT' END) THEN amount_minor
                ELSE -amount_minor
            END
        ), 0)
        INTO v_ledger_bal
        FROM ledger_entries
        WHERE account_id = NEW.account_id;

        IF v_wb_bal IS DISTINCT FROM v_ledger_bal THEN
            RAISE EXCEPTION 'wallet_balances projection (%) for account % does not match ledger-derived balance (%)',
                v_wb_bal, NEW.account_id, v_ledger_bal;
        END IF;
        RETURN NULL;
    END;
    $$ LANGUAGE plpgsql;
    """,
    "DROP TRIGGER IF EXISTS trg_verify_wb_matches_ledger ON wallet_balances;",
    """
    CREATE CONSTRAINT TRIGGER trg_verify_wb_matches_ledger
    AFTER INSERT OR UPDATE ON wallet_balances
    DEFERRABLE INITIALLY DEFERRED
    FOR EACH ROW
    EXECUTE FUNCTION fn_verify_wb_matches_ledger();
    """,
    "DROP FUNCTION IF EXISTS fn_lock_and_read_wallet_balances(UUID[]);",
    """
    CREATE OR REPLACE FUNCTION fn_lock_and_read_wallet_balances(
        p_account_ids UUID[]
    ) RETURNS TABLE(account_id UUID, balance_minor BIGINT, version BIGINT)
    LANGUAGE plpgsql
    SECURITY DEFINER
    SET search_path = public, pg_temp
    AS $$
    BEGIN
        RETURN QUERY
        SELECT wb.account_id, wb.balance_minor, wb.version
        FROM wallet_balances wb
        WHERE wb.account_id = ANY(p_account_ids)
        ORDER BY wb.account_id ASC
        FOR UPDATE;
    END;
    $$;
    """,
    """
    CREATE OR REPLACE FUNCTION fn_init_wallet_balance_projection(
        p_account_id UUID,
        p_wallet_id UUID,
        p_currency VARCHAR(3)
    ) RETURNS VOID
    LANGUAGE plpgsql
    SECURITY DEFINER
    SET search_path = public, pg_temp
    AS $$
    BEGIN
        PERFORM set_config('nexora.allow_projection_write', '1', true);
        INSERT INTO wallet_balances (account_id, wallet_id, currency, balance_minor, version, updated_at)
        VALUES (p_account_id, p_wallet_id, p_currency, 0, 1, NOW())
        ON CONFLICT (account_id) DO NOTHING;
    END;
    $$;
    """,
    "DROP FUNCTION IF EXISTS fn_apply_wallet_balance_projection(UUID, INTEGER, BIGINT, TIMESTAMPTZ);",
    "DROP FUNCTION IF EXISTS fn_apply_wallet_balance_projection(UUID, BIGINT, BIGINT, TIMESTAMPTZ);",
    """
    CREATE OR REPLACE FUNCTION fn_apply_wallet_balance_projection(
        p_account_id UUID,
        p_expected_version BIGINT,
        p_new_balance_minor BIGINT,
        p_updated_at TIMESTAMPTZ
    ) RETURNS BIGINT
    LANGUAGE plpgsql
    SECURITY DEFINER
    SET search_path = public, pg_temp
    AS $$
    DECLARE
        v_new_version BIGINT;
    BEGIN
        PERFORM set_config('nexora.allow_projection_write', '1', true);
        UPDATE wallet_balances
        SET balance_minor = p_new_balance_minor,
            version = version + 1,
            updated_at = COALESCE(p_updated_at, NOW())
        WHERE account_id = p_account_id
          AND version = p_expected_version
        RETURNING version INTO v_new_version;

        IF NOT FOUND THEN
            RAISE EXCEPTION 'Optimistic version conflict or missing wallet_balances row for account % (expected version %)',
                p_account_id, p_expected_version;
        END IF;
        RETURN v_new_version;
    END;
    $$;
    """,
    "REVOKE UPDATE, DELETE, TRUNCATE ON ledger_entries, ledger_posting_batches, audit_logs FROM PUBLIC;",
    "REVOKE DELETE, TRUNCATE ON ledger_transactions FROM PUBLIC;",
    "REVOKE INSERT, UPDATE, DELETE, TRUNCATE ON wallet_balances FROM PUBLIC;",
]

PG_DROP_INVARIANT_STATEMENTS: list[str] = [
    "DROP FUNCTION IF EXISTS fn_lock_and_read_wallet_balances(UUID[]);",
    "DROP FUNCTION IF EXISTS fn_apply_wallet_balance_projection(UUID, BIGINT, BIGINT, TIMESTAMPTZ);",
    "DROP FUNCTION IF EXISTS fn_init_wallet_balance_projection(UUID, UUID, VARCHAR);",
    "DROP TRIGGER IF EXISTS trg_verify_wb_matches_ledger ON wallet_balances;",
    "DROP FUNCTION IF EXISTS fn_verify_wb_matches_ledger();",
    "DROP TRIGGER IF EXISTS trg_no_truncate_wallet_balances ON wallet_balances;",
    "DROP TRIGGER IF EXISTS trg_protect_wallet_balances_projection ON wallet_balances;",
    "DROP FUNCTION IF EXISTS fn_protect_wallet_balances_projection();",
    "DROP TRIGGER IF EXISTS trg_verify_wb_ownership ON wallet_balances;",
    "DROP FUNCTION IF EXISTS fn_verify_wb_ownership();",
    "DROP TRIGGER IF EXISTS trg_no_truncate_audit_logs ON audit_logs;",
    "DROP TRIGGER IF EXISTS trg_no_truncate_ledger_transactions ON ledger_transactions;",
    "DROP TRIGGER IF EXISTS trg_no_truncate_posting_batches ON ledger_posting_batches;",
    "DROP TRIGGER IF EXISTS trg_no_truncate_ledger_entries ON ledger_entries;",
    "DROP FUNCTION IF EXISTS fn_forbid_truncate();",
    "DROP TRIGGER IF EXISTS trg_no_delete_ledger_transactions ON ledger_transactions;",
    "DROP FUNCTION IF EXISTS fn_forbid_delete_transactions();",
    "DROP TRIGGER IF EXISTS trg_immutable_audit_logs ON audit_logs;",
    "DROP FUNCTION IF EXISTS fn_immutable_audit_logs();",
    "DROP TRIGGER IF EXISTS trg_immutable_posting_batches ON ledger_posting_batches;",
    "DROP FUNCTION IF EXISTS fn_immutable_posting_batches();",
    "DROP TRIGGER IF EXISTS trg_immutable_ledger_entries ON ledger_entries;",
    "DROP FUNCTION IF EXISTS fn_immutable_ledger_entries();",
    "DROP TRIGGER IF EXISTS trg_protect_ledger_transaction_header ON ledger_transactions;",
    "DROP FUNCTION IF EXISTS fn_protect_ledger_transaction_header();",
    "DROP TRIGGER IF EXISTS trg_verify_posted_tx_has_entries ON ledger_transactions;",
    "DROP FUNCTION IF EXISTS fn_verify_posted_tx_has_entries();",
    "DROP TRIGGER IF EXISTS trg_verify_balanced_ledger_tx ON ledger_entries;",
    "DROP FUNCTION IF EXISTS fn_verify_balanced_ledger_tx();",
    "DROP TRIGGER IF EXISTS trg_verify_posting_batch_phase ON ledger_posting_batches;",
    "DROP FUNCTION IF EXISTS fn_verify_posting_batch_phase();",
]
