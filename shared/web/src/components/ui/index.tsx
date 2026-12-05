/* shadcn/ui-style primitives (Radix + Tailwind + cva), kept in one module for this prototype. */
import * as React from "react";
import { Slot } from "@radix-ui/react-slot";
import * as DialogPrimitive from "@radix-ui/react-dialog";
import * as TabsPrimitive from "@radix-ui/react-tabs";
import * as SwitchPrimitive from "@radix-ui/react-switch";
import * as TooltipPrimitive from "@radix-ui/react-tooltip";
import * as CollapsiblePrimitive from "@radix-ui/react-collapsible";
import * as LabelPrimitive from "@radix-ui/react-label";
import { cva, type VariantProps } from "class-variance-authority";
import { ChevronDown, Info, X } from "lucide-react";
import { cn } from "@shared/lib/utils";

/* ---------------------------------------------------------------- Button */
const buttonVariants = cva(
  "inline-flex items-center justify-center gap-1.5 whitespace-nowrap rounded-md text-[13px] font-medium transition-colors focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-ring/50 disabled:pointer-events-none disabled:opacity-50 [&_svg]:size-4 [&_svg]:shrink-0 cursor-pointer",
  {
    variants: {
      variant: {
        default: "bg-primary text-primary-foreground hover:bg-blue-800 shadow-sm",
        secondary: "bg-secondary text-secondary-foreground hover:bg-slate-200 border border-border",
        outline: "border border-input bg-white hover:bg-muted",
        ghost: "hover:bg-muted text-slate-700",
        destructive: "bg-destructive text-white hover:bg-red-700",
        link: "text-primary underline-offset-4 hover:underline px-0",
      },
      size: { default: "h-8 px-3", sm: "h-7 px-2.5 text-xs", lg: "h-10 px-4", icon: "h-8 w-8", "icon-sm": "h-7 w-7" },
    },
    defaultVariants: { variant: "default", size: "default" },
  },
);

export interface ButtonProps extends React.ButtonHTMLAttributes<HTMLButtonElement>, VariantProps<typeof buttonVariants> {
  asChild?: boolean;
}
export const Button = React.forwardRef<HTMLButtonElement, ButtonProps>(({ className, variant, size, asChild, ...props }, ref) => {
  const Comp = asChild ? Slot : "button";
  return <Comp ref={ref} className={cn(buttonVariants({ variant, size }), className)} {...props} />;
});
Button.displayName = "Button";

/* ---------------------------------------------------------------- Card */
export function Card({ className, ...p }: React.HTMLAttributes<HTMLDivElement>) {
  return <div className={cn("rounded-lg border bg-card shadow-[var(--shadow-card)]", className)} {...p} />;
}
export function CardHeader({ className, ...p }: React.HTMLAttributes<HTMLDivElement>) {
  return <div className={cn("flex items-start justify-between gap-3 px-4 pt-3.5 pb-2", className)} {...p} />;
}
export function CardTitle({ className, ...p }: React.HTMLAttributes<HTMLHeadingElement>) {
  return <h3 className={cn("text-[13px] font-semibold text-slate-800", className)} {...p} />;
}
export function CardDescription({ className, ...p }: React.HTMLAttributes<HTMLParagraphElement>) {
  return <p className={cn("text-xs text-muted-foreground", className)} {...p} />;
}
export function CardContent({ className, ...p }: React.HTMLAttributes<HTMLDivElement>) {
  return <div className={cn("px-4 pb-4", className)} {...p} />;
}

/* ---------------------------------------------------------------- Badge */
const badgeVariants = cva("inline-flex items-center gap-1 rounded-md border px-1.5 py-0.5 text-[11px] font-medium leading-none whitespace-nowrap", {
  variants: {
    variant: {
      default: "border-transparent bg-slate-900 text-white",
      secondary: "border-transparent bg-slate-100 text-slate-700",
      outline: "text-slate-700 bg-white",
      blue: "border-blue-200 bg-blue-50 text-blue-700",
      green: "border-green-200 bg-green-50 text-green-700",
      amber: "border-amber-200 bg-amber-50 text-amber-800",
      red: "border-red-200 bg-red-50 text-red-700",
      orange: "border-orange-200 bg-orange-50 text-orange-700",
      violet: "border-violet-200 bg-violet-50 text-violet-700",
    },
  },
  defaultVariants: { variant: "secondary" },
});
export function Badge({ className, variant, ...p }: React.HTMLAttributes<HTMLSpanElement> & VariantProps<typeof badgeVariants>) {
  return <span className={cn(badgeVariants({ variant }), className)} {...p} />;
}

