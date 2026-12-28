export type UserRole =
  | "CUSTOMER"
  | "MERCHANT"
  | "SUPPORT_AGENT"
  | "RISK_OFFICER"
  | "FINANCE_OPERATOR"
  | "APPROVER"
  | "ADMIN"
  | "SUPER_ADMIN";

export interface UserProfile {
  id: string;
  email: string;
  phone: string;
  pay_handle?: string | null;
  full_name: string;
  role: UserRole;
  kyc_tier?: string;
  status: string;
  email_verified: boolean;
  phone_verified: boolean;
  mfa_enabled: boolean;
  has_transaction_pin?: boolean;
  require_pin_on_payments?: boolean;
  created_at: string;
}

export interface WalletLimits {
  per_transaction_limit_minor: number;
  daily_limit_minor: number;
  monthly_limit_minor: number;
  require_step_up_above_minor: number;
  daily_spent_minor?: number;
  monthly_spent_minor?: number;
  remaining_daily_minor?: number;
  remaining_monthly_minor?: number;
  daily_spent_formatted?: string;
  monthly_spent_formatted?: string;
}

export interface Wallet {
  id: string;
  wallet_reference: string;
  user_id: string;
  currency: string;
  label: string;
  is_default: boolean;
  status: "ACTIVE" | "FROZEN" | "REVIEW" | "SUSPENDED" | "CLOSED";
  frozen_reason?: string | null;
  frozen_by?: "OWNER" | "ADMIN" | "SYSTEM" | null;
  available_balance_minor: number;
  held_balance_minor: number;
  total_balance_minor: number;
  ledger_balance_minor?: number;
  as_of?: string;
  available_formatted: string;
  held_formatted: string;
  total_formatted: string;
  available_account_id?: string;
  held_account_id?: string;
  limits: WalletLimits;
  created_at: string;
  updated_at: string;
}

export interface LedgerEntryItem {
  id: string;
  account_id: string;
  account_code: string;
  account_type: string;
  is_system_account: boolean;
  entry_type: "DEBIT" | "CREDIT";
  amount_minor: number;
  amount_formatted: string;
  balance_after_minor: number;
  balance_after_formatted: string;
  description?: string | null;
  created_at: string;
}

export interface StateHistoryItem {
  id: string;
  from_status: string | null;
  to_status: string;
  reason?: string | null;
  actor_id?: string | null;
  created_at: string;
}

export interface TransactionItem {
  id: string;
  reference: string;
  tx_type: string;
  status: string;
  direction?: "INCOMING" | "OUTGOING" | "NEUTRAL";
  currency: string;
  amount_minor: number;
  amount_formatted: string;
  fee_minor: number;
  fee_formatted?: string;
  refunded_amount_minor: number;
  refunded_amount_formatted?: string;
  source_wallet_id?: string | null;
  destination_wallet_id?: string | null;
  related_transaction_id?: string | null;
  external_reference?: string | null;
  category: string;
  description?: string | null;
  metadata: Record<string, unknown>;
  created_at: string;
  completed_at?: string | null;
}

export interface PostingBatchItem {
  id: string;
  posting_phase: string;
  batch_sequence: number;
  principal_minor: number;
  fee_minor: number;
  currency: string;
  operation_reference: string;
  status: string;
  created_at: string;
}

export interface TransactionDetail extends TransactionItem {
  ledger_entries: LedgerEntryItem[];
  posting_batches?: PostingBatchItem[];
  related_transaction_reference?: string | null;
  ledger_balance_proof: {
    total_debits_minor: number;
    total_credits_minor: number;
    is_balanced: boolean;
  };
  state_history: StateHistoryItem[];
  refunds: Array<{
    id: string;
    reference: string;
    amount_minor: number;
    amount_formatted: string;
    reason: string;
    status: string;
    created_at: string;
  }>;
  disputes: Array<{
    id: string;
    reference: string;
    reason_code: string;
    status: string;
    evidence_items?: Array<{
      id: string;
      title: string;
      attachment_url?: string | null;
      note?: string | null;
      submitted_at: string;
    }>;
    created_at: string;
  }>;
}

export interface BeneficiaryItem {
  id: string;
  beneficiary_user_id: string;
  full_name: string;
  pay_handle?: string | null;
  email: string;
  masked_email: string;
  masked_phone?: string | null;
  nickname?: string | null;
  is_favorite: boolean;
  is_verified: boolean;
  last_paid_at?: string | null;
  created_at: string;
}

export interface FxRateBoardItem {
  currency: string;
  name: string;
  symbol: string;
  minor_unit_digits: number;
  rate_from_base: string;
  inverse_to_base: string;
}

export interface FxQuoteResponse {
  id: string;
  quote_reference: string;
  source_currency: string;
  target_currency: string;
  gross_source_minor: number;
  gross_source_formatted: string;
  fee_minor: number;
  fee_formatted: string;
  net_source_minor: number;
  net_source_formatted: string;
  target_amount_minor: number;
  target_amount_formatted: string;
  exchange_rate: string;
  fee_bps: number;
  status: string;
  expires_at: string;
  created_at: string;
}

export interface FxConversionHistoryItem {
  id: string;
  conversion_reference: string;
  source_currency: string;
  target_currency: string;
  gross_source_minor: number;
  gross_source_formatted: string;
  fee_minor: number;
  fee_formatted: string;
  target_amount_minor: number;
  target_amount_formatted: string;
  exchange_rate: string;
  sell_transaction_id: string;
  buy_transaction_id: string;
  created_at: string;
}

export interface PortfolioBreakdownItem {
  wallet_id: string;
  wallet_reference: string;
  label: string;
  currency: string;
  status: string;
  native_total_minor: number;
  native_total_formatted: string;
  converted_total_minor: number;
  converted_total_formatted: string;
  rate_to_base: string;
  share_percent: number;
}

