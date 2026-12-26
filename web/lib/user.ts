// Who is using the screen. There is no login in this demo: the user picks a role in
// the header and every write is sent with that id. The API checks what that role
// may do (approval limits, overrides), so switching roles shows the rules at work.
import { useSyncExternalStore } from "react";

const KEY = "invoiceflow.user";
const EVENT = "invoiceflow:user";
export const DEFAULT_USER = "ap-clerk";

export function getCurrentUser(): string {
  if (typeof window === "undefined") return DEFAULT_USER;
  return window.localStorage.getItem(KEY) || DEFAULT_USER;
}

export function setCurrentUser(id: string) {
  window.localStorage.setItem(KEY, id);
  window.dispatchEvent(new Event(EVENT));
}

function subscribe(onChange: () => void) {
  window.addEventListener(EVENT, onChange);
  window.addEventListener("storage", onChange);
  return () => {
    window.removeEventListener(EVENT, onChange);
    window.removeEventListener("storage", onChange);
  };
}

export function useCurrentUser(): string {
  return useSyncExternalStore(subscribe, getCurrentUser, () => DEFAULT_USER);
}