/* ---------------------------------------------------------------- Inputs */
export const Input = React.forwardRef<HTMLInputElement, React.InputHTMLAttributes<HTMLInputElement>>(({ className, ...p }, ref) => (
  <input
    ref={ref}
    className={cn(
      "flex h-8 w-full rounded-md border border-input bg-white px-2.5 text-[13px] placeholder:text-slate-400 focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-ring/40 disabled:opacity-60",
      className,
    )}
    {...p}
  />
));
Input.displayName = "Input";

export const Textarea = React.forwardRef<HTMLTextAreaElement, React.TextareaHTMLAttributes<HTMLTextAreaElement>>(({ className, ...p }, ref) => (
  <textarea
    ref={ref}
    className={cn(
      "flex min-h-16 w-full rounded-md border border-input bg-white px-2.5 py-1.5 text-[13px] placeholder:text-slate-400 focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-ring/40",
      className,
    )}
    {...p}
  />
));
Textarea.displayName = "Textarea";

export const NativeSelect = React.forwardRef<HTMLSelectElement, React.SelectHTMLAttributes<HTMLSelectElement>>(({ className, children, ...p }, ref) => (
  <div className="relative">
    <select
      ref={ref}
      className={cn(
        "h-8 w-full appearance-none rounded-md border border-input bg-white pl-2.5 pr-7 text-[13px] focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-ring/40",
        className,
      )}
      {...p}
    >
      {children}
    </select>
    <ChevronDown className="pointer-events-none absolute right-2 top-2 size-4 text-slate-400" />
  </div>
));
NativeSelect.displayName = "NativeSelect";

export function Label({ className, ...p }: React.ComponentProps<typeof LabelPrimitive.Root>) {
  return <LabelPrimitive.Root className={cn("text-xs font-medium text-slate-700", className)} {...p} />;
}

/** Explanations for form fields, looked up by field label. Admin pages provide one per form, so every field that
 *  configures the platform carries an info icon saying what it means and what to enter. */
export type FieldHelpMap = Record<string, React.ReactNode>;
const FieldHelpContext = React.createContext<FieldHelpMap>({});
export function FieldHelpProvider({ help, children }: { help: FieldHelpMap; children: React.ReactNode }) {
  const outer = React.useContext(FieldHelpContext);
  const merged = React.useMemo(() => ({ ...outer, ...help }), [outer, help]);
  return <FieldHelpContext.Provider value={merged}>{children}</FieldHelpContext.Provider>;
}
export function useFieldHelp(label: string): React.ReactNode | undefined {
  return React.useContext(FieldHelpContext)[label];
}

/** A small info icon that explains a field on hover or keyboard focus. */
export function InfoTip({ content, label }: { content: React.ReactNode; label: string }) {
  return (
    <Tip content={<div className="max-w-[18rem] whitespace-normal leading-snug">{content}</div>}>
      <button type="button" aria-label={`About ${label}`} data-testid="field-info"
        className="inline-flex size-4 shrink-0 cursor-help items-center justify-center rounded-full text-slate-400 hover:text-blue-600 focus:text-blue-600 focus:outline-none focus-visible:ring-2 focus-visible:ring-blue-300">
        <Info className="size-3.5" />
      </button>
    </Tip>
  );
}

/** A label with its info icon (explicit `info`, else the page's help for this label). */
export function LabelWithInfo({ label, info, htmlFor, className }: { label: React.ReactNode; info?: React.ReactNode; htmlFor?: string; className?: string }) {
  const fromPage = useFieldHelp(typeof label === "string" ? label : "");
  const text = info ?? fromPage;
  return (
    <div className={cn("flex items-center gap-1", className)}>
      <Label htmlFor={htmlFor}>{label}</Label>
      {text ? <InfoTip content={text} label={typeof label === "string" ? label : "this field"} /> : null}
    </div>
  );
}

