"use client";
// Document images are invoices, so the API serves them only with an access token,
// which a plain <img src> cannot send. This fetches the image and hands back a
// temporary object URL (revoked when the component goes away or the path changes).
import { useEffect, useState } from "react";
import { fetchImage } from "./api";

export function useAuthedImage(path: string | null): string | null {
  const [url, setUrl] = useState<string | null>(null);
  useEffect(() => {
    if (!path) return;
    let current: string | null = null;
    let cancelled = false;
    fetchImage(path)
      .then((u) => {
        if (cancelled) URL.revokeObjectURL(u);
        else setUrl((current = u));
      })
      .catch(() => setUrl(null));
    return () => {
      cancelled = true;
      if (current) URL.revokeObjectURL(current);
    };
  }, [path]);
  return url;
}
