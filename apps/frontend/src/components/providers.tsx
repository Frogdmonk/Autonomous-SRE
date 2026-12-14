"use client";

import React, { createContext, useCallback, useContext, useEffect, useState } from "react";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { AlertTriangle, CheckCircle2, Info, X, XCircle } from "lucide-react";
import { api, setActiveAuthToken } from "@/lib/api";

export type OperatorRole = "admin" | "approver" | "viewer";

interface OperatorContextValue {
  operator: string;
  role: OperatorRole;
  tenantId: string;
  jwtToken: string | null;
  isAuthenticated: boolean;
  setOperator: (name: string) => void;
  switchOperator: (username: string) => Promise<void>;
}

const OperatorContext = createContext<OperatorContextValue>({
  operator: "alice.sre",
  role: "admin",
  tenantId: "platform",
  jwtToken: null,
  isAuthenticated: false,
  setOperator: () => {},
  switchOperator: async () => {},
});

export function useOperator() {
  return useContext(OperatorContext);
}

export interface ToastItem {
  id: string;
  tone: "success" | "error" | "warning" | "info";
  title: string;
  description?: string;
}

interface ToastContextValue {
  pushToast: (toast: Omit<ToastItem, "id">) => void;
  dismissToast: (id: string) => void;
}

const ToastContext = createContext<ToastContextValue>({
  pushToast: () => {},
  dismissToast: () => {},
});

export function useToast() {
  return useContext(ToastContext);
}

const STORAGE_KEY = "sre_operator_session_v2";

export function Providers({ children }: { children: React.ReactNode }) {
  const [queryClient] = useState(
    () =>
      new QueryClient({
        defaultOptions: {
          queries: {
            retry: 1,
            refetchOnWindowFocus: false,
          },
        },
      }),
  );

  const [operator, setOperatorState] = useState("alice.sre");
  const [role, setRole] = useState<OperatorRole>("admin");
  const [tenantId, setTenantId] = useState("platform");
  const [jwtToken, setJwtToken] = useState<string | null>(null);
  const [toasts, setToasts] = useState<ToastItem[]>([]);

  const dismissToast = useCallback((id: string) => {
    setToasts((prev) => prev.filter((t) => t.id !== id));
  }, []);

  const pushToast = useCallback(
    (toast: Omit<ToastItem, "id">) => {
      const id = `${Date.now()}-${Math.random().toString(36).slice(2, 7)}`;
      setToasts((prev) => [...prev.slice(-3), { id, ...toast }]);
      window.setTimeout(() => {
        setToasts((prev) => prev.filter((t) => t.id !== id));
      }, 4800);
    },
    [],
  );

  const switchOperator = useCallback(
    async (username: string) => {
      const clean = username.trim() || "alice.sre";
      try {
        const res = await api.issueOperatorToken(clean);
        const nextRole = (
          res.role === "admin" || res.role === "viewer" ? res.role : "approver"
        ) as OperatorRole;
        setOperatorState(res.username);
        setRole(nextRole);
        setTenantId(res.tenant_id || "default");
        setJwtToken(res.access_token);
        setActiveAuthToken(res.access_token);
        window.localStorage.setItem(
          STORAGE_KEY,
          JSON.stringify({
            operator: res.username,
            role: nextRole,
            tenantId: res.tenant_id || "default",
            jwtToken: res.access_token,
          }),
        );
      } catch {
        // Fallback header-only identity when issuing custom unseeded names
        setOperatorState(clean);
        setRole("approver");
        setTenantId("default");
        setJwtToken(null);
        setActiveAuthToken(null);
        window.localStorage.setItem(
          STORAGE_KEY,
          JSON.stringify({ operator: clean, role: "approver", tenantId: "default", jwtToken: null }),
        );
      }
    },
    [],
  );

  useEffect(() => {
    let active = true;
    const raw = window.localStorage.getItem(STORAGE_KEY);
    if (raw) {
      try {
        const parsed = JSON.parse(raw) as {
          operator?: string;
          role?: OperatorRole;
          tenantId?: string;
          jwtToken?: string | null;
        };
        if (parsed.operator && active) {
          setOperatorState(parsed.operator);
          setRole(parsed.role || "approver");
          setTenantId(parsed.tenantId || "default");
          if (parsed.jwtToken) {
            setJwtToken(parsed.jwtToken);
            setActiveAuthToken(parsed.jwtToken);
            return;
          }
          void switchOperator(parsed.operator);
          return;
        }
      } catch {
        // ignore invalid stored session
      }
    }
    void switchOperator("alice.sre");
    return () => {
      active = false;
    };
  }, [switchOperator]);

  const setOperator = (name: string) => {
    setOperatorState(name);
    window.localStorage.setItem("sre_operator_name", name);
  };

  return (
    <QueryClientProvider client={queryClient}>
      <OperatorContext.Provider
        value={{
          operator,
          role,
          tenantId,
          jwtToken,
          isAuthenticated: Boolean(jwtToken),
          setOperator,
          switchOperator,
        }}
      >
        <ToastContext.Provider value={{ pushToast, dismissToast }}>
          {children}

          {/* Global Frosted Toast Viewport */}
          {toasts.length > 0 && (
            <div
              aria-live="polite"
              className="pointer-events-none fixed right-5 bottom-5 z-[100] flex w-full max-w-sm flex-col gap-2.5"
            >
              {toasts.map((t) => {
                const icon =
                  t.tone === "success" ? (
                    <CheckCircle2 className="h-4 w-4 shrink-0 text-[#30D158]" />
                  ) : t.tone === "error" ? (
                    <XCircle className="h-4 w-4 shrink-0 text-[#FF453A]" />
                  ) : t.tone === "warning" ? (
                    <AlertTriangle className="h-4 w-4 shrink-0 text-[#FF9F0A]" />
                  ) : (
                    <Info className="h-4 w-4 shrink-0 text-[#0A84FF]" />
                  );
                const border =
                  t.tone === "success"
                    ? "border-[#30D158]/35"
                    : t.tone === "error"
                      ? "border-[#FF453A]/40"
                      : t.tone === "warning"
                        ? "border-[#FF9F0A]/40"
                        : "border-[#0A84FF]/35";
                return (
                  <div
                    key={t.id}
                    className={`pointer-events-auto animate-fade-in-up flex items-start justify-between gap-3 rounded-[12px] border ${border} bg-[#141417]/95 p-3.5 shadow-[0_18px_45px_rgba(0,0,0,0.75)] backdrop-blur-2xl`}
                  >
                    <div className="flex items-start gap-2.5 min-w-0">
                      <div className="mt-0.5">{icon}</div>
                      <div className="min-w-0">
                        <div className="text-xs font-semibold text-white">{t.title}</div>
                        {t.description && (
                          <div className="mt-0.5 text-[11.5px] leading-snug text-zinc-400">
                            {t.description}
                          </div>
                        )}
                      </div>
                    </div>
                    <button
                      type="button"
                      onClick={() => dismissToast(t.id)}
                      className="rounded-lg p-1 text-zinc-500 transition hover:bg-white/[0.08] hover:text-white"
                      aria-label="Dismiss notification"
                    >
                      <X className="h-3.5 w-3.5" />
                    </button>
                  </div>
                );
              })}
            </div>
          )}
        </ToastContext.Provider>
      </OperatorContext.Provider>
    </QueryClientProvider>
  );
}
