"use client";

import React, { createContext, useContext, useEffect, useState } from "react";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";

interface OperatorContextValue {
  operator: string;
  setOperator: (name: string) => void;
}

const OperatorContext = createContext<OperatorContextValue>({
  operator: "sre-operator",
  setOperator: () => {},
});

export function useOperator() {
  return useContext(OperatorContext);
}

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
  const [operator, setOperatorState] = useState("sre-operator");

  useEffect(() => {
    const saved = window.localStorage.getItem("sre_operator_name");
    if (saved) setOperatorState(saved);
  }, []);

  const setOperator = (name: string) => {
    setOperatorState(name);
    window.localStorage.setItem("sre_operator_name", name);
  };

  return (
    <QueryClientProvider client={queryClient}>
      <OperatorContext.Provider value={{ operator, setOperator }}>
        {children}
      </OperatorContext.Provider>
    </QueryClientProvider>
  );
}
