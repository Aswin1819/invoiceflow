"use client";
// Who is signed in. <SessionProvider> wraps the app; <AuthGate> around the page
// content shows a sign-in screen instead of the page when there is no valid access
// token. The API is the judge of the token (GET /api/me), so an expired or forged
// one also lands on the sign-in screen.
import { LogIn } from "lucide-react";
import { usePathname } from "next/navigation";
import { createContext, useCallback, useContext, useEffect, useState } from "react";
import { Button } from "@/components/ui/button";
import { Card } from "@/components/ui/card";
import { api, ApiError, SIGNED_OUT_EVENT } from "./api";
import { getAccessToken, login } from "./oidc";
import type { Me } from "./types";

type Session = { status: "loading" | "signed-out" | "signed-in"; me: Me | null; error: string | null };

const SessionContext = createContext<Session>({ status: "loading", me: null, error: null });

export function useSession(): Session {
  return useContext(SessionContext);
}

export const ROLE_LABEL: Record<string, string> = {
  clerk: "AP clerk",
  ap_manager: "Finance manager",
  admin: "Administrator",
};

export function SessionProvider({ children }: { children: React.ReactNode }) {
  const pathname = usePathname();
  const [session, setSession] = useState<Session>({ status: "loading", me: null, error: null });

  const refresh = useCallback(() => {
    // No token: signed out without asking the API (a 401 from it would fire the
    // signed-out event again). Either way the state is set when the promise settles.
    const check = getAccessToken() ? api.me() : Promise.reject(new ApiError("signed out", 401));
    check
      .then((me) => setSession({ status: "signed-in", me, error: null }))
      .catch((e: Error) =>
        setSession({
          status: "signed-out",
          me: null,
          // A 401 is just "sign in again"; anything else (API down, no role) is worth showing.
          error: e instanceof ApiError && e.status === 401 ? null : e.message,
        }),
      );
  }, []);

  useEffect(() => {
    if (pathname === "/callback") return; // the callback page finishes sign-in, then navigates
    refresh();
    window.addEventListener(SIGNED_OUT_EVENT, refresh);
    return () => window.removeEventListener(SIGNED_OUT_EVENT, refresh);
  }, [pathname, refresh]);

  return <SessionContext.Provider value={session}>{children}</SessionContext.Provider>;
}

export function AuthGate({ children }: { children: React.ReactNode }) {
  const pathname = usePathname();
  const session = useSession();
  if (pathname === "/callback" || session.status === "signed-in") return <>{children}</>;
  return <SignInScreen session={session} />;
}

function SignInScreen({ session }: { session: Session }) {
  const [error, setError] = useState<string | null>(null);
  if (session.status === "loading") {
    return <p className="text-sm text-muted-foreground">Checking your sign-in…</p>;
  }
  return (
    <Card className="mx-auto mt-12 max-w-md p-8 text-center">
      <h1 className="text-2xl font-semibold">Sign in to InvoiceFlow+</h1>
      <p className="mt-2 text-sm text-muted-foreground">
        Invoices are financial records, so every page needs a signed-in user. Your role decides what you can approve.
      </p>
      {(session.error || error) && (
        <p role="alert" className="mt-4 text-sm text-danger">
          {session.error || error}
        </p>
      )}
      <Button
        variant="primary"
        className="mt-6 w-full"
        onClick={() => login().catch((e: Error) => setError(`Cannot reach the sign-in service: ${e.message}`))}
      >
        <LogIn className="size-4" aria-hidden />
        Sign in
      </Button>
    </Card>
  );
}