export interface PortfolioSummary {
  base_currency: string;
  total_available_minor: number;
  total_available_formatted: string;
  total_portfolio_minor: number;
  total_portfolio_formatted: string;
  breakdown: PortfolioBreakdownItem[];
}

export interface CashflowPoint {
  date: string;
  label: string;
  inflow_minor: number;
  outflow_minor: number;
  inflow_formatted: string;
  outflow_formatted: string;
}

export interface CashflowSummary {
  currency: string;
  days: number;
  total_inflow_minor: number;
  total_inflow_formatted: string;
  total_outflow_minor: number;
  total_outflow_formatted: string;
  net_flow_minor: number;
  series: CashflowPoint[];
}

export interface MerchantPaymentLinkLookup {
  id: string;
  reference: string;
  merchant_id: string;
  merchant_code: string;
  business_name: string;
  category: string;
  merchant_status: string;
  amount_minor?: number | null;
  amount_formatted?: string | null;
  currency: string;
  description?: string | null;
  qr_payload: string;
  status: string;
  created_at: string;
}

export interface MerchantSettlementItem {
  id: string;
  transaction_id: string;
  bank_reference: string;
  amount_minor: number;
  amount_formatted: string;
  currency: string;
  status: string;
  created_at: string;
}

export interface PaymentMethod {
  id: string;
  method_type: "BANK_ACCOUNT" | "DEBIT_CARD" | "UPI_GATEWAY";
  label: string;
  masked_identifier: string;
  is_verified: boolean;
  verification_status?: "SIMULATED" | "VERIFIED" | "UNVERIFIED";
  is_default?: boolean;
  created_at: string;
}

export interface PaymentRequestItem {
  id: string;
  reference: string;
  split_group_id?: string | null;
  requester_user_id: string;
  requester_name?: string;
  requester_email?: string;
  requester_handle?: string | null;
  payer_user_id: string;
  payer_name?: string;
  payer_email?: string;
  payer_handle?: string | null;
  amount_minor: number;
  amount_formatted: string;
  currency: string;
  description?: string;
  status: string;
  linked_transaction_id?: string;
  expires_at: string;
  created_at: string;
}

export interface MerchantItem {
  id: string;
  merchant_code: string;
  business_name: string;
  category: string;
  currency?: string;
  static_qr_payload?: string;
  webhook_url?: string | null;
  webhook_key_version?: number;
  has_webhook_secret?: boolean;
  status: string;
  wallet_id: string;
  owner_user_id: string;
  is_mine: boolean;
  wallet?: Wallet | null;
  created_at: string;
}

export interface PaymentIntentItem {
  id: string;
  reference: string;
  merchant_id: string;
  merchant_code?: string | null;
  business_name?: string | null;
  merchant_wallet_id: string;
  customer_user_id?: string | null;
  customer_wallet_id?: string | null;
  hold_id?: string | null;
  authorization_transaction_id?: string | null;
  capture_transaction_id?: string | null;
  amount_minor: number;
  amount_formatted: string;
  fee_minor: number;
  fee_formatted: string;
  fee_policy_version?: number | null;
  currency: string;
  order_reference?: string | null;
  description?: string | null;
  status: "CREATED" | "AUTHORIZED" | "CAPTURED" | "CANCELLED" | "EXPIRED";
  expires_at: string;
  authorized_at?: string | null;
  captured_at?: string | null;
  cancelled_at?: string | null;
  created_at: string;
}

export interface NotificationPreferenceItem {
  user_id: string;
  in_app_enabled: boolean;
  email_enabled: boolean;
  sms_enabled: boolean;
  security_alerts_only: boolean;
  updated_at?: string | null;
}

export interface SupportCaseNoteItem {
  id: string;
  case_id: string;
  author_user_id: string;
  author_name: string;
  author_role: string;
  body: string;
  is_internal: boolean;
  created_at: string;
}

export interface SupportCaseItem {
  id: string;
  reference: string;
  user_id: string;
  transaction_id?: string | null;
  subject: string;
  category: string;
  priority: "LOW" | "NORMAL" | "HIGH" | "URGENT";
  status: "OPEN" | "IN_PROGRESS" | "WAITING_CUSTOMER" | "RESOLVED" | "CLOSED";
  assigned_to_user_id?: string | null;
  assignee_name?: string | null;
  customer_name?: string;
  customer_masked_email?: string;
  created_at: string;
  updated_at: string;
  resolved_at?: string | null;
  notes?: SupportCaseNoteItem[];
}

export interface FeePolicyItem {
  id: string;
  policy_version: number;
  operation_type: string;
  currency: string;
  flat_fee_minor: number;
  fee_bps: number;
  min_fee_minor: number;
  max_fee_minor?: number | null;
  is_active: boolean;
  description: string;
  created_at: string;
}

export interface ReconciliationCheckpointItem {
  id: string;
  provider_name: string;
  last_window_end: string;
  last_provider_ref?: string | null;
  last_run_id?: string | null;
  updated_at: string;
}

export interface WorkerHeartbeatItem {
  worker_name: string;
  status: string;
  is_stale: boolean;
  last_heartbeat_at: string;
  last_success_at?: string | null;
  last_error?: string | null;
  processed_count: number;
  queue_depth: number;
}

export interface NotificationItem {
  id: string;
  title: string;
  message: string;
  category: string;
  severity: "INFO" | "SUCCESS" | "WARNING" | "ALERT";
  is_read: boolean;
  created_at: string;
}

export interface ActiveSessionItem {
  id: string;
  device_name: string;
  ip_address?: string;
  user_agent?: string;
  is_current: boolean;
  last_seen_at: string;
  created_at: string;
  expires_at: string;
}
