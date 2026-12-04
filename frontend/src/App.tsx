import { useState } from "react";
import { BrowserRouter, Navigate, Route, Routes, useLocation } from "react-router-dom";

import { Layout } from "./app/Layout";
import { SetPassword } from "./app/SetPassword";
import { SignIn } from "./app/SignIn";
import { Unsubscribe } from "./app/Unsubscribe";
import { Loading } from "./components/ui";
import type { Role } from "./lib/api/types";
import { AuthProvider, useAuth } from "./lib/auth";
import { DepartmentDashboard } from "./pages/department/DepartmentDashboard";
import { PlatformDashboard } from "./pages/platform/PlatformDashboard";
import { ProfessorDashboard } from "./pages/professor/ProfessorDashboard";
import { keepAskFromAddress } from "./pages/reports/AskAnalyst";
import { UserDashboard } from "./pages/user/UserDashboard";

/** Each role's home page. The view switch (D21) moves between them. */
const HOME: Record<Role, string> = {
  user: "/me", professor: "/professor", department_admin: "/department", platform_admin: "/platform",
};

function Guard({ role, children }: { role: Role; children: JSX.Element }) {
  const { me, view } = useAuth();
  if (!me || !view) return <Navigate to="/" replace />;
  if (!me.roles.includes(role)) return <Navigate to={HOME[view]} replace />; // never show a view you don't hold
  if (view !== role) return <Navigate to={HOME[view]} replace />;
  return <Layout>{children}</Layout>;
}

function Routed() {
  const { me, loading, view, passwordSetup } = useAuth();
  const { pathname } = useLocation();
  // The unsubscribe link from a weekly email (task 10): works signed in or not.
  if (pathname === "/unsubscribe") return <Unsubscribe />;
  if (loading) {
    return (
      <main className="signin">
        <Loading what="your account" />
      </main>
    );
  }
  if (!me || !view) {
    // Signed out (or not yet signed in): the address says so too, not /me or /professor.
    // Nothing is lost: after signing in, everyone lands on their own dashboard anyway.
    if (pathname !== "/") return <Navigate to="/" replace />;
    return <SignIn />;
  }
  // Opened from an invite or reset email: a password first, then the dashboard.
  if (passwordSetup) return <SetPassword />;
  return (
    <Routes>
      <Route path="/me" element={<Guard role="user"><UserDashboard /></Guard>} />
      <Route path="/professor" element={<Guard role="professor"><ProfessorDashboard /></Guard>} />
      <Route path="/department" element={<Guard role="department_admin"><DepartmentDashboard /></Guard>} />
      <Route path="/platform" element={<Guard role="platform_admin"><PlatformDashboard /></Guard>} />
      <Route path="*" element={<Navigate to={HOME[view]} replace />} />
    </Routes>
  );
}

export function App() {
  useState(keepAskFromAddress); // once, as the app opens: a question from a weekly email's link
  return (
    <AuthProvider>
      <BrowserRouter future={{ v7_startTransition: true, v7_relativeSplatPath: true }}>
        <Routed />
      </BrowserRouter>
    </AuthProvider>
  );
}