export function Field({ label, hint, info, children, className }: { label: string; hint?: string; info?: React.ReactNode; children: React.ReactNode; className?: string }) {
  // Associate the label with a single form control child so it is announced and clickable (and findable by label).
  const autoId = React.useId();
  let control = children;
  let htmlFor: string | undefined;
  const only = React.Children.toArray(children);
  if (only.length === 1 && React.isValidElement(only[0])) {
    const el = only[0] as React.ReactElement<{ id?: string }>;
    const isControl = typeof el.type !== "string" || ["input", "select", "textarea"].includes(el.type);
    if (isControl) {
      htmlFor = el.props.id ?? autoId;
      control = el.props.id ? el : React.cloneElement(el, { id: autoId });
    }
  }
  return (
    <div className={cn("space-y-1", className)}>
      <LabelWithInfo label={label} info={info} htmlFor={htmlFor} />
      {control}
      {hint && <p className="text-[11px] text-muted-foreground">{hint}</p>}
    </div>
  );
}

/* ---------------------------------------------------------------- Switch */
export function Switch({ className, ...p }: React.ComponentProps<typeof SwitchPrimitive.Root>) {
  return (
    <SwitchPrimitive.Root
      className={cn(
        "peer inline-flex h-5 w-9 shrink-0 cursor-pointer items-center rounded-full border-2 border-transparent transition-colors data-[state=checked]:bg-primary data-[state=unchecked]:bg-slate-300",
        className,
      )}
      {...p}
    >
      <SwitchPrimitive.Thumb className="pointer-events-none block h-4 w-4 rounded-full bg-white shadow transition-transform data-[state=checked]:translate-x-4 data-[state=unchecked]:translate-x-0" />
    </SwitchPrimitive.Root>
  );
}

/* ---------------------------------------------------------------- Tabs */
export const Tabs = TabsPrimitive.Root;
export function TabsList({ className, ...p }: React.ComponentProps<typeof TabsPrimitive.List>) {
  return <TabsPrimitive.List className={cn("inline-flex h-8 items-center rounded-md bg-slate-100 p-0.5 text-slate-600", className)} {...p} />;
}
export function TabsTrigger({ className, ...p }: React.ComponentProps<typeof TabsPrimitive.Trigger>) {
  return (
    <TabsPrimitive.Trigger
      className={cn(
        "inline-flex items-center gap-1.5 rounded-[5px] px-2.5 py-1 text-xs font-medium transition-all data-[state=active]:bg-white data-[state=active]:text-slate-900 data-[state=active]:shadow-sm cursor-pointer [&_svg]:size-3.5",
        className,
      )}
      {...p}
    />
  );
}
export function TabsContent({ className, ...p }: React.ComponentProps<typeof TabsPrimitive.Content>) {
  return <TabsPrimitive.Content className={cn("mt-3 focus-visible:outline-none", className)} {...p} />;
}

/* ---------------------------------------------------------------- Dialog */
export const Dialog = DialogPrimitive.Root;
export const DialogTrigger = DialogPrimitive.Trigger;
export const DialogClose = DialogPrimitive.Close;
export function DialogContent({ className, children, wide, ...p }: React.ComponentProps<typeof DialogPrimitive.Content> & { wide?: boolean }) {
  return (
    <DialogPrimitive.Portal>
      <DialogPrimitive.Overlay className="fixed inset-0 z-50 bg-slate-950/40 backdrop-blur-[1px]" />
      <DialogPrimitive.Content
        className={cn(
          "fixed left-1/2 top-1/2 z-50 max-h-[90vh] w-[calc(100%-2rem)] -translate-x-1/2 -translate-y-1/2 overflow-y-auto rounded-lg border bg-white p-5 shadow-xl scrollbar-thin",
          wide ? "max-w-4xl" : "max-w-lg",
          className,
        )}
        {...p}
      >
        {children}
        <DialogPrimitive.Close className="absolute right-3 top-3 rounded p-1 text-slate-400 hover:bg-slate-100 hover:text-slate-700 cursor-pointer">
          <X className="size-4" />
        </DialogPrimitive.Close>
      </DialogPrimitive.Content>
    </DialogPrimitive.Portal>
  );
}
export function DialogHeader({ className, ...p }: React.HTMLAttributes<HTMLDivElement>) {
  return <div className={cn("mb-4 space-y-1 pr-6", className)} {...p} />;
}
export function DialogTitle({ className, ...p }: React.ComponentProps<typeof DialogPrimitive.Title>) {
  return <DialogPrimitive.Title className={cn("text-base font-semibold", className)} {...p} />;
}
export function DialogDescription({ className, ...p }: React.ComponentProps<typeof DialogPrimitive.Description>) {
  return <DialogPrimitive.Description className={cn("text-xs text-muted-foreground", className)} {...p} />;
}
export function DialogFooter({ className, ...p }: React.HTMLAttributes<HTMLDivElement>) {
  return <div className={cn("mt-5 flex justify-end gap-2", className)} {...p} />;
}

