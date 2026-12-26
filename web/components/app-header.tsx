"use client";
import * as Dialog from "@radix-ui/react-dialog";
import { FileCheck2, Menu, X } from "lucide-react";
import Link from "next/link";
import { usePathname } from "next/navigation";
import { useState } from "react";
import { Button } from "@/components/ui/button";
import { cn } from "@/lib/utils";
import { ThemeToggle } from "./theme-toggle";
import { UserSwitcher } from "./user-switcher";

const LINKS = [
  { href: "/", label: "Dashboard" },
  { href: "/upload", label: "Add invoices" },
  { href: "/review", label: "Review queue" },
  { href: "/exports", label: "Exports" },
];

function isActive(pathname: string, href: string) {
  return href === "/" ? pathname === "/" : pathname.startsWith(href);
}

function Logo() {
  return (
    <Link href="/" className="flex items-center gap-2 rounded-md font-semibold tracking-tight">
      <span className="flex size-8 items-center justify-center rounded-lg bg-primary text-primary-foreground shadow-sm">
        <FileCheck2 className="size-4.5" aria-hidden />
      </span>
      <span>
        InvoiceFlow<span className="text-primary">+</span>
      </span>
    </Link>
  );
}

export function AppHeader() {
  const pathname = usePathname();
  const [open, setOpen] = useState(false);

  const nav = (onNavigate?: () => void, vertical = false) =>
    LINKS.map((l) => {
      const active = isActive(pathname, l.href);
      return (
        <Link
          key={l.href}
          href={l.href}
          onClick={onNavigate}
          aria-current={active ? "page" : undefined}
          className={cn(
            "rounded-md px-3 py-2 text-sm font-medium transition-colors",
            vertical && "py-3 text-base",
            active ? "bg-primary-soft text-primary" : "text-muted-foreground hover:bg-muted hover:text-foreground",
          )}
        >
          {l.label}
        </Link>
      );
    });

  return (
    <header className="sticky top-0 z-40 border-b bg-card/85 backdrop-blur supports-[backdrop-filter]:bg-card/70">
      <div className="mx-auto flex h-16 max-w-7xl items-center gap-6 px-4 sm:px-6 lg:px-8">
        <Logo />
        <nav aria-label="Main" className="hidden items-center gap-1 md:flex">
          {nav()}
        </nav>
        <div className="ml-auto flex items-center gap-1">
          <UserSwitcher />
          <ThemeToggle />
          <Dialog.Root open={open} onOpenChange={setOpen}>
            <Dialog.Trigger asChild>
              <Button variant="ghost" size="icon" className="md:hidden" aria-label="Open menu">
                <Menu />
              </Button>
            </Dialog.Trigger>
            <Dialog.Portal>
              <Dialog.Overlay className="fixed inset-0 z-50 bg-overlay" />
              <Dialog.Content className="fixed inset-y-0 right-0 z-50 flex w-72 flex-col gap-2 border-l bg-card p-4 shadow-xl">
                <div className="mb-2 flex items-center justify-between">
                  <Dialog.Title asChild>
                    <span className="font-semibold">Menu</span>
                  </Dialog.Title>
                  <Dialog.Close asChild>
                    <Button variant="ghost" size="icon" aria-label="Close menu">
                      <X />
                    </Button>
                  </Dialog.Close>
                </div>
                <Dialog.Description className="sr-only">Go to a section of InvoiceFlow+</Dialog.Description>
                <nav aria-label="Mobile" className="flex flex-col gap-1">
                  {nav(() => setOpen(false), true)}
                </nav>
              </Dialog.Content>
            </Dialog.Portal>
          </Dialog.Root>
        </div>
      </div>
    </header>
  );
}

export function PageHeader({
  title,
  description,
  action,
}: {
  title: string;
  description?: string;
  action?: React.ReactNode;
}) {
  return (
    <div className="mb-8 flex flex-col gap-4 sm:flex-row sm:items-end">
      <div className="min-w-0 flex-1">
        <h1 className="text-2xl font-semibold tracking-tight sm:text-3xl">{title}</h1>
        {description && <p className="mt-2 max-w-2xl text-muted-foreground">{description}</p>}
      </div>
      {action}
    </div>
  );
}
