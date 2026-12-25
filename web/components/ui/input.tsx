import type {
  InputHTMLAttributes,
  SelectHTMLAttributes,
  TableHTMLAttributes,
  HTMLAttributes,
  ThHTMLAttributes,
  TdHTMLAttributes,
} from "react";
import { cn } from "@/lib/utils";

/* Form fields keep the stronger --input border: a field's boundary must reach 3:1 (WCAG 1.4.11). */
const control =
  "h-(--control-height) rounded-md border border-input bg-card px-3 text-sm text-foreground shadow-xs transition-[border-color,box-shadow] duration-(--duration-fast) placeholder:text-muted-foreground disabled:opacity-50";

export function Input({ className, ...props }: InputHTMLAttributes<HTMLInputElement>) {
  return <input className={cn(control, "w-full", className)} {...props} />;
}

export function Select({ className, ...props }: SelectHTMLAttributes<HTMLSelectElement>) {
  return <select className={cn(control, "pr-8", className)} {...props} />;
}

/* Tables: a horizontal scroll wrapper keeps wide tables usable on phones; tabular figures
   line amounts up digit for digit. */
export function Table({ className, ...props }: TableHTMLAttributes<HTMLTableElement>) {
  return (
    <div className="relative -mx-6 overflow-x-auto px-6">
      <table className={cn("w-full border-collapse text-sm tabular-nums", className)} {...props} />
    </div>
  );
}

export function Th({ className, ...props }: ThHTMLAttributes<HTMLTableCellElement>) {
  return (
    <th
      className={cn(
        "border-b px-2.5 py-2 text-left text-xs font-medium tracking-wide whitespace-nowrap text-muted-foreground uppercase first:pl-0 last:pr-0",
        className,
      )}
      {...props}
    />
  );
}

export function Td({ className, ...props }: TdHTMLAttributes<HTMLTableCellElement>) {
  return <td className={cn("border-b px-2.5 py-2.5 align-middle first:pl-0 last:pr-0", className)} {...props} />;
}

type TrProps = HTMLAttributes<HTMLTableRowElement> & {
  /** The row opens something on click: show a pointer and a hover background. */
  interactive?: boolean;
};

export function Tr({ className, interactive = false, ...props }: TrProps) {
  return (
    <tr
      className={cn(
        "transition-colors duration-(--duration-fast)",
        interactive && "cursor-pointer hover:bg-(--table-row-hover)",
        className,
      )}
      {...props}
    />
  );
}
