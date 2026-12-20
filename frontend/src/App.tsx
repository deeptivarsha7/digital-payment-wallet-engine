import React from "react";
import { BrowserRouter, Navigate, Route, Routes } from "react-router-dom";
import { ErrorBoundary } from "./components/ErrorBoundary";
import { AuthProvider, useAuth } from "./context/AuthContext";
import { AdminConsolePage } from "./pages/AdminConsolePage";
import { LoginPage, RegisterPage, ResetPasswordPage } from "./pages/AuthPages";
import { DashboardPage } from "./pages/DashboardPage";
import { FxExchangePage } from "./pages/FxExchangePage";
import { LandingPage } from "./pages/LandingPage";
import {
  DisputesPage,
  NotificationsPage,
  RecurringPage,
  RefundsPage,
  SecurityAndProfilePage,
  TransactionDetailPage,
  TransactionsPage,
} from "./pages/LedgerAndAccountPages";
import {
  AddMoneyPage,
  MerchantsPage,
  RequestMoneyPage,
  SendMoneyPage,
  WithdrawPage,
} from "./pages/PaymentFlowsPages";
import { WalletsPage } from "./pages/WalletsPage";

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
          <Route path="/notifications" element={<ProtectedRoute><NotificationsPage /></ProtectedRoute>} />
          <Route path="/security" element={<ProtectedRoute><SecurityAndProfilePage mode="security" /></ProtectedRoute>} />
          <Route path="/profile" element={<ProtectedRoute><SecurityAndProfilePage mode="profile" /></ProtectedRoute>} />
          <Route path="/admin" element={<ProtectedRoute><AdminConsolePage /></ProtectedRoute>} />

          <Route path="*" element={<Navigate to="/" replace />} />
        </Routes>
      </BrowserRouter>
    </AuthProvider>
    </ErrorBoundary>
  );
};

export default App;
