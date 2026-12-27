"use client";
// Who is signed in, their role, and sign-out. The role comes from the identity
// provider; the API enforces what it allows (approval limits, overrides, ERP syncs).
import { LogOut, UserRound } from "lucide-react";
import { logout } from "@/lib/oidc";
import { ROLE_LABEL, useSession } from "@/lib/session";
import { Button } from "./ui/button";

export function AccountMenu() {
  const { me } = useSession();
  if (!me) return null;
  return (
    <div className="flex items-center gap-2 text-sm">
      <UserRound className="size-4 text-muted-foreground" aria-hidden />
      <span className="hidden sm:inline">
        <span className="font-medium text-foreground">{me.name}</span>
        <span className="text-muted-foreground"> · {ROLE_LABEL[me.role] ?? me.role}</span>
      </span>
      <Button variant="ghost" size="sm" onClick={() => logout()} aria-label={`Sign out ${me.name}`}>
        <LogOut className="size-4" aria-hidden />
        <span className="sr-only sm:not-sr-only">Sign out</span>
      </Button>
    </div>
  );
}
