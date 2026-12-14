import type { Metadata } from "next";
import "./globals.css";
import { Providers } from "@/components/providers";
import { NavShell } from "@/components/nav-shell";

export const metadata: Metadata = {
  title: "Autonomous SRE & Incident Response Agent",
  description: "Simulated local incident detection, investigation, RAG, approval, and verification dashboard.",
};

export default function RootLayout({ children }: { children: React.ReactNode }) {
  return (
    <html lang="en">
      <body>
        <Providers>
          <NavShell>{children}</NavShell>
        </Providers>
      </body>
    </html>
  );
}
