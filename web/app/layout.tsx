import "@fontsource-variable/inter";
import type { Metadata, Viewport } from "next";
import { AppHeader } from "@/components/app-header";
import { THEME_SCRIPT } from "@/components/theme-toggle";
import { AuthGate, SessionProvider } from "@/lib/session";
import "./globals.css";

export const metadata: Metadata = {
  title: { default: "InvoiceFlow+", template: "%s · InvoiceFlow+" },
  description: "Invoice automation for finance teams: extract, check, match, approve and export.",
};

export const viewport: Viewport = {
  themeColor: [
    // Browser UI colour must be a literal; these mirror --background (slate-50 / slate-950).
    { media: "(prefers-color-scheme: light)", color: "#f8fafc" },
    { media: "(prefers-color-scheme: dark)", color: "#020617" },
  ],
};

export default function RootLayout({ children }: { children: React.ReactNode }) {
  return (
    // The theme script adds `dark` before hydration, so the class differs from the server HTML.
    <html lang="en" suppressHydrationWarning>
      <head>
        <script dangerouslySetInnerHTML={{ __html: THEME_SCRIPT }} />
      </head>
      <body className="min-h-dvh">
        <a
          href="#main"
          className="sr-only focus:not-sr-only focus:fixed focus:top-2 focus:left-2 focus:z-50 focus:rounded-md focus:bg-card focus:px-3 focus:py-2"
        >
          Skip to content
        </a>
        <SessionProvider>
          <AppHeader />
          <main id="main" className="mx-auto max-w-7xl px-4 py-8 sm:px-6 lg:px-8">
            <AuthGate>{children}</AuthGate>
          </main>
        </SessionProvider>
      </body>
    </html>
  );
}
