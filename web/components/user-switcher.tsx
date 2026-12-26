"use client";
// "Acting as": picks which user the UI acts for. Roles differ in what they may
// approve, so this is how the approval rules can be seen without a login system.
import { UserRound } from "lucide-react";
import { useEffect, useState } from "react";
import { api } from "@/lib/api";
import type { AppUser } from "@/lib/types";
import { setCurrentUser, useCurrentUser } from "@/lib/user";

const FALLBACK: AppUser[] = [
  { id: "ap-clerk", name: "AP clerk", role: "clerk", approval_limit: null },
  { id: "finance-manager", name: "Finance manager", role: "manager", approval_limit: null },
];

export function UserSwitcher() {
  const current = useCurrentUser();
  const [users, setUsers] = useState<AppUser[]>(FALLBACK);

  useEffect(() => {
    api
      .users()
      .then((u) => setUsers(u.users))
      .catch(() => {}); // the pages already explain an unreachable API
  }, []);

  return (
    <label className="flex items-center gap-1.5 text-sm text-muted-foreground">
      <UserRound className="size-4" aria-hidden />
      <span className="sr-only sm:not-sr-only">Acting as</span>
      <select
        value={current}
        onChange={(e) => setCurrentUser(e.target.value)}
        className="h-(--control-height-sm) rounded-md border border-input bg-card px-2 text-sm text-foreground"
        aria-label="Acting as"
      >
        {users.map((u) => (
          <option key={u.id} value={u.id}>
            {u.name}
          </option>
        ))}
      </select>
    </label>
  );
}
