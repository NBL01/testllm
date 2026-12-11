import type { Metadata } from "next";
import { LocaleProvider, Topbar } from "./LocaleProvider";
import "./globals.css";

export const metadata: Metadata = {
  title: "LLM Reliability",
  description: "Create evaluation jobs, review failures and traces, and export reliability reports."
};

export default function RootLayout({ children }: { children: React.ReactNode }) {
  return (
    <html lang="en">
      <body>
        <LocaleProvider>
          <Topbar />
          {children}
        </LocaleProvider>
      </body>
    </html>
  );
}
