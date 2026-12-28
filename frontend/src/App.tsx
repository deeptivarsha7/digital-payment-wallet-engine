import React, { Suspense, lazy } from "react";
import { BrowserRouter, Navigate, Route, Routes } from "react-router-dom";
import { ErrorBoundary } from "./components/ErrorBoundary";
import { AuthProvider, useAuth } from "./context/AuthContext";
import { LandingPage } from "./pages/LandingPage";

const AdminConsolePage = lazy(() =>
  import("./features/admin/AdminConsoleFeaturePage").then((m) => ({ default: m.AdminConsolePage }))
);
const LoginPage = lazy(() => import("./pages/AuthPages").then((m) => ({ default: m.LoginPage })));
const RegisterPage = lazy(() => import("./pages/AuthPages").then((m) => ({ default: m.RegisterPage })));
const ResetPasswordPage = lazy(() =>
  import("./pages/AuthPages").then((m) => ({ default: m.ResetPasswordPage }))
);
const DashboardPage = lazy(() => import("./pages/DashboardPage").then((m) => ({ default: m.DashboardPage })));
const FxExchangePage = lazy(() =>
  import("./pages/FxExchangePage").then((m) => ({ default: m.FxExchangePage }))
);
const WalletsPage = lazy(() => import("./pages/WalletsPage").then((m) => ({ default: m.WalletsPage })));
const DisputesPage = lazy(() =>
  import("./features/accounts/AccountFeaturePages").then((m) => ({ default: m.DisputesPage }))
);
const NotificationsPage = lazy(() =>
  import("./features/notifications/NotificationsFeaturePage").then((m) => ({ default: m.NotificationsFeaturePage }))
);
const SupportPage = lazy(() =>
  import("./features/support/SupportPage").then((m) => ({ default: m.SupportPage }))
);
const RecurringPage = lazy(() =>
  import("./features/accounts/AccountFeaturePages").then((m) => ({ default: m.RecurringPage }))
);
const RefundsPage = lazy(() =>
  import("./features/accounts/AccountFeaturePages").then((m) => ({ default: m.RefundsPage }))
);
const SecurityAndProfilePage = lazy(() =>
  import("./features/accounts/AccountFeaturePages").then((m) => ({ default: m.SecurityAndProfilePage }))
);
const TransactionDetailPage = lazy(() =>
  import("./features/transactions/TransactionsFeaturePages").then((m) => ({ default: m.TransactionDetailPage }))
);
const TransactionsPage = lazy(() =>
  import("./features/transactions/TransactionsFeaturePages").then((m) => ({ default: m.TransactionsPage }))
);
const AddMoneyPage = lazy(() =>
  import("./features/payments/PaymentsFeaturePages").then((m) => ({ default: m.AddMoneyPage }))
);
const MerchantsPage = lazy(() =>
  import("./features/merchants/MerchantsFeaturePage").then((m) => ({ default: m.MerchantsPage }))
);
const RequestMoneyPage = lazy(() =>
  import("./features/payments/PaymentsFeaturePages").then((m) => ({ default: m.RequestMoneyPage }))
);
const SendMoneyPage = lazy(() =>
  import("./features/payments/PaymentsFeaturePages").then((m) => ({ default: m.SendMoneyPage }))
);
const WithdrawPage = lazy(() =>
  import("./features/payments/PaymentsFeaturePages").then((m) => ({ default: m.WithdrawPage }))
);

const ProtectedRoute: React.FC<{ children: React.ReactNode }> = ({ children }) => {
  const { user, loading } = useAuth();
  if (loading) {
    return <div style={{ padding: 48, textAlign: "center", color: "var(--text-muted)" }}>Loading NexaPay...</div>;
  }
  if (!user) return <Navigate to="/auth/login" replace />;
  return <>{children}</>;
};

export const App: React.FC = () => {
  return (
    <ErrorBoundary>
      <AuthProvider>
        <BrowserRouter>
          <Suspense fallback={<div style={{ padding: 48, textAlign: "center", color: "var(--text-muted)" }}>Loading view...</div>}>
            <Routes>
              <Route path="/" element={<LandingPage />} />
              <Route path="/auth/login" element={<LoginPage />} />
              <Route path="/auth/register" element={<RegisterPage />} />
              <Route path="/auth/reset-password" element={<ResetPasswordPage />} />

              <Route path="/dashboard" element={<ProtectedRoute><DashboardPage /></ProtectedRoute>} />
              <Route path="/wallets" element={<ProtectedRoute><WalletsPage /></ProtectedRoute>} />
              <Route path="/exchange" element={<ProtectedRoute><FxExchangePage /></ProtectedRoute>} />
              <Route path="/add-money" element={<ProtectedRoute><AddMoneyPage /></ProtectedRoute>} />
              <Route path="/send" element={<ProtectedRoute><SendMoneyPage /></ProtectedRoute>} />
              <Route path="/requests" element={<ProtectedRoute><RequestMoneyPage /></ProtectedRoute>} />
              <Route path="/withdraw" element={<ProtectedRoute><WithdrawPage /></ProtectedRoute>} />
              <Route path="/merchants" element={<ProtectedRoute><MerchantsPage /></ProtectedRoute>} />
              <Route path="/transactions" element={<ProtectedRoute><TransactionsPage /></ProtectedRoute>} />
              <Route path="/transactions/:id" element={<ProtectedRoute><TransactionDetailPage /></ProtectedRoute>} />
              <Route path="/refunds" element={<ProtectedRoute><RefundsPage /></ProtectedRoute>} />
              <Route path="/recurring" element={<ProtectedRoute><RecurringPage /></ProtectedRoute>} />
              <Route path="/disputes" element={<ProtectedRoute><DisputesPage /></ProtectedRoute>} />
              <Route path="/support" element={<ProtectedRoute><SupportPage /></ProtectedRoute>} />
              <Route path="/notifications" element={<ProtectedRoute><NotificationsPage /></ProtectedRoute>} />
              <Route path="/security" element={<ProtectedRoute><SecurityAndProfilePage mode="security" /></ProtectedRoute>} />
              <Route path="/profile" element={<ProtectedRoute><SecurityAndProfilePage mode="profile" /></ProtectedRoute>} />
              <Route path="/admin" element={<ProtectedRoute><AdminConsolePage /></ProtectedRoute>} />

              <Route path="*" element={<Navigate to="/" replace />} />
            </Routes>
          </Suspense>
        </BrowserRouter>
      </AuthProvider>
    </ErrorBoundary>
  );
};

export default App;
