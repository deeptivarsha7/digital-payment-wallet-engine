export type UserRole =
  | "CUSTOMER"
  | "MERCHANT"
  | "SUPPORT_AGENT"
  | "FINANCE_OPERATOR"
  | "ADMIN"
  | "SUPER_ADMIN";

export interface UserProfile {
  id: string;
  email: string;
  phone: string;
  full_name: string;
  role: UserRole;
  status: string;
  email_verified: boolean;
  phone_verified: boolean;
  mfa_enabled: boolean;
  created_at: string;
}

export interface WalletLimits {
  per_transaction_limit_minor: number;
  daily_limit_minor: number;
  monthly_limit_minor: number;
  require_step_up_above_minor: number;
}

export interface Wallet {
  id: string;
  wallet_reference: string;
  user_id: string;
  currency: string;
  label: string;
  is_default: boolean;
  status: "ACTIVE" | "FROZEN" | "SUSPENDED" | "CLOSED";
  frozen_reason?: string | null;
  available_balance_minor: number;
  held_balance_minor: number;
  total_balance_minor: number;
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
  refunded_amount_minor: number;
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

export interface TransactionDetail extends TransactionItem {
  ledger_entries: LedgerEntryItem[];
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
    created_at: string;
  }>;
}

export interface PaymentMethod {
  id: string;
  method_type: "BANK_ACCOUNT" | "DEBIT_CARD" | "UPI_GATEWAY";
  label: string;
  masked_identifier: string;
  is_verified: boolean;
  created_at: string;
}

export interface PaymentRequestItem {
  id: string;
  reference: string;
  requester_user_id: string;
  requester_name?: string;
  requester_email?: string;
  payer_user_id: string;
  payer_name?: string;
  payer_email?: string;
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
  status: string;
  wallet_id: string;
  owner_user_id: string;
  is_mine: boolean;
  wallet?: Wallet | null;
  created_at: string;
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