/* ---------------------------------------------------------------- Tooltip */
export const TooltipProvider = TooltipPrimitive.Provider;
export function Tip({ content, children, side = "top" }: { content: React.ReactNode; children: React.ReactNode; side?: "top" | "right" | "bottom" | "left" }) {
  return (
    <TooltipPrimitive.Root delayDuration={200}>
      <TooltipPrimitive.Trigger asChild>{children}</TooltipPrimitive.Trigger>
      <TooltipPrimitive.Portal>
        <TooltipPrimitive.Content side={side} sideOffset={6} className="z-50 max-w-xs rounded-md bg-slate-900 px-2 py-1 text-[11px] text-white shadow">
          {content}
        </TooltipPrimitive.Content>
      </TooltipPrimitive.Portal>
    </TooltipPrimitive.Root>
  );
}

/* ---------------------------------------------------------------- Collapsible section */
export function Section({ title, icon, children, defaultOpen = false, count }: { title: string; icon?: React.ReactNode; children: React.ReactNode; defaultOpen?: boolean; count?: number | string }) {
  const [open, setOpen] = React.useState(defaultOpen);
  return (
    <CollapsiblePrimitive.Root open={open} onOpenChange={setOpen} className="border-t first:border-t-0">
      <CollapsiblePrimitive.Trigger className="flex w-full items-center gap-2 py-2 text-left text-xs font-medium text-slate-700 hover:text-slate-950 cursor-pointer">
        <ChevronDown className={cn("size-3.5 text-slate-400 transition-transform", !open && "-rotate-90")} />
        {icon}
        <span>{title}</span>
        {count !== undefined && <span className="text-slate-400 font-normal">({count})</span>}
      </CollapsiblePrimitive.Trigger>
      <CollapsiblePrimitive.Content className="pb-3 pl-5">{children}</CollapsiblePrimitive.Content>
    </CollapsiblePrimitive.Root>
  );
}

/* ---------------------------------------------------------------- Table */
export function Table({ className, ...p }: React.HTMLAttributes<HTMLTableElement>) {
  return (
    <div className="w-full overflow-auto scrollbar-thin">
      <table className={cn("w-full caption-bottom text-[12.5px]", className)} {...p} />
    </div>
  );
}
export function THead({ className, ...p }: React.HTMLAttributes<HTMLTableSectionElement>) {
  return <thead className={cn("bg-slate-50 [&_tr]:border-b", className)} {...p} />;
}
export function TBody({ className, ...p }: React.HTMLAttributes<HTMLTableSectionElement>) {
  return <tbody className={cn("[&_tr:last-child]:border-0", className)} {...p} />;
}
export function TR({ className, ...p }: React.HTMLAttributes<HTMLTableRowElement>) {
  return <tr className={cn("border-b transition-colors hover:bg-slate-50/70", className)} {...p} />;
}
export function TH({ className, ...p }: React.ThHTMLAttributes<HTMLTableCellElement>) {
  return <th className={cn("h-8 px-3 text-left align-middle text-[11px] font-semibold uppercase tracking-wide text-slate-500 whitespace-nowrap", className)} {...p} />;
}
export function TD({ className, ...p }: React.TdHTMLAttributes<HTMLTableCellElement>) {
  return <td className={cn("px-3 py-2 align-middle", className)} {...p} />;
}

export function Skeleton({ className }: { className?: string }) {
  return <div className={cn("animate-pulse rounded-md bg-slate-200/70", className)} />;
}
export function Separator({ className }: { className?: string }) {
  return <div className={cn("h-px w-full bg-border", className)} />;
}
